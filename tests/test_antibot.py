"""Anti-crawler: rate limit, kuota tamu per IP, jebakan bot, kontak untuk login saja,
bot mesin pencari terverifikasi (DNS tiruan), dan IP Cloudflare yang tak bisa dipalsukan."""
import logging
import socket

import pytest
from starlette.requests import Request

from app import antibot, auth, models

IP_A, IP_B = "198.51.100.7", "203.0.113.9"
GOOGLE_IP = "66.249.66.1"
GBOT = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"


@pytest.fixture(autouse=True)
def proxy_ip(monkeypatch):
    """Tes memilih IP klien lewat X-Forwarded-For (TRUST_PROXY=1, entri paling kanan)."""
    monkeypatch.setattr(auth, "TRUST_PROXY", True)
    monkeypatch.setattr(auth, "TRUST_CLOUDFLARE", False)


def h(ip, **extra):
    return {"X-Forwarded-For": ip, **extra}


@pytest.fixture()
def journal(db):
    j = models.Journal(nama_jurnal="Jurnal Rahasia Kontak", sinta_score="S2", issn="1234-5678",
                       fee="Rp 500.000", url="https://contoh.ac.id/j",
                       contact_person="Budi Kontak", contact_info="redaksi@contoh.ac.id / 0812-3456-7890")
    db.add(j)
    db.commit()
    return j


# ---------------------------------------------------------------- rate limit

def test_detail_burst_100_gets_429_after_limit(client, journal):
    limit, _ = antibot.RATE_LIMITS["detail"]
    codes = [client.get(f"/journals/{journal.id}", headers=h(IP_A)).status_code for _ in range(100)]
    assert codes[:limit] == [200] * limit
    assert set(codes[limit:]) == {429}
    r = client.get(f"/journals/{journal.id}", headers=h(IP_A))
    assert r.status_code == 429 and 1 <= int(r.headers["Retry-After"]) <= 61
    assert "Coba lagi dalam" in r.text and r.headers["Content-Security-Policy"]  # template UI + header keamanan
    assert client.get(f"/journals/{journal.id}", headers=h(IP_B)).status_code == 200  # IP lain aman


def test_api_search_limit_returns_fragment(client, journal):
    limit, _ = antibot.RATE_LIMITS["api_search"]
    for _ in range(limit):
        assert client.get("/api/search", headers=h(IP_A)).status_code == 200
    r = client.get("/api/search", headers=h(IP_A))
    assert r.status_code == 429 and "Retry-After" in r.headers
    assert r.text.startswith('<p class="rate-limit">')


def test_bucket_and_window():
    assert antibot.bucket_for("/journals/12") == "detail"
    assert antibot.bucket_for("/api/search") == "api_search"
    assert antibot.bucket_for("/") == antibot.bucket_for("/cari") == "page"
    for p in ("/static/css/a.css", "/admin/login", "/robots.txt", "/api/journals", antibot.TRAP_PATH):
        assert antibot.bucket_for(p) is None
    limit, window = antibot.RATE_LIMITS["page"]
    assert limit > antibot.RATE_LIMITS["detail"][0]  # halaman umum paling longgar
    for i in range(limit):
        assert antibot.check_rate(IP_A, "page", now=1000 + i * 0.01) == 0
    assert antibot.check_rate(IP_A, "page", now=1002) > 0
    assert antibot.check_rate(IP_A, "page", now=1000 + window + 1) == 0  # jendela bergeser


def test_static_and_robots_not_limited(client):
    for _ in range(150):
        assert client.get("/robots.txt", headers=h(IP_A)).status_code == 200


# ------------------------------------------------------------------ jebakan

def test_trap_blocks_ip_24h(client, journal):
    r = client.get(antibot.TRAP_PATH, headers=h(IP_A))
    assert r.status_code == 200 and "noindex" in r.headers["X-Robots-Tag"]
    blocked = client.get(f"/journals/{journal.id}", headers=h(IP_A))
    assert blocked.status_code == 403
    assert 23 * 3600 < int(blocked.headers["Retry-After"]) <= 24 * 3600 + 1
    assert client.get("/", headers=h(IP_A)).status_code == 403
    assert client.get("/robots.txt", headers=h(IP_A)).status_code == 200
    assert client.get(f"/journals/{journal.id}", headers=h(IP_B)).status_code == 200
    import time
    assert antibot.blocked_for(IP_A, now=time.time() + 24 * 3600 + 5) == 0  # lepas setelah 24 jam


def test_trap_in_robots_not_in_sitemap(client):
    assert f"Disallow: {antibot.TRAP_PATH}" in client.get("/robots.txt").text
    assert antibot.TRAP_PATH not in client.get("/sitemap-pages.xml").text


# ---------------------------------------------------------- bot terverifikasi

