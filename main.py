from __future__ import annotations

import argparse
import asyncio
import csv
import itertools
import json
import os
import random
import re
import string
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

import pandas as pd
import requests
from requests.adapters import HTTPAdapter

try:
    from playwright.async_api import async_playwright, Browser, BrowserContext, Page
    HAS_PLAYWRIGHT = True
except Exception:
    HAS_PLAYWRIGHT = False

# ── Solvers gratuitos (sin API key) ────────────────────────────
try:
    from tiktok_rotate_captcha import RotateCaptchaSolver, captcha_present
    HAS_ROTATE = True
except Exception:
    HAS_ROTATE = False

try:
    from captcha import handle_captcha
    HAS_SLIDER = True
except Exception:
    HAS_SLIDER = False

try:
    from cloudflare_challenge_solver import turnstile
    HAS_CF = True
except Exception:
    HAS_CF = False

# ── Configuración ──────────────────────────────────────────────
ACCOUNTS_CSV = Path("accounts.csv")
PROXIES_FILE = Path("proxies.txt")

SOLVER_HTTP_URL = os.getenv("SOLVER_URL", "")   # universal-captcha-solver
FALLBACK_DOMAINS = ["web-library.net", "mail.tm", "inbox.testmail.app"]

HOSTS = [
    "api19.tiktokv.com",
    "api16-normal-c-useast1a.tiktokv.com",
    "api19-core-useast5.us.tiktokv.com",
    "api16-normal-c-useast5.us.tiktokv.com",
]
STATS_PATH = "/aweme/v1/aweme/stats"
DIGG_PATH = "/aweme/v1/commit/item/digg/"
TIMEOUT = 5
DEFAULT_WORKERS = 500
DEFAULT_SESSIONS = 16
DEVICE_POOL_SIZE = 5000

BUILDS = [247, 312, 322, 357, 358, 415, 422, 444, 466]
VID_REGEX = re.compile(r"(?:/video/|v=)(\d{10,30})")
NUMERIC_ID = re.compile(r"^\d{10,30}$")

ANDROID_MODELS: List[Tuple[str, str]] = [
    ("SM-F926B", "samsung"), ("SM-G998B", "samsung"), ("SM-G991B", "samsung"),
    ("SM-A536B", "samsung"), ("SM-A546B", "samsung"), ("SM-S918B", "samsung"),
    ("SM-G781B", "samsung"),
    ("Pixel 7", "google"), ("Pixel 6", "google"), ("Pixel 8", "google"),
    ("Pixel 8 Pro", "google"), ("Pixel 7a", "google"),
    ("Redmi Note 12", "xiaomi"), ("Redmi Note 11", "xiaomi"),
    ("Redmi Note 13", "xiaomi"), ("POCO F5", "xiaomi"), ("POCO F6", "xiaomi"),
    ("POCO X5", "xiaomi"),
    ("OnePlus 11", "oneplus"), ("OnePlus 10", "oneplus"),
    ("OnePlus 12", "oneplus"), ("OnePlus 9", "oneplus"),
    ("OPPO Find X5", "oppo"), ("OPPO Find X6", "oppo"), ("OPPO Reno 8", "oppo"),
    ("vivo X80", "vivo"), ("vivo X90", "vivo"), ("vivo Y78", "vivo"),
    ("Honor 70", "honor"), ("Honor 90", "honor"), ("Honor Magic5", "honor"),
    ("Nothing Phone (2)", "nothing"), ("Nothing Phone (1)", "nothing"),
    ("Realme GT 2", "realme"), ("Realme 11", "realme"),
    ("Motorola Edge 40", "motorola"), ("Motorola Razr 40", "motorola"),
    ("Sony Xperia 1 V", "sony"), ("Sony Xperia 5 V", "sony"),
    ("Nokia X30", "nokia"), ("Nokia G60", "nokia"),
]

ANDROID_OS = ["10", "11", "12", "13", "14"]
REGIONS = [
    "US", "CA", "GB", "DE", "FR", "IT", "ES", "NL", "SE", "NO",
    "IN", "JP", "KR", "SG", "TH", "ID", "MY", "PH", "VN", "TW",
    "BR", "AR", "MX", "CO", "PE", "CL",
    "AU", "NZ", "RU", "TR", "UA",
]

MOBILE_UA = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36"
)

