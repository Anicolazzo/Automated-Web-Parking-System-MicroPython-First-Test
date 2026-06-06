# hub75.py for Raspberry Pi Pico — 32x64 HUB75 (1/16 scan, ABCD)
# Andy Crook 2025 https://github.com/andycrook
# Acknowledgement of https://github.com/benevpi/PicoPythonHub75

import rp2
import time
from machine import Pin
import array
import _thread
import fonts as FONT
import random

# Wiring (typical 32x64, 1/16 scan, dual data-lane):
#
# Data: R0 G0 B0 R1 G1 B1  -> 6 pins contiguous, starting at data_pin_start
# Rows: A  B  C  D         -> 4 pins contiguous, starting at row_pin_start
# CLK  -> clock_pin
# LAT  -> latch_pin_start (sideset bit 0)
# OE   -> latch_pin_start+1 (sideset bit 1)

# ---------------------------------------------------------------------------
# PIO Programs
# ---------------------------------------------------------------------------

@rp2.asm_pio(
    out_shiftdir=1,
    autopull=True,
    pull_thresh=24,
    out_init=(
        rp2.PIO.OUT_HIGH, rp2.PIO.OUT_LOW, rp2.PIO.OUT_HIGH,
        rp2.PIO.OUT_HIGH, rp2.PIO.OUT_HIGH, rp2.PIO.OUT_HIGH
    ),
    sideset_init=(rp2.PIO.OUT_LOW,)
)
def data_hub75():
    # Clock out 24 bits (4 pixels × 6 bits/pixel)
    out(pins, 6)
    nop()        .side(1)
    nop()        .side(0)
    out(pins, 6)
    nop()        .side(1)
    nop()        .side(0)
    out(pins, 6)
    nop()        .side(1)
    nop()        .side(0)
    out(pins, 6)
    nop()        .side(1)
    nop()        .side(0)
    wrap()

@rp2.asm_pio(
    out_shiftdir=1,
    autopull=False,
    out_init=(rp2.PIO.OUT_LOW, rp2.PIO.OUT_LOW, rp2.PIO.OUT_LOW, rp2.PIO.OUT_LOW),
    sideset_init=(rp2.PIO.OUT_LOW, rp2.PIO.OUT_LOW)
)
def row_hub75():
    # Pull row bits (ABCD) into OSR, put on pins, pulse LAT via sideset
    wrap_target()
    pull()                   # OSR <= row index (ABCD)
    nop()      .side(2)      # sideset '10' (OE/LAT precondition if desired)
    out(pins, 4)   [2]       # output ABCD
    nop()      .side(1)      # LAT high
    nop()      .side(0)      # LAT low
    nop()      .side(0)
    wrap()

# ---------------------------------------------------------------------------
# Hub75 Class Definition
# ---------------------------------------------------------------------------