@pytest.fixture()
def fake_dns(monkeypatch):
    calls = []
    ptr = {GOOGLE_IP: "crawl-66-249-66-1.googlebot.com", IP_A: "crawl-x.googlebot.com.evil.net",
           IP_B: "crawl-fake.googlebot.com"}
    fwd = {"crawl-66-249-66-1.googlebot.com": GOOGLE_IP, "crawl-fake.googlebot.com": "66.249.99.99"}

    def gethostbyaddr(ip):
        calls.append(ip)
        if ip not in ptr:
            raise socket.herror("no ptr")
        return ptr[ip], [], [ip]

    def getaddrinfo(host, port):
        if host not in fwd:
            raise socket.gaierror("nx")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (fwd[host], 0))]

    monkeypatch.setattr(antibot.socket, "gethostbyaddr", gethostbyaddr)
    monkeypatch.setattr(antibot.socket, "getaddrinfo", getaddrinfo)
    return calls


def test_verified_googlebot_not_limited_nor_trapped(client, journal, fake_dns):
    hdr = h(GOOGLE_IP, **{"User-Agent": GBOT})
    assert client.get(antibot.TRAP_PATH, headers=hdr).status_code == 200
    codes = {client.get(f"/journals/{journal.id}", headers=hdr).status_code for _ in range(100)}
    assert codes == {200}
    assert fake_dns.count(GOOGLE_IP) == 1  # hasil DNS di-cache


@pytest.mark.parametrize("ip", [IP_A, IP_B, "192.0.2.55"])  # PTR palsu / forward beda / tanpa PTR
def test_fake_googlebot_is_limited(client, journal, fake_dns, ip):
    hdr = h(ip, **{"User-Agent": GBOT})
    codes = [client.get(f"/journals/{journal.id}", headers=hdr).status_code for _ in range(70)]
    assert codes[-1] == 429


def test_normal_ua_skips_dns(client, journal, fake_dns):
    client.get(f"/journals/{journal.id}", headers=h(GOOGLE_IP))
    assert fake_dns == []  # DNS hanya dicek kalau UA mengaku bot


# ------------------------------------------------------------ kuota tamu IP

def test_guest_quota_per_ip_survives_cookie_reset(client, journal, monkeypatch):
    monkeypatch.setattr("app.routers.public.FREE_SEARCHES", 1)
    allowed = 1 * antibot.GUEST_IP_MULTIPLIER
    for i in range(allowed):
        client.cookies.clear()  # hapus cookie = kuota cookie baru
        r = client.get("/api/search", params={"q": f"kata{i}"}, headers=h(IP_A))
        assert "js-wall" not in r.text, i
    client.cookies.clear()
    assert "js-wall" in client.get("/api/search", params={"q": "baru"}, headers=h(IP_A)).text
    # pencarian lama boleh diulang (tidak menambah hitungan), IP lain tetap punya jatah
    client.cookies.clear()
    assert "js-wall" not in client.get("/api/search", params={"q": "kata0"}, headers=h(IP_A)).text
    client.cookies.clear()
    assert "js-wall" not in client.get("/api/search", params={"q": "baru"}, headers=h(IP_B)).text


def test_guest_ip_page_quota_unit():
    fs, fp, mult = 3, 3, antibot.GUEST_IP_MULTIPLIER
    for i in range(fs * mult):
        for p in range(1, fp + 1):
            assert antibot.guest_ip_allows(IP_A, f"q={i}", p, fs, fp, now=100)
    assert not antibot.guest_ip_allows(IP_A, "q=new", 1, fs, fp, now=100)
    assert antibot.guest_ip_allows(IP_A, "q=0", 2, fs, fp, now=100)  # halaman yang sama boleh diulang
    assert antibot.guest_ip_allows(IP_A, "q=new", 1, fs, fp, now=100 + antibot.GUEST_IP_WINDOW + 1)


def test_logged_in_not_subject_to_ip_quota(client, db, journal, monkeypatch):
    user = models.User(nama_lengkap="U", email="u@x.id", password_hash="x")
    db.add(user)
    db.commit()
    monkeypatch.setattr("app.routers.public.FREE_SEARCHES", 1)
    monkeypatch.setattr(auth, "get_current_user", lambda request, db: user)
    for i in range(10):
        assert "js-wall" not in client.get("/api/search", params={"q": f"k{i}"}, headers=h(IP_A)).text


# ------------------------------------------------------------------- kontak

def test_contact_hidden_for_guest(client, journal):
    r = client.get(f"/journals/{journal.id}", headers=h(IP_A))
    assert r.status_code == 200
    for secret in ("Budi Kontak", "redaksi@contoh.ac.id", "0812-3456-7890", "3456"):
        assert secret not in r.text
    for public in ("Jurnal Rahasia Kontak", "1234-5678", "Rp 500.000", "https://contoh.ac.id/j"):
        assert public in r.text


