import csv
import sqlite3

import unnes_urls


def test_propose_new_url():
    p = unnes_urls.propose
    assert p("https://journal.unnes.ac.id/nju/index.php/JKT") == "https://journal.unnes.ac.id/journals/JKT"
    assert p("http://journal.unnes.ac.id/sju/index.php/jese/authorFees") == "https://journal.unnes.ac.id/journals/jese"
    assert p("https://journal.unnes.ac.id/sju/index.php/ujet/about/submissions#x") == \
        "https://journal.unnes.ac.id/journals/ujet"
    assert p(" https://journal.unnes.ac.id/nju/index.php/kreatif/ ") == "https://journal.unnes.ac.id/journals/kreatif"
    assert p("https://journal.unnes.ac.id/journals/JKT") is None
    assert p("https://journal.unnes.ac.id/nju/index.php/index") is None
    assert p("https://journal.unnes.ac.id/nju/") is None
    assert p("https://ejournal.undip.ac.id/index.php/x") is None
    assert p(None) is None


def test_dry_run_without_check_writes_csv_and_keeps_db(tmp_path):
    db = tmp_path / "jurnal.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE journals (id INTEGER PRIMARY KEY, nama_jurnal TEXT, sinta_score TEXT, url TEXT)")
    con.executemany("INSERT INTO journals VALUES (?,?,?,?)", [
        (1, "A", "S2", "https://journal.unnes.ac.id/nju/index.php/aaa"),
        (2, "B", None, "https://journal.unnes.ac.id/journals/bbb"),
        (3, "C", None, "https://lain.ac.id/index.php/c"),
    ])
    con.commit()
    con.close()
    before = db.read_bytes()
    out = tmp_path / "out.csv"
    rows, results = unnes_urls.main(["--db", str(db), "--out", str(out)])
    assert results == {}
    got = list(csv.DictReader(out.open()))
    assert [r["id"] for r in got] == ["1", "2"]
    assert got[0]["url_baru"] == "https://journal.unnes.ac.id/journals/aaa"
    assert got[0]["keterangan"] == "belum dicek"
    assert got[1]["url_baru"] == ""
    assert db.read_bytes() == before


def test_propose_without_index_php():
    p = unnes_urls.propose
    assert p("https://journal.unnes.ac.id/nju/integralistik/about/submissions#authorFees") == \
        "https://journal.unnes.ac.id/journals/integralistik"
    assert p("https://journal.unnes.ac.id/sju/ijcs/fees") == "https://journal.unnes.ac.id/journals/ijcs"
    assert p("https://journal.unnes.ac.id/nju/index.php/") is None


def test_same_journal_title_check():
    assert unnes_urls.same_journal("Jurnal Pendidikan Fisika Indonesia", "Jurnal Pendidikan Fisika Indonesia")
    assert unnes_urls.same_journal("Edu Geography", "Edu Geography")
    assert not unnes_urls.same_journal("Indonesian Journal of Mathematics and Natural Science", "Edu Geography")