# ── Utilidades ─────────────────────────────────────────────────
def rand_str(n=12, digits=True):
    chars = string.ascii_letters + (string.digits if digits else "")
    return "".join(random.choice(chars) for _ in range(n))


def _digits(n: int) -> str:
    return "".join(random.choices(string.digits, k=n))


def _digits_nonzero(n: int) -> str:
    first = random.choice("123456789")
    rest = "".join(random.choices(string.digits, k=max(0, n - 1)))
    return first + rest


def rand_birthdate():
    return random.randint(1988, 2002), random.randint(1, 12), random.randint(1, 28)


def load_accounts() -> List[Dict]:
    if not ACCOUNTS_CSV.exists():
        return []
    try:
        return pd.read_csv(ACCOUNTS_CSV).to_dict("records")
    except Exception:
        return []


def save_account(row: Dict):
    exists = ACCOUNTS_CSV.exists()
    with ACCOUNTS_CSV.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(
            f,
            fieldnames=["email", "password", "username", "sessionid", "created_at"],
        )
        if not exists:
            w.writeheader()
        w.writerow(row)


def load_proxies() -> List[str]:
    if not PROXIES_FILE.exists():
        return []
    out = []
    for ln in PROXIES_FILE.read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if ln and not ln.startswith("#"):
            out.append(ln)
    return out


def parse_proxy(raw: Optional[str]) -> Optional[Dict]:
    if not raw:
        return None
    if "://" not in raw:
        raw = "http://" + raw
    u = urlparse(raw)
    d = {"server": f"{u.scheme}://{u.hostname}:{u.port or 80}"}
    if u.username:
        d["username"] = u.username
    if u.password:
        d["password"] = u.password
    return d


def resolve_video_id(text: str) -> str:
    text = text.strip()
    if NUMERIC_ID.fullmatch(text):
        return text
    if "tiktok.com/" not in text:
        raise ValueError("not a tiktok link or numeric id")
    r = requests.get(
        text, timeout=10, allow_redirects=True,
        headers={"User-Agent": "Mozilla/5.0"},
    )
    m = VID_REGEX.search(r.url)
    if not m:
        m = VID_REGEX.search(r.text)
    if not m:
        raise ValueError("couldn't extract video id from final url")
    return m.group(1)


# ── Device y pools ─────────────────────────────────────────────
@dataclass(frozen=True)
class Device:
    did: str
    iid: str
    model: str
    brand: str
    os_version: str
    channel: str
    user_agent: str
    region: str

    @classmethod
    def random(cls) -> "Device":
        model, brand = random.choice(ANDROID_MODELS)
        osv = random.choice(ANDROID_OS)
        ua = (
            f"com.ss.android.ugc.trill/300804 "
            f"(Linux; U; Android {osv}; en_US; {model}; "
            f"Build/RP1A.200720.012; Cronet/58.0.2991.0)"
        )
        return cls(
            did=_digits_nonzero(19),
            iid=_digits_nonzero(19),
            model=model,
            brand=brand,
            os_version=osv,
            channel="googleplay",
            user_agent=ua,
            region=random.choice(REGIONS),
        )


class DevicePool:
    def __init__(self, size: int = DEVICE_POOL_SIZE):
        self._devices: List[Device] = [Device.random() for _ in range(size)]
        self._counter = itertools.count()

    def next(self) -> Device:
        return self._devices[next(self._counter) % len(self._devices)]


class HostPool:
    def __init__(self):
        self._cycle = itertools.cycle(HOSTS)
        self._lock = threading.Lock()

    def next(self) -> str:
        with self._lock:
            return next(self._cycle)


class Stats:
    __slots__ = ("sent", "failed", "timeouts", "errors", "_lock")

    def __init__(self) -> None:
        self.sent = 0
        self.failed = 0
        self.timeouts = 0
        self.errors = 0
        self._lock = threading.Lock()

    def hit(self, key: str) -> None:
        with self._lock:
            setattr(self, key, getattr(self, key) + 1)


