"""FastAPI app + include routers.

Menyusun: SessionMiddleware (login admin), static files, dan exception handler
untuk proteksi route admin (redirect ke login untuk halaman, 401 untuk API).
"""
import ipaddress
import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Request

load_dotenv()  # muat variabel dari .env jika ada
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.sessions import SessionMiddleware

from .auth import (
    CSRF_COOKIE, CsrfError, client_ip, get_current_user, NotAuthenticated, NotAuthenticatedUser,
    new_csrf_token, redirect_to_login, redirect_to_user_login,
)
from . import antibot, visitors
from .database import Base, SessionLocal, engine
from .routers import admin, admin_api, public, seo, user
from .templating import templates

BASE_DIR = Path(__file__).resolve().parent

DEFAULT_SECRET = "ganti-secret-ini-di-produksi"
SECRET_KEY = os.getenv("SECRET_KEY", DEFAULT_SECRET)
# Tolak startup kalau SECRET_KEY masih default / terlalu lemah: kalau bocor,
# penyerang bisa memalsukan cookie sesi = akses admin penuh.
# Set COOKIE_INSECURE=1 hanya untuk dev lokal (HTTP tanpa TLS).
if SECRET_KEY == DEFAULT_SECRET or len(SECRET_KEY) < 32:
    raise RuntimeError(
        "SECRET_KEY belum diset atau terlalu pendek (min 32 karakter). "
        "Buat yang kuat: python -c \"import secrets; print(secrets.token_urlsafe(32))\""
    )

# Di produksi (di balik HTTPS) cookie WAJIB Secure. Default aman = True;
# untuk dev lokal via HTTP, set COOKIE_INSECURE=1.
COOKIE_SECURE = os.getenv("COOKIE_INSECURE", "").lower() not in ("1", "true", "yes")

# --- Allowlist IP untuk area admin ---
# /admin/* dan API admin hanya boleh dari IP/CIDR ini. Default: localhost saja.
# Contoh: ADMIN_ALLOWED_IPS="127.0.0.1,::1,203.0.113.4,10.0.0.0/8"
#
# IP klien:
#  - Direct (VPS/lokal): request.client.host = peer TCP asli.
#  - Di balik reverse proxy / SHARED HOSTING: set TRUST_PROXY=1. App membaca IP
#    asli dari header X-Forwarded-For (default ambil entri PALING KANAN = IP yang
#    dilihat proxy tepercaya, anti-spoof untuk 1 proxy). Ganti nama header via
#    CLIENT_IP_HEADER kalau hosting pakai lain (mis. X-Real-IP, CF-Connecting-IP).
ADMIN_WEB_PREFIXES = ("/admin", "/api/journals", "/api/users")
ADMIN_API_PREFIX = "/api/admin/"
ADMIN_PREFIXES = ADMIN_WEB_PREFIXES + (ADMIN_API_PREFIX, "/api/admin")


def _env_flag(name: str, default: str) -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes")


# Admin web (/admin + API session lama). Default TUTUP: admin lewat aplikasi desktop
# (/api/admin/v1). Dev lokal boleh ADMIN_WEB_ENABLED=1. Kalau tutup, semua path itu
# membalas 404 yang sama persis dengan halaman yang tidak ada.
ADMIN_WEB_ENABLED = _env_flag("ADMIN_WEB_ENABLED", "0")

# Gerbang mTLS API admin (default NYALA). Request /api/admin/* hanya diterima kalau
# peer TCP = 127.0.0.1 (Nginx di mesin yang sama) DAN header X-Client-Verify = SUCCESS
# (diset Nginx dari $ssl_client_verify). Header dari peer lain diabaikan = tak bisa
# dipalsukan. Dev lokal tanpa Nginx: ADMIN_REQUIRE_MTLS=0 (allowlist IP tetap berlaku).
ADMIN_REQUIRE_MTLS = _env_flag("ADMIN_REQUIRE_MTLS", "1")
MTLS_PROXY_PEER = "127.0.0.1"
# Opsional: hanya terima API admin untuk Host ini (mis. admin.rahwanahub.com).
ADMIN_API_HOST = os.getenv("ADMIN_API_HOST", "").strip().lower()


def _parse_networks(raw: str) -> list:
    nets = []
    for part in raw.split(","):
        part = part.strip()
        if part:
            nets.append(ipaddress.ip_network(part, strict=False))
    return nets


