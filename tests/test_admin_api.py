"""Admin web ditutup (ADMIN_WEB_ENABLED=0), API admin Bearer /api/admin/v1, gerbang mTLS."""
import ipaddress
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import auth, main, models
from app.main import app
from app.routers import admin_api

API = admin_api.PREFIX
PW = "rahasia-panjang-123"


def with_peer(asgi, host):
    """TestClient selalu memakai peer 'testclient'; bungkus untuk memilih IP peer TCP."""
    async def wrapped(scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            scope = dict(scope, client=(host, 40000))
        await asgi(scope, receive, send)
    return wrapped


@pytest.fixture(autouse=True)
def _setelan(monkeypatch):
    monkeypatch.setattr(main, "ADMIN_WEB_ENABLED", False)
    monkeypatch.setattr(main, "ADMIN_REQUIRE_MTLS", False)
    monkeypatch.setattr(main, "ADMIN_API_HOST", "")
    monkeypatch.setattr(main, "ADMIN_ALLOWED", [ipaddress.ip_network("127.0.0.1/32")])
    monkeypatch.setattr(auth, "TRUST_PROXY", False)
    monkeypatch.setattr(auth, "TRUST_CLOUDFLARE", False)
    auth._login_attempts.clear()
    yield
    auth._login_attempts.clear()


@pytest.fixture()
def api(db):
    """Klien dari 127.0.0.1 (seperti Nginx di mesin yang sama)."""
    with TestClient(with_peer(app, "127.0.0.1")) as c:
        yield c


@pytest.fixture()
def admin(db):
    a = models.Admin(username="admin", password_hash=auth.hash_password(PW))
    db.add(a)
    db.commit()
    return a


def login(c, password=PW):
    return c.post(f"{API}/login", json={"username": "admin", "password": password})


def bearer(c):
    r = login(c)
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


# ---------------------------------------------------------------- admin web tertutup

@pytest.mark.parametrize("method,path", [
    ("get", "/admin"), ("get", "/admin/login"), ("post", "/admin/login"),
    ("get", "/admin/journals"), ("get", "/admin/users"),
    ("post", "/api/journals"), ("put", "/api/journals/1"), ("patch", "/api/journals/1"),
    ("delete", "/api/journals/1"), ("delete", "/api/users/1"), ("get", "/api/journals"),
])
def test_admin_web_tertutup_404_seperti_path_tak_ada(api, admin, method, path):
    r = getattr(api, method)(path)
    assert r.status_code == 404, path
    if path.startswith("/api/"):
        tak_ada = api.get("/api/tidak-ada-sama-sekali")
        assert r.json() == tak_ada.json() == {"detail": "Not Found"}
    else:
        other = "/halaman-tidak-ada-sama-sekali"
        tak_ada = getattr(api, method)(other)
        assert tak_ada.status_code == 404
        # halaman 404 yang sama persis; hanya URL kanonik memuat path yang diminta
        assert r.text.replace(path, "@") == tak_ada.text.replace(other, "@")


def test_admin_web_bisa_dinyalakan_untuk_dev(api, admin, monkeypatch):
    monkeypatch.setattr(main, "ADMIN_WEB_ENABLED", True)
    assert api.get("/admin/login").status_code == 200


def test_robots_dan_sitemap_tanpa_admin(api):
    assert "admin" not in api.get("/robots.txt").text
    assert "admin" not in api.get("/sitemap-pages.xml").text


# ---------------------------------------------------------------- login & token

def test_login_benar_salah_dan_bearer_wajib(api, admin, db):
    assert login(api, "salah").status_code == 401
    r = login(api)
    assert r.status_code == 200
    body = r.json()
    assert body["token_type"] == "Bearer" and body["expires_at"].endswith("Z")
    assert "set-cookie" not in r.headers  # API tanpa cookie
    row = db.query(models.AdminToken).one()
    assert row.token_hash == admin_api.hash_token(body["token"])
    assert body["token"] not in row.token_hash  # token mentah tidak disimpan
    assert row.expires_at - row.created_at == timedelta(hours=8)

    assert api.get(f"{API}/stats").status_code == 401
    assert api.get(f"{API}/stats", headers={"Authorization": "Basic abc"}).status_code == 401
    assert api.get(f"{API}/stats", headers={"Authorization": "Bearer palsu"}).status_code == 401
    ok = api.get(f"{API}/stats", headers={"Authorization": f"Bearer {body['token']}"})
    assert ok.status_code == 200 and ok.json()["total_journals"] == 0


def test_login_lockout(api, admin):
    for _ in range(auth.LOGIN_MAX_ATTEMPTS):
        assert login(api, "salah").status_code == 401
    r = login(api)  # password benar pun ditolak selama terkunci
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0


def test_token_kedaluwarsa_dan_dicabut(api, admin, db):
    h = bearer(api)
    assert api.get(f"{API}/me", headers=h).json()["username"] == "admin"
    assert api.post(f"{API}/logout", headers=h).json() == {"ok": True}
    assert api.get(f"{API}/me", headers=h).status_code == 401  # dicabut

    h2 = bearer(api)
    row = db.query(models.AdminToken).filter(models.AdminToken.revoked_at.is_(None)).one()
    row.expires_at = admin_api.utcnow() - timedelta(seconds=1)
    db.commit()
    assert api.get(f"{API}/me", headers=h2).status_code == 401  # kedaluwarsa


def test_cookie_sesi_admin_ditolak(api, admin, monkeypatch):
    h = bearer(api)
    monkeypatch.setattr(main, "ADMIN_WEB_ENABLED", True)
    api.post("/admin/login", data={"username": "admin", "password": PW})  # cookie sesi admin
    assert api.get(f"{API}/stats", headers=h).status_code == 400


def test_api_admin_tetap_kena_allowlist_ip(db, admin):
    with TestClient(with_peer(app, "203.0.113.9")) as c:
        assert login(c).status_code == 404


def test_api_admin_tanpa_kuota_tamu(api, admin):
    h = bearer(api)
    for _ in range(150):  # melebihi batas halaman publik 120/menit
        assert api.get(f"{API}/stats", headers=h).status_code == 200


# ---------------------------------------------------------------- mTLS

def test_mtls_header_palsu_dari_luar_ditolak(db, admin, monkeypatch):
    monkeypatch.setattr(main, "ADMIN_REQUIRE_MTLS", True)
    monkeypatch.setattr(main, "ADMIN_ALLOWED", [ipaddress.ip_network("0.0.0.0/0")])
    palsu = {"X-Client-Verify": "SUCCESS"}
    with TestClient(with_peer(app, "203.0.113.9")) as luar:
        r = luar.post(f"{API}/login", json={"username": "admin", "password": PW}, headers=palsu)
        assert r.status_code == 404 and r.json() == {"detail": "Not Found"}
    with TestClient(with_peer(app, "127.0.0.1")) as nginx:
        assert login(nginx).status_code == 404  # tanpa header verifikasi
        gagal = {"X-Client-Verify": "FAILED:certificate has expired"}
        r = nginx.post(f"{API}/login", json={"username": "admin", "password": PW}, headers=gagal)
        assert r.status_code == 404
        r = nginx.post(f"{API}/login", json={"username": "admin", "password": PW}, headers=palsu)
        assert r.status_code == 200


def test_mtls_host_opsional(api, admin, monkeypatch):
    monkeypatch.setattr(main, "ADMIN_API_HOST", "admin.rahwanahub.com")
    assert login(api).status_code == 404
    r = api.post(f"{API}/login", json={"username": "admin", "password": PW},
                 headers={"Host": "admin.rahwanahub.com"})
    assert r.status_code == 200


# ---------------------------------------------------------------- CRUD jurnal & user

def test_crud_jurnal(api, admin, db):
    h = bearer(api)
    r = api.post(f"{API}/journals", headers=h, json={
        "nama_jurnal": "  Jurnal Uji Sinkron  ", "sinta_score": "S2", "penerbit": "",
        "url": "https://contoh.ac.id/j",
    })
    assert r.status_code == 201, r.text
    j = r.json()
    assert j["nama_jurnal"] == "Jurnal Uji Sinkron" and j["penerbit"] is None
    jid = j["id"]

    # validasi sama dengan admin web
    for bad in ({"nama_jurnal": ""}, {"nama_jurnal": "x", "url": "javascript:alert(1)"},
                {"nama_jurnal": "x", "sinta_score": "S9"}):
        assert api.post(f"{API}/journals", headers=h, json=bad).status_code == 400
    assert api.post(f"{API}/journals", headers=h, json={"nama_jurnal": "x", "aneh": 1}).status_code == 422

    # cari (FTS sinkron lewat trigger) + filter + per_page maks 100
    lst = api.get(f"{API}/journals", headers=h, params={"q": "Sinkron", "sinta": "S2"}).json()
    assert lst["total"] == 1 and lst["items"][0]["id"] == jid
    assert api.get(f"{API}/journals", headers=h, params={"per_page": 101}).status_code == 422

    # PATCH sebagian: field lain tetap
    r = api.patch(f"{API}/journals/{jid}", headers=h, json={"nama_jurnal": "Jurnal Ganti Nama"})
    assert r.status_code == 200 and r.json()["sinta_score"] == "S2"
    assert api.patch(f"{API}/journals/{jid}", headers=h, json={"nama_jurnal": None}).status_code == 400
    assert api.get(f"{API}/journals", headers=h, params={"q": "Sinkron"}).json()["total"] == 0
    assert api.get(f"{API}/journals", headers=h, params={"q": "Ganti"}).json()["total"] == 1

    # alias: id lama yang digabung -> 404 + moved_to
    db.add(models.JournalAlias(old_id=jid + 100, new_id=jid))
    db.commit()
    r = api.get(f"{API}/journals/{jid + 100}", headers=h)
    assert r.status_code == 404 and r.json()["moved_to"] == jid

    # DELETE: jurnal, alias ke sana, FTS ikut bersih
    assert api.delete(f"{API}/journals/{jid}", headers=h).json() == {"ok": True}
    assert api.get(f"{API}/journals/{jid}", headers=h).status_code == 404
    assert db.query(models.JournalAlias).count() == 0
    assert api.get(f"{API}/journals", headers=h, params={"q": "Ganti"}).json()["total"] == 0


def test_jurnal_baru_menghapus_alias_dengan_id_sama(api, admin, db):
    h = bearer(api)
    keep = models.Journal(nama_jurnal="Simpan")
    db.add(keep)
    db.commit()
    db.add(models.JournalAlias(old_id=keep.id + 1, new_id=keep.id))
    db.commit()
    jid = api.post(f"{API}/journals", headers=h, json={"nama_jurnal": "Baru"}).json()["id"]
    assert jid == keep.id + 1  # SQLite memakai id berikutnya
    assert api.get(f"/journals/{jid}", follow_redirects=False).status_code == 200


def test_cover_lewat_upload_py(api, admin):
    h = bearer(api)
    jid = api.post(f"{API}/journals", headers=h, json={"nama_jurnal": "Cover"}).json()["id"]
    bad = api.put(f"{API}/journals/{jid}/cover", headers=h,
                  files={"cover": ("x.txt", b"hai", "text/plain")})
    assert bad.status_code == 400
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 32
    r = api.put(f"{API}/journals/{jid}/cover", headers=h,
                files={"cover": ("c.png", png, "image/png")})
    assert r.status_code == 200 and r.json()["cover_url"].endswith(".png")
    r = api.delete(f"{API}/journals/{jid}/cover", headers=h)
    assert r.json()["cover_image"] is None


def test_users_list_dan_hapus(api, admin, db):
    h = bearer(api)
    u = models.User(nama_lengkap="Budi", email="budi@contoh.test", password_hash="x")
    j = models.Journal(nama_jurnal="J")
    db.add_all([u, j])
    db.commit()
    db.add(models.Bookmark(user_id=u.id, journal_id=j.id))
    db.commit()
    lst = api.get(f"{API}/users", headers=h).json()
    assert lst["total"] == 1 and lst["items"][0]["bookmarks"] == 1
    assert api.delete(f"{API}/users/{u.id}", headers=h).json() == {"ok": True}
    assert api.delete(f"{API}/users/{u.id}", headers=h).status_code == 404
    assert db.query(models.Bookmark).count() == 0
