"""Statistik pengunjung ringan untuk admin (GET /api/admin/v1/stats -> "visitors").

Yang dihitung: GET halaman HTML yang dijawab 200, selain /static, /api, /admin,
robots.txt, sitemap, jebakan antibot, dan bot (UA bot/crawler, termasuk Googlebot/
Bingbot asli). Request yang diblokir antibot (429/403) tidak sampai ke sini / bukan 200.

Privasi: pengunjung unik per hari = SHA-256(garam harian acak + IP + User-Agent).
IP dan UA mentah tidak pernah disimpan. Garam disimpan di DB (sama untuk semua proses
Passenger), garam hari lalu dihapus, dan hash dihapus setelah lewat 2 hari.

Murah & aman: penulisan jalan di thread SETELAH respons terkirim (uvicorn dan a2wsgi
sudah menutup respons saat body terakhir dikirim). Kalau gagal, cukup dicatat di log
(tanpa IP), halaman tetap jalan.
"""
from __future__ import annotations

import hashlib
import logging
import re
import secrets
from datetime import date, datetime, timedelta, timezone

import anyio
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from . import antibot, models
from .auth import USER_SESSION_KEY, client_ip
from .database import SessionLocal

log = logging.getLogger("rahwana.visitors")

# Asia/Jakarta = UTC+7 tetap (tanpa DST); tidak bergantung paket tzdata di hosting.
JAKARTA = timezone(timedelta(hours=7), "Asia/Jakarta")
HASH_KEEP_DAYS = 2       # hash hari ini + 2 hari sebelumnya; lebih tua dihapus
DAILY_DAYS = 30

SKIP_PREFIXES = ("/static/", "/api/", "/api", "/admin")
SKIP_PATHS = {"/robots.txt", "/favicon.ico", antibot.TRAP_PATH}
_SITEMAP_RE = re.compile(r"^/sitemap[^/]*\.xml$")
BOT_UA_RE = re.compile(
    r"bot|crawl|spider|slurp|archiver|scrap|fetch|curl|wget|python|httpx|aiohttp|"
    r"go-http|java/|libwww|okhttp|headless|phantom|lighthouse|pagespeed|"
    r"facebookexternalhit|whatsapp|telegram|preview|monitor|uptime|pingdom|validator",
    re.I,
)

_salt_cache: dict[date, str] = {}
_state = {"cleaned": None}


def today_jakarta(now: datetime | None = None) -> date:
    return (now or datetime.now(timezone.utc)).astimezone(JAKARTA).date()


def reset() -> None:
    """Kosongkan cache per proses (dipakai tes)."""
    _salt_cache.clear()
    _state["cleaned"] = None


def should_count_path(path: str) -> bool:
    return not (path in SKIP_PATHS or path.startswith(SKIP_PREFIXES) or _SITEMAP_RE.match(path))


def is_bot(user_agent: str) -> bool:
    ua = (user_agent or "").strip()
    return not ua or bool(BOT_UA_RE.search(ua)) or antibot.claimed_bot(ua) is not None


def visitor_hash(salt: str, ip: str, user_agent: str) -> str:
    return hashlib.sha256(f"{salt}\n{ip}\n{user_agent}".encode()).hexdigest()


def _insert(db: Session):
    return pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert


def _salt_for(db: Session, day: date) -> str:
    salt = _salt_cache.get(day)
    if salt:
        return salt
    ins = _insert(db)
    db.execute(ins(models.VisitorSalt).values(day=day, salt=secrets.token_hex(32))
               .on_conflict_do_nothing(index_elements=["day"]))
    salt = db.scalar(select(models.VisitorSalt.salt).where(models.VisitorSalt.day == day))
    _salt_cache.clear()  # cukup simpan garam hari ini di memori
    _salt_cache[day] = salt
    return salt


def _cleanup(db: Session, day: date) -> None:
    """Sekali per hari per proses: hapus hash > 2 hari dan garam hari-hari lalu."""
    if _state["cleaned"] == day:
        return
    db.execute(delete(models.VisitorHash)
               .where(models.VisitorHash.day < day - timedelta(days=HASH_KEEP_DAYS)))
    db.execute(delete(models.VisitorSalt).where(models.VisitorSalt.day < day))
    _state["cleaned"] = day


