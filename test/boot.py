# Ensures Wi-Fi country is set and gives a quick boot blink.
try:
    import rp2
    rp2.country('US')  # set your country
except:
    pass

try:
    from machine import Pin
    led = Pin("LED", Pin.OUT)
    for _ in range(2):
        led.on(); led.off()
except:
    pass
