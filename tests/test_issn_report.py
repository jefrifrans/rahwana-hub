import sqlite3

import pytest

import issn_report as r


@pytest.mark.parametrize("v,cat,fix", [
    ("0215-191x", "x_kecil", "0215-191X"),
    ("2088647", "terpotong", None),
    ("2089", "terpotong", None),
    ("9792602631", "isbn", None),
    ("012660421", "lainnya", None),
    ("0000", "lainnya", None),
    ("-", "lainnya", None),
    ("1234567X", "tanpa_tanda_hubung", "1234-567X"),
])
def test_categorize(v, cat, fix):
    assert r.categorize(v) == (cat, fix)


def test_check_digits():
    assert r.issn_check_ok("03785955") and not r.issn_check_ok("03785951")
    assert r.check_digit("1978743") == "X" and r.check_digit("1412121") == "2"
    assert r.isbn_ok("0306406152") and r.isbn_ok("9780306406157")


def test_related():
    assert r.related("2089", "20892624")          # terpotong di belakang
    assert r.related("1978743", "1978743X")       # X hilang
    assert r.related("2162547", "02162547")       # 0 di depan hilang
    assert r.related("225417088", "25417088")     # digit dobel
    assert not r.related("2549009", "25797387")
    assert not r.related("233", "23301234")       # terlalu pendek


def _sinta(rows):
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE sinta_journals (sinta_id, nama, issn, eissn, website)")
    db.executemany("INSERT INTO sinta_journals VALUES (?,?,?,?,?)", rows)
    return r.load_sinta(db)


J = dict(id=1, nama_jurnal="Jurnal Kimia Valensi", issn="1978743", e_issn="2338-4654",
         url="https://journal.uinjkt.ac.id/index.php/valensi", sinta_score="S2")


def test_propose_via_other_issn_high_confidence():
    s = _sinta([(9, "Jurnal Kimia Valensi", "1978743X", "23384654", "")])
    usul, src, conf, note = r.propose(J, "issn", "1978743", "terpotong", None, s, {})
    assert (usul, conf) == ("1978-743X", "tinggi") and "ISSN lain" in src and note == ""


def test_propose_flags_duplicate_journal():
    s = _sinta([(9, "Jurnal Kimia Valensi", "1978743X", "23384654", "")])
    usul, _, conf, note = r.propose(J, "issn", "1978743", "terpotong", None, s, {"1978743X": [77]})
    assert usul == "1978-743X" and conf == "rendah" and "77" in note and "duplikat" in note


def test_propose_falls_back_to_check_digit_low_confidence():
    j = dict(J, e_issn="", url="", nama_jurnal="Jurnal Unik Sekali")
    usul, src, conf, _ = r.propose(j, "issn", "1978743", "terpotong", None, _sinta([]), {})
    assert (usul, src, conf) == ("1978-743X", "hitung cek digit", "rendah")


def test_propose_no_guess_for_short_or_isbn():
    j = dict(J, e_issn="", url="", nama_jurnal="Jurnal Unik Sekali")
    assert r.propose(j, "issn", "233", "terpotong", None, _sinta([]), {})[2] == "-"
    assert r.propose(j, "issn", "9792602631", "isbn", None, _sinta([]), {})[0] == ""


def test_main_is_read_only(tmp_path):
    db = tmp_path / "j.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE journals (id INTEGER PRIMARY KEY, nama_jurnal, issn, e_issn, url, sinta_score)")
    c.execute("INSERT INTO journals VALUES (1,'A','2089','2620-4703','','S1'), (2,'B','1234-5679','','','S2')")
    c.commit()
    g = tmp_path / "g.db"
    gc = sqlite3.connect(g)
    gc.execute("CREATE TABLE sinta_journals (sinta_id, nama, issn, eissn, website)")
    gc.execute("INSERT INTO sinta_journals VALUES (5,'A','20892624','26204703','')")
    gc.commit()
    gc.close()
    before = db.read_bytes()
    out = r.main(["--db", str(db), "--garuda", str(g), "--out", str(tmp_path / "o.csv")])
    assert db.read_bytes() == before
    assert [(x["id"], x["usulan"], x["keyakinan"]) for x in out] == [(1, "2089-2624", "tinggi")]