def record_visit(ip: str, user_agent: str, logged_in: bool, now: datetime | None = None) -> None:
    """Catat 1 tampilan halaman. Tidak pernah melempar exception."""
    db = None
    try:
        db = SessionLocal()
        day = today_jakarta(now)
        _cleanup(db, day)
        h = visitor_hash(_salt_for(db, day), ip, user_agent)
        ins = _insert(db)
        new = db.execute(
            ins(models.VisitorHash).values(day=day, visitor_hash=h, logged_in=logged_in)
            .on_conflict_do_nothing(index_elements=["day", "visitor_hash"])
        ).rowcount == 1
        new_login = new and logged_in
        if not new and logged_in:  # pengunjung yang sama baru login hari ini
            new_login = db.execute(
                update(models.VisitorHash)
                .where(models.VisitorHash.day == day, models.VisitorHash.visitor_hash == h,
                       models.VisitorHash.logged_in.is_(False))
                .values(logged_in=True)
            ).rowcount == 1
        stmt = ins(models.VisitorDaily).values(
            day=day, visitors=int(new), views=1, logged_in=int(new_login))
        db.execute(stmt.on_conflict_do_update(
            index_elements=["day"],
            set_={"visitors": models.VisitorDaily.visitors + stmt.excluded.visitors,
                  "views": models.VisitorDaily.views + 1,
                  "logged_in": models.VisitorDaily.logged_in + stmt.excluded.logged_in},
        ))
        db.commit()
    except Exception as exc:  # noqa: BLE001 - statistik tidak boleh merusak halaman
        _salt_cache.clear()
        log.warning("gagal mencatat kunjungan: %s", type(exc).__name__)
        if db is not None:
            try:
                db.rollback()
            except Exception:  # noqa: BLE001
                pass
    finally:
        if db is not None:
            db.close()


class VisitorMiddleware:
    """ASGI murni. Pasang DI DALAM SessionMiddleware (supaya status login terbaca)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (scope["type"] != "http" or scope.get("method") != "GET"
                or not should_count_path(scope.get("path", ""))):
            await self.app(scope, receive, send)
            return
        seen = {"status": 0, "html": False}

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                seen["status"] = message["status"]
                for k, v in message.get("headers", []):
                    if k.lower() == b"content-type":
                        seen["html"] = v.lower().startswith(b"text/html")
            await send(message)

        await self.app(scope, receive, send_wrapper)
        if seen["status"] != 200 or not seen["html"]:
            return
        try:
            from starlette.requests import Request
            request = Request(scope)
            ua = request.headers.get("user-agent", "")
            if is_bot(ua):
                return
            ip = client_ip(request)
            session = scope.get("session") or {}
            logged_in = bool(session.get(USER_SESSION_KEY))
        except Exception:  # noqa: BLE001
            return
        await anyio.to_thread.run_sync(record_visit, ip, ua, logged_in)


# ---------- ringkasan untuk API admin ----------

def summary(db: Session, today: date | None = None) -> dict:
    today = today or today_jakarta()
    start = today - timedelta(days=DAILY_DAYS - 1)
    rows = {r.day: r for r in db.scalars(
        select(models.VisitorDaily).where(models.VisitorDaily.day >= start,
                                          models.VisitorDaily.day <= today))}
    daily = []
    for i in range(DAILY_DAYS):
        d = start + timedelta(days=i)
        r = rows.get(d)
        daily.append({"date": d.isoformat(), "visitors": r.visitors if r else 0,
                      "views": r.views if r else 0})
    total, total_views = db.execute(select(
        func.coalesce(func.sum(models.VisitorDaily.visitors), 0),
        func.coalesce(func.sum(models.VisitorDaily.views), 0))).one()
    return {
        "today": daily[-1]["visitors"],
        "today_views": daily[-1]["views"],
        "last_7d": sum(x["visitors"] for x in daily[-7:]),
        "last_30d": sum(x["visitors"] for x in daily),
        "total": int(total),
        "total_views": int(total_views),
        "daily": daily,
    }
