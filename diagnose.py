import os
import requests
from playwright.sync_api import sync_playwright

TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT = os.environ["TELEGRAM_CHAT_ID"]
USER = os.environ["BEACON_USER"]
PWD = os.environ["BEACON_PASSWORD"]
URL = "https://beacon.ciee.org/participant/385956/connect/find-a-host"
API = f"https://api.telegram.org/bot{TOKEN}"


def msg(text):
    requests.post(f"{API}/sendMessage",
                  data={"chat_id": CHAT, "text": text[:4000]})


def photo(path, caption):
    with open(path, "rb") as f:
        requests.post(f"{API}/sendPhoto",
                      data={"chat_id": CHAT, "caption": caption},
                      files={"photo": f})


calls = []


def on_response(r):
    ctype = r.headers.get("content-type") or ""
    if "json" in ctype:
        calls.append(r.url.split("?")[0])


try:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 1500})
        page.on("response", on_response)
        page.goto(URL, wait_until="networkidle")
        page.screenshot(path="before.png")
        photo("before.png", "Giris oncesi sayfa")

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
        page.wait_for_timeout(5000)
        page.screenshot(path="after.png")
        photo("after.png", "Giris sonrasi: " + page.url.split("?")[0])
        msg("JSON adresleri:\n" + "\n".join(sorted(set(calls))[:30]))
        browser.close()
except Exception as e:
    msg("Hata: " + repr(e))
    raise
