import time, machine
import hub75  # your module with Hub75, color_select, start_server()

# Small power-up delay so brownouts/chargers settle before init
time.sleep_ms(800)

# LED on while starting
try:
    from machine import Pin
    led = Pin("LED", Pin.OUT)
    led.on()
except:
    led = None

# Init display and paint all sectors green
hub75.display = hub75.Hub75(orientation="landscape")
for i in range(1, 9):
    hub75.color_select(hub75.display, i, "green")

# Start web server (your start_server has mDNS parking.local if available)
if led: led.off()
hub75.start_server()   # blocks; runs on power-up automatically