ADMIN_ALLOWED = _parse_networks(os.getenv("ADMIN_ALLOWED_IPS", "127.0.0.1,::1"))



def _admin_ip_allowed(request: Request) -> bool:
    try:
        addr = ipaddress.ip_address(client_ip(request))
    except ValueError:
        return False
    return any(addr in net for net in ADMIN_ALLOWED)


app = FastAPI(title="Rahwana — Database Jurnal Ilmiah Indonesia")


def _is_admin_web(path: str) -> bool:
    return path.startswith(ADMIN_WEB_PREFIXES)


async def close_admin_web(request: Request, call_next):
    """Admin web tertutup -> 404 persis seperti path tak dikenal (HTML untuk /admin,
    JSON untuk /api/*). Dipasang DI DALAM SessionMiddleware supaya halaman 404-nya
    sama (navigasi user yang login ikut tampil)."""
    if not ADMIN_WEB_ENABLED and _is_admin_web(request.url.path):
        return await not_found_page_handler(request, StarletteHTTPException(status_code=404))
    return await call_next(request)


def _mtls_ok(request: Request) -> bool:
    peer = request.client.host if request.client else ""
    if peer != MTLS_PROXY_PEER:
        return False
    return request.headers.get("x-client-verify", "") == "SUCCESS"


# Ditambah sebelum SessionMiddleware = lebih dalam darinya (punya akses session).
app.add_middleware(BaseHTTPMiddleware, dispatch=close_admin_web)
# Statistik pengunjung (app/visitors.py): di dalam SessionMiddleware agar status login
# terbaca; di dalam antibot_guard, jadi request yang diblokir (429/403) tidak dihitung.
app.add_middleware(visitors.VisitorMiddleware)

app.add_middleware(
    SessionMiddleware,
    secret_key=SECRET_KEY,
    max_age=60 * 60 * 8,  # 8 jam
    same_site="strict",   # panel admin: blokir pengiriman cookie lintas-situs
    https_only=COOKIE_SECURE,
)

@app.middleware("http")
async def antibot_guard(request: Request, call_next):
    """Rate limit per IP + jebakan bot (lihat app/antibot.py; batas per proses).
    Didaftarkan sebelum middleware lain = paling dalam, jadi respons 429/403 tetap
    mendapat header keamanan dan cookie CSRF."""
    path = request.url.path
    is_trap = path == antibot.TRAP_PATH
    bucket = antibot.bucket_for(path)
    if bucket is None and not is_trap:
        return await call_next(request)
    ip = client_ip(request)
    ua = request.headers.get("user-agent", "")
    if antibot.claimed_bot(ua) and await antibot.is_verified_bot(ip, ua):
        return await call_next(request)  # Googlebot/Bingbot asli: tanpa batas & tanpa blokir
    if is_trap:
        antibot.block_ip(ip)
        antibot.record_event(ip, "jebakan")
        return await call_next(request)
    left = antibot.blocked_for(ip)
    if left:
        antibot.record_event(ip, "diblokir")
        return public.too_many_response(request, left, blocked=True)
    retry = antibot.check_rate(ip, bucket)
    if retry:
        antibot.record_event(ip, "429")
        return public.too_many_response(request, retry)
    return await call_next(request)


@app.middleware("http")
async def restrict_admin_by_ip(request: Request, call_next):
    path = request.url.path
    if path.startswith(ADMIN_API_PREFIX) or path == "/api/admin":
        if ADMIN_REQUIRE_MTLS and not _mtls_ok(request):
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        if ADMIN_API_HOST and request.headers.get("host", "").lower() != ADMIN_API_HOST:
            return JSONResponse({"detail": "Not Found"}, status_code=404)
    elif not ADMIN_WEB_ENABLED and _is_admin_web(path):
        return await call_next(request)  # close_admin_web (lebih dalam) membalas 404
    if path.startswith(ADMIN_PREFIXES) and not _admin_ip_allowed(request):
        # 404 (bukan 403) agar keberadaan area admin tak terekspos ke publik.
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    return await call_next(request)


