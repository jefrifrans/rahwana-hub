"""Tes parser kalimat bebas + pencarian per kata (AND) + kuota tamu."""
import pytest

from app import crud, models
from app.database import IS_SQLITE


@pytest.fixture()
def data(db):
    rows = [
        # nama, penerbit, issn, sinta, bidang
        ("Jurnal Teknik Kimia Indonesia", "ITB", "2775-6289", "S2", "Teknik"),
        ("Kimia dan Teknik Terapan", "UGM", "1234-5678", "S2", "Teknik"),
        ("Jurnal Teknik Kimia Lanjut", "UI", "1111-2222", "S3", "Teknik"),
        ("Jurnal Teknik Sipil", "UNDIP", "3333-4444", "S2", "Teknik"),
        ("Jurnal Kimia Murni", "UNPAD", "5555-6666", "S2", "Sains"),
        ("AI dan Data", "ITS", "7777-8888", "S4", "Teknik"),
        ("Journal of PS2 Studies", "PS Press", "9999-0000", None, "Sosial Humaniora"),
    ]
    for nama, pub, issn, sinta, bidang in rows:
        db.add(models.Journal(nama_jurnal=nama, penerbit=pub, issn=issn,
                              sinta_score=sinta, bidang_ilmu=bidang))
    db.commit()


def names(rows):
    return sorted(j.nama_jurnal for j in rows)


# ---------- parse_query ----------

def test_contoh_utama():
    assert crud.parse_query("jurnal teknik kimia sinta 2") == ("teknik kimia", "S2")


@pytest.mark.parametrize("q", [
    "kimia sinta 2", "kimia sinta2", "kimia SINTA-2", "kimia s2", "kimia S 2",
    "Sinta 2 kimia", "kimia (s2)", "kimia, sinta 2.",
])
def test_varian_pola_sinta(q):
    assert crud.parse_query(q) == ("kimia", "S2")


@pytest.mark.parametrize("q,expected", [
    ("ps2 studies", ("ps2 studies", None)),        # menempel ke huruf
    ("s23 kimia", ("s23 kimia", None)),            # angka lanjut
    ("sinta 7", ("sinta 7", None)),                # di luar 1–6
    ("2775-6289", ("2775-6289", None)),            # ISSN utuh
    ("s2-6289", ("s2-6289", None)),                # tersambung tanda hubung
    ("kurs 2025", ("kurs 2025", None)),
    ("kelas", ("kelas", None)),
])
def test_tanpa_false_positive(q, expected):
    assert crud.parse_query(q) == expected


@pytest.mark.parametrize("q", ["jurnal", "Journal of the", "JURNAL ilmiah dan", "", "   ", None])
def test_hanya_kata_umum_jadi_kosong(q):
    assert crud.parse_query(q) == (None, None)


def test_hanya_sinta():
    assert crud.parse_query("jurnal sinta 1") == (None, "S1")


# ---------- search_journals per kata ----------

def test_urutan_kata_bebas(db, data):
    a, _ = crud.search_journals(db, q="teknik kimia", limit=50)
    b, _ = crud.search_journals(db, q="kimia teknik", limit=50)
    assert names(a) == names(b) == [
        "Jurnal Teknik Kimia Indonesia", "Jurnal Teknik Kimia Lanjut", "Kimia dan Teknik Terapan",
    ]


def test_issn_tetap_ketemu(db, data):
    rows, total = crud.search_journals(db, q="2775-6289")
    assert total == 1 and rows[0].issn == "2775-6289"
    rows, total = crud.search_journals(db, q="6289")
    assert total == 1


def test_kata_pendek_pakai_like_digabung_and(db, data):
    rows, _ = crud.search_journals(db, q="ai data", limit=50)
    assert names(rows) == ["AI dan Data"]
    rows, _ = crud.search_journals(db, q="ai kimia", limit=50)
    assert rows == []


def test_karakter_like_di_escape(db, data):
    rows, total = crud.search_journals(db, q="%", limit=50)
    assert total == 0
    rows, total = crud.search_journals(db, q="_", limit=50)
    assert total == 0


def test_kutip_dalam_kata_aman(db, data):
    rows, total = crud.search_journals(db, q='kim"ia')
    assert total == 0  # tidak error


@pytest.mark.skipif(not IS_SQLITE, reason="cek jalur FTS khusus SQLite")
def test_fallback_like_tanpa_fts(db, data, monkeypatch):
    monkeypatch.setattr(crud, "IS_SQLITE", False)
    rows, _ = crud.search_journals(db, q="kimia teknik", limit=50)
    assert len(rows) == 3
    rows, total = crud.search_journals(db, q="2775-6289")
    assert total == 1


# ---------- /api/search ----------

def test_api_contoh_utama(client, db, data):
    r = client.get("/api/search", params={"q": "jurnal teknik kimia sinta 2"})
    assert r.status_code == 200
    assert names(r.context["journals"]) == ["Jurnal Teknik Kimia Indonesia", "Kimia dan Teknik Terapan"]
    assert r.context["detected_sinta"] == "S2"


def test_api_dropdown_sinta_menang(client, db, data):
    r = client.get("/api/search", params={"q": "teknik kimia s2", "sinta": "S3"})
    assert names(r.context["journals"]) == ["Jurnal Teknik Kimia Lanjut"]
    assert r.context["detected_sinta"] is None


def test_api_tanpa_sinta_detected_none(client, db, data):
    r = client.get("/api/search", params={"q": "kimia"})
    assert r.context["detected_sinta"] is None


def test_api_q_kata_umum_saja_bukan_pencarian(client, db, data):
    r = client.get("/api/search", params={"q": "jurnal"})
    assert r.context["total"] == 7
    # Bukan pencarian, jadi kuota masih utuh untuk pencarian sungguhan.
    r = client.get("/api/search", params={"q": "kimia"})
    assert "js-wall" not in r.text


def test_kuota_bentuk_setara_dihitung_sama(client, db, data, monkeypatch):
    monkeypatch.setattr("app.routers.public.FREE_SEARCHES", 1)
    r = client.get("/api/search", params={"q": "Kimia s2"})
    assert "js-wall" not in r.text
    for params in ({"q": "kimia", "sinta": "S2"}, {"q": "jurnal kimia sinta-2"}, {"q": "KIMIA  S 2"}):
        r = client.get("/api/search", params=params)
        assert "js-wall" not in r.text, params
    # Hasil berbeda = pencarian baru → kena tembok.
    for params in ({"q": "kimia"}, {"q": "kimia", "sinta": "S3"}, {"q": "kimia s2", "fee": "gratis"}):
        r = client.get("/api/search", params=params)
        assert "js-wall" in r.text, params
