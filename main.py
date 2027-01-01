from __future__ import annotations
import argparse, asyncio, csv, itertools, json, os, random, re, string, subprocess, sys, threading, time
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

# ── Solvers locales (sin API key) ──────────────────────────────
try:
    from tiktok_rotate_captcha import RotateCaptchaSolver, captcha_present
    HAS_ROTATE = True
except Exception:
    HAS_ROTATE = False

try:
    from cloudflare_challenge_solver import turnstile as cf_turnstile
    HAS_CF = True
except Exception:
    HAS_CF = False

try:
    from capsnap import solve as capsnap_solve
    HAS_CAPSNAP = True
except Exception:
    HAS_CAPSNAP = False

try:
    from stealthhttp import identify
    HAS_STEALTHHTTP = True
except Exception:
    HAS_STEALTHHTTP = False

try:
    from cloudflare_skip import solve as cf_skip_solve
    HAS_CF_SKIP = True
except Exception:
    HAS_CF_SKIP = False

# Servicios HTTP locales (se inician en server.py si están presentes)
UNIVERSAL_URL = os.getenv("UNIVERSAL_SOLVER_URL", "http://127.0.0.1:5050")
THUONGA_URL = os.getenv("THUONGA_SOLVER_URL", "http://127.0.0.1:5000")
CLOUDFLARE_HTTP_URL = os.getenv("CLOUDFLARE_SOLVER_URL", "http://127.0.0.1:8191")

# ── Configuración general ──────────────────────────────────────
ACCOUNTS_CSV = Path("accounts.csv")
PROXIES_FILE = Path("proxies.txt")
FALLBACK_DOMAINS = ["web-library.net", "mail.tm", "inbox.testmail.app"]

HOSTS = [
    "api19.tiktokv.com",
    "api16-normal-c-useast1a.tiktokv.com",
    "api19-core-useast5.us.tiktokv.com",
    "api16-normal-c-useast5.us.tiktokv.com",
]
STATS_PATH = "/aweme/v1/aweme/stats"
TIMEOUT = 5
DEFAULT_WORKERS = 500
DEFAULT_SESSIONS = 16
DEVICE_POOL_SIZE = 5000
BUILDS = [247, 312, 322, 357, 358, 415, 422, 444, 466]
VID_REGEX = re.compile(r"(?:/video/|v=)(\d{10,30})")
NUMERIC_ID = re.compile(r"^\d{10,30}$")

