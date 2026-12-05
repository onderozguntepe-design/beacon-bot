import json
import os
import time

import requests
from playwright.sync_api import sync_playwright

# ---------- Ayarlar (istersen değiştir) ----------
POLL_SECONDS = 120        # kontrol aralığı (saniye)
MAX_NOTIFS = 5            # aynı iş için en fazla bildirim sayısı
REMIND_SECONDS = 60       # aynı iş için bildirimler arası bekleme
RUN_SECONDS = 340 * 60    # bir çalışma ne kadar sürsün
ERROR_ALERT_GAP = 30 * 60
STATE_FILE = "state.json"
# --------------------------------------------------

TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT = os.environ["TELEGRAM_CHAT_ID"]
USER = os.environ["BEACON_USER"]
PWD = os.environ["BEACON_PASSWORD"]
PID = os.environ["BEACON_PARTICIPANT_ID"]

PAGE_URL = f"https://beacon.ciee.org/participant/{PID}/connect/find-a-host"
HOSTS_URL = f"https://api.ciee.org/beacon/Connect/{PID}/hosts"
JOBTYPES_URL = "https://api.ciee.org/beacon/LookupList/jobtypes"
TG = f"https://api.telegram.org/bot{TOKEN}"

DEFAULT_BODY = {
    "mode": "findahost", "sort": "HostName asc",
    "earliestArrivalDate": None, "latestDepartureDate": None,
    "jobLatestStartDate": None, "jobLatestEndDate": None,
    "page": 1, "pageSize": 10,
}
SKIP_HEADERS = {"host", "content-length", "connection", "cookie",
                "accept-encoding"}


class AuthError(Exception):
    pass


def safe(e):
    text = (type(e).__name__ + ": " + str(e))[:300]
    for secret in (TOKEN, PWD):
        if secret:
            text = text.replace(secret, "***")
    return text


def tg(text):
    try:
        requests.post(
            f"{TG}/sendMessage",
            data={"chat_id": CHAT, "text": text[:4000],
                  "disable_web_page_preview": "true"},
            timeout=20,
        )
    except Exception as e:
        print("Telegram gonderilemedi:", type(e).__name__)


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f), False
    return {"hosts": {}}, True


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1, ensure_ascii=False)


def host_id(h):
    return str(h.get("hostProfileId") or h.get("siteOfActivityId")
               or h.get("hostName"))


def pkey(h, p):
    return "|".join([
        host_id(h), str(p.get("jobTypeId")),
        str(p.get("jobLatestStartDate"))[:10],
        str(p.get("jobLatestEndDate"))[:10],
    ])


def housing(p):
    if p.get("housingForAllParticipants"):
        return "herkese konaklama var"
    if p.get("housingForSomeParticipants"):
        return "bazılarına konaklama var"
    if p.get("housingNotProvided"):
        return "konaklama yok"
    return "konaklama bilgisi yok"


def message(h, kind, n, jobtypes):
    title = "🆕 Yeni host" if kind == "new" else "➕ Yeni pozisyon eklendi"
    name = h.get("hostName") or h.get("siteOfActivityName")
    lines = [
        f"{title}: {name}",
        f"📍 {h.get('siteOfActivityCity')}, "
        f"{h.get('siteOfActivityState') or h.get('state')}",
    ]
    for p in h.get("placementProfiles") or []:
        jt = jobtypes.get(p.get("jobTypeId"),
                          f"iş türü {p.get('jobTypeId')}")
        rate = p.get("rate")
        rate_txt = f"${rate:.2f}/saat" if isinstance(rate, (int, float)) \
            else "ücret ?"
        lines.append(
            f"• {jt}: {rate_txt}, {housing(p)}, "
            f"{str(p.get('jobLatestStartDate'))[:10]} → "
            f"{str(p.get('jobLatestEndDate'))[:10]}"
        )
    lines.append(f"🔔 Bildirim {n}/{MAX_NOTIFS}")
    lines.append(PAGE_URL)
    return "\n".join(lines)


