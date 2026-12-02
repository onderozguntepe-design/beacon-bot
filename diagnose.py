import os
import json
import requests
from playwright.sync_api import sync_playwright

TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT = os.environ["TELEGRAM_CHAT_ID"]
USER = os.environ["BEACON_USER"]
PWD = os.environ["BEACON_PASSWORD"]
URL = "https://beacon.ciee.org/participant/385956/connect/find-a-host"
API = f"https://api.telegram.org/bot{TOKEN}"


def msg(text):
    for i in range(0, len(text), 3500):
        requests.post(f"{API}/sendMessage",
                      data={"chat_id": CHAT, "text": text[i:i + 3500]})


captured = []


def on_response(r):
    if "/Connect/" in r.url and "hosts" in r.url.lower():
        captured.append(r)


try:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 1500})
        page.on("response", on_response)
        page.goto(URL, wait_until="networkidle")

        pw = page.locator("input[type=password]").first
        if pw.count() > 0:
            user = page.locator("input[type=text], input[type=email]").first
            user.fill(USER)
            pw.fill(PWD)
            pw.press("Enter")
            page.wait_for_load_state("networkidle")
            page.wait_for_timeout(5000)

        if "find-a-host" not in page.url:
            page.goto(URL, wait_until="networkidle")
        page.wait_for_timeout(6000)

        out = []
        for r in captured:
            req = r.request
            try:
                body = r.text()
            except Exception as e:
                body = "okunamadi: " + repr(e)
            out.append({
                "method": req.method,
                "url": r.url,
                "post_data": req.post_data,
                "status": r.status,
                "body": body[:3000],
            })
        msg(json.dumps(out, indent=1, ensure_ascii=False))
        browser.close()
except Exception as e:
    msg("Hata: " + repr(e))
    raise
