"""Tes urutan hasil /api/search (parameter `sort`) dan kuota tamu."""
import re

from app import crud


def names(rows):
    return [j.nama_jurnal for j in rows]


def api_names(client, db, **params):
    """Ambil urutan nama dari context template _results.html."""
    r = client.get("/api/search", params=params)
    assert r.status_code == 200
    return [j.nama_jurnal for j in r.context["journals"]], r


# ---------- crud.search_journals ----------

def test_sort_nama_naik_dan_turun_tanpa_peduli_huruf_besar(db, journals):
    rows, _ = crud.search_journals(db, sort="nama", limit=50)
    assert names(rows) == ["Alpha", "Bravo", "charlie", "delta", "echo", "Foxtrot", "golf"]
    rows, _ = crud.search_journals(db, sort="-nama", limit=50)
    assert names(rows) == ["golf", "Foxtrot", "echo", "delta", "charlie", "Bravo", "Alpha"]


def test_sort_sinta_null_selalu_di_akhir(db, journals):
    rows, _ = crud.search_journals(db, sort="sinta", limit=50)
    scores = [j.sinta_score for j in rows]
    assert scores == ["S1", "S1", "S3", "S5", "S6", None, None]
    # Skor sama / null → id naik sebagai pengurut kedua (stabil antarhalaman).
    assert names(rows)[:2] == ["Bravo", "golf"]
    assert names(rows)[-2:] == ["charlie", "Foxtrot"]

    rows, _ = crud.search_journals(db, sort="-sinta", limit=50)
    assert [j.sinta_score for j in rows] == ["S6", "S5", "S3", "S1", "S1", None, None]


def test_sort_konsisten_antar_halaman(db, journals):
    full, _ = crud.search_journals(db, sort="-sinta", limit=50)
    paged = []
    for page in range(4):
        rows, total = crud.search_journals(db, sort="-sinta", limit=2, offset=page * 2)
        paged += rows
    assert total == 7
    assert [j.id for j in paged] == [j.id for j in full]


def test_sort_ngawur_jatuh_ke_urutan_acak_default(db, journals):
    default, _ = crud.search_journals(db, seed=42, limit=50)
    for bad in ("nama; DROP TABLE journals", "id", "NAMA", "--nama", "sinta_score", ""):
        rows, _ = crud.search_journals(db, seed=42, sort=bad, limit=50)
        assert [j.id for j in rows] == [j.id for j in default], bad
    assert crud.count_journals(db) == 7


def test_sort_bisa_digabung_filter(db, journals):
    rows, total = crud.search_journals(db, fee="gratis", sort="-nama", limit=50)
    assert total == 2
    assert names(rows) == ["golf", "charlie"]


# ---------- /api/search ----------

def test_api_sort_nama_dan_sinta(client, db, journals):
    got, r = api_names(client, db, sort="nama")
    assert got == ["Alpha", "Bravo", "charlie", "delta", "echo", "Foxtrot", "golf"]
    assert r.context["sort"] == "nama"

    got, r = api_names(client, db, sort="-sinta")
    assert got[:3] == ["echo", "Alpha", "delta"]
    assert got[-2:] == ["charlie", "Foxtrot"]
    assert r.context["sort"] == "-sinta"


def test_api_sort_ngawur_dikirim_kosong_ke_template(client, db, journals):
    default, _ = api_names(client, db, seed=7)
    got, r = api_names(client, db, seed=7, sort="1 OR 1=1")
    assert got == default
    assert r.context["sort"] == ""


def test_api_sort_tidak_memakan_kuota_tamu(client, db, journals, monkeypatch):
    monkeypatch.setattr("app.routers.public.FREE_SEARCHES", 1)
    # Pencarian gratis pertama (kuota tamu dipaksa 1 untuk tes ini).
    got, _ = api_names(client, db, q="alpha")
    assert got == ["Alpha"]
    # Mengganti urutan pada pencarian yang sama: bukan pencarian baru.
    for s in ("nama", "-nama", "sinta", "-sinta", "ngawur"):
        r = client.get("/api/search", params={"q": "alpha", "sort": s})
        assert "js-wall" not in r.text, s
        assert r.context["journals"]
    # Tanpa filter + sort saja juga bukan pencarian.
    r = client.get("/api/search", params={"sort": "nama"})
    assert "js-wall" not in r.text
    # Pencarian dengan kata kunci lain tetap kena tembok.
    r = client.get("/api/search", params={"q": "bravo", "sort": "nama"})
    assert re.search(r"js-wall", r.text)


def test_kuota_tamu_sesuai_free_searches(client, db, journals):
    from app.routers.public import FREE_SEARCHES
    for i in range(FREE_SEARCHES):
        r = client.get("/api/search", params={"q": f"cari{i}"})
        assert "js-wall" not in r.text, i
    r = client.get("/api/search", params={"q": "satu-lagi"})
    assert "js-wall" in r.text