class Session:
    def __init__(self, pw):
        self.browser = pw.chromium.launch()
        self.ctx = None
        self.headers = {}
        self.body = dict(DEFAULT_BODY)
        self.jobtypes = {}

    def login(self):
        if self.ctx:
            self.ctx.close()
        self.ctx = self.browser.new_context(
            viewport={"width": 1280, "height": 1200})
        page = self.ctx.new_page()
        found = {}

        def on_request(req):
            if req.method == "POST" and req.url.split("?")[0] == HOSTS_URL:
                found["req"] = req

        page.on("request", on_request)
        page.goto(PAGE_URL, wait_until="networkidle")
        pw_box = page.locator("input[type=password]").first
        if pw_box.count() > 0:
            page.locator("input[type=text], input[type=email]").first.fill(USER)
            pw_box.fill(PWD)
            pw_box.press("Enter")
            page.wait_for_load_state("networkidle")
            page.wait_for_timeout(4000)
        if "find-a-host" not in page.url:
            page.goto(PAGE_URL, wait_until="networkidle")
        for _ in range(20):
            if "req" in found:
                break
            page.wait_for_timeout(1000)
        if "req" not in found:
            raise AuthError("giris yapilamadi ya da liste istegi yakalanamadi")

        req = found["req"]
        try:
            raw = req.all_headers()
        except Exception:
            raw = req.headers
        self.headers = {k: v for k, v in raw.items()
                        if k.lower() not in SKIP_HEADERS
                        and not k.startswith(":")}
        self.headers.setdefault("content-type", "application/json")
        try:
            self.body = json.loads(req.post_data) if req.post_data \
                else dict(DEFAULT_BODY)
        except Exception:
            self.body = dict(DEFAULT_BODY)
        page.close()
        self.load_jobtypes()

    def load_jobtypes(self):
        try:
            h = {k: v for k, v in self.headers.items()
                 if k.lower() != "content-type"}
            r = self.ctx.request.get(JOBTYPES_URL, headers=h)
            if not r.ok:
                return
            items = r.json()
            if isinstance(items, dict):
                items = items.get("data") or items.get("items") or []
            for it in items:
                if not isinstance(it, dict):
                    continue
                i = it.get("id", it.get("jobTypeId", it.get("value")))
                n = (it.get("name") or it.get("description")
                     or it.get("text") or it.get("jobTypeName")
                     or it.get("label"))
                if i is not None and n:
                    self.jobtypes[i] = n
        except Exception:
            pass

    def fetch_hosts(self):
        hosts = []
        for page_no in range(1, 11):
            body = dict(self.body)
            body["page"] = page_no
            r = self.ctx.request.post(
                HOSTS_URL, headers=self.headers, data=json.dumps(body))
            if r.status in (401, 403):
                raise AuthError("oturum dustu")
            if not r.ok:
                raise RuntimeError(f"Liste istegi HTTP {r.status}")
            data = r.json()
            rows = data.get("data") or []
            hosts.extend(rows)
            if not rows or len(hosts) >= (data.get("totalCount") or 0):
                break
            time.sleep(1)
        return hosts


def process(state, hosts, baseline, jobtypes):
    now = time.time()
    current = {host_id(h): h for h in hosts}
    for hid in list(state["hosts"]):
        if hid not in current:
            del state["hosts"][hid]   # listeden kayboldu, sayaç sıfırlanır
    for hid, h in current.items():
        keys = sorted({pkey(h, p) for p in (h.get("placementProfiles") or [])})
        rec = state["hosts"].get(hid)
        if rec is None:
            rec = {"placements": keys, "kind": "new", "last": 0,
                   "sent": MAX_NOTIFS if baseline else 0}
            state["hosts"][hid] = rec
        elif set(keys) - set(rec["placements"]):
            rec.update({"placements": keys, "kind": "update",
                        "sent": 0, "last": 0})
        else:
            rec["placements"] = keys
        if rec["sent"] < MAX_NOTIFS and now - rec["last"] >= REMIND_SECONDS:
            rec["sent"] += 1
            rec["last"] = now
            tg(message(h, rec["kind"], rec["sent"], jobtypes))


def main():
    state, baseline = load_state()
    start = time.time()
    last_error_alert = 0
    fails = 0
    empty_streak = 0

    with sync_playwright() as pw:
        s = Session(pw)
        try:
            s.login()
            hosts = s.fetch_hosts()
        except Exception as e:
            tg("⚠️ Bot başlayamadı: " + safe(e))
            raise

        process(state, hosts, baseline, s.jobtypes)
        save_state(state)
        note = " (İlk çalışma: mevcut hostlar için bildirim yok.)" \
            if baseline else ""
        tg(f"✅ Bot çalışıyor. Listede {len(hosts)} host var.{note}")
        if baseline and hosts:
            tg("Örnek bildirim biçimi:\n"
               + message(hosts[0], "new", 1, s.jobtypes))

        while time.time() - start < RUN_SECONDS:
            time.sleep(POLL_SECONDS)
            try:
                try:
                    hosts = s.fetch_hosts()
                except AuthError:
                    s.login()
                    hosts = s.fetch_hosts()
                fails = 0
                if not hosts and state["hosts"]:
                    empty_streak += 1
                    if empty_streak < 3:
                        continue
                else:
                    empty_streak = 0
                process(state, hosts, False, s.jobtypes)
                save_state(state)
            except Exception as e:
                fails += 1
                print("Hata:", type(e).__name__)
                if fails >= 3 and time.time() - last_error_alert > ERROR_ALERT_GAP:
                    tg("⚠️ Bot sorun yaşıyor: " + safe(e))
                    last_error_alert = time.time()
                if fails >= 2:
                    try:
                        s.login()
                    except Exception:
                        pass
                    time.sleep(60)

    save_state(state)


if __name__ == "__main__":
    main()