def test_contact_shown_for_logged_in(client, db, journal, monkeypatch):
    user = models.User(nama_lengkap="U", email="u@x.id", password_hash="x")
    db.add(user)
    db.commit()
    monkeypatch.setattr(auth, "get_current_user", lambda request, db: user)
    r = client.get(f"/journals/{journal.id}", headers=h(IP_A))
    assert "Budi Kontak" in r.text and "redaksi@contoh.ac.id" in r.text
    db.refresh(journal)
    assert journal.contact_person == "Budi Kontak"  # objek ORM tidak pernah diubah


def test_ketentuan_page_and_sitemap(client):
    r = client.get("/ketentuan")
    assert r.status_code == 200 and "<html" in r.text.lower()
    assert "/ketentuan" in client.get("/sitemap-pages.xml").text


# ------------------------------------------------------------------- log

def test_events_logged_per_hour(caplog):
    caplog.set_level(logging.WARNING, logger="rahwana.antibot")
    t0 = 1_800_000_000 - 1_800_000_000 % 3600
    for i in range(12):
        antibot.record_event(IP_A, "429", now=t0 + i)
    msgs = [r.getMessage() for r in caplog.records]
    assert sum("antibot 429" in m for m in msgs) == 2  # pertama + ke-10
    antibot.record_event(IP_B, "jebakan", now=t0 + 3600)
    assert any("ringkasan" in m and IP_A in m and "jumlah=12" in m for m in
               (r.getMessage() for r in caplog.records))


# --------------------------------------------------------------- Cloudflare

def _req(peer, headers=None):
    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    return Request({"type": "http", "method": "GET", "path": "/", "headers": raw, "client": (peer, 1234)})


def test_cf_header_ignored_unless_enabled(monkeypatch):
    monkeypatch.setattr(auth, "TRUST_PROXY", False)
    assert auth.client_ip(_req("173.245.48.5", {"CF-Connecting-IP": "1.2.3.4"})) == "173.245.48.5"


def test_cf_header_trusted_only_from_cloudflare_peer(monkeypatch):
    monkeypatch.setattr(auth, "TRUST_PROXY", False)
    monkeypatch.setattr(auth, "TRUST_CLOUDFLARE", True)
    assert auth.client_ip(_req("173.245.48.5", {"CF-Connecting-IP": "1.2.3.4"})) == "1.2.3.4"
    assert auth.client_ip(_req("2606:4700::1", {"CF-Connecting-IP": "2001:db8::5"})) == "2001:db8::5"
    # peer bukan Cloudflare: header palsu diabaikan
    assert auth.client_ip(_req("198.51.100.7", {"CF-Connecting-IP": "127.0.0.1"})) == "198.51.100.7"
    # nilai header bukan IP: pakai peer
    assert auth.client_ip(_req("173.245.48.5", {"CF-Connecting-IP": "x, 1.2.3.4"})) == "173.245.48.5"


def test_cf_behind_local_proxy(monkeypatch):
    monkeypatch.setattr(auth, "TRUST_CLOUDFLARE", True)  # TRUST_PROXY=1 dari fixture
    req = _req("127.0.0.1", {"X-Forwarded-For": "6.6.6.6, 162.158.1.2", "CF-Connecting-IP": "1.2.3.4"})
    assert auth.client_ip(req) == "1.2.3.4"
    spoof = _req("127.0.0.1", {"X-Forwarded-For": "162.158.1.2, 198.51.100.7", "CF-Connecting-IP": "1.2.3.4"})
    assert auth.client_ip(spoof) == "198.51.100.7"  # hop terakhir bukan Cloudflare


def test_cf_spoof_cannot_reach_admin_or_dodge_rate_limit(client, journal, monkeypatch):
    monkeypatch.setattr(auth, "TRUST_CLOUDFLARE", True)
    r = client.get("/admin/login", headers=h(IP_A, **{"CF-Connecting-IP": "127.0.0.1"}))
    assert r.status_code == 404  # allowlist admin tidak tertipu
    codes = [client.get(f"/journals/{journal.id}",
                        headers=h(IP_A, **{"CF-Connecting-IP": f"10.0.0.{i}"})).status_code for i in range(70)]
    assert codes[-1] == 429  # ganti-ganti header tidak mereset batas
    ok = client.get("/admin/login", headers=h("173.245.48.5", **{"CF-Connecting-IP": "127.0.0.1"}))
    assert ok.status_code != 404  # lewat Cloudflare asli: IP klien asli dipakai


def test_tamu_lihat_kotak_kontak_terkunci_tanpa_data(client, journal):
    r = client.get(f"/journals/{journal.id}")
    assert r.status_code == 200
    assert "Masuk untuk melihat" in r.text
    assert "Budi Kontak" not in r.text and "redaksi@contoh.ac.id" not in r.text
