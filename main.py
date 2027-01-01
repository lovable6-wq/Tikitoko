from __future__ import annotations

import asyncio
import csv
import json
import os
import random
import re
import string
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urlparse

import pandas as pd
import requests
from playwright.async_api import async_playwright, Browser, BrowserContext, Page

ACCOUNTS_CSV = Path("accounts.csv")
PROXIES_FILE = Path("proxies.txt")

# ── Solvers de GitHub ──────────────────────────────────────────
SOLVERS = [
    {
        "name": "universal-captcha-solver",
        "repo": "icemellow-me/universal-captcha-solver",
        "url": os.getenv("SOLVER_UNIVERSAL_URL", "http://127.0.0.1:8855"),
        "type": "2captcha",
    },
    {
        "name": "waguriagentic-captcha-solver",
        "repo": "waguriagentic/captcha-solver",
        "url": os.getenv("SOLVER_WAGURI_URL", "http://127.0.0.1:8877"),
        "type": "cloakbrowser",
    },
    {
        "name": "ohmycaptcha",
        "repo": "shenhao-stu/ohmycaptcha",
        "url": os.getenv("SOLVER_OHMY_URL", "http://127.0.0.1:8000"),
        "type": "yescaptcha",
    },
]

# ── Sources de GitHub (para extraer lógica/config) ─────────────
SOURCES = [
    "https://github.com/icemellow-me/universal-captcha-solver",
    "https://github.com/waguriagentic/captcha-solver",
    "https://github.com/shenhao-stu/ohmycaptcha",
    "https://github.com/alpkeskin/rota",
    "https://github.com/Cooldudeisbetter/proxyforge",
    "https://github.com/derrickappah/tiktok-motion",
    "https://github.com/huyhoangdev05/tiktok-automation-pro",
    "https://github.com/Dark929293/TikTok-Account-Creator",
    "https://github.com/xtekky/zefoy",
]

# ── Utilidades ─────────────────────────────────────────────────
def rand_str(n=12, digits=True):
    chars = string.ascii_letters + (string.digits if digits else "")
    return "".join(random.choice(chars) for _ in range(n))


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
    return [
        ln.strip()
        for ln in PROXIES_FILE.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.startswith("#")
    ]


def parse_proxy(raw: Optional[str]) -> Optional[Dict]:
    if not raw:
        return None
    u = urlparse(raw if "://" in raw else f"http://{raw}")
    d = {"server": f"{u.scheme}://{u.hostname}:{u.port or 80}"}
    if u.username:
        d["username"] = u.username
    if u.password:
        d["password"] = u.password
    return d


# ── TempMail ───────────────────────────────────────────────────
class TempMail:
    BASE = "https://api.mail.tm"

    def __init__(self):
        self.session = requests.Session()
        self.address = None
        self.password = rand_str(16)

    def create(self) -> str:
        domains = self.session.get(f"{self.BASE}/domains", timeout=15).json()
        domain = domains["hydra:member"][0]["domain"]
        self.address = f"{rand_str(10, digits=False).lower()}@{domain}"
        r = self.session.post(
            f"{self.BASE}/accounts",
            json={"address": self.address, "password": self.password},
            timeout=15,
        )
        if r.status_code not in (200, 201):
            raise RuntimeError(f"mail.tm create failed: {r.status_code}")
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


# ── SolverManager ──────────────────────────────────────────────
class SolverManager:
    def __init__(self, job=None):
        self.job = job
        self.index = 0

    def solve(self, url: str, sitekey: str = "", captcha_type: str = "turnstile") -> Optional[str]:
        for solver in SOLVERS:
            token = self._call(solver, url, sitekey, captcha_type)
            if token:
                if self.job:
                    self.job.log(f"solver OK: {solver['name']}")
                return token
            if self.job:
                self.job.log(f"solver fail: {solver['name']}")
        return None

    def _call(self, solver: Dict, url: str, sitekey: str, captcha_type: str) -> Optional[str]:
        base = solver["url"].rstrip("/")
        try:
            if solver["type"] == "2captcha":
                r = requests.post(
                    f"{base}/in.php",
                    data={
                        "key": "API_KEY",
                        "method": "turnstile",
                        "sitekey": sitekey,
                        "pageurl": url,
                    },
                    timeout=90,
                )
                if r.ok and "OK|" in r.text:
                    return r.text.split("|", 1)[1]
            elif solver["type"] == "cloakbrowser":
                r = requests.post(
                    f"{base}/solve",
                    json={"type": captcha_type, "url": url, "sitekey": sitekey},
                    timeout=90,
                )
                if r.ok:
                    data = r.json()
                    return data.get("token")
            elif solver["type"] == "yescaptcha":
                r = requests.post(
                    f"{base}/createTask",
                    json={
                        "clientKey": "API_KEY",
                        "task": {
                            "type": "TurnstileTaskProxyless",
                            "websiteURL": url,
                            "websiteKey": sitekey,
                        },
                    },
                    timeout=90,
                )
                if r.ok:
                    task_id = r.json().get("taskId")
                    if task_id:
                        for _ in range(30):
                            rr = requests.post(
                                f"{base}/getTaskResult",
                                json={"clientKey": "API_KEY", "taskId": task_id},
                                timeout=15,
                            )
                            if rr.ok and rr.json().get("status") == "ready":
                                return rr.json()["solution"]["gRecaptchaResponse"]
                            time.sleep(3)
        except Exception:
            pass
        return None


