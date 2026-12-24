"""Parser frekuensi/biaya/email dan alur crawl scrape_ojs.py: fixture lokal, tanpa jaringan."""
import asyncio
import json
import sqlite3
from pathlib import Path

import httpx
import pytest

import scrape_ojs as s

FIX = Path(__file__).parent / "fixtures" / "ojs"


def doc(name):
    return s.parse_html((FIX / name).read_text())


def val(found):
    return found.value if found else None


# ---------------------------------------------------------------- fixture HTML

def test_ojs2_editorial_policies():
    d = doc("ojs2_editorial_policies.html")
    assert s.is_ojs(d)
    f = s.parse_frequency(d.text)
    assert f.value == "2 kali setahun (Juni, Desember)"
    assert "twice a year" in f.evidence
    # "free of charge to readers" = akses baca, bukan biaya penulis
    assert s.parse_fee(d.text) is None
    assert "12 times" not in d.text  # isi <script> diabaikan


def test_ojs3_about_indonesia():
    d = doc("ojs3_about_id.html")
    assert val(s.parse_frequency(d.text)) == "2 kali setahun (Januari, Juli)"  # "12 Maret 2023" = tanggal
    fee = s.parse_fee(d.text)
    assert fee.value == "Rp 500.000"  # langganan cetak Rp 150.000 diabaikan
    assert "biaya publikasi" in fee.evidence.lower()
    assert val(s.parse_email(d)) == "redaksi@jurnal.contoh.ac.id"


def test_ojs2_default_author_fees_zero_is_gratis():
    d = doc("ojs2_author_fees_zero.html")
    assert val(s.parse_fee(d.text)) == "gratis"
    assert s.parse_frequency(d.text) is None


def test_apc_two_currencies_skip_fast_track_and_page_charge():
    d = doc("ojs3_submissions_apc.html")
    assert val(s.parse_fee(d.text)) == "Rp 1.500.000 / USD 100"
    assert s.parse_frequency(d.text) is None  # "May 2020" bukan jadwal terbit


def test_quarterly_with_months_free_and_obfuscated_email():
    d = doc("ojs3_free_and_quarterly.html")
    assert val(s.parse_frequency(d.text)) == "4 kali setahun (Maret, Juni, September, Desember)"
    assert val(s.parse_fee(d.text)) == "gratis"
    assert val(s.parse_email(d)) == "editor@contoh.ac.id"  # noreply & sfu.ca dibuang


def test_not_ojs_and_no_false_positives():
    d = doc("not_ojs_reader_free.html")
    assert not s.is_ojs(d)
    assert s.parse_frequency(d.text) is None  # "Nomor 2 Tahun 2023", "may submit"
    assert s.parse_fee(d.text) is None  # gratis untuk pembaca, harga langganan
    assert s.parse_email(d) is None  # email tanpa konteks kontak/redaksi


# ------------------------------------------------------------- frekuensi teks

@pytest.mark.parametrize("text,expected", [
    ("Publication Frequency\nPublished 2 times a year (April and October).", "2 kali setahun (April, Oktober)"),
    ("Jurnal terbit 3 (tiga) kali dalam setahun: Maret, Juli, November.", "3 kali setahun (Maret, Juli, November)"),
    ("Frekuensi Terbit\nSetahun 2 kali (Mei dan November)", "2 kali setahun (Mei, November)"),
    ("The journal publishes two issues per year.", "2 kali setahun"),
    ("Frequency: four issues a year", "4 kali setahun"),
    ("Jurnal ini terbit setiap enam bulan sekali.", "2 kali setahun"),
    ("Published biannually in May and November", "2 kali setahun (Mei, November)"),
    ("Terbit dua kali setahun, periode Januari-Juni dan Juli-Desember", "2 kali setahun"),
    ("This journal is published monthly.", "12 kali setahun"),
    ("Diterbitkan setiap bulan Juni dan Desember.", "2 kali setahun (Juni, Desember)"),
    ("Jurnal ini terbit 2 kali setahun (JUNI dan DESEMBER).", "2 kali setahun (Juni, Desember)"),
    ("The journal publishes six issues annually.", "6 kali setahun"),
    ("published four issues (numbers) annually (February, May, August, and November)",
     "4 kali setahun (Februari, Mei, Agustus, November)"),
    ("this journal will be published as a bimonthly journal (6 issues/year).", "6 kali setahun"),
    ("It is a four-monthly journal published by the university.", "3 kali setahun"),
    ("It publishes one volume annually, which consists of three issues.", None),
    ("In 2018 the journal published four issues annually. It now publishes 6 issues per year.", "6 kali setahun"),
])
def test_frequency_variants(text, expected):
    assert val(s.parse_frequency(text)) == expected


