"""Tes pembersihan nama jurnal/penerbit + skrip clean_names.py + jalur admin."""
import csv

import pytest
from sqlalchemy import text

from app import crud, models
from app.utils.text import clean_title, review_reason


@pytest.mark.parametrize("raw,expected", [
    ("\u2060International Journal", "International Journal"),
    ("Jur\u200bnal\u200c \u200dTeknik\ufeff", "Jurnal Teknik"),
    ("Jurnal\u00adKimia", "JurnalKimia"),              # soft hyphen (Cf)
    ("  Jurnal\u00a0\u00a0Teknik \t Sipil\n", "Jurnal Teknik Sipil"),
    ('"Jurnal Hukum', "Jurnal Hukum"),                # kutip ganda lepas
    ("Jurnal Hukum”", "Jurnal Hukum"),
    ("' Jurnal Hukum", "Jurnal Hukum"),               # petik dipisah spasi
    ("Jurnal Hukum '", "Jurnal Hukum"),
    ("` Jurnal Hukum `", "Jurnal Hukum"),             # sepasang tapi terlepas dari teks
    ("Jurnal Biasa", "Jurnal Biasa"),
    ("", None), ("   ", None), ("\u2060", None), ('""', None), (None, None),
])
def test_clean_title(raw, expected):
    assert clean_title(raw) == expected


@pytest.mark.parametrize("raw", [
    "'Arabiyya: Jurnal Studi Bahasa Arab",           # 'ain
    "'ADALAH",
    "Al-Iqro'",                                      # hamzah
    "An - Nisa`",
    "Tasyri'",
    "Jurnal “Applied geo-mining and metallurgy”",    # kutip berpasangan
    '"Jurnal Hukum"',                                 # membungkus seluruh nama
    "AKRUAL : Jurnal Akuntansi dan Keuangan`",       # ragu → tidak diubah
])
def test_petik_bermakna_dipertahankan_dan_ditinjau(raw):
    assert clean_title(raw) == raw
    assert review_reason(raw)


def test_idempoten():
    for raw in ("\u2060 ' Jurnal  X ”", "'Arabiyya", "Jurnal\u00a0Y"):
        once = clean_title(raw)
        assert clean_title(once) == once


def test_admin_create_dan_update_dibersihkan(db):
    j = crud.create_journal(db, {"nama_jurnal": "\u2060Jurnal  Baru\u00a0", "penerbit": ' "Univ X'}, None)
    assert (j.nama_jurnal, j.penerbit) == ("Jurnal Baru", "Univ X")
    crud.update_journal(db, j, {"nama_jurnal": "Jurnal\u200b Lama ”", "penerbit": "\u2060"}, None)
    assert (j.nama_jurnal, j.penerbit) == ("Jurnal Lama", None)


def test_sort_nama_abaikan_petik_depan(db):
    for n in ("'Arabiyya", "Zebra", "Bahasa", "'Ibadatuna", "Alpha"):
        db.add(models.Journal(nama_jurnal=n))
    db.commit()
    rows, _ = crud.search_journals(db, sort="nama", limit=50)
    assert [j.nama_jurnal for j in rows] == ["Alpha", "'Arabiyya", "Bahasa", "'Ibadatuna", "Zebra"]


def test_skrip_clean_names(db, tmp_path):
    import clean_names
    raw = [
        ("\u2060International Journal of X", "Univ  A"),
        ("'Arabiyya", "Perkumpulan Qurro'"),
        ("Jurnal Bersih", None),
        ('"Jurnal Lepas', "\u00a0Penerbit B\u200b"),
    ]
    for n, p in raw:
        db.add(models.Journal(nama_jurnal=n, penerbit=p, sinta_score="S3"))
    db.commit()
    before = [tuple(r) for r in db.execute(text("SELECT id, updated_at, sinta_score FROM journals ORDER BY id"))]

    clean_names.main(apply=False, out=tmp_path)
    dry = list(csv.DictReader(open(tmp_path / "clean-names-dryrun.csv", encoding="utf-8")))
    assert {(r["kolom"], r["baru"]) for r in dry} == {
        ("nama_jurnal", "International Journal of X"), ("penerbit", "Univ A"),
        ("nama_jurnal", "Jurnal Lepas"), ("penerbit", "Penerbit B"),
    }
    review = list(csv.DictReader(open(tmp_path / "clean-names-review.csv", encoding="utf-8")))
    assert {r["nilai"] for r in review} == {"'Arabiyya", "Perkumpulan Qurro'"}
    db.expire_all()
    assert db.scalar(text("SELECT COUNT(*) FROM journals WHERE nama_jurnal LIKE '%' || char(8288) || '%'")) == 1

    clean_names.main(apply=True, out=tmp_path)
    db.expire_all()
    names = [r[0] for r in db.execute(text("SELECT nama_jurnal FROM journals ORDER BY id"))]
    assert names == ["International Journal of X", "'Arabiyya", "Jurnal Bersih", "Jurnal Lepas"]
    after = [tuple(r) for r in db.execute(text("SELECT id, updated_at, sinta_score FROM journals ORDER BY id"))]
    assert after == before  # kolom lain (termasuk updated_at) tidak tersentuh

    # FTS ikut diperbarui oleh trigger.
    rows, total = crud.search_journals(db, q="International Journal")
    assert total == 1 and rows[0].nama_jurnal == "International Journal of X"
    assert db.scalar(text("SELECT COUNT(*) FROM journals_fts WHERE journals_fts MATCH '\"Penerbit B\"'")) == 1

    # Dijalankan ulang: tidak ada perubahan lagi.
    clean_names.main(apply=True, out=tmp_path)
    again = list(csv.DictReader(open(tmp_path / "clean-names-applied.csv", encoding="utf-8")))
    assert again == []
