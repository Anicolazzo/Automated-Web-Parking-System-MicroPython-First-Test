from hub75 import Hub75
import random

# Create an instance of the Hub75 display (for 32x64)
display = Hub75()  # if your class takes width/height args
# If not, remove the arguments and ensure hub75.py defaults to 64x32 correctly.

try:
    while True:
        # display.clear()  # clear back buffer

        # Draw a few lines crossing near the center
        #display.draw_line(32, 16, 16, 9, 0, 1, 0)
        #display.draw_line(32, 50, 20, 2, 0, 1, 1)

        # Draw a smaller box near the bottom area
        #display.draw_box(1, 16, 13, 15, 1, 1, 1, 1)
        #display.draw_box(18, 16, 13, 15, 1, 1, 1, 1)
        #display.draw_box(34, 16, 13, 15, 1, 1, 1, 1)
        #display.draw_box(50, 16, 13, 15, 1, 1, 1, 1)
        #display.draw_box(66, 16, 13, 15, 1, 1, 1, 1)

        display.color_select(2)

        display.copy_back_buffer()  # copy back buffer to draw buffer

except KeyboardInterrupt:
    pass
