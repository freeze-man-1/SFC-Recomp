#!/usr/bin/env python3
"""Drive the local web build in a headless Chromium (software WebGL2 through SwiftShader) and collect its log and
screenshots. For testing on machines (or app browser panes) without WebGL.

Needs: tools/web/serve.py running with --disc (default http://127.0.0.1:8642/), chromium on PATH (or --chrome),
python3 websocket-client. Everything stays on 127.0.0.1.

Usage: tools/web/headless_test.py [--secs 120] [--shot-every 10] [--out DIR] [--query "PS2X_GS_STATS=1"] [--movies]
"""
import argparse
import base64
import json
import os
import shutil
import subprocess
import time
import urllib.request

import websocket

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


class Cdp:
    def __init__(self, ws_url):
        self.ws = websocket.create_connection(ws_url, timeout=60, suppress_origin=True)
        self.n = 0
        self.console = []

    def call(self, method, **params):
        self.n += 1
        my = self.n
        self.ws.send(json.dumps({"id": my, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == my:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})
            self.event(msg)

    def event(self, msg):
        if msg.get("method") == "Runtime.consoleAPICalled":
            args = msg["params"]["args"]
            self.console.append(" ".join(str(a.get("value", a.get("description", ""))) for a in args))
        elif msg.get("method") == "Runtime.exceptionThrown":
            d = msg["params"]["exceptionDetails"]
            self.console.append("EXCEPTION " + d.get("exception", {}).get("description", d.get("text", "")))

    def eval(self, expr, await_promise=True):
        r = self.call("Runtime.evaluate", expression=expr, awaitPromise=await_promise, returnByValue=True)
        if "exceptionDetails" in r:
            raise RuntimeError(r["exceptionDetails"])
        return r.get("result", {}).get("value")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8642/")
    ap.add_argument("--chrome", default=shutil.which("chromium") or "/snap/bin/chromium")
    ap.add_argument("--profile", default=os.path.expanduser("~/snap/chromium/common/sfc-web-test"))
    ap.add_argument("--port", type=int, default=9333)
    ap.add_argument("--secs", type=int, default=120)
    ap.add_argument("--shot-every", type=int, default=10)
    ap.add_argument("--out", default=os.path.join(ROOT, "runs", "web-" + time.strftime("%Y%m%d-%H%M%S")))
    ap.add_argument("--query", default="")
    ap.add_argument("--movies", action="store_true", help="copy MOVIE/ too (2.2 GB)")
    ap.add_argument("--start-delay", type=float, default=5, help="seconds after page load before Start")
    ap.add_argument("--eval", default="", help="JavaScript to run (awaited) on the page before Start")
    ap.add_argument("--eval-end", default="", help="JavaScript to run (awaited) on the page at the end; its result is printed")
    ap.add_argument("--press", default="", help="key presses 'Key@sec,...' (DOM key codes, e.g. Enter@60, F10@70, ArrowDown@72)")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)

    chrome = subprocess.Popen([a.chrome, "--headless=new", f"--remote-debugging-port={a.port}",
                               "--remote-debugging-address=127.0.0.1", f"--user-data-dir={a.profile}",
                               "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist",
                               "--autoplay-policy=no-user-gesture-required", "--window-size=1280,1100", "about:blank"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{a.port}/json"))
                page = next(t for t in tabs if t["type"] == "page")
                break
            except Exception:
                time.sleep(0.2)
        cdp = Cdp(page["webSocketDebuggerUrl"])
        cdp.call("Runtime.enable")
        cdp.call("Page.enable")
        cdp.call("Page.navigate", url=a.url + ("?" + a.query if a.query else ""))
        time.sleep(2)
        print("webgl2:", cdp.eval("(() => { const g = document.createElement('canvas').getContext('webgl2');"
                                  " return g ? g.getParameter(g.RENDERER) : null; })()"), flush=True)
        if a.movies or cdp.eval("document.getElementById('start').disabled"):
            cdp.eval(f"document.getElementById('skipMovies').checked = {'false' if a.movies else 'true'}")
            print("copying the disc into OPFS…", flush=True)
            cdp.eval("document.getElementById('fromServer').click()")
            while cdp.eval("document.getElementById('start').disabled"):
                time.sleep(2)
            print(cdp.eval("document.getElementById('status').textContent"), flush=True)
        time.sleep(max(0.0, a.start_delay - 2))
        if a.eval:
            print("eval:", cdp.eval(a.eval), flush=True)
        cdp.eval("document.getElementById('start').click()")
        presses = []
        for item in filter(None, a.press.split(",")):
            k, s = item.split("@")
            presses.append((float(s), k))
        t0 = time.time()
        shot = 0
        while time.time() - t0 < a.secs:
            time.sleep(1)
            el = time.time() - t0
            for s, k in [p for p in presses if p[0] <= el]:
                presses.remove((s, k))
                for typ in ("keyDown", "keyUp"):
                    vk = {"Enter": 13, "Escape": 27, "ArrowUp": 38, "ArrowDown": 40, "ArrowLeft": 37,
                          "ArrowRight": 39, "Backquote": 192}.get(k)
                    if vk is None:
                        vk = 111 + int(k[1:]) if k[0] == "F" and k[1:].isdigit() else ord(k[-1].upper())
                    cdp.call("Input.dispatchKeyEvent", type=typ, key=k, code=k, windowsVirtualKeyCode=vk)
                    time.sleep(0.1)
                print(f"pressed {k} at {el:.0f}s", flush=True)
            if int(el) // a.shot_every >= shot:
                shot += 1
                png = cdp.call("Page.captureScreenshot", format="png")["data"]
                with open(os.path.join(a.out, f"shot_{int(el):04d}.png"), "wb") as f:
                    f.write(base64.b64decode(png))
        if a.eval_end:
            print("eval-end:", cdp.eval(a.eval_end), flush=True)
        log = cdp.eval("document.getElementById('log').textContent")
        with open(os.path.join(a.out, "page.log"), "w", encoding="utf-8") as f:
            f.write(log or "")
        with open(os.path.join(a.out, "console.log"), "w", encoding="utf-8") as f:
            f.write("\n".join(cdp.console))
        print(cdp.eval("document.getElementById('status').textContent"))
        print(f"out: {a.out}")
    finally:
        # The snap's confinement refuses signals from outside, so the browser is closed over the DevTools protocol.
        try:
            v = json.load(urllib.request.urlopen(f"http://127.0.0.1:{a.port}/json/version", timeout=5))
            ws = websocket.create_connection(v["webSocketDebuggerUrl"], timeout=10, suppress_origin=True)
            ws.send(json.dumps({"id": 1, "method": "Browser.close"}))
            ws.recv()
        except Exception as e:
            print(f"could not close the browser: {e}")
        try:
            chrome.wait(15)
        except subprocess.TimeoutExpired:
            pass


if __name__ == "__main__":
    main()