# ── ViewSender (unsigned legacy, probado con status_code 0) ────
class ViewSender:
    def __init__(self, pool: DevicePool, sessions: int = DEFAULT_SESSIONS):
        self._pool = pool
        self._hosts = HostPool()
        self._sessions = self._build_sessions(sessions)
        self._cycle = itertools.cycle(self._sessions)
        self._cycle_lock = threading.Lock()
        self.last_status = None
        self.last_body = None
        self.last_url = None
        self.last_headers_sent = None
        self.last_content_type = None
        self.last_params = None
        self.last_body_sent = None
        self.last_device = None
        self.last_build = None
        self.last_host = None
        self.last_tt_status = None
        self.last_tt_msg = None
        self.last_ok = False

    @staticmethod
    def _build_sessions(n: int) -> List[requests.Session]:
        out = []
        for _ in range(n):
            s = requests.Session()
            ad = HTTPAdapter(pool_connections=200, pool_maxsize=200, max_retries=0)
            s.mount("https://", ad)
            s.mount("http://", ad)
            out.append(s)
        return out

    def _session(self) -> requests.Session:
        with self._cycle_lock:
            return next(self._cycle)

    def send(self, video_id: str, delta_field: str = "play_delta") -> bool:
        dev = self._pool.next()
        host = self._hosts.next()
        build = random.choice(BUILDS)

        params = {
            "app_language": "fr",
            "iid": dev.iid,
            "device_id": dev.did,
            "channel": dev.channel,
            "device_type": dev.model,
            "ac": "wifi",
            "os_version": dev.os_version,
            "version_code": str(build),
            "app_name": "trill",
            "device_brand": dev.brand,
            "ssmix": "a",
            "device_platform": "android",
            "aid": "1180",
            "as": "a1iosdfgh",
            "cp": "androide1",
        }
        body = {
            "manifest_version_code": str(build),
            "update_version_code": f"{build}0",
            delta_field: "1",
            "item_id": video_id,
            "version_code": str(build),
            "aweme_type": "0",
        }
        headers = {
            "Host": host,
            "Connection": "keep-alive",
            "Accept-Encoding": "gzip",
            "X-SS-REQ-TICKET": str(int(time.time() * 1000)),
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "User-Agent": dev.user_agent,
        }
        url = f"https://{host}{STATS_PATH}"

        self.last_tt_status = None
        self.last_tt_msg = None
        self.last_host = host
        self.last_ok = False

        try:
            r = self._session().post(
                url, params=params, data=body, headers=headers, timeout=TIMEOUT,
            )
        except requests.Timeout:
            self.last_status = -1
            self.last_body = "TIMEOUT"
            self.last_url = url
            self.last_headers_sent = headers
            self.last_content_type = ""
            self.last_params = params
            self.last_body_sent = body
            self.last_device = dev
            self.last_build = build
            return False
        except requests.RequestException as e:
            self.last_status = -2
            self.last_body = f"EXCEPTION: {e}"
            self.last_url = url
            self.last_headers_sent = headers
            self.last_content_type = ""
            self.last_params = params
            self.last_body_sent = body
            self.last_device = dev
            self.last_build = build
            return False

        self.last_status = r.status_code
        self.last_body = r.text[:2000]
        self.last_url = r.url
        self.last_headers_sent = headers
        self.last_content_type = r.headers.get("Content-Type", "")
        self.last_params = params
        self.last_body_sent = body
        self.last_device = dev
        self.last_build = build

        accepted = False
        try:
            data = json.loads(self.last_body)
            self.last_tt_status = data.get("status_code")
            self.last_tt_msg = data.get("status_msg")
            accepted = self.last_tt_status == 0
        except Exception:
            accepted = False

        self.last_ok = bool(r.status_code == 200 and accepted)
        return self.last_ok


# ── TempMail (con fallback de dominios) ────────────────────────
class TempMail:
    BASE = "https://api.mail.tm"

    def __init__(self):
        self.session = requests.Session()
        self.address = None
        self.password = rand_str(16)

    def _get_domain(self) -> str:
        for _ in range(3):
            try:
                r = self.session.get(f"{self.BASE}/domains", timeout=15)
                data = r.json()
                members = data.get("hydra:member") or []
                if members:
                    return members[0]["domain"]
            except Exception:
                pass
            time.sleep(2)
        return random.choice(FALLBACK_DOMAINS)

    def create(self) -> str:
        domain = self._get_domain()
        self.address = f"{rand_str(10, digits=False).lower()}@{domain}"
        r = self.session.post(
            f"{self.BASE}/accounts",
            json={"address": self.address, "password": self.password},
            timeout=15,
        )
        if r.status_code not in (200, 201):
            raise RuntimeError(f"mail.tm create failed: {r.status_code} {r.text[:120]}")
        r = self.session.post(
            f"{self.BASE}/token",
            json={"address": self.address, "password": self.password},
            timeout=15,
        )
        self.session.headers["Authorization"] = f"Bearer {r.json()['token']}"
        return self.address

    def wait_code(self, timeout=120) -> Optional[str]:
        start = time.time()
        while time.time() - start < timeout:
            try:
                r = self.session.get(f"{self.BASE}/messages", timeout=15)
                for msg in r.json().get("hydra:member", []):
                    body = self.session.get(
                        f"{self.BASE}/messages/{msg['id']}", timeout=15
                    ).json()
                    text = (body.get("text", "") or "") + (body.get("html", "") or "")
                    m = re.search(r"\b(\d{6})\b", text)
                    if m:
                        return m.group(1)
            except Exception:
                pass
            time.sleep(3)
        return None