@pytest.mark.parametrize("text", [
    "Volume 5 Nomor 2 Tahun 2023",
    "Quarterly Journal of Economics is cited here.",  # tanpa konteks terbit
    "Authors may submit their papers in March 2024.",
    "Received 12 June 2023; accepted 3 December 2023",
])
def test_frequency_negative(text):
    assert s.parse_frequency(text) is None


# ----------------------------------------------------------------- biaya teks

@pytest.mark.parametrize("text,expected", [
    ("Article Processing Charge: IDR 750,000", "Rp 750.000"),
    ("Biaya publikasi Rp 1 juta per artikel", "Rp 1.000.000"),
    ("Biaya publikasi sebesar 350 ribu rupiah", "Rp 350.000"),
    ("Article Publication: 500000.00 (IDR)", "Rp 500.000"),
    ("APC: USD 50.00 for foreign authors", "USD 50"),
    ("Jurnal ini tidak dipungut biaya publikasi.", "gratis"),
    ("No article processing charges (APC) are required.", "gratis"),
    ("Author Fees\nThis journal is free of charge for authors.", "gratis"),
    ("Penulis tidak dikenakan biaya apapun.", "gratis"),
])
def test_fee_variants(text, expected):
    assert val(s.parse_fee(text)) == expected


@pytest.mark.parametrize("text", [
    "Harga langganan Rp 100.000 per eksemplar",
    "Open access: all articles are free to read and download.",
    "Feel free to send your manuscript.",
    "Fast-track review fee IDR 2.000.000",
    "Seminar registration fee Rp 250.000",
    "Visitors: 1,234,567",
    "Total Rp 5.000 per halaman",
])
def test_fee_negative(text):
    assert s.parse_fee(text) is None


# ------------------------------------------------------------------ URL & dasar

@pytest.mark.parametrize("url,base", [
    ("https://journal.contoh.ac.id/index.php/jpe/index", "https://journal.contoh.ac.id/index.php/jpe"),
    ("https://journal.contoh.ac.id/index.php/jpe/article/view/12", "https://journal.contoh.ac.id/index.php/jpe"),
    ("http://ijece.iaescore.com/index.php/IJECE", "http://ijece.iaescore.com/index.php/IJECE"),
    ("https://jurnal.ugm.ac.id/jkki/about/submissions", "https://jurnal.ugm.ac.id/jkki"),
    ("https://jurnal.ugm.ac.id/jkki/", "https://jurnal.ugm.ac.id/jkki"),
    ("https://ejournal.contoh.id/", "https://ejournal.contoh.id"),
])
def test_derive_base(url, base):
    assert s.derive_base(url) == base


def test_clean_url():
    assert s.clean_url(" https://a.ac.id/index.php/x | http://b ") == "https://a.ac.id/index.php/x"
    assert s.clean_url("ejournal.contoh.ac.id/index.php/abc") == "http://ejournal.contoh.ac.id/index.php/abc"
    assert s.clean_url("-") is None


