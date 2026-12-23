"""Tes: import_garuda.py & import_sinta.py melewati nama "--disable--..."."""
import sqlite3

import pytest

import import_garuda
import import_sinta
from app import models
from app.utils.text import is_disabled_name


@pytest.mark.parametrize("name,expected", [
    ("--disable--Jurnal Teknik Industri", True),
    ("--DISABLE--Jurnal X", True),
    ("  \u2060--Disable--Jurnal X", True),
    ("Jurnal --disable-- X", False),
    ("-disable-Jurnal", False),
    ("Jurnal Biasa", False),
    ("", False), (None, False),
])
def test_is_disabled_name(name, expected):
    assert is_disabled_name(name) is expected


GARUDA_COLS = (
    "nama publisher issn eissn subjects website homepage contact_name contact_email "
    "phone mail_official site_email site_phone site_wa fee"
).split()


@pytest.fixture()
def garuda_db(tmp_path):
    path = tmp_path / "garuda.db"
    con = sqlite3.connect(path)
    con.execute(f"CREATE TABLE journals (garuda_id INTEGER PRIMARY KEY, {', '.join(c + ' TEXT' for c in GARUDA_COLS)})")
    con.execute("CREATE TABLE sinta_journals (sinta_id INTEGER PRIMARY KEY, nama TEXT, rank TEXT, "
                "issn TEXT, eissn TEXT, website TEXT, affiliation TEXT)")
    for gid, nama, issn in [(1, "Jurnal Aktif", "11112222"), (2, "--disable--Jurnal Mati", "33334444"),
                            (3, "--DISABLE--Jurnal Mati 2", None)]:
        con.execute("INSERT INTO journals (garuda_id, nama, issn) VALUES (?, ?, ?)", (gid, nama, issn))
    for sid, nama, rank, issn in [(10, "Jurnal SINTA Baru", "3", "55556666"),
                                  (11, "--disable--Jurnal SINTA Mati", "2", "77778888"),
                                  (12, "--disable--Jurnal Aktif", "1", "11112222")]:
        con.execute("INSERT INTO sinta_journals (sinta_id, nama, rank, issn) VALUES (?, ?, ?, ?)",
                    (sid, nama, rank, issn))
    con.commit()
    con.close()
    return path


def test_import_garuda_lewati_disable(db, garuda_db, tmp_path, capsys):
    import_garuda.main(garuda_db, tmp_path / "covers")
    out = capsys.readouterr().out
    assert "dilewati --disable-- 2" in out          # 2 dari tabel journals
    assert out.count("dilewati --disable--") == 2
    assert "SINTA: peringkat diisi 1" in out and "ditambah 1 | dilewati --disable-- 2" in out
    db.expire_all()
    names = sorted(j.nama_jurnal for j in db.query(models.Journal))
    assert names == ["Jurnal Aktif", "Jurnal SINTA Baru"]
    aktif = db.query(models.Journal).filter_by(nama_jurnal="Jurnal Aktif").one()
    assert aktif.sinta_score is None  # entri SINTA "--disable--" tidak menimpa skor


def test_import_sinta_lewati_disable(db, tmp_path, capsys):
    db.add_all([models.Journal(nama_jurnal="A", issn="1111-2222"),
                models.Journal(nama_jurnal="B", issn="3333-4444")])
    db.commit()
    csv_path = tmp_path / "sinta.csv"
    csv_path.write_text(
        "Nama Jurnal,P-ISSN,Peringkat\n"
        "A,1111-2222,Sinta 2\n"
        "--Disable--B,3333-4444,Sinta 1\n",
        encoding="utf-8",
    )
    import_sinta.main(csv_path)
    out = capsys.readouterr().out
    assert "dilewati_disable=1" in out and "berubah=1" in out
    db.expire_all()
    scores = {j.nama_jurnal: j.sinta_score for j in db.query(models.Journal)}
    assert scores == {"A": "S2", "B": None}


def test_import_sinta_tanpa_kolom_nama_tetap_jalan(db, tmp_path, capsys):
    db.add(models.Journal(nama_jurnal="A", issn="1111-2222"))
    db.commit()
    csv_path = tmp_path / "sinta.csv"
    csv_path.write_text("P-ISSN;Peringkat\n1111-2222;S4\n", encoding="utf-8")
    import_sinta.main(csv_path)
    assert "dilewati_disable=0" in capsys.readouterr().out
    db.expire_all()
    assert db.query(models.Journal).one().sinta_score == "S4"
