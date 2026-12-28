"""Statistik pengunjung: pencatat (app/visitors.py) + field "visitors" di /api/admin/v1/stats."""
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import antibot, models, visitors
from app.main import app
from app.routers import admin_api
from tests.test_admin_api import _setelan, admin, api, bearer, with_peer  # noqa: F401

UA = "Mozilla/5.0 (X11; Linux x86_64) Firefox/130.0"
UA2 = "Mozilla/5.0 (Android 14) Chrome/131.0 Mobile"
API = admin_api.PREFIX


@pytest.fixture(autouse=True)
def _reset_visitors():
    visitors.reset()
    yield
    visitors.reset()


def peer_client(ip="203.0.113.7"):
    return TestClient(with_peer(app, ip))


def daily_row(db, day=None):
    db.expire_all()
    return db.get(models.VisitorDaily, day or visitors.today_jakarta())


def test_halaman_html_dihitung_dan_ip_ua_sama_satu_pengunjung(db):
    with peer_client() as c:
        for _ in range(3):
            assert c.get("/", headers={"User-Agent": UA}).status_code == 200
        c.get("/ketentuan", headers={"User-Agent": UA})
        c.get("/", headers={"User-Agent": UA2})  # UA lain = pengunjung lain
    row = daily_row(db)
    assert (row.visitors, row.views) == (2, 5)


def test_ip_lain_pengunjung_lain(db):
    for ip in ("203.0.113.7", "203.0.113.8"):
        with peer_client(ip) as c:
            c.get("/", headers={"User-Agent": UA})
    assert daily_row(db).visitors == 2


@pytest.mark.parametrize("ua", [
    "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
    "Mozilla/5.0 (compatible; bingbot/2.0; +http://www.bing.com/bingbot.htm)",
    "Mozilla/5.0 (compatible; AhrefsBot/7.0)",
    "python-requests/2.32",
    "curl/8.5.0",
    "",
])
def test_bot_tidak_dihitung(db, ua):
    with peer_client() as c:
        c.get("/", headers={"User-Agent": ua})
    assert daily_row(db) is None


def test_static_api_admin_seo_trap_tidak_dihitung(db):
    with peer_client() as c:
        h = {"User-Agent": UA}
        c.get("/static/css/style.css", headers=h)
        c.get("/api/search?q=abc", headers=h)
        c.get("/robots.txt", headers=h)
        c.get("/sitemap.xml", headers=h)
        c.get("/halaman-yang-tidak-ada", headers=h)  # 404
        c.get(antibot.TRAP_PATH, headers=h)
    assert daily_row(db) is None


def test_request_diblokir_antibot_tidak_dihitung(db):
    antibot.block_ip("203.0.113.7")
    with peer_client() as c:
        r = c.get("/", headers={"User-Agent": UA})
    assert r.status_code in (403, 429)
    assert daily_row(db) is None


def test_tidak_ada_ip_atau_ua_mentah_di_db(db):
    ip = "198.51.100.23"
    with peer_client(ip) as c:
        c.get("/", headers={"User-Agent": UA})
    db.expire_all()
    dump = []
    for model in (models.VisitorDaily, models.VisitorHash, models.VisitorSalt):
        for obj in db.scalars(select(model)):
            dump += [str(getattr(obj, col.key)) for col in model.__table__.columns]
    text = " ".join(dump)
    assert dump and ip not in text and "Firefox" not in text and "Mozilla" not in text
    h = db.scalars(select(models.VisitorHash)).one()
    assert len(h.visitor_hash) == 64


def test_garam_harian_beda_dan_hash_lama_dibersihkan(db):
    t0 = datetime(2026, 12, 1, 3, 0, tzinfo=timezone.utc)
    for i in range(5):
        visitors.record_visit("203.0.113.7", UA, False, now=t0 + timedelta(days=i))
    db.expire_all()
    hashes = db.scalars(select(models.VisitorHash)).all()
    days = sorted(h.day for h in hashes)
    assert days == [date(2026, 12, 3), date(2026, 12, 4), date(2026, 12, 5)]
    assert len({h.visitor_hash for h in hashes}) == 3  # garam beda = tak bisa dilacak lintas hari
    assert [s.day for s in db.scalars(select(models.VisitorSalt))] == [date(2026, 12, 5)]
    assert db.scalars(select(models.VisitorDaily)).all().__len__() == 5  # agregat tetap


def test_tanggal_zona_jakarta(db):
    # 18:30 UTC = 01:30 WIB hari berikutnya
    visitors.record_visit("203.0.113.7", UA, False, now=datetime(2026, 12, 1, 18, 30, tzinfo=timezone.utc))
    assert daily_row(db, date(2026, 12, 2)).visitors == 1


def test_pengunjung_login_dihitung_sekali(db):
    now = datetime(2026, 12, 1, 3, 0, tzinfo=timezone.utc)
    visitors.record_visit("203.0.113.7", UA, False, now=now)
    visitors.record_visit("203.0.113.7", UA, True, now=now)
    visitors.record_visit("203.0.113.7", UA, True, now=now)
    row = daily_row(db, date(2026, 12, 1))
    assert (row.visitors, row.views, row.logged_in) == (1, 3, 1)


def test_gagal_tulis_halaman_tetap_jalan(db, monkeypatch):
    def rusak():
        raise RuntimeError("db mati")
    monkeypatch.setattr(visitors, "SessionLocal", rusak)
    visitors.record_visit("1.2.3.4", UA, False)  # tidak melempar
    with peer_client() as c:
        assert c.get("/", headers={"User-Agent": UA}).status_code == 200

    class Gagal:
        def __init__(self):
            self.real = visitors.SessionLocal()
        def __getattr__(self, n):
            return getattr(self.real, n)
        def execute(self, *a, **k):
            raise RuntimeError("disk penuh")
    monkeypatch.setattr(visitors, "SessionLocal", Gagal)
    with peer_client() as c:
        assert c.get("/", headers={"User-Agent": UA}).status_code == 200
    assert daily_row(db) is None


def test_stats_tanpa_token_401(api):
    assert api.get(f"{API}/stats").status_code == 401


def test_stats_visitors_format(api, admin, db):
    today = visitors.today_jakarta()
    db.add_all([
        models.VisitorDaily(day=today, visitors=4, views=10, logged_in=1),
        models.VisitorDaily(day=today - timedelta(days=3), visitors=2, views=5, logged_in=0),
        models.VisitorDaily(day=today - timedelta(days=10), visitors=7, views=9, logged_in=0),
        models.VisitorDaily(day=today - timedelta(days=40), visitors=100, views=200, logged_in=0),
    ])
    db.commit()
    r = api.get(f"{API}/stats", headers=bearer(api))
    assert r.status_code == 200
    v = r.json()["visitors"]
    assert (v["today"], v["today_views"]) == (4, 10)
    assert (v["last_7d"], v["last_30d"], v["total"], v["total_views"]) == (6, 13, 113, 224)
    daily = v["daily"]
    assert len(daily) == 30
    assert daily[0]["date"] == (today - timedelta(days=29)).isoformat()
    assert daily[-1] == {"date": today.isoformat(), "visitors": 4, "views": 10}
    assert [d["date"] for d in daily] == sorted(d["date"] for d in daily)
    assert daily[-2] == {"date": (today - timedelta(days=1)).isoformat(), "visitors": 0, "views": 0}