def test_base_from_links_picks_journal_not_site():
    d = s.parse_html('<a href="/index.php/abc/about">About</a><a href="/index.php/abc/issue/archive">A</a>'
                     '<a href="/index.php/index/login">L</a><a href="https://other.org/x/about">X</a>')
    assert s.base_from_links(d, "https://j.ac.id/", "https://j.ac.id") == "https://j.ac.id/index.php/abc"
    many = s.parse_html('<a href="/index.php/a/about">a</a><a href="/index.php/b/about">b</a>')
    assert s.base_from_links(many, "https://j.ac.id/", "https://j.ac.id") is None


def test_blocked_page_detection():
    assert s.is_blocked_page(s.parse_html("<title>Just a moment...</title>"), "https://x.id/")
    assert s.is_blocked_page(s.parse_html("<p>Login</p>"), "https://x.id/index.php/a/login")
    assert not s.is_blocked_page(doc("ojs3_about_id.html"), "https://x.id/index.php/a/about")


# --------------------------------------------------------- alur crawl (tiruan)

def _site(pages, robots="User-agent: *\nDisallow:\n", log=None):
    def handler(req: httpx.Request):
        if log is not None:
            log.append(str(req.url))
        assert req.method == "GET"
        assert req.headers["user-agent"] == "RahwanaBot/1.0"
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text=robots) if robots is not None else httpx.Response(404)
        hit = pages.get(str(req.url))
        if hit is None:
            return httpx.Response(404, text="nf")
        if isinstance(hit, tuple):  # (status, headers)
            return httpx.Response(hit[0], headers=hit[1])
        return httpx.Response(200, html=hit)
    return httpx.MockTransport(handler)


def _run(jobs, transport, tmp_path):
    out = s.open_out(str(tmp_path / "out.db"))
    asyncio.run(s.run(jobs, out, 1, workers=2, delay=0.0, transport=transport, quiet=True))
    out.row_factory = sqlite3.Row
    return {r["journal_id"]: r for r in out.execute("SELECT * FROM results")}


B = "https://j.contoh.ac.id/index.php/jpe"


def test_crawl_ojs_full_flow(tmp_path):
    log = []
    pages = {
        "https://j.contoh.ac.id/jpe": (301, {"location": B + "/index"}),
        B + "/index": (FIX / "ojs2_editorial_policies.html").read_text()
        .replace("<body>", f'<body><a href="{B}/about">About</a><a href="{B}/article/download/1/2">PDF</a>'),
        B + "/about/submissions": (FIX / "ojs3_submissions_apc.html").read_text(),
        B + "/about/contact": '<html><meta name="generator" content="Open Journal Systems 3">'
                              '<p>Principal Contact</p><p>jpe@contoh.ac.id</p></html>',
    }
    rows = _run([s.Job(1, "S1", "https://j.contoh.ac.id/jpe", ("frequency", "fee", "contact_info"))],
                _site(pages, log=log), tmp_path)
    r = rows[1]
    assert r["status"] == "ok" and r["is_ojs"] == 1 and r["base_url"] == B
    assert r["frequency"] == "2 kali setahun (Juni, Desember)" and r["frequency_src"] == B + "/index"
    assert r["fee"] == "Rp 1.500.000 / USD 100" and r["fee_src"] == B + "/about/submissions"
    assert r["contact_info"] == "jpe@contoh.ac.id" and r["contact_info_src"] == B + "/about/contact"
    assert not any("download" in u or u.endswith(".pdf") for u in log)  # PDF tidak diunduh
    assert log.count("https://j.contoh.ac.id/robots.txt") == 1


def test_crawl_stops_early_when_needed_fields_found(tmp_path):
    log = []
    pages = {B: (FIX / "ojs3_free_and_quarterly.html").read_text()}
    rows = _run([s.Job(2, "S2", B, ("frequency", "fee"))], _site(pages, log=log), tmp_path)
    assert rows[2]["status"] == "ok" and rows[2]["fee"] == "gratis"
    assert [u for u in log if "robots" not in u] == [B]  # tak perlu halaman lain


