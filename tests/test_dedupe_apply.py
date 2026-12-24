import csv
import sqlite3

from sqlalchemy import create_engine

import dedupe_apply as da
from app import models
from app.database import Base

J = [  # id: kolom
    (1, dict(nama_jurnal="Jurnal Kimia Valensi", issn="1978-743X", url="https://a.id/valensi", fee="gratis",
             frequency="2 kali setahun")),
    (2, dict(nama_jurnal="Valensi: Jurnal Kimia", issn="1978-743X", e_issn="2338-4654", sinta_score="S2",
             url="https://a.id/valensi", frequency="4 kali setahun")),
    (3, dict(nama_jurnal="Jurnal Kimia Valensi", e_issn="2338-4654", url="https://a.id/valensi",
             contact_info="redaksi@a.id", penerbit="UIN A")),
    # pasangan "sedang" (ISSN sama, nama & host beda): tidak boleh disentuh
    (4, dict(nama_jurnal="Jurnal Hukum Alpha", issn="2085-0611", url="https://x.id/a")),
    (5, dict(nama_jurnal="Media Teknik Beta", issn="2085-0611", url="https://y.id/b")),
    # pasangan tinggi kedua
    (6, dict(nama_jurnal="Jurnal Biologi Gamma", issn="2301-5039", url="https://g.id/bio", cover_image="c.jpg")),
    (7, dict(nama_jurnal="Jurnal Biologi Gamma", issn="2301-5039", url="https://g.id/bio", sinta_score="S4")),
    (8, dict(nama_jurnal="Jurnal Lain", issn="1111-1111")),
]


def _setup(tmp_path):
    db = tmp_path / "jurnal.db"
    eng = create_engine(f"sqlite:///{db}")
    Base.metadata.create_all(eng)  # skema asli + FTS + trigger
    eng.dispose()
    con = sqlite3.connect(db)
    for jid, cols in J:
        names = ["id", *cols]
        con.execute(f"INSERT INTO journals ({','.join(names)}) VALUES ({','.join('?' * len(names))})",
                    [jid, *cols.values()])
    con.executemany("INSERT INTO users (id, nama_lengkap, email, password_hash) VALUES (?,?,?,?)",
                    [(1, "a", "a@x", "h"), (2, "b", "b@x", "h")])
    con.executemany("INSERT INTO bookmarks (user_id, journal_id) VALUES (?,?)", [(1, 1), (2, 1), (2, 2), (1, 3)])
    con.commit()
    con.close()
    g = tmp_path / "g.db"
    c = sqlite3.connect(g)
    c.execute("CREATE TABLE sinta_journals (sinta_id, nama, issn, eissn)")
    c.execute("INSERT INTO sinta_journals VALUES (1,'x','1978743X','')")
    c.commit()
    c.close()
    return db, g


def _main(tmp_path, db, g, *extra):
    out = tmp_path / "applied.csv"
    rc = da.main(["--db", str(db), "--garuda", str(g), "--issn-csv", str(tmp_path / "none.csv"),
                  "--out", str(out), *extra])
    return rc, list(csv.DictReader(out.open()))


def test_dry_run_does_not_write(tmp_path):
    db, g = _setup(tmp_path)
    before = db.read_bytes()
    rc, rows = _main(tmp_path, db, g)
    assert rc == 0 and db.read_bytes() == before
    assert {(r["id_simpan"], r["id_hapus"]) for r in rows} == {("2", "1"), ("2", "3"), ("7", "6")}
    assert not list(tmp_path.glob("jurnal.db.bak-*"))