class Hub75:
    def __init__(self,
                 data_pin_start=2,
                 clock_pin=13,
                 latch_pin_start=14,
                 row_pin_start=8,
                 orientation="landscape"  # "landscape" or "portrait"
                 ):
        # Configuration for 32x64 HUB75 panel
        self.width = 64      # 64 pixels wide
        self.height = 32     # 32 pixels tall
        self.num_rows = 16   # 16 row addresses (A,B,C,D) for 1/16 scan
        self.blocks_per_row = 16  # 64 pixels / 4 pixels-per-block = 16 blocks
        self.buf_size = self.num_rows * self.blocks_per_row  # 16 * 16 = 256 blocks
        self.orientation = orientation

        # Triple buffers (arrays of 24-bit blocks in 32-bit 'I' slots)
        self.buffer1 = array.array("I", [0] * self.buf_size)
        self.buffer2 = array.array("I", [0] * self.buf_size)
        self.buffer3 = array.array("I", [0] * self.buf_size)

        self.draw_buffer = self.buffer1
        self.frame_buffer = self.buffer2
        self.back_buffer  = self.buffer3

        # PIO state machines
        self.sm_data = rp2.StateMachine(
            0, data_hub75,
            out_base=Pin(data_pin_start),
            sideset_base=Pin(clock_pin),
            freq=20_000_000
        )
        self.sm_row = rp2.StateMachine(
            1, row_hub75,
            out_base=Pin(row_pin_start),
            sideset_base=Pin(latch_pin_start),
            freq=20_000_000
        )

        self.sm_data.active(1)
        self.sm_row.active(1)

        self.running = True
        _thread.start_new_thread(self._refresh, ())

    def _refresh(self):
        """
        Refresh thread: outputs frame_buffer row-by-row.
        After a full sweep, copies draw_buffer -> frame_buffer.
        """
        row_index = 0
        while self.running:
            # Select row (ABCD) - only 16 row addresses for 32 physical rows
            self.sm_row.put(row_index & 0x0F)

            # Stream the 16 blocks for this row
            base = row_index * self.blocks_per_row
            for i in range(self.blocks_per_row):
                self.sm_data.put(self.frame_buffer[base + i])

            row_index += 1
            if row_index >= self.num_rows:  # Only 16 row addresses!
                row_index = 0
                # Copy draw -> frame
                fb = self.frame_buffer
                db = self.draw_buffer
                for i in range(self.buf_size):
                    fb[i] = db[i]

    def _map_coordinates(self, x, y):
        """Map logical coordinates to physical panel coordinates based on orientation"""
        if self.orientation == "landscape":
            # No transformation - x is width (64), y is height (32)
            return x, y
        else:  # portrait
            # Rotate 90 degrees counter-clockwise
            # Logical x becomes physical y
            # Logical y becomes physical (31 - x) to maintain orientation
            return y, 31 - x

    def set_pixel(self, x, y, r, g, b):
        """
        Set (x,y) in 32x64. 
        - 16 row addresses control 32 physical rows via dual data lines
        - R1/G1/B1 control rows 0-15 (top half)
        - R2/G2/B2 control rows 16-31 (bottom half)
        """
        if not (0 <= x < 64 and 0 <= y < 32):
            return

        # Map to physical coordinates
        phys_x, phys_y = self._map_coordinates(x, y)

        block = phys_x >> 2                 # 0..15 (64 pixels / 4 = 16 blocks)
        bit_offset = (phys_x & 3) * 6       # 0,6,12,18
        
        # CORRECTED: For 32 rows, we only have 16 row addresses
        # Each row address controls 2 physical rows (top and bottom halves)
        row_addr = 15 - (phys_y & 0x0F)     # Inverted mapping for 0-15
        
        # Use R2/G2/B2 (upper 3 bits) for bottom half (rows 16-31)
        if phys_y >= 16:
            bit_offset += 3

        index = row_addr * self.blocks_per_row + block

        color = (int(r) & 1) | ((int(g) & 1) << 1) | ((int(b) & 1) << 2)
        mask = 0b111 << bit_offset
        self.back_buffer[index] = (self.back_buffer[index] & ~mask) | (color << bit_offset)

    def clear(self):
        """Clear the back buffer"""
        for i in range(self.buf_size):
            self.back_buffer[i] = 0

    def copy_back_buffer(self):
        """Copy back_buffer to draw_buffer for display"""
        for i in range(self.buf_size):
            self.draw_buffer[i] = self.back_buffer[i]

    def draw_box(self, x, y, w, h, r, g, b, filled=0):
        """Draw a box at (x,y) with size (w,h)"""
        if filled == 0:
            # Outline - only draw if coordinates are valid
            # Top line
            for i in range(x, min(x + w, 64)):
                if 0 <= y < 32:
                    self.set_pixel(i, y, r, g, b)
            # Bottom line
            bottom_y = y + h - 1
            for i in range(x, min(x + w, 64)):
                if 0 <= bottom_y < 32:
                    self.set_pixel(i, bottom_y, r, g, b)
            # Left line
            for j in range(y + 1, min(y + h - 1, 32)):
                if 0 <= x < 64:
                    self.set_pixel(x, j, r, g, b)
            # Right line
            right_x = x + w - 1
            for j in range(y + 1, min(y + h - 1, 32)):
                if 0 <= right_x < 64:
                    self.set_pixel(right_x, j, r, g, b)
        else:
            # Filled
            for i in range(x, min(x + w, 64)):
                for j in range(y, min(y + h, 32)):
                    self.set_pixel(i, j, r, g, b)

    def draw_line(self, x1, y1, x2, y2, r, g, b):
        """Draw a line from (x1,y1) to (x2,y2) using Bresenham's algorithm"""
        dx = abs(x2 - x1)
        dy = abs(y2 - y1)
        sx = 1 if x1 < x2 else -1
        sy = 1 if y1 < y2 else -1
        err = dx - dy
        
        x, y = x1, y1
        while True:
            if 0 <= x < 64 and 0 <= y < 32:
                self.set_pixel(x, y, r, g, b)
            if x == x2 and y == y2:
                break
            e2 = 2 * err
            if e2 > -dy:
                err -= dy
                x += sx
            if e2 < dx:
                err += dx
                y += sy

    def draw_circle(self, x0, y0, radius, r, g, b):
        """Draw a circle centered at (x0,y0) with given radius"""
        x = radius
        y = 0
        err = 0
        while x >= y:
            points = [
                (x0 + x, y0 + y), (x0 + y, y0 + x),
                (x0 - y, y0 + x), (x0 - x, y0 + y),
                (x0 - x, y0 - y), (x0 - y, y0 - x),
                (x0 + y, y0 - x), (x0 + x, y0 - y)
            ]
            for px, py in points:
                if 0 <= px < 64 and 0 <= py < 32:
                    self.set_pixel(px, py, r, g, b)
            y += 1
            err += 1 + 2 * y
            if 2 * (err - x) + 1 > 0:
                x -= 1
                err += 1 - 2 * x

    def draw_text(self, x, y, font_name, text, r, g, b, spacing=1, scale=1):
        """
        Draw text using the specified font.
        For 32x64 display, coordinates are adjusted to fit the taller display.
        """
        # Simple implementation - you can expand this with actual font rendering
        char_x = x
        for char in text:
            # Simple 5x7 character drawing (placeholder)
            if char == 'H':
                self.draw_box(char_x, y, 1, 7, r, g, b, 1)  # Left vertical
                self.draw_box(char_x + 4, y, 1, 7, r, g, b, 1)  # Right vertical
                self.draw_box(char_x, y + 3, 5, 1, r, g, b, 1)  # Middle horizontal
            elif char == 'I':
                self.draw_box(char_x + 2, y, 1, 7, r, g, b, 1)  # Middle vertical
            elif char == '!':
                self.draw_box(char_x + 2, y, 1, 5, r, g, b, 1)  # Vertical line
                self.draw_box(char_x + 2, y + 6, 1, 1, r, g, b, 1)  # Dot
            # Add more characters as needed
            
            char_x += 6 + spacing  # Move to next character position

    def fill(self, r, g, b):
        """Fill entire display with specified color"""
        for i in range(64):
            for j in range(32):
                self.set_pixel(i, j, r, g, b)

    def test_all_rows(self):
        """Test function to verify ALL 32 rows work correctly"""
        print("Testing all 32 rows...")
        self.clear()
        
        # Fill each row with a different pattern to see all rows
        for row in range(32):
            for col in range(64):
                # Alternate colors every 8 pixels to create stripes
                if (col // 4) % 2 == 0:
                    self.set_pixel(col, row, 1, 1, 1)  # White
                else:
                    self.set_pixel(col, row, 1, 0, 0)  # Red
        
        self.copy_back_buffer()
        print("You should see 32 alternating red/white striped rows")
        time.sleep(3)

def color_select(display, sector, color_val):
    # FIXED: Use tuples () instead of sets {} for ordered, subscriptable colors
    if color_val == "green":
        color = (0, 0, 1)  # Tuple - ordered and subscriptable
    elif color_val == "red":
        color = (1, 0, 0)  # Tuple - ordered and subscriptable
    else:
        color = (1, 0, 1)  # Tuple - ordered and subscriptable

    if sector == 1:
        display.draw_box(1, 2, 13, 14, color[0], color[1], color[2], 1)
    elif sector == 2:
        display.draw_box(18, 2, 13, 14, color[0], color[1], color[2], 1)
    elif sector == 3:
        display.draw_box(34, 2, 13, 14, color[0], color[1], color[2], 1)
    elif sector == 4:
        display.draw_box(50, 2, 13, 14, color[0], color[1], color[2], 1)
    elif sector == 5:
        display.draw_box(1, 18, 13, 14, color[0], color[1], color[2], 1)
    elif sector == 6:
        display.draw_box(18, 18, 13, 14, color[0], color[1], color[2], 1)
    elif sector == 7:
        display.draw_box(34, 18, 13, 14, color[0], color[1], color[2], 1)
    elif sector == 8:
        display.draw_box(50, 18, 13, 14, color[0], color[1], color[2], 1)
    
    display.copy_back_buffer()

# Demo function for testing
def run_demo():
    """Run a simple demo on the 32x64 display"""
    print("Testing with landscape orientation...")
    display = Hub75(orientation="landscape")
    
    try:
        # First test all 32 rows
        display.test_all_rows()
            
    except KeyboardInterrupt:
        display.running = False


    
    
    
    import network
import socket
import time
import machine
import ujson
import uselect  # <-- non-blocking multiplexing

# ==== Parking Logic ====
spots = {i: 1 for i in range(1, 9)}   # 1=empty, 2=reserved, 0=full
timers = {}                            # spot_id: seconds remaining

def reserve_spot(spot_id):
    if spots.get(spot_id, 0) != 1:
        print("Spot %d not available." % spot_id)
        return
    color_select(display, spot_id, "ur mom")
    spots[spot_id] = 2
    timers[spot_id] = 30
    print("Spot %d reserved for 30s." % spot_id)

def take_spot(spot_id):
    spots[spot_id] = 0
    timers.pop(spot_id, None)
    color_select(display, spot_id, "red")
    print("Spot %d now occupied." % spot_id)

def release_spot(spot_id):
    spots[spot_id] = 1
    timers.pop(spot_id, None)
    color_select(display, spot_id, "green")
    print("Spot %d released." % spot_id)

# ==== Wi-Fi Setup ====
WIFI_SSID = "GU Hackathon"
WIFI_PASSWORD = ""

led = machine.Pin("LED", machine.Pin.OUT)
led.value(0)

# ==== HTML Page ====
def build_page():
    html = [
        "HTTP/1.1 200 OK\r\nContent-Type:text/html; charset=utf-8\r\nConnection:close\r\n\r\n",
        "<!DOCTYPE html><html><head><meta name='viewport' content='width=device-width,initial-scale=1'>",
        "<title>Pico Parking</title>",
        "<style>",
        "body{font-family:sans-serif;margin:16px;background:#111;color:#eee}",
        ".lot{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}",
        ".spot{position:relative;border-radius:10px;padding-top:60%;overflow:hidden;box-shadow:0 2px 6px rgba(0,0,0,.5)}",
        ".label{position:absolute;top:6px;left:8px;font-weight:bold;text-shadow:0 1px 2px #000}",
        ".timer{position:absolute;top:6px;right:8px;opacity:.85}",
        ".controls{position:absolute;bottom:6px;left:6px;right:6px;display:flex;gap:6px}",
        ".btn{flex:1 1 33%;text-align:center;padding:6px 8px;border-radius:8px;border:1px solid #333;text-decoration:none;background:#222;color:#fff}",
        ".empty{background:#0b7a0b}",
        ".reserved{background:#b58900}",
        ".full{background:#a00}",
        ".stall{background-image:repeating-linear-gradient(90deg,rgba(255,255,255,.18)0 8px,transparent 8px 16px)}",
        "</style>",
        "<script>",
        "async function refreshData(){",
        "  try{",
        "    const r=await fetch('/data'); const d=await r.json();",
        "    for(let i=1;i<=8;i++){",
        "      const v=d.spots[i]; const t=d.timers[i]||0;",
        "      const el=document.getElementById('s'+i); if(!el) continue;",
        "      const cls=(v===1)?'empty':(v===2)?'reserved':'full';",
        "      el.className='spot '+cls+' stall';",
        "      el.querySelector('.timer').textContent = t? (t+'s') : '';",
        "    }",
        "  }catch(e){console.log(e)}",
        "}",
        "setInterval(refreshData,500);",
        "</script></head><body>",
        "<h1>Pico Parking</h1>",
        "<div class='lot'>"
    ]
    for i in range(1,9):
        v = spots[i]
        cls = 'empty' if v==1 else ('reserved' if v==2 else 'full')
        t_rem = timers.get(i, 0)
        html.append(
            "<div class='spot %s stall' id='s%d'>"
            "<div class='label'>Spot %d</div>"
            "<div class='timer'>%s</div>"
            "<div class='controls'>"
            "<a class='btn' href='/reserve?spot=%d'>Reserve</a>"
            "<a class='btn' href='/release?spot=%d'>Release</a>"
            "<a class='btn' href='/take?spot=%d'>Occupy</a>"
            "</div>"
            "</div>" % (cls, i, i, (str(t_rem) if t_rem else ''), i, i, i)
        )
    html.append("</div></body></html>")
    return "".join(html)

def _snapshot_state():
    s = {str(k): v for k, v in spots.items()}
    t = {str(k): v for k, v in timers.items()}
    return {"spots": s, "timers": t}

def _tick_timers():
    """Decrement timers by one second and handle expirations."""
    to_remove = []
    for spot_id, remaining in list(timers.items()):
        new_rem = remaining - 1
        timers[spot_id] = new_rem
        if new_rem <= 0:
            if spots.get(spot_id, 1) == 2:
                release_spot(spot_id)
                print("Spot %d expired — now empty." % spot_id)
            to_remove.append(spot_id)
    for s in to_remove:
        timers.pop(s, None)

# ==== HTTP Server (single loop + timer ticks) ====
def start_server():
    # Connect Wi-Fi
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    wlan.connect(WIFI_SSID, WIFI_PASSWORD)
    while not wlan.isconnected():
        time.sleep(0.2)
    ip = wlan.ifconfig()[0]
    print("Connected! Open http://%s/" % ip)

    # Socket (non-blocking accept via select)
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(('0.0.0.0', 80))
    s.listen(8)
    s.setblocking(False)
    print("Server on", ip)

    poller = uselect.select
    TICK_MS = 1000
    next_tick = time.ticks_add(time.ticks_ms(), TICK_MS)

    while True:
        try:
            # Prioritize server: wait up to 100ms for a client
            r, _, _ = poller([s], [], [], 0.1)
            if r:
                cl, addr = s.accept()
                cl.settimeout(2)
                req = cl.recv(1024)
                if not req:
                    cl.close()
                else:
                    first = req.decode().split("\r\n")[0]
                    print(first)

                    if first.startswith("GET /data"):
                        payload = ujson.dumps(_snapshot_state()).encode()
                        hdr = (
                            b"HTTP/1.1 200 OK\r\n"
                            b"Content-Type: application/json\r\n"
                            b"Connection: close\r\n"
                            b"Content-Length: " + str(len(payload)).encode() + b"\r\n\r\n"
                        )
                        cl.send(hdr)
                        cl.send(payload)
                        cl.close()
                    else:
                        if "GET /reserve?spot=" in first:
                            try: reserve_spot(int(first.split("spot=")[1].split()[0]))
                            except: pass
                        elif "GET /release?spot=" in first:
                            try: release_spot(int(first.split("spot=")[1].split()[0]))
                            except: pass
                        elif "GET /take?spot=" in first:
                            try: take_spot(int(first.split("spot=")[1].split()[0]))
                            except: pass

                        led.value(any(v != 1 for v in spots.values()))
                        cl.sendall(build_page().encode())
                        cl.close()

            # Timer tick(s) without a separate thread
            now = time.ticks_ms()
            while time.ticks_diff(now, next_tick) >= 0:
                _tick_timers()
                led.value(any(v != 1 for v in spots.values()))
                next_tick = time.ticks_add(next_tick, TICK_MS)

        except Exception as e:
            print("Error:", e)
            try:
                cl.close()
            except:
                pass
            time.sleep(0.05)

# ==== Run Server ====

if __name__ == "__main__":
    display = Hub75(orientation="landscape")
    color_select(display, 1, "green")
    color_select(display, 2, "green")
    color_select(display, 3, "green")
    color_select(display, 4, "green")
    color_select(display, 5, "green")
    color_select(display, 6, "green")
    color_select(display, 7, "green")
    color_select(display, 8, "green")
    start_server()