# ── Solvers de captcha ─────────────────────────────────────────
async def solve_captcha(page: Page) -> bool:
    # 1) rotate de TikTok
    if HAS_ROTATE:
        try:
            if await captcha_present(page):
                solver = RotateCaptchaSolver(attempts=3)
                if await solver.solve(page):
                    return True
        except Exception:
            pass

    # 2) slider de TikTok
    if HAS_SLIDER:
        try:
            if await handle_captcha(page):
                return True
        except Exception:
            pass

    # 3) Cloudflare Turnstile / Managed Challenge
    if HAS_CF:
        try:
            token = turnstile(page.url)
            if token:
                await page.evaluate(
                    """(t)=>{const el=document.querySelector('input[name="captcha_token"], input[name="cf-turnstile-response"]'); if(el) el.value=t;}""",
                    token,
                )
                return True
        except Exception:
            pass

    # 4) universal-captcha-solver por HTTP (si está configurado)
    if SOLVER_HTTP_URL:
        try:
            r = requests.post(
                SOLVER_HTTP_URL.rstrip("/") + "/solve-auto",
                json={"url": page.url},
                timeout=90,
            )
            if r.ok:
                tok = r.json().get("token")
                if tok:
                    await page.evaluate(
                        """(t)=>{const el=document.querySelector('input[name="captcha_token"], input[name="cf-turnstile-response"]'); if(el) el.value=t;}""",
                        tok,
                    )
                    return True
        except Exception:
            pass

    return False


def probe_solver(url: str, sitekey: str = "", captcha_type: str = "turnstile") -> Dict:
    token = None
    if captcha_type == "turnstile" and HAS_CF:
        try:
            token = turnstile(url)
        except Exception:
            pass
    if not token and SOLVER_HTTP_URL:
        try:
            r = requests.post(
                SOLVER_HTTP_URL.rstrip("/") + "/solve-auto",
                json={"url": url},
                timeout=90,
            )
            if r.ok:
                token = r.json().get("token")
        except Exception:
            pass
    return {"ok": bool(token), "token": token}


# ── Playwright: launch + creación de cuentas ───────────────────
async def _launch(pw):
    return await pw.chromium.launch(
        headless=True,
        args=[
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--disable-gpu",
            "--disable-blink-features=AutomationControlled",
        ],
    )