# ── ProxyManager ───────────────────────────────────────────────
class ProxyManager:
    def __init__(self, job=None):
        self.job = job
        self.proxies = load_proxies()
        self.index = 0

    def next(self) -> Optional[Dict]:
        if not self.proxies:
            return None
        raw = self.proxies[self.index % len(self.proxies)]
        self.index += 1
        return parse_proxy(raw)


# ── AccountCreator ─────────────────────────────────────────────
async def create_accounts(job, count: int):
    proxies = ProxyManager(job)
    solvers = SolverManager(job)
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=True,
            args=[
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-gpu",
                "--disable-blink-features=AutomationControlled",
            ],
        )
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
            ctx = await browser.new_context(
                user_agent="Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36",
                proxy=proxies.next(),
                viewport={"width": 412, "height": 915},
                is_mobile=True,
                has_touch=True,
            )
            page = await ctx.new_page()
            try:
                await page.goto(
                    "https://www.tiktok.com/signup/phone-or-email/email",
                    wait_until="domcontentloaded",
                    timeout=60000,
                )
                await page.fill('input[placeholder*="Email"]', email)
                await page.fill('input[placeholder*="Password"]', password)
                await page.fill('input[placeholder*="Username"]', username)

                selects = await page.query_selector_all("select")
                if len(selects) >= 3:
                    await selects[0].select_option(str(m))
                    await selects[1].select_option(str(d))
                    await selects[2].select_option(str(y))

                # Solver de captcha
                if await page.query_selector('iframe[src*="captcha"]') or await page.query_selector('[class*="captcha"]'):
                    token = solvers.solve(page.url, sitekey="", captcha_type="turnstile")
                    if token:
                        await page.evaluate(
                            """(t)=>{const el=document.querySelector('input[name="captcha_token"]'); if(el)el.value=t;}""",
                            token,
                        )
                    else:
                        job.log(f"[{i+1}/{count}] captcha sin solver, esperando 25s")
                        await page.wait_for_timeout(25000)

                await page.click('button[type="submit"]')
                await page.wait_for_timeout(4000)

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


# ── EngagementBot ──────────────────────────────────────────────
async def engage_video(job, video_url: str, action: str, limit: int):
    accounts = load_accounts()
    if limit > 0:
        accounts = accounts[:limit]
    if not accounts:
        job.error = "no hay cuentas; crea primero"
        return

    proxies = ProxyManager(job)
    selectors = {
        "like": ['button[data-e2e="like-icon"]', 'span[data-e2e="like-icon"]', 'svg[aria-label="Like"]', 'button[aria-label="Like"]'],
        "save": ['button[data-e2e="undefined-icon"]', 'button[data-e2e="favorite-icon"]', 'svg[aria-label="Favorite"]', 'button[aria-label="Add to Favorites"]', 'button[aria-label="Favorite"]'],
        "share": ['button[data-e2e="share-icon"]', 'span[data-e2e="share-icon"]', 'svg[aria-label="Share"]', 'button[aria-label="Share"]'],
    }
    sels = selectors.get(action, selectors["like"])

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
        )
        for idx, acc in enumerate(accounts, 1):
            if job.stop.is_set():
                break
            sid = acc.get("sessionid", "")
            if not sid:
                job.inc("failed")
                job.log(f"[{idx}] sin sessionid")
                continue

            ctx = await browser.new_context(
                user_agent="Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36",
                proxy=proxies.next(),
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


# ── FarmJob ────────────────────────────────────────────────────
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
        except Exception as e:
            self.error = str(e)
            self.log(f"fatal: {e}")
        finally:
            self.finished = True


def start_farm_job(kind: str, params: Dict) -> FarmJob:
    job = FarmJob(kind, params)
    threading.Thread(target=job.run, daemon=True).start()
    return job


def probe_solver(url: str, sitekey: str = "", captcha_type: str = "turnstile") -> Dict:
    mgr = SolverManager()
    token = mgr.solve(url, sitekey, captcha_type)
    return {"ok": bool(token), "token": token}
