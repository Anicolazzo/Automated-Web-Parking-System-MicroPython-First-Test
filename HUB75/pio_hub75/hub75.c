/**
 * Copyright (c) 2020 Raspberry Pi (Trading) Ltd.
 *
 * SPDX-License-Identifier: BSD-3-Clause
 */

#include <stdio.h>
#include <stdint.h>

#include "pico/stdlib.h"
#include "hardware/gpio.h"
#include "hardware/pio.h"
#include "hub75.pio.h"

// --- Panel wiring (64x32, 1/16 scan) ---
#define DATA_BASE_PIN   0
#define DATA_N_PINS     6
#define ROWSEL_BASE_PIN 6      // A..D on 6..9 (avoid 11/12/13)
#define ROWSEL_N_PINS   4
#define CLK_PIN         11
#define STROBE_PIN      12
#define OEN_PIN         13

// --- Logical size ---
#define WIDTH  64
#define HEIGHT 32
#define ROWS_PER_LANE (1u << ROWSEL_N_PINS) // 16 rows per lane
#define LANES 2

// 565 -> gamma-corrected 0x00RRGGBB (B<<16 | G<<8 | R)
static inline uint32_t gamma_correct_565_888(uint16_t pix) {
    uint32_t r = pix & 0xf800u; r *= r;
    uint32_t g = pix & 0x07e0u; g *= g;
    uint32_t b = pix & 0x001fu; b *= b;
    return (b >> 2 << 16) | (g >> 14 << 8) | (r >> 24 << 0);
}
static inline uint16_t rgb565(uint8_t r, uint8_t g, uint8_t b) {
    return (uint16_t)(((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3));
}

// --- Simple 2D framebuffer (RGB565) ---
static uint16_t fb[HEIGHT][WIDTH];

// Draw helpers
static inline void pset(int x, int y, uint16_t c) {
    if ((unsigned)x < WIDTH && (unsigned)y < HEIGHT) fb[y][x] = c;
}
static void clear_fb(uint16_t c) {
    for (int y = 0; y < HEIGHT; ++y)
        for (int x = 0; x < WIDTH; ++x)
            fb[y][x] = c;
}
static void fill_circle(int cx, int cy, int r, uint16_t c) {
    int r2 = r * r;
    for (int dy = -r; dy <= r; ++dy) {
        int y = cy + dy;
        int dxmax = 0;
        // dxmax = floor(sqrt(r^2 - dy^2)) without sqrt: expand until past
        while ((dxmax+1)*(dxmax+1) + dy*dy <= r2) ++dxmax;
        for (int dx = -dxmax; dx <= dxmax; ++dx) pset(cx + dx, y, c);
    }
}
static void draw_smiley(void) {
    const uint16_t YELLOW = rgb565(255, 210, 0);
    const uint16_t BLACK  = rgb565(0, 0, 0);

    clear_fb(rgb565(0,0,0));                  // background
    fill_circle(32, 16, 14, YELLOW);          // face
    fill_circle(24, 12, 2, BLACK);            // left eye
    fill_circle(40, 12, 2, BLACK);            // right eye

    // Smile (thick parabola)
    int cx = 32, cy = 18;
    for (int dx = -10; dx <= 10; ++dx) {
        int x = cx + dx;
        int y = cy + (dx*dx)/10;  // upward-opening parabola gives a smile below center
        pset(x, y, BLACK);
        pset(x, y+1, BLACK);      // thickness
    }
}

int main() {
    stdio_init_all();

    // Init PIO
    PIO pio = pio0;
    uint sm_data = 0, sm_row = 1;
    uint data_prog_offs = pio_add_program(pio, &hub75_data_rgb888_program);
    uint row_prog_offs  = pio_add_program(pio, &hub75_row_program);
    hub75_data_rgb888_program_init(pio, sm_data, data_prog_offs, DATA_BASE_PIN, CLK_PIN);
    hub75_row_program_init(pio, sm_row, row_prog_offs, ROWSEL_BASE_PIN, ROWSEL_N_PINS, STROBE_PIN);

    // Build smiley once, precompute gamma framebuffer
    draw_smiley();
    static uint32_t gfb[HEIGHT][WIDTH];
    for (int y = 0; y < HEIGHT; ++y)
        for (int x = 0; x < WIDTH; ++x)
            gfb[y][x] = gamma_correct_565_888(fb[y][x]);

    static uint32_t gc_row[LANES][WIDTH];

    while (1) {
        for (int rowsel = 0; rowsel < (int)ROWS_PER_LANE; ++rowsel) {
            // Lane 0: y = rowsel, Lane 1: y = rowsel + 16
            int y0 = rowsel;
            int y1 = rowsel + ROWS_PER_LANE;
            for (int x = 0; x < WIDTH; ++x) {
                gc_row[0][x] = gfb[y0][x];
                gc_row[1][x] = gfb[y1][x];
            }
            for (int bit = 0; bit < 8; ++bit) {
                hub75_data_rgb888_set_shift(pio, sm_data, data_prog_offs, bit);
                for (int x = 0; x < WIDTH; ++x) {
                    pio_sm_put_blocking(pio, sm_data, gc_row[0][x]); // top
                    pio_sm_put_blocking(pio, sm_data, gc_row[1][x]); // bottom
                }
                pio_sm_put_blocking(pio, sm_data, 0); // dummy per lane
                pio_sm_put_blocking(pio, sm_data, 0);
                hub75_wait_tx_stall(pio, sm_data);
                hub75_wait_tx_stall(pio, sm_row);
                pio_sm_put_blocking(pio, sm_row, rowsel | (100u * (1u << bit) << 5));
            }
        }
    }
}
