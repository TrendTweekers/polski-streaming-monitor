#!/usr/bin/env python3
"""Polsat Box Go: one-time login done BY A PERSON at the PC (WSLg window).

Step 1: opens a plain Chrome window (not automated) through the NordVPN Poland tunnel, with its
own profile in bot/secrets/pbg_profile (not in git). The person logs in by hand and closes the window.
Step 2: the bot opens the same profile, checks "logged:true" and saves bot/secrets/pbg_state.json.

Run:  python3 bot/pbg_local_login.py
"""
import glob, json, os, subprocess, sys, pathlib

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import bot
from playwright.sync_api import sync_playwright

SEC = bot.ROOT / "secrets"
STATE = SEC / "pbg_state.json"
PROFILE = SEC / "pbg_profile"
URL = "https://polsatboxgo.pl/uzytkownik/zaloguj"


def logged_in(ctx):
    for c in ctx.cookies():
        if c["name"] == "client-context-token":
            return "logged:true" in (bot.jwt_groups(json.dumps({"result": c["value"]})) or [])
    return False


def main():
    chrome = os.environ.get("BOT_CHROME") or sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium-*/chrome-linux64/chrome")))[-1]
    PROFILE.mkdir(exist_ok=True)
    tun = bot.make_tunnel(bot.secret_for("NORD_PL_WG"))
    try:
        print("Chrome window opens now. Log in, then CLOSE the window.", flush=True)
        subprocess.run([chrome, f"--user-data-dir={PROFILE}", f"--proxy-server={bot.PROXY}", "--lang=pl",
                        "--no-first-run", "--no-default-browser-check", URL],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("Window closed. Checking the login...", flush=True)
        with sync_playwright() as p:
            ctx = p.chromium.launch_persistent_context(str(PROFILE), headless=True, executable_path=chrome,
                                                       proxy={"server": bot.PROXY}, locale="pl-PL", timezone_id="Europe/Warsaw")
            pg = ctx.pages[0] if ctx.pages else ctx.new_page()
            pg.goto("https://polsatboxgo.pl/", wait_until="domcontentloaded", timeout=90000)
            pg.wait_for_timeout(6000)
            if logged_in(ctx):
                ctx.storage_state(path=str(STATE))
                STATE.chmod(0o600)
                print("LOGGED IN, session saved.", flush=True)
            else:
                print("NOT logged in. Nothing saved. Run again.", flush=True)
            ctx.close()
    finally:
        tun.close()


if __name__ == "__main__":
    main()