ANDROID_MODELS = [
    ("SM-F926B", "samsung"), ("SM-G998B", "samsung"), ("SM-G991B", "samsung"),
    ("SM-A536B", "samsung"), ("SM-A546B", "samsung"), ("SM-S918B", "samsung"),
    ("SM-G781B", "samsung"), ("Pixel 7", "google"), ("Pixel 6", "google"),
    ("Pixel 8", "google"), ("Pixel 8 Pro", "google"), ("Pixel 7a", "google"),
    ("Redmi Note 12", "xiaomi"), ("Redmi Note 11", "xiaomi"), ("Redmi Note 13", "xiaomi"),
    ("POCO F5", "xiaomi"), ("POCO F6", "xiaomi"), ("POCO X5", "xiaomi"),
    ("OnePlus 11", "oneplus"), ("OnePlus 10", "oneplus"), ("OnePlus 12", "oneplus"),
    ("OnePlus 9", "oneplus"), ("OPPO Find X5", "oppo"), ("OPPO Find X6", "oppo"),
    ("OPPO Reno 8", "oppo"), ("vivo X80", "vivo"), ("vivo X90", "vivo"),
    ("vivo Y78", "vivo"), ("Honor 70", "honor"), ("Honor 90", "honor"),
    ("Honor Magic5", "honor"), ("Nothing Phone (2)", "nothing"), ("Nothing Phone (1)", "nothing"),
    ("Realme GT 2", "realme"), ("Realme 11", "realme"), ("Motorola Edge 40", "motorola"),
    ("Motorola Razr 40", "motorola"), ("Sony Xperia 1 V", "sony"), ("Sony Xperia 5 V", "sony"),
    ("Nokia X30", "nokia"), ("Nokia G60", "nokia"),
]
ANDROID_OS = ["10", "11", "12", "13", "14"]
REGIONS = [
    "US", "CA", "GB", "DE", "FR", "IT", "ES", "NL", "SE", "NO",
    "IN", "JP", "KR", "SG", "TH", "ID", "MY", "PH", "VN", "TW",
    "BR", "AR", "MX", "CO", "PE", "CL", "AU", "NZ", "RU", "TR", "UA",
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
    return random.choice("123456789") + "".join(random.choices(string.digits, k=max(0, n - 1)))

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
        w = csv.DictWriter(f, fieldnames=["email", "password", "username", "sessionid", "created_at"])
        if not exists:
            w.writeheader()
        w.writerow(row)

def load_proxies() -> List[str]:
    if not PROXIES_FILE.exists():
        return []
    return [ln.strip() for ln in PROXIES_FILE.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]

def parse_proxy(raw: Optional[str]) -> Optional[Dict]:
    if not raw:
        return None
    if "://" not in raw:
        raw = "http://" + raw
    u = urlparse(raw)
    d = {"server": f"{u.scheme}://{u.hostname}:{u.port or 80}"}
    if u.username: d["username"] = u.username
    if u.password: d["password"] = u.password
    return d

def resolve_video_id(text: str) -> str:
    text = text.strip()
    if NUMERIC_ID.fullmatch(text):
        return text
    if "tiktok.com/" not in text:
        raise ValueError("not a tiktok link or numeric id")
    r = requests.get(text, timeout=10, allow_redirects=True, headers={"User-Agent": "Mozilla/5.0"})
    m = VID_REGEX.search(r.url) or VID_REGEX.search(r.text)
    if not m:
        raise ValueError("couldn't extract video id")
    return m.group(1)

# ── Device / ViewSender ────────────────────────────────────────
@dataclass(frozen=True)
class Device:
    did: str; iid: str; model: str; brand: str; os_version: str; channel: str; user_agent: str; region: str
    @classmethod
    def random(cls) -> "Device":
        model, brand = random.choice(ANDROID_MODELS)
        osv = random.choice(ANDROID_OS)
        ua = f"com.ss.android.ugc.trill/300804 (Linux; U; Android {osv}; en_US; {model}; Build/RP1A.200720.012; Cronet/58.0.2991.0)"
        return cls(_digits_nonzero(19), _digits_nonzero(19), model, brand, osv, "googleplay", ua, random.choice(REGIONS))

class DevicePool:
    def __init__(self, size: int = DEVICE_POOL_SIZE):
        self._devices = [Device.random() for _ in range(size)]
        self._counter = itertools.count()
    def next(self) -> Device:
        return self._devices[next(self._counter) % len(self._devices)]

class HostPool:
    def __init__(self):
        self._cycle = itertools.cycle(HOSTS); self._lock = threading.Lock()
    def next(self) -> str:
        with self._lock: return next(self._cycle)

class Stats:
    __slots__ = ("sent", "failed", "timeouts", "errors", "_lock")
    def __init__(self):
        self.sent = 0; self.failed = 0; self.timeouts = 0; self.errors = 0; self._lock = threading.Lock()
    def hit(self, key: str):
        with self._lock: setattr(self, key, getattr(self, key) + 1)

class ViewSender:
    def __init__(self, pool: DevicePool, sessions: int = DEFAULT_SESSIONS):
        self._pool = pool; self._hosts = HostPool()
        self._sessions = [self._new_session() for _ in range(sessions)]
        self._cycle = itertools.cycle(self._sessions)
        self._cycle_lock = threading.Lock()
        self.last_status = None; self.last_body = None; self.last_url = None
        self.last_headers_sent = None; self.last_content_type = None
        self.last_params = None; self.last_body_sent = None
        self.last_device = None; self.last_build = None; self.last_host = None
        self.last_tt_status = None; self.last_tt_msg = None; self.last_ok = False
    @staticmethod
    def _new_session() -> requests.Session:
        s = requests.Session()
        ad = HTTPAdapter(pool_connections=200, pool_maxsize=200, max_retries=0)
        s.mount("https://", ad); s.mount("http://", ad)
        return s
    def _session(self) -> requests.Session:
        with self._cycle_lock: return next(self._cycle)
    def send(self, video_id: str, delta_field: str = "play_delta") -> bool:
        dev = self._pool.next(); host = self._hosts.next(); build = random.choice(BUILDS)
        params = {
            "app_language": "fr", "iid": dev.iid, "device_id": dev.did, "channel": dev.channel,
            "device_type": dev.model, "ac": "wifi", "os_version": dev.os_version,
            "version_code": str(build), "app_name": "trill", "device_brand": dev.brand,
            "ssmix": "a", "device_platform": "android", "aid": "1180",
            "as": "a1iosdfgh", "cp": "androide1",
        }
        body = {
            "manifest_version_code": str(build), "update_version_code": f"{build}0",
            delta_field: "1", "item_id": video_id, "version_code": str(build), "aweme_type": "0",
        }
        headers = {
            "Host": host, "Connection": "keep-alive", "Accept-Encoding": "gzip",
            "X-SS-REQ-TICKET": str(int(time.time() * 1000)),
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "User-Agent": dev.user_agent,
        }
        url = f"https://{host}{STATS_PATH}"
        self.last_tt_status = None; self.last_tt_msg = None; self.last_host = host; self.last_ok = False
        try:
            r = self._session().post(url, params=params, data=body, headers=headers, timeout=TIMEOUT)
        except requests.Timeout:
            self.last_status = -1; self.last_body = "TIMEOUT"; self.last_url = url
            self.last_headers_sent = headers; self.last_content_type = ""; self.last_params = params; self.last_body_sent = body
            self.last_device = dev; self.last_build = build
            return False
        except requests.RequestException as e:
            self.last_status = -2; self.last_body = f"EXCEPTION: {e}"; self.last_url = url
            self.last_headers_sent = headers; self.last_content_type = ""; self.last_params = params; self.last_body_sent = body
            self.last_device = dev; self.last_build = build
            return False
        self.last_status = r.status_code; self.last_body = r.text[:2000]; self.last_url = r.url
        self.last_headers_sent = headers; self.last_content_type = r.headers.get("Content-Type", "")
        self.last_params = params; self.last_body_sent = body; self.last_device = dev; self.last_build = build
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

# ── EmailManager (rotación de proveedores) ─────────────────────
class EmailManager:
    def __init__(self):
        self.providers = ["mail.tm", "guerrilla", "10minutemail", "tempmail"]
        self.idx = 0
        self.address = None
        self.token = None
        self.provider_name = None
        self._session = requests.Session()
        self._extra = {}

    def _backoff(self, seconds=6):
        time.sleep(seconds + random.uniform(0, 3))

    def _create_mail_tm(self):
        s = requests.Session()
        domains = s.get("https://api.mail.tm/domains", timeout=15).json().get("hydra:member") or []
        if not domains:
            return None, "no_domains"
        domain = random.choice(domains)["domain"]
        user = rand_str(10, digits=False).lower()
        addr = f"{user}@{domain}"
        pw = rand_str(16)
        r = s.post("https://api.mail.tm/accounts", json={"address": addr, "password": pw}, timeout=15)
        if r.status_code == 429:
            return None, "rate_limited"
        if r.status_code not in (200, 201):
            return None, f"http_{r.status_code}"
        r = s.post("https://api.mail.tm/token", json={"address": addr, "password": pw}, timeout=15)
        s.headers["Authorization"] = f"Bearer {r.json()['token']}"
        self._session = s
        self._extra["mail_tm_base"] = "https://api.mail.tm"
        return addr, "ok"

    def _create_guerrilla(self):
        s = requests.Session()
        r = s.get("https://api.guerrillamail.com/ajax.php?f=get_email_address&lang=en&site=guerrillamail.com", timeout=15)
        if not r.ok:
            return None, f"http_{r.status_code}"
        data = r.json()
        addr = data.get("email_addr")
        sid = data.get("sid_token")
        if not addr:
            return None, "no_addr"
        self._session = s
        self._extra["guerrilla_sid"] = sid
        return addr, "ok"

    def _create_10minutemail(self):
        s = requests.Session()
        r = s.post("https://api.10minutemail.com/session/address", timeout=15)
        if r.status_code == 429:
            return None, "rate_limited"
        if not r.ok:
            return None, f"http_{r.status_code}"
        data = r.json()
        addr = data.get("address") or data.get("email")
        if not addr:
            return None, "no_addr"
        self._session = s
        return addr, "ok"

    def _create_tempmail(self):
        s = requests.Session()
        r = s.post("https://mob2.temp-mail.org/mailbox", timeout=15)
        if r.status_code == 429:
            return None, "rate_limited"
        if not r.ok:
            return None, f"http_{r.status_code}"
        data = r.json()
        addr = data.get("mailbox") or data.get("email")
        if not addr:
            return None, "no_addr"
        self._session = s
        self._extra["tempmail_token"] = data.get("token")
        return addr, "ok"

    def create(self) -> str:
        for _ in range(len(self.providers)):
            p = self.providers[self.idx % len(self.providers)]
            self.idx += 1
            try:
                if p == "mail.tm":
                    addr, status = self._create_mail_tm()
                elif p == "guerrilla":
                    addr, status = self._create_guerrilla()
                elif p == "10minutemail":
                    addr, status = self._create_10minutemail()
                elif p == "tempmail":
                    addr, status = self._create_tempmail()
                else:
                    addr, status = None, "unknown"
            except Exception as e:
                addr, status = None, str(e)

            if addr:
                self.address = addr
                self.provider_name = p
                return addr
            if status == "rate_limited":
                self._backoff()
        raise RuntimeError("no email provider available")

    def wait_code(self, timeout=120) -> Optional[str]:
        start = time.time()
        while time.time() - start < timeout:
            try:
                if self.provider_name == "mail.tm":
                    base = self._extra.get("mail_tm_base", "https://api.mail.tm")
                    r = self._session.get(f"{base}/messages", timeout=15)
                    for msg in r.json().get("hydra:member", []):
                        body = self._session.get(f"{base}/messages/{msg['id']}", timeout=15).json()
                        text = (body.get("text", "") or "") + (body.get("html", "") or "")
                        m = re.search(r"\b(\d{6})\b", text)
                        if m: return m.group(1)
                elif self.provider_name == "guerrilla":
                    sid = self._extra.get("guerrilla_sid")
                    r = self._session.get(f"https://api.guerrillamail.com/ajax.php?f=check_email&sid_token={sid}&seq=0", timeout=15)
                    for msg in r.json().get("list", []):
                        body = self._session.get(f"https://api.guerrillamail.com/ajax.php?f=fetch_email&sid_token={sid}&email_id={msg['mail_id']}", timeout=15).json()
                        text = body.get("mail_body", "")
                        m = re.search(r"\b(\d{6})\b", text)
                        if m: return m.group(1)
                elif self.provider_name == "10minutemail":
                    r = self._session.get("https://api.10minutemail.com/messages", timeout=15)
                    if r.ok:
                        for msg in r.json():
                            text = msg.get("body", "") or msg.get("text", "")
                            m = re.search(r"\b(\d{6})\b", text)
                            if m: return m.group(1)
                elif self.provider_name == "tempmail":
                    token = self._extra.get("tempmail_token")
                    r = self._session.get(f"https://mob2.temp-mail.org/messages?token={token}", timeout=15)
                    if r.ok:
                        for msg in r.json():
                            text = msg.get("body", "") or msg.get("text", "")
                            m = re.search(r"\b(\d{6})\b", text)
                            if m: return m.group(1)
            except Exception:
                pass
            time.sleep(4)
        return None

# ── Registro de solvers (auto-descubrimiento) ──────────────────
# Cada entrada: name, label, available, callable (async o sync)
async def _solve_tiktok_rotate(page: Page) -> bool:
    if not HAS_ROTATE: return False
    try:
        if await captcha_present(page):
            solver = RotateCaptchaSolver(attempts=3)
            return await solver.solve(page)
    except Exception:
        pass
    return False

async def _solve_cloudflare_turnstile(url: str) -> Optional[str]:
    if not HAS_CF: return None
    try:
        r = cf_turnstile(url)
        return r.get("token") if isinstance(r, dict) else r
    except Exception:
        return None

async def _solve_universal_http(url: str) -> Optional[str]:
    try:
        r = requests.post(f"{UNIVERSAL_URL.rstrip('/')}/solve-auto", json={"url": url}, timeout=90)
        if r.ok:
            return r.json().get("token")
    except Exception:
        pass
    return None

async def _solve_thuonga_http(url: str) -> Optional[str]:
    try:
        r = requests.post(f"{THUONGA_URL.rstrip('/')}/solve", json={"url": url}, timeout=90)
        if r.ok:
            data = r.json()
            return data.get("token") or data.get("solution")
    except Exception:
        pass
    return None

async def _solve_capsnap(page: Page) -> bool:
    if not HAS_CAPSNAP: return False
    try:
        # capsnap es OCR genérico; se usa como fallback para slider si hay imagen
        img = await page.screenshot()
        result = capsnap_solve(img)
        return bool(result)
    except Exception:
        return False

async def _solve_stealthhttp(url: str) -> Optional[str]:
    if not HAS_STEALTHHTTP: return None
    try:
        ident = identify(url)
        if ident:
            # stealthhttp puede resolver algunos tipos; aquí solo identificamos
            return None
    except Exception:
        return None
    return None

SOLVER_REGISTRY = [
    {"name": "tiktok_rotate",   "label": "TikTok Rotate (Playwright local)", "available": HAS_ROTATE,    "fn": _solve_tiktok_rotate,   "need_url": False},
    {"name": "cloudflare",      "label": "Cloudflare Turnstile (local)",     "available": HAS_CF,        "fn": _solve_cloudflare_turnstile, "need_url": True},
    {"name": "universal_http",  "label": "Universal HTTP (hCaptcha/reCAPTCHA/ALTCHA)", "available": True, "fn": _solve_universal_http, "need_url": True},
    {"name": "thuonga_http",    "label": "Thuonga Slide (HTTP local)",       "available": True,        "fn": _solve_thuonga_http,    "need_url": True},
    {"name": "capsnap",         "label": "CapSnap OCR (fallback)",           "available": HAS_CAPSNAP,   "fn": _solve_capsnap,         "need_url": False},
    {"name": "stealthhttp",     "label": "StealthHTTP (identificación)",     "available": HAS_STEALTHHTTP,"fn": _solve_stealthhttp,     "need_url": True},
]

def get_available_solvers() -> List[Dict]:
    return [s for s in SOLVER_REGISTRY if s["available"]]

async def solve_captcha(page: Page) -> bool:
    """Intenta todos los solvers disponibles en orden."""
    for solver in get_available_solvers():
        try:
            if solver["name"] == "tiktok_rotate":
                if await solver["fn"](page):
                    return True
            elif solver["need_url"]:
                token = await solver["fn"](page.url)
                if token:
                    await page.evaluate("""(t)=>{const el=document.querySelector('input[name="captcha_token"], input[name="cf-turnstile-response"]'); if(el) el.value=t;}""", token)
                    return True
            else:
                if await solver["fn"](page):
                    return True
        except Exception:
            continue
    return False

def probe_solver(solver_name: str, url: str) -> Dict:
    """Prueba un solver específico desde la UI."""
    for solver in SOLVER_REGISTRY:
        if solver["name"] == solver_name and solver["available"]:
            try:
                if solver_name in ("tiktok_rotate", "capsnap"):
                    # Necesitan página; usamos Playwright para abrir la URL
                    async def _run():
                        async with async_playwright() as pw:
                            browser = await pw.chromium.launch(headless=True, args=["--no-sandbox"])
                            ctx = await browser.new_context(user_agent=MOBILE_UA)
                            page = await ctx.new_page()
                            await page.goto(url, wait_until="domcontentloaded", timeout=60000)
                            ok = await solver["fn"](page)
                            await ctx.close(); await browser.close()
                            return ok
                    loop = asyncio.new_event_loop(); asyncio.set_event_loop(loop)
                    ok = loop.run_until_complete(_run()); loop.close()
                    return {"ok": bool(ok), "token": "solved" if ok else None, "error": None if ok else "no resuelto"}
                else:
                    token = asyncio.run(solver["fn"](url))
                    return {"ok": bool(token), "token": token, "error": None if token else "sin token"}
            except Exception as e:
                return {"ok": False, "token": None, "error": str(e)}
    return {"ok": False, "token": None, "error": "solver no disponible"}

# ── Playwright: launch y creación de cuentas ───────────────────
async def _launch(pw):
    return await pw.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu", "--disable-blink-features=AutomationControlled"])

async def create_accounts(job, count: int):
    if not HAS_PLAYWRIGHT:
        job.error = "playwright no instalado"; return
    proxies = load_proxies(); proxy_idx = 0
    async with async_playwright() as pw:
        browser = await _launch(pw)
        for i in range(count):
            if job.stop.is_set(): break
            tm = EmailManager()
            try:
                email = tm.create()
            except Exception as e:
                job.log(f"[{i+1}/{count}] email fail: {e}")
                email = f"user{rand_str(8)}@example.com"
            password = rand_str(15); username = f"user{rand_str(8).lower()}"
            y, m, d = rand_birthdate()
            proxy = parse_proxy(proxies[proxy_idx % len(proxies)]) if proxies else None
            proxy_idx += 1 if proxies else 0
            ctx = await browser.new_context(user_agent=MOBILE_UA, proxy=proxy, viewport={"width": 412, "height": 915}, is_mobile=True, has_touch=True)
            page = await ctx.new_page()
            try:
                await page.goto("https://www.tiktok.com/signup/phone-or-email/email", wait_until="domcontentloaded", timeout=60000)

                # 1) Forzar "Use email instead" si aparece
                try:
                    use_email = await page.wait_for_selector(
                        'a:has-text("Use email instead"), button:has-text("Use email instead"), '
                        'div:has-text("Use email instead")',
                        timeout=6000
                    )
                    if use_email:
                        await use_email.click()
                        await page.wait_for_timeout(1500)
                except Exception:
                    pass

                # 2) Esperar y rellenar email
                await page.wait_for_selector(
                    'input[type="email"], input[name="email"], input[autocomplete="email"]',
                    timeout=25000, state="visible"
                )
                await page.fill(
                    'input[type="email"], input[name="email"], input[autocomplete="email"]',
                    email
                )

                # 3) Hacer clic en "Next" para avanzar a la pantalla de contraseña
                try:
                    next_btn = await page.wait_for_selector(
                        'button:has-text("Next"), button:has-text("Continue"), '
                        'button[type="submit"], button[data-e2e="send-code-button"]',
                        timeout=8000
                    )
                    if next_btn:
                        await next_btn.click()
                        await page.wait_for_timeout(2000)
                except Exception:
                    pass

                # 4) AHORA esperar contraseña
                await page.wait_for_selector(
                    'input[autocomplete="new-password"], input[type="password"], input[name="password"]',
                    timeout=25000, state="visible"
                )
                await page.fill(
                    'input[autocomplete="new-password"], input[type="password"], input[name="password"]',
                    password
                )

                # Username (puede no existir en todas las variantes)
                try:
                    await page.fill('input[name="username"], input[placeholder*="Username"]', username, timeout=5000)
                except Exception:
                    pass

                # Fecha de nacimiento
                selects = await page.query_selector_all("select")
                if len(selects) >= 3:
                    await selects[0].select_option(str(m)); await selects[1].select_option(str(d)); await selects[2].select_option(str(y))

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
                            await inputs[0].fill(code); await page.click('button[type="submit"]'); await page.wait_for_timeout(3000)

                cookies = await ctx.cookies()
                sid = next((c["value"] for c in cookies if c["name"] == "sessionid"), "")
                save_account({"email": email, "password": password, "username": username, "sessionid": sid, "created_at": time.strftime("%Y-%m-%d %H:%M:%S")})
                job.inc("sent"); job.log(f"[{i+1}/{count}] OK {email} ({tm.provider_name}) sid={'si' if sid else 'no'}")
            except Exception as e:
                job.inc("failed"); job.log(f"[{i+1}/{count}] error: {e}")
            finally:
                await ctx.close(); await asyncio.sleep(random.uniform(3, 8))
        await browser.close()

# ── Enganche (like/save/share) ─────────────────────────────────
async def engage_video(job, video_url: str, action: str, limit: int):
    if not HAS_PLAYWRIGHT:
        job.error = "playwright no instalado"; return
    accounts = load_accounts()
    if limit > 0: accounts = accounts[:limit]
    if not accounts:
        job.error = "no hay cuentas; crea primero"; return
    proxies = load_proxies(); proxy_idx = 0
    selectors = {
        "like": ['button[data-e2e="like-icon"]', 'span[data-e2e="like-icon"]', 'svg[aria-label="Like"]', 'button[aria-label="Like"]'],
        "save": ['button[data-e2e="undefined-icon"]', 'button[data-e2e="favorite-icon"]', 'svg[aria-label="Favorite"]', 'button[aria-label="Add to Favorites"]', 'button[aria-label="Favorite"]'],
        "share": ['button[data-e2e="share-icon"]', 'span[data-e2e="share-icon"]', 'svg[aria-label="Share"]', 'button[aria-label="Share"]'],
    }
    sels = selectors.get(action, selectors["like"])
    async with async_playwright() as pw:
        browser = await _launch(pw)
        for idx, acc in enumerate(accounts, 1):
            if job.stop.is_set(): break
            sid = acc.get("sessionid", "")
            if not sid:
                job.inc("failed"); job.log(f"[{idx}] sin sessionid"); continue
            proxy = parse_proxy(proxies[proxy_idx % len(proxies)]) if proxies else None
            proxy_idx += 1 if proxies else 0
            ctx = await browser.new_context(user_agent=MOBILE_UA, proxy=proxy, viewport={"width": 412, "height": 915}, is_mobile=True, has_touch=True)
            await ctx.add_cookies([{"name": "sessionid", "value": sid, "domain": ".tiktok.com", "path": "/"}, {"name": "sessionid_ss", "value": sid, "domain": ".tiktok.com", "path": "/"}])
            page = await ctx.new_page()
            try:
                await page.goto(video_url, wait_until="domcontentloaded", timeout=60000)
                await page.wait_for_timeout(3000)
                if await page.query_selector('iframe[src*="captcha"]'):
                    await solve_captcha(page); await page.wait_for_timeout(1500)
                btn = None
                for sel in sels:
                    try:
                        btn = await page.wait_for_selector(sel, timeout=6000)
                        if btn: break
                    except Exception: continue
                if not btn:
                    job.inc("failed"); job.log(f"[{idx}] boton {action} no encontrado"); continue
                await btn.click(); await page.wait_for_timeout(1500)
                job.inc("sent"); job.log(f"[{idx}] {action} enviado con {acc.get('email','?')}")
            except Exception as e:
                job.inc("failed"); job.log(f"[{idx}] error {action}: {e}")
            finally:
                await ctx.close(); await asyncio.sleep(random.uniform(4, 10))
        await browser.close()

# ── Job genérico ───────────────────────────────────────────────
class FarmJob:
    def __init__(self, kind: str, params: Dict):
        self.kind = kind; self.params = params; self.stats = {"sent": 0, "failed": 0}
        self._lock = threading.Lock(); self.logs: List[str] = []
        self.stop = threading.Event(); self.started = time.time()
        self.finished = False; self.error: Optional[str] = None
    def inc(self, key: str):
        with self._lock: self.stats[key] = self.stats.get(key, 0) + 1
    def log(self, msg: str):
        with self._lock:
            self.logs.append(f"{time.strftime('%H:%M:%S')} {msg}"); self.logs = self.logs[-120:]
    def snapshot(self) -> Dict:
        elapsed = time.time() - self.started
        with self._lock:
            return {"kind": self.kind, "params": self.params, "sent": self.stats.get("sent", 0), "failed": self.stats.get("failed", 0), "elapsed": round(elapsed, 1), "finished": self.finished, "error": self.error, "logs": list(self.logs), "accounts": len(load_accounts())}
    def run(self):
        try:
            if self.kind == "create": asyncio.run(create_accounts(self, int(self.params.get("count", 1))))
            elif self.kind == "engage": asyncio.run(engage_video(self, self.params["url"], self.params.get("action", "like"), int(self.params.get("limit", 50))))
        except Exception as e:
            self.error = str(e); self.log(f"fatal: {e}")
        finally:
            self.finished = True

def start_farm_job(kind: str, params: Dict) -> FarmJob:
    job = FarmJob(kind, params); threading.Thread(target=job.run, daemon=True).start(); return job

# ── Probe de vistas y helpers ──────────────────────────────────
def probe_request(vid: str, delta_field: str = "play_delta") -> Dict:
    pool = DevicePool(1); sender = ViewSender(pool, sessions=1); ok = sender.send(vid, delta_field)
    return {
        "vid": vid, "delta_field": delta_field, "status": sender.last_status,
        "ok_status_code_0": ok, "tt_status_code": sender.last_tt_status, "tt_status_msg": sender.last_tt_msg,
        "content_type": sender.last_content_type or "", "body_preview": sender.last_body or "",
        "url": sender.last_url, "host": sender.last_host, "mode": "unsigned-legacy", "build": sender.last_build,
        "device": {
            "device_id": sender.last_device.did if sender.last_device else None,
            "iid": sender.last_device.iid if sender.last_device else None,
            "device_type": sender.last_device.model if sender.last_device else None,
        } if sender.last_device else None,
    }

def generate_devices(amount: int) -> list:
    amount = max(1, min(5000, int(amount)))
    return [{"device_id": d.did, "iid": d.iid, "device_type": d.model, "device_brand": d.brand, "os_version": d.os_version, "channel": d.channel, "user_agent": d.user_agent, "platform": "android", "region": d.region} for d in (Device.random() for _ in range(amount))]

def get_banner() -> str:
    return "tiktok farm"

if __name__ == "__main__":
    print("use server.py to run the web app")