async def create_accounts(job, count: int):
    if not HAS_PLAYWRIGHT:
        job.error = "playwright no instalado"
        return

    proxies = load_proxies()
    proxy_idx = 0

    async with async_playwright() as pw:
        browser = await _launch(pw)
        for i in range(count):
            if job.stop.is_set():
                break
            tm = TempMail()
            try:
                email = tm.create()
            except Exception as e:
                job.log(f"[{i+1}/{count}] email fail: {e}")
                email = f"user{rand_str(8)}@example.com"

            password = rand_str(15)
            username = f"user{rand_str(8).lower()}"
            y, m, d = rand_birthdate()

            proxy = None
            if proxies:
                proxy = parse_proxy(proxies[proxy_idx % len(proxies)])
                proxy_idx += 1

            ctx: BrowserContext = await browser.new_context(
                user_agent=MOBILE_UA,
                proxy=proxy,
                viewport={"width": 412, "height": 915},
                is_mobile=True,
                has_touch=True,
            )
            page: Page = await ctx.new_page()
            try:
                await page.goto(
                    "https://www.tiktok.com/signup/phone-or-email/email",
                    wait_until="domcontentloaded",
                    timeout=60000,
                )
                # Email
                await page.wait_for_selector(
                    'input[type="email"], input[name="email"]',
                    timeout=20000,
                )
                await page.fill('input[type="email"], input[name="email"]', email)

                # Password (selector robusto)
                await page.wait_for_selector(
                    'input[type="password"], input[name="password"]',
                    timeout=20000,
                )
                await page.fill('input[type="password"], input[name="password"]', password)

                # Username (puede no existir en todas las variantes)
                try:
                    await page.fill(
                        'input[name="username"], input[placeholder*="Username"]',
                        username,
                        timeout=5000,
                    )
                except Exception:
                    pass

                # Fecha de nacimiento
                selects = await page.query_selector_all("select")
                if len(selects) >= 3:
                    await selects[0].select_option(str(m))
                    await selects[1].select_option(str(d))
                    await selects[2].select_option(str(y))

                # Captcha
                if await page.query_selector('iframe[src*="captcha"]') or await page.query_selector('[class*="captcha"]'):
                    solved = await solve_captcha(page)
                    if not solved:
                        job.log(f"[{i+1}/{count}] captcha sin resolver, esperando 25s")
                        await page.wait_for_timeout(25000)

                await page.click('button[type="submit"]')
                await page.wait_for_timeout(4000)

                # Verificación por email
                if await page.query_selector("text=Verify") or await page.query_selector("text=verification"):
                    code = tm.wait_code(timeout=120)
                    if code:
                        inputs = await page.query_selector_all('input[type="text"]')
                        if inputs:
                            await inputs[0].fill(code)
                            await page.click('button[type="submit"]')
                            await page.wait_for_timeout(3000)

                cookies = await ctx.cookies()
                sid = next((c["value"] for c in cookies if c["name"] == "sessionid"), "")
                save_account({
                    "email": email,
                    "password": password,
                    "username": username,
                    "sessionid": sid,
                    "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                })
                job.inc("sent")
                job.log(f"[{i+1}/{count}] OK {email} sid={'si' if sid else 'no'}")
            except Exception as e:
                job.inc("failed")
                job.log(f"[{i+1}/{count}] error: {e}")
            finally:
                await ctx.close()
                await asyncio.sleep(random.uniform(3, 8))
        await browser.close()


# ── Playwright: like / save / share ────────────────────────────
async def engage_video(job, video_url: str, action: str, limit: int):
    if not HAS_PLAYWRIGHT:
        job.error = "playwright no instalado"
        return

    accounts = load_accounts()
    if limit > 0:
        accounts = accounts[:limit]
    if not accounts:
        job.error = "no hay cuentas en accounts.csv; crea primero"
        return

    proxies = load_proxies()
    proxy_idx = 0

    selectors = {
        "like": [
            'button[data-e2e="like-icon"]',
            'span[data-e2e="like-icon"]',
            'svg[aria-label="Like"]',
            'button[aria-label="Like"]',
        ],
        "save": [
            'button[data-e2e="undefined-icon"]',
            'button[data-e2e="favorite-icon"]',
            'svg[aria-label="Favorite"]',
            'button[aria-label="Add to Favorites"]',
            'button[aria-label="Favorite"]',
        ],
        "share": [
            'button[data-e2e="share-icon"]',
            'span[data-e2e="share-icon"]',
            'svg[aria-label="Share"]',
            'button[aria-label="Share"]',
        ],
    }
    sels = selectors.get(action, selectors["like"])

    async with async_playwright() as pw:
        browser = await _launch(pw)
        for idx, acc in enumerate(accounts, 1):
            if job.stop.is_set():
                break
            sid = acc.get("sessionid", "")
            if not sid:
                job.inc("failed")
                job.log(f"[{idx}] sin sessionid")
                continue

            proxy = None
            if proxies:
                proxy = parse_proxy(proxies[proxy_idx % len(proxies)])
                proxy_idx += 1

            ctx = await browser.new_context(
                user_agent=MOBILE_UA,
                proxy=proxy,
                viewport={"width": 412, "height": 915},
                is_mobile=True,
                has_touch=True,
            )
            await ctx.add_cookies([
                {"name": "sessionid", "value": sid, "domain": ".tiktok.com", "path": "/"},
                {"name": "sessionid_ss", "value": sid, "domain": ".tiktok.com", "path": "/"},
            ])
            page = await ctx.new_page()
            try:
                await page.goto(video_url, wait_until="domcontentloaded", timeout=60000)
                await page.wait_for_timeout(3000)

                if await page.query_selector('iframe[src*="captcha"]'):
                    await solve_captcha(page)
                    await page.wait_for_timeout(1500)

                btn = None
                for sel in sels:
                    try:
                        btn = await page.wait_for_selector(sel, timeout=6000)
                        if btn:
                            break
                    except Exception:
                        continue

                if not btn:
                    job.inc("failed")
                    job.log(f"[{idx}] boton {action} no encontrado")
                    continue

                await btn.click()
                await page.wait_for_timeout(1500)
                job.inc("sent")
                job.log(f"[{idx}] {action} enviado con {acc.get('email','?')}")
            except Exception as e:
                job.inc("failed")
                job.log(f"[{idx}] error {action}: {e}")
            finally:
                await ctx.close()
                await asyncio.sleep(random.uniform(4, 10))
        await browser.close()


# ── Job genérico ───────────────────────────────────────────────
class FarmJob:
    def __init__(self, kind: str, params: Dict):
        self.kind = kind
        self.params = params
        self.stats = {"sent": 0, "failed": 0}
        self._lock = threading.Lock()
        self.logs: List[str] = []
        self.stop = threading.Event()
        self.started = time.time()
        self.finished = False
        self.error: Optional[str] = None

    def inc(self, key: str):
        with self._lock:
            self.stats[key] = self.stats.get(key, 0) + 1

    def log(self, msg: str):
        with self._lock:
            self.logs.append(f"{time.strftime('%H:%M:%S')} {msg}")
            self.logs = self.logs[-120:]

    def snapshot(self) -> Dict:
        elapsed = time.time() - self.started
        with self._lock:
            return {
                "kind": self.kind,
                "params": self.params,
                "sent": self.stats.get("sent", 0),
                "failed": self.stats.get("failed", 0),
                "elapsed": round(elapsed, 1),
                "finished": self.finished,
                "error": self.error,
                "logs": list(self.logs),
                "accounts": len(load_accounts()),
            }

    def _run_views(self):
        vid = self.params["vid"]
        target = int(self.params.get("target", 100))
        workers = int(self.params.get("workers", 100))
        delta = self.params.get("delta_field", "play_delta")

        pool = DevicePool()
        sender = ViewSender(pool)

        def worker():
            while not self.stop.is_set():
                with self._lock:
                    if self.stats.get("sent", 0) >= target:
                        return
                ok = sender.send(vid, delta)
                if ok:
                    self.inc("sent")
                else:
                    self.inc("failed")

        with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
            futs = [ex.submit(worker) for _ in range(max(1, workers))]
            for f in futs:
                try:
                    f.result()
                except Exception as e:
                    self.log(f"worker error: {e}")
        self.log(f"views done: sent={self.stats.get('sent',0)} failed={self.stats.get('failed',0)}")

    def run(self):
        try:
            if self.kind == "create":
                asyncio.run(create_accounts(self, int(self.params.get("count", 1))))
            elif self.kind == "engage":
                asyncio.run(
                    engage_video(
                        self,
                        self.params["url"],
                        self.params.get("action", "like"),
                        int(self.params.get("limit", 50)),
                    )
                )
            elif self.kind == "views":
                self._run_views()
        except Exception as e:
            self.error = str(e)
            self.log(f"fatal: {e}")
        finally:
            self.finished = True


def start_farm_job(kind: str, params: Dict) -> FarmJob:
    job = FarmJob(kind, params)
    threading.Thread(target=job.run, daemon=True).start()
    return job


# ── Probe de vistas y helpers de web ───────────────────────────
def probe_request(vid: str, delta_field: str = "play_delta") -> Dict:
    pool = DevicePool(1)
    sender = ViewSender(pool, sessions=1)
    ok = sender.send(vid, delta_field)

    return {
        "vid": vid,
        "delta_field": delta_field,
        "status": sender.last_status,
        "ok_status_code_0": ok,
        "ok_unsigned": ok,
        "tt_status_code": sender.last_tt_status,
        "tt_status_msg": sender.last_tt_msg,
        "content_type": sender.last_content_type or "",
        "body_preview": sender.last_body or "",
        "url": sender.last_url,
        "host": sender.last_host,
        "headers_sent": sender.last_headers_sent,
        "params_sent": sender.last_params,
        "body_sent": sender.last_body_sent,
        "mode": "unsigned-legacy",
        "build": sender.last_build,
        "device": {
            "device_id": sender.last_device.did if sender.last_device else None,
            "iid": sender.last_device.iid if sender.last_device else None,
            "device_type": sender.last_device.model if sender.last_device else None,
            "os_version": sender.last_device.os_version if sender.last_device else None,
            "ua": sender.last_device.user_agent if sender.last_device else None,
            "channel": sender.last_device.channel if sender.last_device else None,
            "region": sender.last_device.region if sender.last_device else None,
        } if sender.last_device else None,
    }


def generate_devices(amount: int) -> list:
    amount = max(1, min(5000, int(amount)))
    out = []
    for _ in range(amount):
        d = Device.random()
        out.append({
            "device_id": d.did,
            "iid": d.iid,
            "device_type": d.model,
            "device_brand": d.brand,
            "os_version": d.os_version,
            "channel": d.channel,
            "user_agent": d.user_agent,
            "platform": "android",
            "region": d.region,
        })
    return out


# ── Banner ─────────────────────────────────────────────────────
BANNER = r"""
▄▄▄█████▓ ██ ▄█▀      ██▒   █▓ ██▓▓█████  █     █░ ▄▄▄▄    ▒█████  ▄▄▄█████▓
▓  ██▒ ▓▒ ██▄█▒      ▓██░   █▒▓██▒▓█   ▀ ▓█░ █ ░█░▓█████▄ ▒██▒  ██▒▓  ██▒ ▓▒
▒ ▓██░ ▒░▓███▄░       ▓██  █▒░▒██▒▒███   ▒█░ █ ░█ ▒██▒ ▄██▒██░  ██▒▒ ▓██░ ▒░
░ ▓██▓ ░ ▓██ █▄        ▒██ █░░░██░▒▓█  ▄ ░█░ █ ░█ ▒██░█▀  ▒██   ██░░ ▓██▓ ░
  ▒██▒ ░ ▒██▒ █▄ ██▓    ▒▀█░  ░██░░▒████▒░░██▒██▓ ░▓█  ▀█▓░ ████▓▒░  ▒██▒ ░
  ▒ ░░   ▒ ▒▒ ▓▒ ▒▓▒    ░ ▐░  ░▓  ░░ ▒░ ░░ ▓░▒ ▒  ░▒▓███▀▒░ ▒░▒░▒░   ▒ ░░
    ░    ░ ░▒ ▒░ ░▒     ░ ░░   ▒ ░ ░ ░  ░  ▒ ░ ░  ▒░▒   ░   ░ ▒ ▒░     ░
  ░      ░ ░░ ░  ░        ░░   ▒ ░   ░     ░   ░   ░    ░ ░ ░ ░ ▒    ░
         ░  ░     ░        ░   ░     ░  ░    ░     ░          ░ ░
                  ░       ░                             ░
"""


def get_banner() -> str:
    return BANNER.strip("\n")


# ── CLI local ──────────────────────────────────────────────────
def cli() -> int:
    p = argparse.ArgumentParser(prog="tiktok_farm")
    sub = p.add_subparsers(dest="cmd", required=True)

    pv = sub.add_parser("views")
    pv.add_argument("target", help="URL o video id")
    pv.add_argument("amount", type=int)
    pv.add_argument("-w", "--workers", type=int, default=100)

    pc = sub.add_parser("create")
    pc.add_argument("--count", type=int, default=1)

    pe = sub.add_parser("engage")
    pe.add_argument("--video", required=True)
    pe.add_argument("--action", choices=["like", "save", "share"], default="like")
    pe.add_argument("--limit", type=int, default=20)

    args = p.parse_args()

    if args.cmd == "views":
        try:
            vid = resolve_video_id(args.target)
        except Exception as e:
            print(f"[!] {e}", file=sys.stderr)
            return 2
        print(f"[+] vid: {vid}")
        job = FarmJob("views", {"vid": vid, "target": args.amount,
                                "workers": args.workers, "delta_field": "play_delta"})
        job.run()
        for ln in job.logs:
            print(" ", ln)
        print(f"[+] done sent={job.stats.get('sent',0)} failed={job.stats.get('failed',0)}")
        return 0

    if args.cmd == "create":
        job = FarmJob("create", {"count": args.count})
        job.run()
        for ln in job.logs:
            print(" ", ln)
        return 0

    if args.cmd == "engage":
        job = FarmJob("engage", {"url": args.video, "action": args.action, "limit": args.limit})
        job.run()
        for ln in job.logs:
            print(" ", ln)
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(cli())
