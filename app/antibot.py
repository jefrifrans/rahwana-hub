"""Perlindungan anti-crawler ringan: rate limit per IP, kuota tamu per IP, jebakan bot.

PENTING (batas per proses): semua penyimpanan di sini in-memory, sama seperti
throttle login di auth.py. Di Passenger/cPanel dengan beberapa proses, tiap proses
punya hitungan sendiri, jadi batas efektif bisa sampai N proses x angka di bawah,
dan restart menghapus semuanya. Ini lapisan cadangan; lapisan utama nantinya
Cloudflare (rate limiting rules / bot fight mode).

Bot mesin pencari asli (Googlebot, Bingbot) dikecualikan setelah verifikasi
reverse DNS + forward DNS (hasil di-cache), bukan hanya dari User-Agent.
"""
from __future__ import annotations

import asyncio
import logging
import re
import socket
import time
from collections import defaultdict, deque

log = logging.getLogger("rahwana.antibot")

# ---------- Angka batas (ubah di sini) ----------
# (maks request, jendela detik) per IP per kelompok route.
RATE_LIMITS = {
    "detail": (60, 60),      # /journals/{id}: manusia jarang > 1 halaman/detik terus-menerus
    "api_search": (30, 60),  # /api/search: tiap ketik/scroll 1 request, 30/menit sudah longgar
    "page": (120, 60),       # /, /cari, halaman publik lain: longgar
}
TRAP_PATH = "/arsip-lengkap"   # dilarang di robots.txt, noindex, tidak di sitemap
TRAP_BLOCK_SECONDS = 24 * 3600
# Kuota tamu per IP = kuota cookie x pengali. 5x karena satu IP bisa dipakai
# bersama (kampus, kantor, NAT operator seluler): kira-kira 5 orang menghabiskan
# jatahnya masing-masing sebelum IP itu kena dinding daftar/masuk.
GUEST_IP_MULTIPLIER = 5
GUEST_IP_WINDOW = 8 * 3600     # sama dengan umur cookie session
# Bot yang diakui setelah verifikasi DNS: pola User-Agent -> akhiran hostname sah.
SEARCH_BOTS = {
    re.compile(r"googlebot|google-inspectiontool|googleother|adsbot-google|mediapartners-google", re.I):
        (".googlebot.com", ".google.com", ".googleusercontent.com"),
    re.compile(r"bingbot|msnbot|adidxbot|bingpreview", re.I): (".search.msn.com",),
}
DNS_TIMEOUT = 2.0
DNS_CACHE_OK = 24 * 3600
DNS_CACHE_FAIL = 3600
MAX_TRACKED = 50_000           # pengaman memori: kunci IP yang dilacak per tabel

# /api/admin/: tanpa kuota tamu/rate limit halaman; login dibatasi lockout di auth.py.
SKIP_PREFIXES = ("/static/", "/admin", "/api/journals", "/api/users", "/api/admin/")
SKIP_PATHS = {"/robots.txt", "/favicon.ico"}
_DETAIL_RE = re.compile(r"^/journals/\d+/?$")

# ---------- penyimpanan per proses ----------
_hits: dict[tuple[str, str], deque] = defaultdict(deque)
_blocked: dict[str, float] = {}
_guest: dict[str, dict] = {}
_dns_cache: dict[str, tuple[bool, float]] = {}
_events: dict[tuple[str, str, str], int] = defaultdict(int)  # (jam, ip, jenis) -> jumlah
_state = {"calls": 0, "hour": ""}


def reset() -> None:
    """Kosongkan semua state (dipakai tes)."""
    for d in (_hits, _blocked, _guest, _dns_cache, _events):
        d.clear()
    _state.update(calls=0, hour="")


def bucket_for(path: str) -> str | None:
    if path in SKIP_PATHS or path.startswith(SKIP_PREFIXES) or path == TRAP_PATH:
        return None
    if _DETAIL_RE.match(path):
        return "detail"
    if path == "/api/search":
        return "api_search"
    if path.startswith("/api/"):
        return None
    return "page"


# ---------- log ringan ----------

def _hour(now: float) -> str:
    return time.strftime("%Y-%m-%dT%H", time.localtime(now))


def record_event(ip: str, kind: str, now: float | None = None) -> None:
    """Hitung kejadian 429/jebakan per IP per jam. Log saat pertama, saat 10/100/1000...,
    dan ringkasan jam sebelumnya ketika jam berganti. Hanya IP + jumlah, tanpa data lain."""
    now = now or time.time()
    hour = _hour(now)
    if _state["hour"] and _state["hour"] != hour:
        for (h, i, k), n in sorted(_events.items()):
            if h == _state["hour"]:
                log.warning("antibot ringkasan jam=%s jenis=%s ip=%s jumlah=%d", h, k, i, n)
        for key in [k for k in _events if k[0] != hour]:
            del _events[key]
    _state["hour"] = hour
    _events[(hour, ip, kind)] += 1
    n = _events[(hour, ip, kind)]
    if n == 1 or (n >= 10 and str(n).rstrip("0") == "1"):
        log.warning("antibot %s ip=%s jam=%s jumlah=%d", kind, ip, hour, n)


