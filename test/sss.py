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
    spots[spot_id] = 2
    timers[spot_id] = 30
    print("Spot %d reserved for 30s." % spot_id)

def take_spot(spot_id):
    spots[spot_id] = 0
    timers.pop(spot_id, None)
    print("Spot %d now occupied." % spot_id)

def release_spot(spot_id):
    spots[spot_id] = 1
    timers.pop(spot_id, None)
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
start_server()