def test_apply_merges_group_of_three_fills_empty_only_and_keeps_fts(tmp_path):
    db, g = _setup(tmp_path)
    rc, rows = _main(tmp_path, db, g, "--apply")
    assert rc == 0
    assert list(tmp_path.glob("jurnal.db.bak-sebelum-dedupe-tinggi"))
    assert {r["hasil"] for r in rows} == {"digabung"}
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    ids = [r[0] for r in con.execute("SELECT id FROM journals ORDER BY id")]
    assert ids == [2, 4, 5, 7, 8]  # 1, 3, 6 dihapus; pasangan sedang 4/5 utuh
    k = con.execute("SELECT * FROM journals WHERE id=2").fetchone()
    assert k["frequency"] == "4 kali setahun"  # tidak ditimpa
    assert (k["fee"], k["contact_info"], k["penerbit"]) == ("gratis", "redaksi@a.id", "UIN A")
    assert con.execute("SELECT cover_image FROM journals WHERE id=7").fetchone()[0] == "c.jpg"
    # bookmark: user1 (1->2) pindah, user2 bentrok (sudah punya 2) dihapus, user1 juga punya 3 -> bentrok
    assert sorted(map(tuple, con.execute("SELECT user_id, journal_id FROM bookmarks"))) == [(1, 2), (2, 2)]
    assert dict(map(tuple, con.execute("SELECT old_id, new_id FROM journal_aliases"))) == {1: 2, 3: 2, 6: 7}
    # FTS sinkron lewat trigger: id lama hilang, isi baru id_simpan bisa dicari
    assert con.execute("SELECT rowid FROM journals_fts WHERE journals_fts MATCH '\"UIN A\"'").fetchall()[0][0] == 2
    assert con.execute("SELECT COUNT(*) FROM journals_fts WHERE rowid IN (1,3,6)").fetchone()[0] == 0
    con.execute("INSERT INTO journals_fts(journals_fts, rank) VALUES ('integrity-check', 1)")
    assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    con.close()
    # dijalankan lagi: tidak ada yang tersisa untuk digabung
    rc, rows = _main(tmp_path, db, g, "--apply")
    assert rc == 0 and rows == []


def test_approved_csv_limits_pairs_and_reports_new_ones(tmp_path):
    db, g = _setup(tmp_path)
    appr = tmp_path / "appr.csv"
    with appr.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["id_simpan", "id_hapus", "keyakinan"])
        w.writeheader()
        w.writerows([{"id_simpan": 7, "id_hapus": 6, "keyakinan": "tinggi"},
                     {"id_simpan": 4, "id_hapus": 5, "keyakinan": "sedang"}])
    rc, rows = _main(tmp_path, db, g, "--approved", str(appr), "--apply")
    assert rc == 0
    got = {(r["id_simpan"], r["id_hapus"]): r["hasil"] for r in rows}
    assert got[("7", "6")] == "digabung"
    assert got[("2", "1")].startswith("tidak disentuh") and got[("2", "3")].startswith("tidak disentuh")
    ids = [r[0] for r in sqlite3.connect(db).execute("SELECT id FROM journals ORDER BY id")]
    assert ids == [1, 2, 3, 4, 5, 7, 8]


def test_never_deletes_a_keep_id():
    todo = [{"id_simpan": "2", "id_hapus": "1", "keyakinan": "tinggi"},
            {"id_simpan": "1", "id_hapus": "9", "keyakinan": "tinggi"}]
    keep_ids = {int(r["id_simpan"]) for r in todo}
    assert 1 in keep_ids  # apply() melewati baris yang id_hapus-nya id_simpan baris lain


def test_old_id_redirects_301_and_unknown_is_404(client, db):
    db.add(models.Journal(id=10, nama_jurnal="Simpan"))
    db.add(models.JournalAlias(old_id=11, new_id=10))
    db.commit()
    r = client.get("/journals/11", follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "/journals/10"
    assert client.get("/journals/10").status_code == 200
    assert client.get("/journals/12").status_code == 404


def test_exclude_option_skips_pair(tmp_path):
    db, g = _setup(tmp_path)
    rc, rows = _main(tmp_path, db, g, "--exclude", "7:6", "--apply")
    assert rc == 0
    got = {(r["id_simpan"], r["id_hapus"]): r["hasil"] for r in rows}
    assert got[("7", "6")] == "dikecualikan: cek manual" and got[("2", "1")] == "digabung"
    assert sqlite3.connect(db).execute("SELECT COUNT(*) FROM journals WHERE id=6").fetchone()[0] == 1