# ---------- rate limit ----------

def _sweep(now: float) -> None:
    _state["calls"] += 1
    if _state["calls"] % 1000:
        return
    longest = max(w for _, w in RATE_LIMITS.values())
    for key in [k for k, q in _hits.items() if not q or now - q[-1] > longest]:
        del _hits[key]
    for ip in [i for i, t in _blocked.items() if t <= now]:
        del _blocked[ip]
    for ip in [i for i, g in _guest.items() if now - g["last"] > GUEST_IP_WINDOW]:
        del _guest[ip]
    for ip in [i for i, (_, exp) in _dns_cache.items() if exp <= now]:
        del _dns_cache[ip]
    for table in (_hits, _guest, _dns_cache):  # pengaman terakhir saat dibanjiri banyak IP
        if len(table) > MAX_TRACKED:
            table.clear()


def check_rate(ip: str, bucket: str, now: float | None = None) -> int:
    """Catat 1 hit; kembalikan detik Retry-After kalau melewati batas, selain itu 0."""
    now = now or time.time()
    _sweep(now)
    limit, window = RATE_LIMITS[bucket]
    q = _hits[(bucket, ip)]
    while q and now - q[0] >= window:
        q.popleft()
    if len(q) >= limit:
        return max(1, int(window - (now - q[0])) + 1)
    q.append(now)
    return 0


# ---------- jebakan ----------

def block_ip(ip: str, seconds: int = TRAP_BLOCK_SECONDS, now: float | None = None) -> None:
    _blocked[ip] = (now or time.time()) + seconds


def blocked_for(ip: str, now: float | None = None) -> int:
    until = _blocked.get(ip)
    if not until:
        return 0
    left = until - (now or time.time())
    if left <= 0:
        _blocked.pop(ip, None)
        return 0
    return int(left) + 1


# ---------- kuota tamu per IP ----------

def guest_ip_allows(ip: str, key: str, page: int, free_searches: int, free_pages: int,
                    now: float | None = None) -> bool:
    """Kuota tamu per IP (jendela GUEST_IP_WINDOW), selain kuota di cookie.

    Dihitung: pencarian berbeda (key filter, maks free_searches x pengali) dan halaman
    hasil berbeda (key, page) (maks free_searches x free_pages x pengali). Request
    ulang key/halaman yang sama (refresh, ganti urutan) tidak menambah hitungan.
    Mencatat pemakaian bila diizinkan."""
    now = now or time.time()
    g = _guest.setdefault(ip, {"keys": {}, "pages": {}, "last": now})
    for name in ("keys", "pages"):
        g[name] = {k: t for k, t in g[name].items() if now - t < GUEST_IP_WINDOW}
    g["last"] = now
    max_keys = free_searches * GUEST_IP_MULTIPLIER
    max_pages = free_searches * free_pages * GUEST_IP_MULTIPLIER
    new_key = bool(key) and key not in g["keys"]
    new_page = (key, page) not in g["pages"]
    if (new_key and len(g["keys"]) >= max_keys) or (new_page and len(g["pages"]) >= max_pages):
        return False
    if new_key:
        g["keys"][key] = now
    if new_page:
        g["pages"][(key, page)] = now
    return True


# ---------- verifikasi bot mesin pencari ----------

def claimed_bot(user_agent: str) -> tuple[str, ...] | None:
    for rx, suffixes in SEARCH_BOTS.items():
        if rx.search(user_agent or ""):
            return suffixes
    return None


def _verify_dns(ip: str, suffixes: tuple[str, ...]) -> bool:
    """Reverse DNS harus berakhiran domain resmi, lalu forward DNS hostname itu harus
    kembali ke IP yang sama (mencegah PTR palsu)."""
    try:
        host = socket.gethostbyaddr(ip)[0].lower().rstrip(".")
    except (OSError, UnicodeError):
        return False
    if not host.endswith(suffixes):
        return False
    try:
        addrs = {ai[4][0] for ai in socket.getaddrinfo(host, None)}
    except (OSError, UnicodeError):
        return False
    return ip in addrs


async def is_verified_bot(ip: str, user_agent: str, now: float | None = None) -> bool:
    suffixes = claimed_bot(user_agent)
    if not suffixes or not ip:
        return False
    now = now or time.time()
    hit = _dns_cache.get(ip)
    if hit and hit[1] > now:
        return hit[0]
    try:
        ok = await asyncio.wait_for(asyncio.to_thread(_verify_dns, ip, suffixes), DNS_TIMEOUT)
    except (asyncio.TimeoutError, Exception):  # noqa: BLE001 - DNS gagal = tidak terverifikasi
        ok = False
    _dns_cache[ip] = (ok, now + (DNS_CACHE_OK if ok else DNS_CACHE_FAIL))
    return ok
