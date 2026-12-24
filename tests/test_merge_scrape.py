"""merge_scrape.py: hanya mengisi kolom kosong, dry-run tidak menulis, --apply backup dulu."""
import sqlite3

import merge_scrape as m
import scrape_ojs as s


def _setup(tmp_path):
    jdb, sdb = tmp_path / "jurnal.db", tmp_path / "scrape.db"
    con = sqlite3.connect(jdb)
    con.execute("CREATE TABLE journals (id INTEGER PRIMARY KEY, nama_jurnal TEXT, frequency TEXT, fee TEXT, "
                "contact_info TEXT, updated_at TEXT DEFAULT '2020-01-01')")
    con.executemany("INSERT INTO journals (id, nama_jurnal, frequency, fee, contact_info) VALUES (?,?,?,?,?)", [
        (1, "A", None, "Rp 300.000", ""),       # fee sudah ada -> jangan ditimpa
        (2, "B", "  ", None, "lama@x.id"),       # frequency spasi = kosong
        (3, "C", None, None, None),              # status gagal -> diabaikan
    ])
    con.commit()
    con.close()
    out = s.open_out(str(sdb))
    base = dict(sinta="S1", url="u", base_url="b", need="", error_type=None, error=None, pages="[]",
                requests=1, elapsed=1.0)
    for jid, st, ojs in ((1, "ok", 1), (2, "ok", 0), (3, "gagal", None), (99, "ok", 1)):
        r = dict(base, journal_id=jid, status=st, is_ojs=ojs)
        for f in s.FIELDS:
            r.update({f: {"frequency": "2 kali setahun", "fee": "gratis", "contact_info": "baru@x.id"}[f],
                      f + "_src": "https://x/about", f + "_evidence": "bukti"})
        s.save(out, r, 1)
    out.close()
    return jdb, sdb


def _rows(jdb):
    con = sqlite3.connect(jdb)
    return {r[0]: r[1:] for r in con.execute("SELECT id, frequency, fee, contact_info, updated_at FROM journals")}


def test_dry_run_does_not_write(tmp_path):
    jdb, sdb = _setup(tmp_path)
    before = _rows(jdb)
    assert m.main(["--db", str(jdb), "--scrape", str(sdb), "--report-dir", str(tmp_path)]) == 0
    assert _rows(jdb) == before
    assert (tmp_path / "merge-scrape-dryrun.csv").exists()
    assert not list(tmp_path.glob("jurnal.db.bak-*"))




def test_apply_fills_only_empty_and_backs_up(tmp_path):
    jdb, sdb = _setup(tmp_path)
    items = m.plan(str(jdb), str(sdb))
    assert sorted((i[0], i[2]) for i in items) == [(1, "contact_info"), (1, "frequency"), (2, "fee"),
                                                  (2, "frequency")]
    assert m.main(["--db", str(jdb), "--scrape", str(sdb), "--report-dir", str(tmp_path), "--apply"]) == 0
    r = _rows(jdb)
    assert r[1][:3] == ("2 kali setahun", "Rp 300.000", "baru@x.id")  # fee lama tetap
    assert r[2][:3] == ("2 kali setahun", "gratis", "lama@x.id")       # email lama tetap
    assert r[3][:3] == (None, None, None)                               # status gagal diabaikan
    assert r[1][3] != "2020-01-01" and r[3][3] == "2020-01-01"
    baks = list(tmp_path.glob("jurnal.db.bak-sebelum-merge-scrape-*"))
    assert len(baks) == 1
    assert sqlite3.connect(baks[0]).execute("SELECT fee FROM journals WHERE id=2").fetchone() == (None,)


def test_apply_rechecks_inside_transaction(tmp_path):
    jdb, sdb = _setup(tmp_path)
    items = m.plan(str(jdb), str(sdb))
    con = sqlite3.connect(jdb)
    con.execute("UPDATE journals SET fee='Rp 1.000.000' WHERE id=2")  # diisi admin setelah plan
    con.commit()
    con.close()
    assert m.apply(str(jdb), items) == len(items) - 1
    assert _rows(jdb)[2][1] == "Rp 1.000.000"


def test_only_ojs(tmp_path):
    jdb, sdb = _setup(tmp_path)
    assert {i[0] for i in m.plan(str(jdb), str(sdb), only_ojs=True)} == {1}
