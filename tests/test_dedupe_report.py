import csv
import sqlite3

import dedupe_report as d


def _db(tmp_path, journals, bookmarks=()):
    p = tmp_path / "j.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE journals (id INTEGER PRIMARY KEY, " + ", ".join(f"{f} TEXT" for f in d.FIELDS) + ")")
    c.execute("CREATE TABLE bookmarks (id INTEGER PRIMARY KEY, user_id INT, journal_id INT)")
    for j in journals:
        cols = ["id"] + list(j)
        c.execute(f"INSERT INTO journals ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                  [None] + list(j.values()))
    for i, (u, jid) in enumerate(bookmarks, 1):
        c.execute("INSERT INTO bookmarks VALUES (?,?,?)", (i, u, jid))
    c.commit()
    c.close()
    return p


def _garuda(tmp_path, keys=()):
    p = tmp_path / "g.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE sinta_journals (sinta_id, nama, issn, eissn)")
    for i, k in enumerate(keys):
        c.execute("INSERT INTO sinta_journals VALUES (?,?,?,?)", (i, "x", k, ""))
    c.commit()
    c.close()
    return p


def _run(tmp_path, journals, bookmarks=(), sinta=(), issn_csv=None):
    tmp_path = tmp_path / f"r{len(list(tmp_path.glob('r*')))}"
    tmp_path.mkdir()
    out = tmp_path / "o.csv"
    db = _db(tmp_path, journals, bookmarks)
    before = db.read_bytes()
    rows = d.main(["--db", str(db), "--garuda", str(_garuda(tmp_path, sinta)), "--out", str(out),
                   "--issn-csv", str(issn_csv or tmp_path / "none.csv")])
    assert db.read_bytes() == before  # dry-run: tidak menulis
    assert len(list(csv.DictReader(out.open()))) == len(rows)
    return rows


def test_same_issn_pair_keeps_sinta_and_lists_moves_and_bookmarks(tmp_path):
    rows = _run(tmp_path, [
        dict(nama_jurnal="Jurnal Kimia Valensi", issn="1978-743X", url="https://a.id/valensi", fee="gratis"),
        dict(nama_jurnal="Valensi: Jurnal Kimia", issn="1978-743X", e_issn="2338-4654", sinta_score="S2",
             url="https://a.id/valensi"),
    ], bookmarks=[(1, 1), (2, 1), (2, 2)], sinta=["1978743X"])
    assert len(rows) == 1
    r = rows[0]
    assert (r["id_simpan"], r["id_hapus"], r["keyakinan"]) == (2, 1, "tinggi")
    assert r["kolom_dipindah"] == "fee=gratis"
    assert (r["bookmark_dipindah"], r["bookmark_bentrok"]) == (1, 1)


def test_generic_name_with_different_issn_is_not_duplicate(tmp_path):
    rows = _run(tmp_path, [
        dict(nama_jurnal="Jurnal Kesehatan", issn="1111-1111"),
        dict(nama_jurnal="JURNAL KESEHATAN", issn="2222-2222"),
    ])
    assert rows == []


def test_name_only_without_issn_is_low_or_ambiguous(tmp_path):
    rows = _run(tmp_path, [
        dict(nama_jurnal="Jurnal Gramatika", issn="2442-8485"),
        dict(nama_jurnal="Jurnal Gramatika"),
    ])
    assert [(r["id_simpan"], r["id_hapus"], r["keyakinan"]) for r in rows] == [(1, 2, "rendah")]
    rows = _run(tmp_path, [
        dict(nama_jurnal="Jurnal Pendidikan", issn="1111-1111"),
        dict(nama_jurnal="Jurnal Pendidikan", issn="2222-2222"),
        dict(nama_jurnal="Jurnal Pendidikan"),
    ])
    assert {r["keyakinan"] for r in rows} == {"ambigu"} and all(r["id_hapus"] == 3 for r in rows)


def test_issn_csv_conflict_pair_and_typo_note(tmp_path):
    issn_csv = tmp_path / "issn.csv"
    issn_csv.write_text("id,catatan,usulan\n1,nilai ini sudah dipakai jurnal id 2 (kemungkinan duplikat),2579-7387\n")
    rows = _run(tmp_path, [
        dict(nama_jurnal="English Community Journal", issn="2549009", e_issn="2579-7378"),
        dict(nama_jurnal="English Community Journal", e_issn="2579-7387", url="https://x.id/ecj"),
    ], sinta=["25797387"], issn_csv=issn_csv)
    assert len(rows) == 1 and rows[0]["id_simpan"] == 2 and rows[0]["keyakinan"] == "sedang"
    assert "salah ketik" in rows[0]["catatan"]