def test_crawl_respects_robots(tmp_path):
    log = []
    rows = _run([s.Job(3, "S1", B + "/index", ("fee",))],
                _site({B + "/index": "<p>x</p>"}, robots="User-agent: *\nDisallow: /index.php/\n", log=log),
                tmp_path)
    assert rows[3]["status"] == "gagal" and rows[3]["error_type"] == "robots"
    assert log == ["https://j.contoh.ac.id/robots.txt"]


def test_crawl_not_ojs_captcha_and_resume(tmp_path):
    pages = {"https://web.id/": (FIX / "not_ojs_reader_free.html").read_text(),
             "https://cf.id/": "<html><title>Just a moment...</title><div id=cf-chl></div></html>"}
    jobs = [s.Job(4, "S2", "https://web.id/", ("fee",)), s.Job(5, "S2", "https://cf.id/", ("fee",)),
            s.Job(6, "S2", "https://mati.id/", ("fee",))]
    rows = _run(jobs, _site(pages), tmp_path)
    assert rows[4]["status"] == "bukan_ojs" and rows[4]["is_ojs"] == 0
    assert rows[5]["status"] == "gagal" and rows[5]["error_type"] == "captcha_login"
    assert rows[6]["status"] == "gagal" and rows[6]["error_type"] == "url_404"
    assert json.loads(rows[4]["pages"]) == ["https://web.id/"]


def test_load_jobs_pilot_and_needs(tmp_path):
    db = tmp_path / "j.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE journals (id INTEGER PRIMARY KEY, sinta_score TEXT, url TEXT, "
                "frequency TEXT, fee TEXT, contact_info TEXT, nama_jurnal TEXT)")
    rows = [(i, "S1" if i <= 250 else "S2", f"https://j{i % 7}.id/index.php/x{i}",
             None, "gratis" if i % 2 else "", "a@b.id" if i % 3 == 0 else None, f"J{i}") for i in range(1, 501)]
    rows.append((999, "S1", "", None, None, None, "tanpa url"))
    rows.append((998, "S1", "https://x.id", "2 kali setahun", "gratis", "a@x.id", "lengkap"))
    con.executemany("INSERT INTO journals VALUES (?,?,?,?,?,?,?)", rows)
    con.commit()
    jobs = s.load_jobs(str(db), s.TIERS, True, 1, None)
    assert sum(j.sinta == "S1" for j in jobs) == 200 and sum(j.sinta == "S2" for j in jobs) == 100
    assert {999, 998}.isdisjoint(j.id for j in jobs)
    j3 = next(j for j in s.load_jobs(str(db), ("S1",), False, 0, None) if j.id == 3)
    assert j3.need == ("frequency",)  # fee "gratis" & email sudah ada
    assert [j.id for j in s.load_jobs(str(db), s.TIERS, True, 1, None)] == [j.id for j in jobs]  # sampel tetap


def test_crawl_labels_waf_block(tmp_path):
    def handler(req):
        if req.url.host == "waf.id":
            return httpx.Response(403, text="Forbidden")
        return httpx.Response(403, headers={"cf-mitigated": "challenge"}, text="<title>Just a moment...</title>")
    rows = _run([s.Job(7, "S3", "https://waf.id/index.php/a", ("fee",)),
                 s.Job(8, "S3", "https://cf2.id/index.php/a", ("fee",))], httpx.MockTransport(handler), tmp_path)
    assert rows[7]["error_type"] == "diblokir_403"
    assert rows[8]["error_type"] == "captcha_login"