# Header keamanan. CSP ketat: semua skrip/CSS dari 'self' (tidak ada inline/CDN);
# img-src menambah blob: untuk preview cover di form admin.
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' blob: data:; "
        "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
}
if COOKIE_SECURE:  # HSTS hanya bermakna di atas HTTPS
    SECURITY_HEADERS["Strict-Transport-Security"] = "max-age=31536000"


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    for k, v in SECURITY_HEADERS.items():
        response.headers.setdefault(k, v)
    return response


# Halaman privat/utilitas jangan diindeks mesin pencari (tambahan robots.txt,
# karena URL yang di-Disallow tetap bisa muncul di hasil pencarian).
NOINDEX_PREFIXES = ("/admin", "/akun", "/api/")
NOINDEX_PATHS = {"/masuk", "/daftar", "/keluar", antibot.TRAP_PATH}


@app.middleware("http")
async def add_noindex_header(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path.startswith(NOINDEX_PREFIXES) or path in NOINDEX_PATHS:
        response.headers["X-Robots-Tag"] = "noindex"
    return response


# File statis: URL ber-versi (?v=, dari templating.asset) di-cache 1 tahun karena
# isi baru selalu dapat ?v= baru; tanpa versi (mis. cover upload) cukup 1 jam.
STATIC_CACHE_VERSIONED = "public, max-age=31536000, immutable"
STATIC_CACHE_DEFAULT = "public, max-age=3600"


@app.middleware("http")
async def static_cache_headers(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/static/") and response.status_code in (200, 304):
        versioned = "v" in request.query_params
        response.headers.setdefault(
            "Cache-Control", STATIC_CACHE_VERSIONED if versioned else STATIC_CACHE_DEFAULT
        )
    return response


@app.middleware("http")
async def ensure_csrf_cookie(request: Request, call_next):
    # Pastikan cookie CSRF ada agar JS bisa membacanya & mengirim di header.
    response = await call_next(request)
    # API admin murni Bearer tanpa cookie: jangan tanam cookie apa pun di sana.
    if CSRF_COOKIE not in request.cookies and not request.url.path.startswith(ADMIN_API_PREFIX):
        response.set_cookie(
            CSRF_COOKIE, new_csrf_token(),
            max_age=60 * 60 * 8, samesite="strict",
            secure=COOKIE_SECURE, httponly=False,
        )
    return response


app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")

app.include_router(public.router)
app.include_router(admin.router)
app.include_router(admin_api.router)
app.add_exception_handler(admin_api.ApiError, admin_api.api_error_handler)
app.include_router(user.router)
app.include_router(seo.router)


@app.on_event("startup")
def on_startup():
    # Buat tabel jika belum ada (MVP: tanpa Alembic).
    Base.metadata.create_all(bind=engine)


@app.exception_handler(NotAuthenticated)
async def not_authenticated_handler(request: Request, exc: NotAuthenticated):
    # Endpoint API → 401 JSON; halaman biasa → redirect ke login.
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": "Perlu login admin."}, status_code=401)
    return redirect_to_login()


@app.exception_handler(CsrfError)
async def csrf_error_handler(request: Request, exc: CsrfError):
    return JSONResponse({"detail": "Token CSRF tidak valid."}, status_code=403)


@app.exception_handler(NotAuthenticatedUser)
async def not_authenticated_user_handler(request: Request, exc: NotAuthenticatedUser):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": "Perlu login."}, status_code=401)
    return redirect_to_user_login()


# Path tidak dikenal: halaman HTML 404 (noindex). API & file statis tetap JSON
# bawaan; status selain 404 (405, dst.) ditangani handler bawaan FastAPI.
NOT_FOUND_RAW_PREFIXES = ("/api/", "/static/")


@app.exception_handler(StarletteHTTPException)
async def not_found_page_handler(request: Request, exc: StarletteHTTPException):
    if exc.status_code != 404 or request.url.path.startswith(NOT_FOUND_RAW_PREFIXES):
        return await http_exception_handler(request, exc)
    current_user = None
    if "session" in request.scope:
        db = SessionLocal()
        try:
            current_user = get_current_user(request, db)
        except Exception:  # noqa: BLE001 - halaman 404 jangan sampai jadi 500
            current_user = None
        finally:
            db.close()
    return templates.TemplateResponse(
        request, "user/halaman_tidak_ada.html",
        {"current_user": current_user}, status_code=404,
        headers={"X-Robots-Tag": "noindex"},
    )
