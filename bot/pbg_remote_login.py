#!/usr/bin/env python3
"""Polsat Box Go: one-time login done BY A PERSON, from a phone.

The bot never solves or bypasses the captcha. This script opens a real browser through the
NordVPN Poland tunnel, fills in the login, and shows that browser on a private web page
(random secret link, sent by Telegram, open for max 30 minutes). The person taps the login
button and solves any captcha by hand. When Polsat says "logged:true", the script saves the
session to bot/secrets/pbg_state.json (not in git) and stops.

Run:  xvfb-run -a python3 bot/pbg_remote_login.py
"""
import base64, json, os, queue, re, secrets, subprocess, sys, threading, time, urllib.request, pathlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import bot
from playwright.sync_api import sync_playwright

SEC = bot.ROOT / "secrets"
STATE = SEC / "pbg_state.json"
LPORT = 8765
TOKEN = secrets.token_urlsafe(24)
VW, VH = 1000, 760
ACTIONS = queue.Queue()
SHOT = {"jpg": b""}
LIMIT = 30 * 60

PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Polsat login</title><style>body{margin:0;background:#111;color:#eee;font:16px system-ui}img{width:100%;display:block;touch-action:manipulation}
.bar{display:flex;gap:6px;padding:8px;flex-wrap:wrap}input{flex:1;min-width:150px;font-size:16px;padding:8px}button{font-size:16px;padding:8px 12px}</style></head>
<body><div class="bar"><span id="st">Tap the picture to click. Type below to write.</span></div>
<img id="s" src="">
<div class="bar"><input id="t" placeholder="text to type"><button onclick="typ()">Type</button><button onclick="key('Enter')">Enter</button>
<button onclick="key('Backspace')">⌫</button><button onclick="sc(-400)">▲</button><button onclick="sc(400)">▼</button></div>
<script>
const B=location.pathname.replace(/\\/$/,'');const W=__VW__,H=__VH__;
function post(p,d){return fetch(B+'/'+p,{method:'POST',body:JSON.stringify(d)})}
const img=document.getElementById('s');
img.addEventListener('click',e=>{const r=img.getBoundingClientRect();post('click',{x:(e.clientX-r.left)*W/r.width,y:(e.clientY-r.top)*H/r.height})});
function typ(){const t=document.getElementById('t');post('type',{text:t.value});t.value=''}
function key(k){post('key',{key:k})} function sc(d){post('scroll',{dy:d})}
async function loop(){try{const r=await fetch(B+'/shot?'+Date.now());if(r.status==410){document.getElementById('st').textContent='Done. You can close this page.';return}
const b=await r.blob();img.src=URL.createObjectURL(b)}catch(e){} setTimeout(loop,700)} loop();
</script></body></html>""".replace("__VW__", str(VW)).replace("__VH__", str(VH))

DONE = threading.Event()


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _ok(self, body, ctype):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.rstrip("/") == "/" + TOKEN:
            return self._ok(PAGE.encode(), "text/html; charset=utf-8")
        if self.path.startswith("/" + TOKEN + "/shot"):
            if DONE.is_set():
                self.send_response(410); self.end_headers(); return
            return self._ok(SHOT["jpg"], "image/jpeg")
        self.send_response(404); self.end_headers()

    def do_POST(self):
        m = re.fullmatch(r"/" + re.escape(TOKEN) + r"/(click|type|key|scroll)", self.path)
        if not m:
            self.send_response(404); self.end_headers(); return
        n = int(self.headers.get("Content-Length") or 0)
        try:
            ACTIONS.put((m.group(1), json.loads(self.rfile.read(n) or b"{}")))
        except Exception:
            pass
        self._ok(b"ok", "text/plain")


def tg(text):
    env = {}
    for line in (SEC / "telegram.env").read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip("'\"")
    body = json.dumps({"chat_id": env["TELEGRAM_CHAT_ID"], "text": text, "disable_web_page_preview": True}).encode()
    urllib.request.urlopen(urllib.request.Request(f"https://api.telegram.org/bot{env['TELEGRAM_BOT_TOKEN']}/sendMessage", body,
                                                  {"Content-Type": "application/json"}), timeout=20)


def start_tunnel():
    exe = os.environ.get("CLOUDFLARED") or "cloudflared"
    p = subprocess.Popen([exe, "tunnel", "--no-autoupdate", "--url", f"http://localhost:{LPORT}"], stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True)
    t0 = time.time()
    while time.time() - t0 < 60:
        line = p.stdout.readline()
        m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", line or "")
        if m:
            threading.Thread(target=lambda: [None for _ in p.stdout], daemon=True).start()
            return p, m.group(0)
    p.kill()
    raise RuntimeError("cloudflared gave no URL")


def logged_in(ctx):
    for c in ctx.cookies():
        if c["name"] == "client-context-token":
            g = bot.jwt_groups(json.dumps({"result": c["value"]})) or []
            return "logged:true" in g
    return False


def main():
    env = dict(l.strip().split("=", 1) for l in (SEC / "polsatboxgo.env").read_text().splitlines() if "=" in l)
    user, pw = env["PBG_USER"], env["PBG_PASS"].strip("'")
    srv = ThreadingHTTPServer(("127.0.0.1", LPORT), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    tun = bot.make_tunnel(bot.secret_for("NORD_PL_WG"))
    cf = None
    try:
        with sync_playwright() as p:
            b = p.chromium.launch(headless=False, proxy={"server": bot.PROXY}, executable_path=os.environ.get("BOT_CHROME") or None)
            ctx = b.new_context(viewport={"width": VW, "height": VH}, locale="pl-PL", timezone_id="Europe/Warsaw")
            pg = ctx.new_page()
            pg.goto("https://polsatboxgo.pl/uzytkownik/zaloguj", wait_until="domcontentloaded", timeout=90000)
            pg.wait_for_timeout(5000)
            bot.click_first(pg, bot.CONSENT)
            try:
                pg.fill("input[name=email]", user)
                pg.fill("input[name=password]", pw)
            except Exception:
                pass
            cf, url = start_tunnel()
            tg(f"Polsat Box Go: open this link on your phone, tap 'Zaloguj się' and solve the captcha if one shows. "
               f"Link works for 30 minutes:\n{url}/{TOKEN}")
            print("link sent by Telegram", flush=True)
            t0 = time.time()
            while time.time() - t0 < LIMIT:
                while not ACTIONS.empty():
                    kind, d = ACTIONS.get()
                    try:
                        if kind == "click":
                            pg.mouse.click(float(d["x"]), float(d["y"]))
                        elif kind == "type":
                            pg.keyboard.type(str(d.get("text", ""))[:200], delay=60)
                        elif kind == "key" and d.get("key") in ("Enter", "Backspace", "Tab"):
                            pg.keyboard.press(d["key"])
                        elif kind == "scroll":
                            pg.mouse.wheel(0, float(d.get("dy", 0)))
                    except Exception as e:
                        print("action error", type(e).__name__, flush=True)
                try:
                    SHOT["jpg"] = pg.screenshot(type="jpeg", quality=60)
                except Exception:
                    pass
                if logged_in(ctx):
                    pg.wait_for_timeout(3000)
                    STATE.parent.mkdir(exist_ok=True)
                    ctx.storage_state(path=str(STATE))
                    STATE.chmod(0o600)
                    DONE.set()
                    print("LOGGED IN, session saved", flush=True)
                    tg("✅ Polsat Box Go: login done. The bot saved the session. You can close the page.")
                    time.sleep(5)
                    break
                time.sleep(0.5)
            else:
                print("timeout, no login", flush=True)
                tg("Polsat Box Go: the login link timed out (30 min). Nothing was saved.")
            b.close()
    finally:
        DONE.set()
        if cf:
            cf.kill()
        srv.shutdown()
        tun.close()


if __name__ == "__main__":
    main()