def test_request_count_is_per_journal_with_concurrent_workers(tmp_path):
    """Crawler dipakai bersama; hitungan per jurnal tak boleh ikut request worker lain."""
    log = []
    hosts = [f"https://h{i}.id/index.php/j" for i in range(4)]
    pages = {h: "<html><p>tanpa info</p></html>" for h in hosts}  # bukan OJS: 1 halaman per URL
    rows = _run([s.Job(i, "S1", h, ("fee",)) for i, h in enumerate(hosts)], _site(pages, log=log), tmp_path)
    total = sum(r["requests"] for r in rows.values())
    assert total == len(log)  # robots + halaman, dihitung tepat sekali
    assert all(1 <= r["requests"] <= len(log) // 2 for r in rows.values())


# ------------------------------------------- kasus review PM (fee "gratis")

@pytest.mark.parametrize("name,value,review", [
    ("fee_biotropia_color.html", None, None),                      # biaya gambar warna bukan APC
    ("fee_samarah_budapest.html", None, None),                     # boilerplate Budapest OA
    ("fee_oscm_since.html", "berbayar (nominal tidak disebut)", True),  # dulu gratis, kini APC
    ("fee_script_submission_only.html", "gratis", True),           # hanya submission gratis -> tinjau
    ("fee_tadibuna_publication.html", "Rp 2.000.000", False),      # nominal publikasi menang
    ("fee_jcef_no_apc.html", "gratis", False),                     # tegas: tanpa APC
])
def test_fee_pm_review_cases(name, value, review):
    got = s.parse_fee(doc(name).text)
    assert val(got) == value
    if got:
        assert got.review is review


@pytest.mark.parametrize("text,value,review", [
    ("Article Publication: 0.00 (IDR)", "gratis", False),
    ("Article Submission: 0.00 (IDR)", "gratis", True),
    ("This journal does not charge any fees for publication.", "gratis", False),
    ("Tidak dipungut biaya publikasi.", "gratis", False),
    ("No submission fee.", "gratis", True),
    ("Previously free. Starting 2024 the APC applies.", "berbayar (nominal tidak disebut)", True),
    ("All articles are available without payment to readers.", None, None),
])
def test_fee_free_rules(text, value, review):
    got = s.parse_fee(text)
    assert val(got) == value
    if got:
        assert got.review is review


def test_amount_beats_free_across_pages():
    free = s.Found("gratis", "x", 2)
    strong_amt = s.Found("Rp 1.000.000", "y", 2)
    weak_amt = s.Found("Rp 500.000", "z", 1)
    assert s._better("fee", strong_amt, free) and not strong_amt.review
    assert not s._better("fee", free, s.Found("USD 50", "q", 2))
    assert s._better("fee", weak_amt, s.Found("gratis", "x", 2)) and weak_amt.review  # ragu -> tinjau


def test_review_field_sets_status_and_is_skipped_by_merge(tmp_path):
    pages = {B: (FIX / "fee_script_submission_only.html").read_text()}
    rows = _run([s.Job(3, "S2", B, ("fee",))], _site(pages), tmp_path)
    assert rows[3]["status"] == "tinjau" and rows[3]["tinjau"] == "fee" and rows[3]["fee"] == "gratis"


def test_host_blocking_bot_is_skipped_after_streak(tmp_path):
    log = []

    def handler(req):
        log.append(str(req.url))
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow:\n")
        return httpx.Response(403, headers={"cf-mitigated": "challenge"}, text="<title>Just a moment...</title>")
    jobs = [s.Job(i, "S4", f"https://cf.id/index.php/j{i}", ("fee",)) for i in range(s.BLOCK_AFTER + 3)]
    rows = _run(jobs, httpx.MockTransport(handler), tmp_path)
    assert all(r["status"] == "gagal" and r["error_type"] == "captcha_login" for r in rows.values())
    skipped = [r for r in rows.values() if (r["error"] or "").startswith("dilewati")]
    assert len(skipped) == 3 and all(r["requests"] == 0 for r in skipped)
    assert not any(f"/j{i}" in u for i in range(s.BLOCK_AFTER, s.BLOCK_AFTER + 3) for u in log)


@pytest.mark.parametrize("text,value,review", [
    ("ANALISIS KEBIJAKAN PROGRAM MAKANAN BERGIZI GRATIS PADA SEKOLAH", None, None),   # judul artikel
    ("Free APC for International Authors", "gratis", True),                          # bersyarat
    ("APC waived for authors from low-income countries; no publication fee for members.", "gratis", True),
    ("The Article Processing Charge (APC) has been adjusted from IDR 500,000 to IDR 1,000,000 per article.",
     "Rp 1.000.000", False),
    ("Biaya publikasi naik dari Rp 300.000 menjadi Rp 450.000.", "Rp 450.000", False),
    ("Publication Fee: FREE", "gratis", False),
    ("The original article will remain accessible. Corrections are published free of charge.", None, None),
])
def test_fee_full_run_spotcheck_cases(text, value, review):
    got = s.parse_fee(text)
    assert val(got) == value
    if got:
        assert got.review is review


def test_fee_pm_review3_menu_labels_and_but_payment():
    from scrape_ojs import parse_fee
    menu13 = ("Reviewer Guidelines\nPeer Review Process\nCorrection and Retraction\nOpen Access Policy\n"
              "Publication Ethics\nAuthor Free Charge\nPublication Frequency\nAbout\nAbout the Journal\nSubmissions")
    menu29 = ("Focus and Scope\nPeer Review Process\nPublication Frequency\nOpen Access Policy\nPlagiarism Policy\n"
              "Publication Ethics\nAuthor Free of Charge\nSUBMISSIONS\nOnline Submissions\nAuthor Guidelines")
    assert parse_fee(menu13) is None
    assert parse_fee(menu29) is None
    jce = ("3. User Rights\nJCE (Journal of Childhood Education)'s spirit is to disseminate articles published are "
           "as free as possible but there is a little payment for publication. Under the Creative Commons license")
    got = parse_fee(jce)
    assert got.value == "berbayar (nominal tidak disebut)" and got.review
    # bukan menu: judul + isi, pasangan "kunci: nilai", dan kalimat kebijakan tetap gratis
    for txt in ("About\nArticle Processing Charges\nFree\nThis journal does not charge any fee to authors.",
                "ISSN: 1\nBahasa: Indonesia\nBiaya publikasi: GRATIS\nIndeks: Scholar\nAlamat OAI: x",
                "Language: English\nmore info\nAPC: Free (publishing)\nmore info\nPublisher:",
                "Author Fees\nThis journal charges no fees for article processing and publication."):
        got = parse_fee(txt)
        assert got and got.value == "gratis" and not got.review, txt
    # "namun" sebelum kata gratis bukan "gratis tapi bayar"
    got = parse_fee("Jurnal ini fokus pada sistem informasi namun tak terbatas, serta tidak memungut biaya "
                    "publikasi dari penulis.")
    assert got and got.value == "gratis"


def test_refee_from_evidence_only_changes_new_rule_rows(tmp_path):
    import sqlite3
    import scrape_ojs
    db = tmp_path / "s.db"
    con = scrape_ojs.open_out(str(db))
    menu = ("…Open Access Policy | Publication Ethics | Author Free Charge | Publication Frequency | About | "
            "About the Journal | Submissions…")
    rows = [(1, "ok", "frequency,fee", "2 kali setahun", "gratis", menu),
            (2, "ok", "fee", None, "gratis", menu),
            (3, "ok", "fee", None, "gratis", "Author Fees | This journal charges no fees for article processing."),
            (4, "ok", "fee", None, "gratis", "x | articles published are as free as possible but there is a "
                                             "little payment for publication. y")]
    for jid, st, need, freq, fee, ev in rows:
        con.execute("INSERT INTO results (journal_id, status, need, frequency, fee, fee_src, fee_evidence) "
                    "VALUES (?,?,?,?,?,?,?)", (jid, st, need, freq, fee, "http://x", ev))
    con.commit()
    con.close()
    assert [c[0] for c in scrape_ojs.refee_from_evidence(str(db))] == [1, 2, 4]
    assert sqlite3.connect(db).execute("SELECT COUNT(*) FROM results WHERE fee='gratis'").fetchone()[0] == 4
    scrape_ojs.refee_from_evidence(str(db), apply=True)
    got = {r[0]: r[1:] for r in sqlite3.connect(db).execute(
        "SELECT journal_id, status, fee, fee_evidence, tinjau FROM results")}
    assert got[1] == ("ok", None, None, None)
    assert got[2] == ("tidak_ditemukan", None, None, None)
    assert got[3][1] == "gratis"
    assert got[4][:2] == ("tinjau", "berbayar (nominal tidak disebut)") and got[4][3] == "fee"
    assert scrape_ojs.refee_from_evidence(str(db)) == []


def test_fee_pm_review3_sample_followups():
    from scrape_ojs import parse_fee
    fokus = ("Article Processing Charges\nEvery article submitted to FOKUS does not charge authors for article "
             "submission (No Submission Fee). However, to cover production costs, it will charge an article "
             "publication fee.")
    pcd = ("Processing Charge\nThis journal does not charge any fees for article submission. However, for "
           "publication... read more")
    for t in (fokus, pcd):
        got = parse_fee(t)
        assert got.value == "berbayar (nominal tidak disebut)" and got.review, t
    jjkk = ("Open Access Policies\nPublishing in JJKK is free of charges. However, we have found that more and more "
            "papers have ignored the standard of writing.")
    assert parse_fee(jjkk).value == "gratis" and not parse_fee(jjkk).review
    reader = ("semua karya tulis yang telah terpublikasi dapat diakses secara gratis tanpa imbalan biaya yang harus "
              "dikeluarkan oleh user atau lembaga.")
    assert parse_fee(reader) is None
    ojs_default = ("Article Publication: 0.00 (IDR)\nIf this paper is accepted for publication, you will be asked "
                   "to pay an Article Publication Fee to cover publications costs.")
    got = parse_fee(ojs_default)
    assert got.value == "gratis" and got.review
    ok_zero = ("Article Publication: 0.00 (IDR)\nNO Article Publication Fee will be charged for publications costs.")
    got = parse_fee(ok_zero)
    assert got.value == "gratis" and not got.review


def test_fee_pm_review3_contradictions_are_review():
    from scrape_ojs import parse_fee
    jpk = ("Author Fees\nThis journal charges the following author fees.\nArticle Publication: 0.00 (IDR)\n"
           "To accompanying the open access policy, JPK applies new policy for the article processing fee")
    got = parse_fee(jpk)
    assert got.value == "gratis" and got.review
    jkp = ("Article Processing Charge (APCs)\nArticle Processing Charges is free, IDR.500.000. allows people to "
           "access the full text versions of the articles.")
    got = parse_fee(jkp)
    assert got.value == "Rp 500.000" and got.review
    assert parse_fee("Article Processing Charge: IDR.750.000").value == "Rp 750.000"


def test_fee_pm_review3_second_sample_cases():
    from scrape_ojs import parse_fee
    paid = [
        "Article Publication Fee\nSubmission free\nProcessing Free\nPublishing 250.000\nOnce the paper is accepted",
        ("APC model. Submitting a manuscript and undergoing peer review is completely free of charge. A flat fee "
         "applies only if the manuscript is formally accepted for publication."),
    ]
    for t in paid:
        got = parse_fee(t)
        assert got and got.value == "berbayar (nominal tidak disebut)" and got.review, t
    none = [
        "Author will receive one free copy of publication and will be charged if additional copy is requested.",
        ("Royalties\nBeing an open access journal and disseminating articles for free under the Creative Commons "
         "license term mentioned, author(s) are aware that the journal entitles the author(s) to no royalties."),
        "Accepted articles will be published online and the article can be downloaded for free (free of charge).",
    ]
    for t in none:
        assert parse_fee(t) is None, t
    ok = ("Submission & Publication Fees\nThere are no submission and publication fees for Authors (free of charge).\n"
          "Scope\nThis journal accepts articles about Pharmacy Practice.")
    got = parse_fee(ok)
    assert got.value == "gratis" and not got.review


def test_fee_open_access_journal_no_apc_still_free():
    from scrape_ojs import parse_fee
    for t in ("Access and author charges\nImmediate open access; no article processing charges",
              "JVHS is an open-access journal and does not charge article publication charge (APC) for submitting.",
              "Open access · No publication fees",
              "This journal is open access and does not charge a fee for submission or publication.",
              "DIAMOND OPEN ACCESS\nTANPA BIAYA PUBLIKASI\nSEJAK 2021\nTentang Jurnal"):
        got = parse_fee(t)
        assert got and got.value == "gratis", t
    assert parse_fee("Semua konten artikel dapat diakses dan diunduh secara gratis, tanpa dipungut biaya.") is None


def test_fee_pm_review3_third_sample_cases():
    from scrape_ojs import parse_fee
    review = [
        "Article Processing Charge (APC) for Abroad Author (International Authors) : Free: 0.00 (USD)",
        ("Article Processing Cost is FREE for manuscript submitted by overseas author/s. Manuscript written by "
         "Indonesian author/s collaborated"),
        "Publication Opportunities & Awards\nBest Article 1-10\nWill be published in EDUMATIKA with Free Fee Publication",
        "effective starting from Vol. 16, No. 1 (May 2027) with Free APC (IDR 0).",
        "For the 2027 issues (Volume 8, Nos. 1, 2, 3, and 4), publication in JAT is free of charge, there are no APCs.",
    ]
    for t in review:
        got = parse_fee(t)
        assert got and got.value == "gratis" and got.review, t
    got = parse_fee("The APC is charged only after a manuscript has been formally accepted for publication. "
                    "The journal follows a strict policy of no submission fees.")
    assert got.value == "berbayar (nominal tidak disebut)" and got.review
    assert parse_fee("The paper is available on the journal webpage, and free of charge for download.") is None
    got = parse_fee("Publication Fee: Naskah yang diterbitkan oleh Manutech tidak dipungut biaya (free of charge).")
    assert got.value == "gratis" and not got.review


def test_fee_royalties_creative_commons_not_fee():
    from scrape_ojs import parse_fee, _free_vetoed
    t = ("6. Royalties\nBeing an open accessed journal and disseminating articles for free under the Creative "
         "Commons license term mentioned, author(s) aware that the journal entitles the author(s) to no royalties "
         "and no fees.")
    assert parse_fee(t) is None
    trunc = ("6. Royalties\nBeing an open accessed journal and disseminating articles for free under the Creative "
             "Commons license term mentioned, author(s) aware that Psikoislamika")
    assert _free_vetoed(trunc)
    assert not _free_vetoed("Author Fees\nThis journal charges no fees for article processing.")
    got = parse_fee("Author Fees\nThis journal charges no fees for article processing and publication.")
    assert got.value == "gratis" and not got.review


def test_refee_truncated_royalty_evidence_is_cleared(tmp_path):
    import sqlite3
    import scrape_ojs
    db = tmp_path / "s.db"
    con = scrape_ojs.open_out(str(db))
    ev = ("…author. | 6. Royalties | Being an open accessed journal and disseminating articles for free under the "
          "Creative Commons license term mentioned, author(s) aware that Psikoislamika…")
    con.execute("INSERT INTO results (journal_id, status, need, frequency, fee, fee_src, fee_evidence) "
                "VALUES (1,'ok','frequency,fee','2 kali setahun','gratis','http://x',?)", (ev,))
    con.commit()
    con.close()
    assert scrape_ojs.refee_from_evidence(str(db), apply=True) == [(1, "gratis", None, None)]
    assert sqlite3.connect(db).execute("SELECT status, fee FROM results").fetchone() == ("ok", None)
