"""Tes cache busting asset() + Cache-Control /static + urut nama abaikan kurung."""
import os
import re

from app import crud, models
from app.templating import STATIC_DIR, asset, templates


def test_asset_menambah_versi():
    url = asset("/static/css/style.css")
    assert re.fullmatch(r"/static/css/style\.css\?v=[0-9a-f]{8}", url)
    assert asset("/static/css/style.css") == url  # stabil selama file tidak berubah


def test_asset_berubah_saat_file_berubah(tmp_path):
    f = STATIC_DIR / "_test_asset.tmp"
    try:
        f.write_text("a")
        os.utime(f, (1_700_000_000, 1_700_000_000))
        v1 = asset("/static/_test_asset.tmp")
        f.write_text("ab")
        os.utime(f, (1_700_000_100, 1_700_000_100))
        assert asset("/static/_test_asset.tmp") != v1
    finally:
        f.unlink(missing_ok=True)


def test_asset_aman_untuk_path_aneh():
    assert asset("/static/tidak-ada.css") == "/static/tidak-ada.css"
    assert asset("/static/../main.py") == "/static/../main.py"  # di luar static: tanpa versi
    assert asset("/bukan-static.css") == "/bukan-static.css"


def test_asset_global_jinja():
    out = templates.env.from_string("{{ asset('/static/css/style.css') }}").render()
    assert out.startswith("/static/css/style.css?v=")


def test_cache_control_static(client):
    r = client.get(asset("/static/css/style.css"))
    assert r.status_code == 200
    assert r.headers["cache-control"] == "public, max-age=31536000, immutable"
    r = client.get("/static/css/style.css")
    assert r.headers["cache-control"] == "public, max-age=3600"
    r = client.get("/static/tidak-ada.css")
    assert r.status_code == 404 and "max-age=31536000" not in r.headers.get("cache-control", "")
    r = client.get("/")
    assert "immutable" not in r.headers.get("cache-control", "")


def test_sort_nama_abaikan_kurung_depan(db):
    for n in ("(ETTLI) English Teaching", "Zebra", "Delta", "(ABC) Alpha", "Fokus", "'Arabiyya"):
        db.add(models.Journal(nama_jurnal=n))
    db.commit()
    rows, _ = crud.search_journals(db, sort="nama", limit=50)
    assert [j.nama_jurnal for j in rows] == [
        "(ABC) Alpha", "'Arabiyya", "Delta", "(ETTLI) English Teaching", "Fokus", "Zebra",
    ]
    rows, _ = crud.search_journals(db, sort="-nama", limit=50)
    assert rows[0].nama_jurnal == "Zebra" and rows[-1].nama_jurnal == "(ABC) Alpha"
