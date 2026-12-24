"""Lengkapi frequency / fee / contact_info jurnal SINTA dari situs OJS resminya.

Hasil ditulis ke DB terpisah (default scrape_ojs.db), TIDAK ke jurnal.db.
jurnal.db hanya dibuka read-only. Gabungkan nanti lewat merge_scrape.py.

    python scrape_ojs.py --pilot              # 200 S1 + 100 S2 (sampel acak tetap)
    python scrape_ojs.py --tiers S1,S2,S3     # run penuh per tier (tunggu izin PM)
    python scrape_ojs.py --report             # statistik, 20 contoh acak, perkiraan waktu
    python scrape_ojs.py --retry-failed ...   # ulangi baris berstatus gagal

Bisa dilanjutkan: jurnal yang sudah punya baris di scrape_ojs.db dilewati.
Status per jurnal: ok, tidak_ditemukan, bukan_ojs, gagal.

Etika: robots.txt dihormati (termasuk Crawl-delay), 1 request bersamaan per host,
jeda >= 1,5 detik per host, maksimal --workers host sekaligus, timeout 15 detik,
1 kali retry, User-Agent generik tanpa data pribadi, hanya GET halaman HTML publik
(PDF/berkas lain tidak diunduh, halaman login/CAPTCHA dilewati). Verifikasi SSL
tetap aktif; sertifikat rusak dicatat sebagai gagal ssl.
"""
from __future__ import annotations

import argparse
import asyncio
import contextvars
import json
import random
import re
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

USER_AGENT = "RahwanaBot/1.0"
UA_TOKEN = "RahwanaBot"
TIMEOUT = 15.0
HOST_DELAY = 1.5
JITTER = 0.5
MAX_BYTES = 2_000_000
MAX_CRAWL_DELAY = 60
DEAD_AFTER = 3  # kegagalan koneksi berturut-turut sebelum host dianggap mati
FIELDS = ("frequency", "fee", "contact_info")
BLOCK_AFTER = 5  # setelah 5 jurnal berturut-turut kena captcha/403 di satu host, sisanya dilewati
BLOCK_KINDS = ("captcha_login", "diblokir_403")
TIERS = ("S1", "S2", "S3", "S4", "S5")
PAGES = ("/about", "/about/submissions", "/about/editorialPolicies",
         "/about/contact", "/about/journalSponsorship")

# --------------------------------------------------------------------------- teks


class _Extract(HTMLParser):
    SKIP = {"script", "style", "noscript", "template", "svg"}
    BLOCK = {"p", "div", "br", "li", "tr", "td", "th", "h1", "h2", "h3", "h4", "h5",
             "h6", "section", "article", "header", "footer", "ul", "ol", "table",
             "dd", "dt", "blockquote", "nav", "aside", "form", "option", "title", "hr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.links: list[str] = []
        self.mailtos: list[str] = []
        self.generator = ""
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in self.SKIP:
            self._skip += 1
        elif tag == "meta" and (a.get("name") or "").lower() == "generator":
            self.generator = a.get("content") or ""
        elif tag == "a" and a.get("href"):
            href = a["href"].strip()
            if href.lower().startswith("mailto:"):
                self.mailtos.append(href[7:].split("?")[0])
            else:
                self.links.append(href)
        if tag in self.BLOCK:
            self.parts.append("\n")

    handle_startendtag = handle_starttag

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


@dataclass
class Doc:
    text: str
    links: list[str]
    mailtos: list[str]
    generator: str
    raw: str


def parse_html(html: str) -> Doc:
    p = _Extract()
    try:
        p.feed(html)
        p.close()
    except Exception:  # HTML rusak: pakai yang sudah terbaca
        pass
    text = "".join(p.parts).replace("\xa0", " ").replace("\u200b", "")
    lines = (re.sub(r"[ \t\r\f\v]+", " ", ln).strip() for ln in text.split("\n"))
    text = "\n".join(ln for ln in lines if ln)
    return Doc(text, p.links, p.mailtos, p.generator, html)


def snippet(text: str, start: int, end: int, pad: int = 120) -> str:
    s = text[max(0, start - pad):end + pad].replace("\n", " | ")
    s = re.sub(r"\s+", " ", s).strip()
    return (("…" if start > pad else "") + s + ("…" if end + pad < len(text) else ""))[:400]


@dataclass
class Found:
    value: str
    evidence: str
    score: int = 1
    review: bool = False  # ragu -> status "tinjau", tidak ikut merge


# ------------------------------------------------------------------- frekuensi

_NUMW = {"dua belas": 12, "satu": 1, "sekali": 1, "one": 1, "once": 1, "dua": 2, "two": 2,
         "twice": 2, "tiga": 3, "three": 3, "thrice": 3, "empat": 4, "four": 4, "lima": 5,
         "five": 5, "enam": 6, "six": 6, "tujuh": 7, "seven": 7, "delapan": 8,
         "eight": 8, "sepuluh": 10, "ten": 10, "twelve": 12}
_NUM = r"(\d{1,2}|" + "|".join(sorted(_NUMW, key=len, reverse=True)) + r")"
_PAREN = r"(?:\s*\(\s*(?:\d{1,2}|[a-z]+)\s*\))?"
_YEAR = r"(?:setahun|tahun|years?|annum|annually|yearly)\b(?!\s*\d{4})"
_PREP = r"(?:(?:dalam|in|per|a|an|each|every|setiap|tiap|within|for|satu|one)\s+){0,3}"

_FREQ_STRONG = [
    # "2 kali setahun", "two (2) issues per year", "dua nomor dalam satu tahun"
    re.compile(_NUM + _PAREN + r"\s+(?:kali|times|issues?|nomor|edisi|terbitan|numbers?|editions?)" + _PAREN
               + r"(?:\s*/\s*|\s+" + _PREP + r")" + _YEAR, re.I),
    # "setahun 2 kali", "setiap tahun sebanyak dua nomor"
    re.compile(r"(?:setahun|per\s+tahun|dalam\s+(?:satu\s+)?tahun|(?:se)?tiap\s+tahun)\s+"
               r"(?:sebanyak\s+|terbit\s+)?" + _NUM + _PAREN
               + r"\s+(?:kali|nomor|edisi|terbitan)\b", re.I),
    # "twice a year", "twice yearly", "semi-annual"
    re.compile(r"(twice)\s+(?:(?:a|per|each|every|in\s+a)\s+)?(?:year|annually|yearly)\b"
               r"|(semi[- ]?annual(?:ly)?|bi[- ]?annual(?:ly)?)\b", re.I),
]
_FREQ_WEAK = [
    (re.compile(r"\bquarterly\b|\btri(?:wulan|bulan)(?:an)?\b|(?:every|setiap|tiap)\s+(?:three|3|tiga)\s+(?:months|bulan)"
                r"|(?:tiga|3)\s+bulan\s+sekali", re.I), 4),
    (re.compile(r"\bbi[- ]?monthly\b|(?:every|setiap|tiap)\s+(?:two|2|dua)\s+(?:months|bulan)|(?:dua|2)\s+bulan\s+sekali", re.I), 6),
    (re.compile(r"(?:every|setiap|tiap)\s+(?:six|6|enam)\s+(?:months|bulan)|(?:enam|6)\s+bulan\s+sekali"
                r"|\bsemester(?:an)?\b|\bper\s+semester\b|\bsetiap\s+semester\b", re.I), 2),
    (re.compile(r"(?:every|setiap|tiap)\s+(?:four|4|empat)\s+(?:months|bulan)|(?:empat|4)\s+bulan\s+sekali"
                r"|\bcaturwulan(?:an)?\b|\btri-?annual(?:ly)?\b", re.I), 3),
    (re.compile(r"\bfour[- ]?monthly\b", re.I), 3),
    (re.compile(r"\btri[- ]?monthly\b|\bthree[- ]?monthly\b", re.I), 4),
    (re.compile(r"(?<![\w-])monthly\b|\bbulanan\b|(?:every|setiap|tiap)\s+(?:month|bulan)\b(?!\s+[A-Z])", re.I), 12),
    (re.compile(r"(?<!volume )(?<!volumes )(?<!issue )(?<!issues )\bannually\b|(?<![\w-])yearly\b|\bonce\s+a\s+year\b|\bsetahun\s+sekali\b|\bsekali\s+setahun\b"
                r"|\btahunan\b", re.I), 1),
]
_FREQ_CTX = re.compile(r"frequen|frekuensi|periodicity|terbit|published|publishes|issued|"
                       r"diterbitkan|penerbitan|appears", re.I)

_MONTHS = {
    1: ("Januari", "January", "Jan"), 2: ("Februari", "Pebruari", "February", "Feb", "Peb"),
    3: ("Maret", "March", "Mar"), 4: ("April", "Apr"), 5: ("Mei", "May"),
    6: ("Juni", "June", "Jun"), 7: ("Juli", "July", "Jul"),
    8: ("Agustus", "August", "Aug", "Agu", "Agt", "Ags"),
    9: ("September", "Sept", "Sep"), 10: ("Oktober", "October", "Oct", "Okt"),
    11: ("November", "Nopember", "Nov", "Nop"), 12: ("Desember", "December", "Dec", "Des"),
}
_MONTH_OF = {name.lower(): n for n, names in _MONTHS.items() for name in names}
_ID_MONTH = {n: names[0] for n, names in _MONTHS.items()}
# Nama bulan harus berhuruf kapital (supaya "may" kata kerja tidak terbaca Mei).
_MONTH_RE = re.compile(
    r"(?<![\w-])(" + "|".join(sorted({x for v in _MONTHS.values() for x in v}, key=len, reverse=True))
    + r"|" + "|".join(sorted({x.upper() for v in _MONTHS.values() for x in v if len(x) > 3}, key=len, reverse=True))
    + r")\.?(?![\w])")
_MONTH_LIST = re.compile(
    r"(?:terbit|published|publishes|diterbitkan|issued|frequency|frekuensi)\b[^.\n]{0,60}?"
    r"(?<![\w-])((?:%(m)s)(?:\s*(?:,|dan|and|&|/|serta)\s*(?:%(m)s))+)(?![\w-])(?!\s*,?\s*\d{4})"
    % {"m": "|".join(sorted({x for v in _MONTHS.values() for x in v if len(x) > 3}, key=len, reverse=True))},
    re.I)


_MONTH_RANGE = re.compile(r"(?<![\w-])(?:%s)\.?\s*(?:-|–|—|s\.?\s?d\.?|sampai(?: dengan)?|hingga|to|until)\s*(?:%s)\b"
                          % ((_MONTH_RE.pattern.split("(", 2)[2].rsplit(")", 1)[0],) * 2), re.I)


def _months_near(text: str, start: int, end: int) -> list[int]:
    ls = text.rfind("\n", 0, start) + 1
    le = text.find("\n", end)
    le = len(text) if le < 0 else le
    a, b = max(ls, start - 200), min(le, end + 200)
    if _MONTH_RANGE.search(text, a, b):
        return []  # "Januari-Juni dan Juli-Desember" = periode, bukan bulan terbit
    out = []
    for m in _MONTH_RE.finditer(text, a, b):
        after = text[m.end():m.end() + 8]
        before = text[max(0, m.start() - 4):m.start()]
        if re.match(r"\s*,?\s*\d{4}", after) or re.search(r"\d\s*$", before):
            continue  # tanggal ("12 Juni 2023"), bukan jadwal terbit
        n = _MONTH_OF[m[1].lower()]
        if n not in out:
            out.append(n)
    return sorted(out)


def _num(word: str) -> int | None:
    w = re.sub(r"\s+", " ", word.lower())
    n = int(w) if w.isdigit() else _NUMW.get(w)
    return n if n and 1 <= n <= 24 else None


def fmt_frequency(n: int, months: list[int] | None = None) -> str:
    s = f"{n} kali setahun"
    if months and len(months) == n:
        s += " (" + ", ".join(_ID_MONTH[m] for m in months) + ")"
    return s


def parse_frequency(text: str) -> Found | None:
    """Teks halaman -> "2 kali setahun (Juni, Desember)" + bukti, atau None."""
    hits = []  # (prioritas, posisi, n, start, end)
    for rx in _FREQ_STRONG:
        for m in rx.finditer(text):
            g = next(x for x in m.groups() if x)
            n = 2 if re.match(r"twice|semi|bi", g, re.I) else _num(g)
            if n:
                ctx = _FREQ_CTX.search(text, max(0, m.start() - 150), m.end() + 30)
                ss = max(text.rfind(c, 0, m.start()) for c in ".\n") + 1
                past = bool(re.search(r"\b(?:19|20)\d{2}\b", text[ss:m.start()]))
                hits.append(((0 if ctx else 1) + (0.5 if past else 0), m.start(), n, m.start(), m.end()))
    for rx, n in _FREQ_WEAK:
        for m in rx.finditer(text):
            ls = text.rfind("\n", 0, m.start()) + 1
            if _FREQ_CTX.search(text, max(0, ls - 60, m.start() - 150), m.end() + 30):
                hits.append((2, m.start(), n, m.start(), m.end()))
    if hits:
        _, _, n, s, e = min(hits)
        return Found(fmt_frequency(n, _months_near(text, s, e)), snippet(text, s, e))
    m = _MONTH_LIST.search(text)
    if m:
        months = _months_near(text, m.start(1), m.end(1))
        if 2 <= len(months) <= 12:
            return Found(fmt_frequency(len(months), months), snippet(text, m.start(), m.end()))
    return None


# ---------------------------------------------------------------------- biaya

_AMOUNT = re.compile(
    r"(?<![\w$])(?P<pre>Rp\.?|IDR\.?|USD|US\s?\$|\$)\s*(?P<num>\d[\d.,]*\d|\d)(?:\s*(?P<mul>ribu|rb|juta|k)\b)?(?:,-|\.-)?"
    r"|(?<![\w.,])(?P<num2>\d[\d.,]*\d|\d)\s*(?P<mul2>ribu|juta)?\s*\(?(?P<suf>IDR|USD|rupiah|Rupiah)\b\)?",
)
_AMOUNT_OLD = re.compile(
    r"(?<![\w$])(?P<pre>Rp\.?|IDR|USD|US\s?\$|\$)\s*(?P<num>\d[\d.,]*\d|\d)(?:\s*(?P<mul>ribu|rb|juta|k)\b)?(?:,-|\.-)?"
    r"|(?<![\w.,])(?P<num2>\d[\d.,]*\d|\d)\s*(?P<mul2>ribu|juta)?\s*\(?(?P<suf>IDR|USD|rupiah|Rupiah)\b\)?",
)
_FEE_KW = re.compile(
    r"article processing charges?|processing charges?|processing fees?|\bAPCs?\b|author(?:'s)? fees?|author charges?|"
    r"publication fees?|publishing fees?|publication charges?|submission fees?|article publication|"
    r"article submission|biaya|\bfees?\b|\bcharges?\b|kontribusi|pembayaran|payment", re.I)
_FEE_STRONG = re.compile(
    r"article processing|processing (?:charge|fee)|\bAPCs?\b|publication (?:fee|charge)|publishing fee|"
    r"article publication|biaya (?:publikasi|penerbitan|pemrosesan|proses|artikel)|kontribusi penulis", re.I)
_FEE_EXCL = re.compile(
    r"langganan|subscri|eksemplar|cetak|\bprint|hard ?copy|reprint|offprint|ongkos kirim|shipping|postage|"
    r"per halaman|per page|halaman tambahan|additional page|extra page|exceed|kelebihan|fast[- ]?track|"
    r"percepatan|proofread|translat|terjemah|turnitin|plagiarism|seminar|conference|konferensi|registrasi|"
    r"registration|workshop|pelatihan|membership|keanggotaan|denda|withdraw|penarikan|pembatalan|donasi|donation",
    re.I)
_FREE = re.compile(
    r"free of charges?|free of cost|\bno (?:article processing |submission |publication |publishing |author )?"
    r"(?:fees?|charges?|apcs?|costs?)\b|without (?:any )?(?:fees?|charges?|costs?|payment)|"
    r"(?:does|do|did|will) not (?:charge|require any (?:fee|payment)|impose)|(?:doesn't|don't|won't) charge|"
    r"\bno cost\b|tidak (?:di)?(?:pungut|kenakan|kenai|dikenakan|dipungut|dikenai|memungut|mengenakan|membebankan|ada|"
    r"perlu membayar|membayar|dibebankan|dibebani|dipungutkan)\s+(?:biaya|pembayaran|apapun|sepeser|apc)|"
    r"tanpa (?:dipungut |dikenakan )?biaya|bebas biaya|\bgratis\b|\bfree\b|zero (?:fees?|apc)|"
    r"(?:fee|charge|biaya|apc)s?\s*[:=]?\s*(?:rp\.?|idr|usd|\$)?\s*0(?:[.,]0+)?\b(?![\d.,])", re.I)
_FREE_NEG = re.compile(r"not free|bukan gratis|tidak gratis|feel free|free to (?:read|access|download|use|share)|"
                       r"free(?:ly)? (?:access|available|accessible|download)|\bfree\s+(?:full|online)", re.I)
_FEE_CORE = re.compile(r"\bfees?\b|charge|\bapcs?\b|biaya|bayar|payment|\bcost|free of charge", re.I)
_READER = re.compile(r"\bread|access|akses|unduh|download|\bbaca|pembaca|available|tersedia|\busers?\b|"
                     r"\bpublic\b|publik", re.I)
_AUTHOR = re.compile(r"author|penulis|submission|submit|publication|publikasi|processing|penerbitan|naskah|"
                     r"manuscript|artikel|article", re.I)
# Konteks biaya PUBLIKASI/APC (bukan sekadar submission).
_PUB_CTX = re.compile(r"article processing|processing (?:charges?|fees?)|\bapcs?\b|publication|publishing|"
                      r"\bpublish|author(?:'s)? (?:fees?|charges?)|publikasi|penerbitan|\bterbit|"
                      r"biaya (?:pemrosesan|proses)", re.I)
# Boilerplate open access (Budapest, "freely available", "without payment"...): bukan soal APC.
_OA_BOILER = re.compile(r"budapest|open access initiative|for the sake of inquiry|scientists and scholars|"
                        r"public good|freely available|free availability|without (?:financial|legal|technical)|"
                        r"\breaders?\b|pembaca", re.I)
_COLOR = re.compile(r"colou?r|figures?\b|gambar|warna|illustrations?|ilustrasi|photo|"
                    r"correction|erratum|errata|retraction|corrigend|koreksi|ralat|pencabutan", re.I)
_PAST = re.compile(r"\bhad no\b|\b(?:was|were) (?:free|no)\b|previously|formerly|sebelumnya|dahulu|"
                   r"(?:until|before|sampai|hingga) \d{4}|first \d+ years", re.I)
_NOW = re.compile(r"\bsince\b|\bnow\b|\bappl(?:y|ies)\b|starting|currently|from \d{4}|\bmulai|\bsejak|"
                  r"saat ini|\bkini\b|berlaku", re.I)
# Gratis bersyarat (hanya penulis asing, waiver, diskon, edisi tertentu) -> tinjau, bukan gratis
_PARTIAL = re.compile(r"\bfor (?:all )?(?:international|foreign|overseas|selected|invited|certain|the first|first)\b|"
                      r"\bwaiv|discount|diskon|potongan|keringanan|\bpenulis (?:asing|luar negeri)|"
                      r"\buntuk (?:edisi|volume|terbitan) (?:pertama|ini)|special issue|edisi khusus|\bpromo", re.I)
_AUTHOR_FREE = re.compile(r"\bauthors?\b|penulis", re.I)  # "tidak memungut biaya apa pun dari penulis"
_SUBMIT_ONLY = re.compile(r"submission|submit|pengiriman naskah|penyerahan|unggah", re.I)
# "free as possible but there is a little payment" -> berbayar, nominal tidak disebut
# (dicari SETELAH kata gratis di kalimat yang sama)
_BUT_PAY = re.compile(r"^[^.!?\n]{0,60}?\b(?:but|however|though|although|except|namun|tetapi|tapi|kecuali)\b"
                      r"[^.!?\n]{0,120}?\b(?:pay(?:s|ment|ing)?|bayar|membayar|pembayaran|biaya|kontribusi|fees?|"
                      r"charges?|costs?)\b", re.I)
# kalimat SESUDAHNYA membalik: "No submission fee. However, it will charge an article publication fee"
_NEXT_BUT = re.compile(r"^[\s.!?)\]]{0,4}(?:however|but|nevertheless|namun|tetapi|akan tetapi|meskipun demikian)\b"
                       r"[^\n]{0,200}?(?:\bpay|\bbayar|biaya|kontribusi|\bfees?\b|\bcharges?\b|\bcosts?\b|"
                       r"\bfor publication|\bpublikasi)", re.I)
# "Article Publication: 0.00 (IDR) ... you will be asked to pay an Article Publication Fee" (teks bawaan OJS)
_ASKED_PAY = re.compile(r"asked to pay|will be charged|akan dikenakan|wajib membayar|harus membayar|diminta membayar",
                        re.I)
_NEG_WORD = re.compile(r"\b(?:no|not|tidak|tanpa|free|gratis)\b", re.I)
_AUTHOR_B = re.compile(r"\bauthor|\bpenulis|\bsubmission|\bsubmit|\bpublication|\bpublikasi|\bprocessing|"
                       r"\bpenerbitan|\bnaskah|\bmanuscript|\bartikel|\barticle", re.I)
# kalimat/baris SESUDAHNYA mengenakan biaya: "A flat fee applies only if accepted", "Publishing 250.000"
_NEXT_PAY = re.compile(r"(?:\bfees?\b|\bcharges?\b|\bapcs?\b|biaya|kontribusi)[^.!?\n]{0,60}?"
                       r"(?:\bappl(?:y|ies)\b|\bwill be charged|\bis charged|dikenakan|berlaku)|"
                       r"(?:\bpay|membayar|bayar)\b[^.!?\n]{0,40}?(?:\bfees?\b|\bcharges?\b|biaya)|"
                       r"^(?:publishing|publication|publikasi|penerbitan)(?: fees?| charges?| biaya)?\s*:?\s*"
                       r"(?:rp\.?\s*|idr\s*)?\d{2,3}[.,]\d{3}\b", re.I | re.M)
_EXCL_NEW = re.compile(r"\bcop(?:y|ies)\b|eksemplar|royalt|creative commons|\bcc[- ]by\b", re.I)  # "one free copy", "no royalties"
_READ_FREE = re.compile(r"(?:download|read|(?<!open )(?<!open-)(?<!OPEN )access|diakses|dibaca|diunduh|unduh|baca)\w*[^.!?\n]{0,25}$", re.I)
# gratis bersyarat/berbatas waktu yang lolos _PARTIAL -> tinjau
_PARTIAL_NEW = re.compile(r"\boverseas\b|\babroad\b|\b(?:international|foreign) authors?\b|best article|\baward|"
                          r"penghargaan|terbaik|\beffective (?:starting )?(?:from )?(?:vol|\d|[A-Z][a-z]+ \d{4})|\bfor the \d{4}\b|\bin \d{4}\b|"
                          r"\buntil (?:\d|the end|[A-Z][a-z]+ \d{4})|\b(?:hingga|sampai) (?:\d|akhir)|\b(?:in|for) \d{4} (?:and|or|-)|\bmulai (?:vol|edisi|tahun|terbitan)|"
                          r"\b(?:untuk|pada) (?:edisi|terbitan|tahun) \d{4}", re.I)
_PREV_PAY = re.compile(r"(?:\bapcs?\b|processing charge|publication fee|biaya publikasi)[^.!?\n]{0,80}?"
                       r"(?:\bis charged|\bwill be charged|dikenakan|\bappl(?:y|ies)\b)", re.I)
_NEW_FEE_RULES = True  # False hanya untuk refee_from_evidence (membandingkan aturan lama vs baru)


def _menu_label(text: str, ss: int, se: int) -> bool:
    """Baris pendek di tengah daftar baris pendek lain (menu sidebar/navigasi), mis.
    "Publication Ethics\nAuthor Free Charge\nPublication Frequency": bukan pernyataan kebijakan."""
    words = lambda t: len(t.split())  # noqa: E731
    line = text[ss:se].strip()
    if not line or words(line) > 6 or re.search(r"[.!?:;]\s*$", line):
        return False
    kv = re.match(r"([^:]{1,40}):\s*\S", line)  # "APC: Free" / "Biaya publikasi: GRATIS" = pernyataan
    if kv and _FEE_KW.search(kv.group(1)):
        return False
    before = [x for x in text[max(0, ss - 400):ss].split("\n")[:-1] if x.strip()][-2:]
    after = [x for x in text[se:se + 400].split("\n")[1:] if x.strip()][:2]
    if len(before) < 2 or len(after) < 2:
        return False
    if _FEE_KW.search(before[-1]):  # "Article Processing Charges\nFree": judul + isi, bukan menu
        return False
    return all(words(x) <= 6 and not _AMOUNT.search(x) for x in before + after)


_USD_NUM = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:[.,]\d{1,2})?")


def _amount(m: re.Match) -> tuple[str, int] | None:
    """Match _AMOUNT -> ("IDR"|"USD", nilai bulat) ; None kalau bukan nominal wajar."""
    cur = (m["pre"] or m["suf"] or "").upper().replace(" ", "").rstrip(".")
    num = m["num"] or m["num2"]
    mul = (m["mul"] or m["mul2"] or "").lower()
    if cur in ("USD", "US$", "$"):
        if not _USD_NUM.fullmatch(num):
            return None
        dec = re.search(r"[.,](\d{1,2})$", num)
        n = int(re.sub(r"\D", "", num[:dec.start()] if dec else num) or 0)
        return ("USD", n) if n <= 5000 else None
    if cur not in ("RP", "IDR", "RUPIAH"):
        return None
    if mul:
        base = float(num.replace(".", "").replace(",", ".")) if re.fullmatch(r"\d+(?:[.,]\d+)?", num) else None
        if base is None:
            return None
        n = int(base * (1_000_000 if mul == "juta" else 1000))
    else:
        dec = re.search(r"[.,]\d{2}$", num) if re.search(r"\d[.,]\d{3}", num) or len(num) > 5 else None
        if re.fullmatch(r"\d+[.,]0{1,2}", num):  # "500000.00", "0.00"
            dec = re.search(r"[.,]0{1,2}$", num)
        n = int(re.sub(r"\D", "", num[:dec.start()] if dec else num) or 0)
    if n == 0:
        return ("IDR", 0)
    return ("IDR", n) if 10_000 <= n <= 50_000_000 else None


def fmt_amount(cur: str, n: int) -> str:
    return f"USD {n:,}" if cur == "USD" else f"Rp {n:,}".replace(",", ".")


def parse_fee(text: str) -> Found | None:
    """Teks halaman -> "Rp 500.000" / "USD 50" / "gratis" + bukti, atau None.
    Hanya dari pernyataan eksplisit dekat kata kunci biaya publikasi."""
    amounts = []  # (kuat?, posisi, cur, n, start, end)
    for m in (_AMOUNT if _NEW_FEE_RULES else _AMOUNT_OLD).finditer(text):
        ls = text.rfind("\n", 0, m.start()) + 1
        le = text.find("\n", m.end())
        le = len(text) if le < 0 else le
        line = text[ls:le]
        pre = text[max(0, m.start() - 250):m.start()]
        if not (_FEE_KW.search(pre) or _FEE_KW.search(line)):
            continue
        # pengecualian (langganan, fast-track, per halaman, ...) hanya di baris yang sama
        if _FEE_EXCL.search(text[max(ls, m.start() - 120):min(le, m.end() + 60)]):
            continue
        a = _amount(m)
        if a:
            strong = bool(_FEE_STRONG.search(text[max(0, m.start() - 250):m.end()]))
            if a[1] == 0:  # nol: harus jelas biaya publikasi di baris yang sama
                strong = bool(_FEE_STRONG.search(text[ls:m.end()]))
            amounts.append((strong, m.start(), *a, m.start(), m.end()))
    nonzero = [x for x in amounts if x[3] > 0]
    # "adjusted from IDR 500,000 to IDR 1,000,000" / "dari Rp X menjadi Rp Y" -> hanya nilai baru
    stale = {i for i in range(len(nonzero) - 1)
             if re.fullmatch(r"\s*(?:to|into|menjadi|ke|->|→)\s*", text[nonzero[i][5]:nonzero[i + 1][4]], re.I)
             and re.search(r"(?:from|dari|semula)\s*$", text[max(0, nonzero[i][4] - 12):nonzero[i][4]], re.I)}
    nonzero = [x for i, x in enumerate(nonzero) if i not in stale]
    if nonzero:
        if any(x[0] for x in nonzero):
            nonzero = [x for x in nonzero if x[0]]
        vals = list(dict.fromkeys(fmt_amount(x[2], x[3]) for x in nonzero))[:3]
        s, e = nonzero[0][4], nonzero[-1][5] if len(nonzero) > 1 and nonzero[-1][5] - nonzero[0][4] < 300 else nonzero[0][5]
        # "Article Processing Charges is free, IDR.500.000" -> bertentangan, tinjau
        a0 = nonzero[0]
        ss0 = max(text.rfind(c, 0, a0[4]) for c in "!?\n") + 1
        clash = _NEW_FEE_RULES and bool(re.search(r"\bfree\b|\bgratis\b", text[ss0:a0[4]], re.I))
        return Found(" / ".join(vals), snippet(text, s, e), 1 if clash else 2 if a0[0] else 1, review=clash)
    zero_strong = [x for x in amounts if x[0]]
    if zero_strong:  # "Article Publication: 0.00 (IDR)"
        z = zero_strong[0]
        after = text[z[5]:z[5] + 300]
        contra = _NEW_FEE_RULES and (any(_ASKED_PAY.search(x) and not _NEG_WORD.search(x)
                                         for x in re.split(r"(?<=[.!?\n])", after))
                                     or bool(re.search(r"new policy|applies (?:a )?new|kebijakan baru", after, re.I)))
        if _NEW_FEE_RULES:
            zl = text[text.rfind("\n", 0, z[4]) + 1:z[5]]
            contra = contra or bool(_PARTIAL.search(zl) or _PARTIAL_NEW.search(zl))
        return Found("gratis", snippet(text, z[4], z[5]), 1 if contra else 2, review=contra)
    weak = paid_later = None
    for m in _FREE.finditer(text):
        ss = max(text.rfind(c, 0, m.start()) for c in ".!?\n") + 1
        se = min([i for i in (text.find(c, m.end()) for c in ".!?\n") if i >= 0] or [len(text)])
        sent = text[ss:se]
        if _FREE_NEG.search(sent) or _FEE_EXCL.search(sent) or _COLOR.search(sent):
            continue
        if _OA_BOILER.search(sent) and not _FEE_STRONG.search(sent):
            continue
        if _NEW_FEE_RULES and (_menu_label(text, ss, se) or _EXCL_NEW.search(sent)
                               or re.search(r"royalt", text[max(0, ss - 60):ss], re.I)
                               or ((_READ_FREE.search(text[ss:m.start()]) or re.match(
                                   r"\s*(?:for|to) (?:download|read|access)", text[m.end():m.end() + 20], re.I))
                                   and re.fullmatch(
                                   r"free(?: of charges?)?|gratis|tanpa (?:dipungut |dikenakan )?biaya|no cost",
                                   m.group().strip(), re.I))):
            continue
        nxt = text[se:se + 260]
        nxt1 = re.split(r"(?<=[.!?])\s|\n", nxt.lstrip(" .!?\n"), maxsplit=1)[0]
        nxt_lines = "\n".join(x.strip() for x in nxt.split("\n")[1:4])
        pss = max(text.rfind(c, 0, max(0, ss - 1)) for c in ".!?\n") + 1
        prev = text[pss:ss]
        if _NEW_FEE_RULES and _PREV_PAY.search(prev) and not (_NEG_WORD.search(prev) or _FREE.search(prev)):
            paid_later = paid_later or snippet(text, pss, se)
            continue
        if _NEW_FEE_RULES and (_BUT_PAY.search(text[m.end():se]) or (
                _NEXT_BUT.search(nxt) and not _FREE.search(nxt.split("\n")[0][:200])) or (
                _NEXT_PAY.search(nxt1) and not _NEG_WORD.search(nxt1)) or (
                _NEXT_PAY.search(nxt_lines) and re.search(r"^(?:publishing|publication|publikasi|penerbitan)",
                                                           nxt_lines, re.I | re.M))):
            paid_later = paid_later or snippet(text, m.start(), se)
            continue
        heading = text[max(0, ss - 120):ss]
        if _PAST.search(sent):  # "had no fee ... Since 2020 applies APC" -> justru berbayar
            after = text[se:se + 300]
            if (_NOW.search(after) or _NOW.search(sent)) and (_FEE_CORE.search(sent + after)
                                                               or _FEE_STRONG.search(sent + after)):
                paid_later = paid_later or snippet(text, m.start(), min(len(text), se + 200))
            continue
        if not (_FEE_CORE.search(sent) or _FEE_STRONG.search(heading)):
            continue
        if _READER.search(sent) and not (_AUTHOR_B if _NEW_FEE_RULES else _AUTHOR).search(sent):
            continue
        author_all = _AUTHOR_FREE.search(sent) and not _SUBMIT_ONLY.search(sent)
        if _PARTIAL.search(sent) or (_NEW_FEE_RULES and (_PARTIAL_NEW.search(
                text[max(text.rfind("\n", 0, m.start()) + 1, m.start() - 150):se]) or re.search(
                r"best article|\baward|penghargaan|terbaik", text[max(0, ss - 120):ss], re.I))):
            weak = weak or snippet(text, m.start(), m.end())
            continue
        if _PUB_CTX.search(sent) or _FEE_STRONG.search(heading) or author_all:
            return Found("gratis", snippet(text, m.start(), m.end()), 2)
        weak = weak or snippet(text, m.start(), m.end())  # mis. hanya submission yang gratis
    if paid_later:
        return Found("berbayar (nominal tidak disebut)", paid_later, 1, review=True)
    if weak:
        return Found("gratis", weak, 1, review=True)
    if amounts:  # nol tapi tak jelas biaya apa (mis. hanya "Article Submission: 0.00")
        return Found("gratis", snippet(text, amounts[0][4], amounts[0][5]), 1, review=True)
    return None


# ---------------------------------------------------------------------- email

_EMAIL = re.compile(r"(?<![\w.+-])[A-Za-z0-9][A-Za-z0-9._%+-]*@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_EMAIL_CTX = re.compile(r"principal contact|support contact|kontak|contact|e-?mail|surel|editor|redaksi|"
                        r"correspondence|korespondensi|sekretariat|secretariat", re.I)
_BAD_DOMAIN = {"example.com", "domain.com", "email.com", "sfu.ca", "pkp.sfu.ca", "yourdomain.com",
               "sentry.io", "wixpress.com", "mail.com", "yourjournal.com", "journal.com", "company.com"}
_BAD_TLD = {"png", "jpg", "jpeg", "gif", "svg", "webp", "css", "js", "php", "html"}


def _ok_email(e: str) -> bool:
    local, _, dom = e.lower().rpartition("@")
    return bool(local) and dom not in _BAD_DOMAIN and dom.rsplit(".", 1)[-1] not in _BAD_TLD \
        and not re.match(r"no-?reply|donotreply|do-not-reply|mailer-daemon|postmaster|abuse@", local)


def parse_email(doc: Doc, contact_page: bool = False) -> Found | None:
    """Email redaksi. Diterima kalau dari tautan mailto, dari halaman kontak,
    atau dekat kata "contact/email/editor/redaksi"."""
    text = re.sub(r"\s*[\[(]\s*(?:at|et)\s*[\])]\s*", "@", doc.text, flags=re.I)
    text = re.sub(r"(?<=\w)\s*[\[(]\s*(?:dot|titik)\s*[\])]\s*(?=\w)", ".", text, flags=re.I)
    cands = {}  # email -> (score, urutan, bukti)
    for i, raw in enumerate(doc.mailtos):
        e = raw.strip().strip(".").lower()
        if _EMAIL.fullmatch(e) and _ok_email(e):
            pos = text.lower().find(e)
            ev = snippet(text, pos, pos + len(e), 80) if pos >= 0 else f"mailto:{e}"
            cands.setdefault(e, (3 if contact_page else 2, i, ev))
    for m in _EMAIL.finditer(text):
        e = m[0].strip(".").lower()
        if not _ok_email(e):
            continue
        pl = text.rfind("\n", 0, max(0, text.rfind("\n", 0, m.start())))  # awal baris sebelumnya
        ctx = bool(_EMAIL_CTX.search(text, max(0, pl + 1, m.start() - 100), m.start()))
        score = 3 if contact_page else (2 if ctx else 1)
        prev = cands.get(e)
        if not prev or prev[0] < score:
            cands[e] = (score, 1000 + m.start() if not prev else prev[1], snippet(text, m.start(), m.end(), 80))
    good = sorted((v[0], -v[1], e, v[2]) for e, v in cands.items() if v[0] >= 2)
    if not good:
        return None
    top = good[-1][0]
    best = [g for g in reversed(good) if g[0] == top][:2]
    return Found(" / ".join(g[2] for g in best), best[0][3], top)


# ------------------------------------------------------------------- deteksi

_OJS_MARK = re.compile(r"open journal systems|pkp_structure|/lib/pkp/|pkp_brand_footer|pkp_page_|"
                       r"index\.php/index/user|ojs/plugins|\bpkp-lib\b|plugins/themes/", re.I)
_CAPTCHA = re.compile(r"cf-chl|challenge-platform|<title>\s*just a moment|attention required! \| cloudflare|"
                      r"/aes\.js|slowaes|ddos-guard|sucuri website firewall|imunify360|"
                      r"please enable (?:javascript|cookies) (?:and|to) ", re.I)
_OJS_SUB = re.compile(r"/(?:index|about(?:/.*)?|issue/.*|article/.*|user/.*|login(?:/.*)?|search(?:/.*)?|"
                      r"announcement(?:/.*)?|information/.*|navigationMenu/.*|pages/.*|catalog/.*)$", re.I)
_BASE_FROM_LINK = re.compile(r"^(https?://[^?#]+?)/(?:about|issue/archive|issue/current|search/search|"
                             r"user/register|login|information/authors|announcement)(?:[/?#]|$)", re.I)


def is_ojs(doc: Doc) -> bool:
    return "open journal systems" in doc.generator.lower() or bool(_OJS_MARK.search(doc.raw[:300_000]))


def is_blocked_page(doc: Doc, url: str) -> bool:
    path = urlsplit(url).path.lower()
    if re.search(r"/(?:login|signin|user/register)(?:/|$)", path):
        return True
    if _CAPTCHA.search(doc.raw[:50_000]):
        return True
    return "captcha" in doc.raw[:200_000].lower() and len(doc.text) < 1500


def clean_url(raw: str | None) -> str | None:
    m = re.search(r"https?://[^\s|,;\"'<>]+", raw or "", re.I)
    if not m:
        m = re.search(r"(?<![\w@.])(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/[^\s|,;\"'<>]*)?", raw or "", re.I)
        return ("http://" + m[0]) if m else None
    return m[0].rstrip(".)")


def derive_base(url: str) -> str:
    """URL jurnal -> akar jurnal OJS (tempat /about dsb.)."""
    parts = urlsplit(url)
    path = re.sub(r"/+", "/", parts.path)
    m = re.match(r"^(.*?/index\.php/[^/]+)", path)
    if m and not m[1].endswith("/index.php/index"):
        path = m[1]
    else:
        path = _OJS_SUB.sub("", path.rstrip("/"))
    return f"{parts.scheme}://{parts.netloc}{path.rstrip('/')}"


def base_from_links(doc: Doc, page_url: str, guess: str) -> str | None:
    host = urlsplit(page_url).netloc.lower()
    cnt = Counter()
    for href in doc.links:
        absu = urljoin(page_url, href)
        if urlsplit(absu).netloc.lower() != host:
            continue
        m = _BASE_FROM_LINK.match(absu)
        if m and not m[1].endswith("/index.php/index"):
            cnt[m[1].rstrip("/")] += 1
    if not cnt:
        return None
    g = guess.rstrip("/").lower()
    for b, _ in cnt.most_common():
        if b.lower() == g or b.lower().split("://", 1)[1] == g.split("://", 1)[1]:
            return b
    related = [b for b, _ in cnt.most_common() if b.lower().split("://", 1)[1].startswith(g.split("://", 1)[1])]
    if len(related) == 1:
        return related[0]
    if len(cnt) == 1:
        return next(iter(cnt))
    return None  # banyak jurnal (indeks situs), tak bisa dipastikan


# ------------------------------------------------------------------ crawler


class FetchError(Exception):
    def __init__(self, kind: str, detail: str = ""):
        super().__init__(f"{kind}: {detail}"[:300])
        self.kind = kind
        self.detail = detail[:300]


CONN_KINDS = {"timeout", "dns", "koneksi", "ssl"}


def classify(exc: Exception) -> str:
    s = f"{type(exc).__name__} {exc}".lower()
    if isinstance(exc, httpx.TimeoutException) or "timed out" in s:
        return "timeout"
    if "ssl" in s or "certificate" in s or "tls" in s:
        return "ssl"
    if "name or service" in s or "getaddrinfo" in s or "nodename" in s or "no address" in s \
            or "temporary failure in name" in s:
        return "dns"
    if isinstance(exc, (httpx.ConnectError, httpx.RemoteProtocolError, httpx.ReadError,
                        httpx.WriteError, httpx.ProxyError)):
        return "koneksi"
    if isinstance(exc, httpx.TooManyRedirects):
        return "redirect"
    if isinstance(exc, (httpx.InvalidURL, httpx.UnsupportedProtocol)):
        return "url_rusak"
    return "lain"


@dataclass
class Host:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    last: float = 0.0
    delay: float = HOST_DELAY
    robots: RobotFileParser | None = None
    robots_done: bool = False
    robots_err: FetchError | None = None
    block_kind: str = "robots"  # label kalau robots melarang: robots | diblokir_403 | captcha_login | robots_5xx
    fails: int = 0
    dead: FetchError | None = None


def _cf_challenge(headers: dict) -> bool:
    return (headers.get("cf-mitigated") or "").lower() == "challenge"


@dataclass
class Page:
    url: str
    status: int
    doc: Doc | None


# Hitungan request per jurnal: Crawler dipakai bersama oleh banyak worker, jadi
# selisih cr.requests ikut menghitung request worker lain. ContextVar = per task.
_JOB_REQS: contextvars.ContextVar[list | None] = contextvars.ContextVar("_JOB_REQS", default=None)


class Crawler:
    def __init__(self, client: httpx.AsyncClient, delay: float = HOST_DELAY, jitter: float = JITTER):
        self.client = client
        self.delay = delay
        self.jitter = jitter
        self.hosts: dict[str, Host] = defaultdict(lambda: Host(delay=self.delay))
        self.requests = 0

    def host(self, url: str) -> tuple[str, Host]:
        p = urlsplit(url)
        key = f"{p.scheme}://{p.netloc.lower()}"
        return key, self.hosts[key]

    async def _raw(self, url: str, want_body: bool = True) -> tuple[int, dict, str | None]:
        """Satu GET (dengan 1 retry), 1 bersamaan per host, berjeda."""
        _, h = self.host(url)
        if h.dead:
            raise h.dead
        last_exc = None
        for attempt in range(2):
            async with h.lock:
                wait = h.last + h.delay + random.uniform(0, self.jitter) - time.monotonic()
                if wait > 0:
                    await asyncio.sleep(wait)
                try:
                    self.requests += 1
                    cnt = _JOB_REQS.get()
                    if cnt is not None:
                        cnt[0] += 1
                    async with self.client.stream("GET", url) as r:
                        ctype = r.headers.get("content-type", "").lower()
                        body = None
                        if want_body is True and r.status_code < 300 and (
                                "html" in ctype or "xml" in ctype or not ctype):
                            buf = bytearray()
                            async for chunk in r.aiter_bytes():
                                buf += chunk
                                if len(buf) > MAX_BYTES:
                                    break
                            enc = r.charset_encoding or "utf-8"
                            try:
                                body = bytes(buf).decode(enc, errors="replace")
                            except LookupError:
                                body = bytes(buf).decode("utf-8", errors="replace")
                        elif want_body == "text" and r.status_code < 300:
                            buf = bytearray()
                            async for chunk in r.aiter_bytes():
                                buf += chunk
                                if len(buf) > 500_000:
                                    break
                            body = bytes(buf).decode("utf-8", errors="replace")
                        status, headers = r.status_code, dict(r.headers)
                except Exception as exc:  # noqa: BLE001
                    kind = classify(exc)
                    last_exc = FetchError(kind, str(exc) or type(exc).__name__)
                    if kind in CONN_KINDS:
                        h.fails += 1
                        if h.fails >= DEAD_AFTER:
                            h.dead = FetchError(kind, "host dianggap mati: " + last_exc.detail)
                    if kind in ("timeout", "koneksi") and attempt == 0:
                        continue
                    raise last_exc
                finally:
                    h.last = time.monotonic()
            h.fails = 0
            if (status >= 500 or status == 429) and attempt == 0:
                continue
            return status, headers, body
        raise last_exc or FetchError("lain")

    async def robots(self, url: str) -> RobotFileParser | None:
        key, h = self.host(url)
        if not h.robots_done:
            h.robots_done = True
            try:
                status, rh, body = await self._raw(key + "/robots.txt", want_body="text")
            except FetchError as e:
                h.robots_err = e
                raise
            rp = RobotFileParser()
            if status in (401, 403):  # situs menolak bot (stdlib: larang semua)
                rp.disallow_all = True
                h.block_kind = "captcha_login" if _cf_challenge(rh) else "diblokir_403"
            elif status >= 500:
                rp.disallow_all = True
                h.block_kind = "robots_5xx"
            elif status >= 400 or body is None:
                rp.allow_all = True
            else:
                rp.parse(body.splitlines())
            cd = rp.crawl_delay(UA_TOKEN) if not (rp.allow_all or rp.disallow_all) else None
            if cd:
                if float(cd) > MAX_CRAWL_DELAY:
                    rp.disallow_all = True
                else:
                    h.delay = max(h.delay, float(cd))
            h.robots = rp
        if h.robots_err:
            raise h.robots_err
        return h.robots

    async def get(self, url: str) -> Page:
        for _ in range(6):
            if re.search(r"\.(?:pdf|docx?|xlsx?|pptx?|zip|rar|jpe?g|png|gif)(?:[?#]|$)", url, re.I) \
                    or "/download/" in url.lower():
                raise FetchError("bukan_html", url)
            rp = await self.robots(url)
            if not rp.can_fetch(UA_TOKEN, url):
                raise FetchError(self.host(url)[1].block_kind, url)
            status, headers, body = await self._raw(url)
            if status in (301, 302, 303, 307, 308) and headers.get("location"):
                url = urljoin(url, headers["location"])
                continue
            if status >= 400:
                kind = ("captcha_login" if _cf_challenge(headers) else "diblokir_403") if status in (401, 403) \
                    else "url_404" if status in (404, 410) else f"http_{status // 100}xx"
                raise FetchError(kind, f"{status} {url}")
            if body is None:
                raise FetchError("bukan_html", headers.get("content-type", "")[:60])
            return Page(url, status, parse_html(body))
        raise FetchError("redirect", url)


# ---------------------------------------------------------------- per jurnal


@dataclass
class Job:
    id: int
    sinta: str
    url: str
    need: tuple[str, ...]


def _better(field: str, new: Found, old: Found) -> bool:
    if field == "fee":
        n_amt, o_amt = new.value[:1] in "RU", old.value[:1] in "RU"  # "Rp ..." / "USD ..."
        if n_amt != o_amt and not (new.review and old.review):
            # nominal > 0 menang atas "gratis"; tapi nominal lemah melawan gratis tegas -> tinjau
            amt, other = (new, old) if n_amt else (old, new)
            if amt.score < 2 and not other.review:
                amt.review = True
            return n_amt
    return (not new.review, new.score) > (not old.review, old.score)


def _have(found, f) -> bool:
    return f in found and not found[f][0].review


def _norm(u: str) -> str:
    p = urlsplit(u)
    return f"{p.netloc.lower()}{p.path.rstrip('/')}".removesuffix("/index")


async def scrape_journal(cr: Crawler, job: Job) -> dict:
    t0, r0 = time.monotonic(), _JOB_REQS.set([0])
    res = {"journal_id": job.id, "sinta": job.sinta, "url": job.url, "need": ",".join(job.need),
           "base_url": None, "status": None, "error_type": None, "error": None, "is_ojs": None,
           "pages": []}
    found: dict[str, tuple[Found, str]] = {}
    url = clean_url(job.url)
    if not url:
        res.update(status="gagal", error_type="url_rusak", error=(job.url or "")[:200])
        return _finish(res, found, cr, t0, r0)

    def take(doc: Doc, page_url: str, contact: bool = False):
        for f, fn in (("frequency", lambda: parse_frequency(doc.text)),
                      ("fee", lambda: parse_fee(doc.text)),
                      ("contact_info", lambda: parse_email(doc, contact))):
            got = fn()
            if got and (f not in found or _better(f, got, found[f][0])):
                found[f] = (got, page_url)

    guess = derive_base(url)
    first: Page | None = None
    errors: list[FetchError] = []
    for start in dict.fromkeys([url, guess]):
        try:
            first = await cr.get(start)
            res["pages"].append(first.url)
            break
        except FetchError as e:
            errors.append(e)
            if e.kind in CONN_KINDS or e.kind == "robots":
                break
    if first is None:
        e = errors[-1]
        res.update(status="gagal", error_type=e.kind, error=e.detail)
        return _finish(res, found, cr, t0, r0)
    if is_blocked_page(first.doc, first.url):
        res.update(status="gagal", error_type="captcha_login", error=first.url)
        return _finish(res, found, cr, t0, r0)

    ojs = is_ojs(first.doc)
    res["is_ojs"] = int(ojs)
    take(first.doc, first.url)
    if not ojs:
        res["status"] = ("ok" if any(_have(found, f) for f in job.need) else
                         "tinjau" if any(f in found for f in job.need) else "bukan_ojs")
        if res["status"] in ("ok", "tinjau"):
            res["error_type"] = "bukan_ojs"
        return _finish(res, found, cr, t0, r0)

    base = base_from_links(first.doc, first.url, derive_base(first.url)) or derive_base(first.url)
    res["base_url"] = base
    seen = {_norm(first.url)}
    todo = [base + "/index"] + [base + p for p in PAGES]
    page_err = Counter()
    for purl in todo:
        if all(_have(found, f) for f in job.need):
            break
        if purl.endswith("/about/contact") and "contact_info" not in job.need:
            continue
        if _norm(purl) in seen:
            continue
        seen.add(_norm(purl))
        try:
            pg = await cr.get(purl)
        except FetchError as e:
            page_err[e.kind] += 1
            if e.kind in CONN_KINDS:
                break
            continue
        if _norm(pg.url) in seen and _norm(pg.url) != _norm(purl):
            continue
        seen.add(_norm(pg.url))
        res["pages"].append(pg.url)
        if is_blocked_page(pg.doc, pg.url):
            page_err["captcha_login"] += 1
            continue
        take(pg.doc, pg.url, contact=purl.endswith("/about/contact"))
    if any(_have(found, f) for f in job.need):
        res["status"] = "ok"
    elif any(f in found for f in job.need):
        res["status"] = "tinjau"
    else:
        res["status"] = "tidak_ditemukan"
    if page_err:
        res["error"] = json.dumps(page_err, sort_keys=True)
    return _finish(res, found, cr, t0, r0)


def _free_vetoed(text: str) -> bool:
    """Ada kata gratis di bukti, dan SEMUA kalimatnya kini ditolak aturan pengecualian baru
    (royalti/lisensi/Creative Commons/salinan, menu navigasi)."""
    hits = list(_FREE.finditer(text))
    if not hits:
        return False
    for m in hits:
        ss = max(text.rfind(c, 0, m.start()) for c in ".!?\n") + 1
        se = min([i for i in (text.find(c, m.end()) for c in ".!?\n") if i >= 0] or [len(text)])
        if not (_EXCL_NEW.search(text[ss:se]) or re.search(r"royalt", text[max(0, ss - 60):ss], re.I)
                or _menu_label(text, ss, se)):
            return False
    return True


def refee_from_evidence(path: str = "scrape_ojs.db", apply: bool = False) -> list[tuple]:
    """Parse ulang fee="gratis" dari bukti tersimpan (tanpa request). HTML halaman tidak disimpan,
    jadi hanya potongan bukti (+-120 karakter) yang bisa dibaca ulang; " | " dikembalikan jadi baris.
    -> daftar (journal_id, lama, baru, tinjau_baru)."""
    con = sqlite3.connect(path)
    changes = []
    for jid, fee, ev, tinjau, status, need in con.execute(
            "SELECT journal_id, fee, fee_evidence, tinjau, status, need FROM results WHERE fee = 'gratis'").fetchall():
        txt = (ev or "").strip("…").replace(" | ", "\n")
        old_rev = "fee" in (tinjau or "").split(",")
        global _NEW_FEE_RULES
        _NEW_FEE_RULES = False
        try:
            before = parse_fee(txt)
        finally:
            _NEW_FEE_RULES = True
        got = parse_fee(txt)
        # hanya ubah kalau ATURAN BARU yang membuat beda (potongan bukti lebih pendek dari halaman asli)
        if before is None and got is None and _free_vetoed(txt):
            pass  # potongan terpotong tak bisa diparse ulang, tapi kalimat gratisnya kini jelas ditolak
        elif before == got or before is None or before.value != fee:
            continue
        if got and got.value == fee and got.review == old_rev:
            continue
        tj = [f for f in (tinjau or "").split(",") if f and f != "fee"] + (["fee"] if got and got.review else [])
        changes.append((jid, fee, got.value if got else None, ",".join(tj) or None))
        if apply:
            fields = [f for f in FIELDS if f in (need or "").split(",")]
            row = dict(zip(FIELDS, con.execute(f"SELECT {','.join(FIELDS)} FROM results WHERE journal_id=?",
                                               (jid,)).fetchone()))
            row["fee"] = got.value if got else None
            have = [f for f in fields if row[f] and f not in tj]
            new_status = status if status not in ("ok", "tinjau") else (
                "ok" if have else "tinjau" if any(row[f] for f in fields) else "tidak_ditemukan")
            con.execute("UPDATE results SET fee=?, fee_src=CASE WHEN ? IS NULL THEN NULL ELSE fee_src END, "
                        "fee_evidence=CASE WHEN ? IS NULL THEN NULL ELSE fee_evidence END, tinjau=?, status=? "
                        "WHERE journal_id=?", (row["fee"], row["fee"], row["fee"], ",".join(tj) or None,
                                               new_status, jid))
    con.commit()
    con.close()
    return changes


def _finish(res, found, cr, t0, r0) -> dict:
    for f in FIELDS:
        got = found.get(f)
        res[f], res[f + "_src"], res[f + "_evidence"] = (got[0].value, got[1], got[0].evidence) if got else (None,) * 3
    res["tinjau"] = ",".join(f for f in FIELDS if f in found and found[f][0].review) or None
    cnt = _JOB_REQS.get()
    res["requests"] = cnt[0] if cnt is not None else 0
    if r0 is not None:
        _JOB_REQS.reset(r0)
    res["elapsed"] = round(time.monotonic() - t0, 2)
    res["pages"] = json.dumps(res["pages"])
    return res


# -------------------------------------------------------------------- DB

SCHEMA = """
CREATE TABLE IF NOT EXISTS results (
    journal_id INTEGER PRIMARY KEY,
    sinta TEXT, url TEXT, base_url TEXT, need TEXT,
    status TEXT NOT NULL,            -- ok | tinjau | tidak_ditemukan | bukan_ojs | gagal
    error_type TEXT, error TEXT, is_ojs INTEGER,
    frequency TEXT, frequency_src TEXT, frequency_evidence TEXT,
    fee TEXT, fee_src TEXT, fee_evidence TEXT,
    contact_info TEXT, contact_info_src TEXT, contact_info_evidence TEXT,
    pages TEXT, requests INTEGER, elapsed REAL, run_id INTEGER,
    tinjau TEXT,                     -- kolom yang ragu (dipisah koma); tidak ikut merge
    scraped_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY, args TEXT, started_at TEXT, finished_at TEXT,
    journals INTEGER, requests INTEGER, wall_seconds REAL, workers INTEGER, delay REAL
);
"""
COLS = ("journal_id", "sinta", "url", "base_url", "need", "status", "error_type", "error", "is_ojs",
        "frequency", "frequency_src", "frequency_evidence", "fee", "fee_src", "fee_evidence",
        "contact_info", "contact_info_src", "contact_info_evidence", "pages", "requests", "elapsed", "run_id", "tinjau")


def open_out(path: str) -> sqlite3.Connection:
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    if "tinjau" not in {r[1] for r in con.execute("PRAGMA table_info(results)")}:  # db lama
        con.execute("ALTER TABLE results ADD COLUMN tinjau TEXT")
    return con


def save(con: sqlite3.Connection, res: dict, run_id: int):
    res = {**res, "run_id": run_id}
    con.execute(f"INSERT OR REPLACE INTO results ({','.join(COLS)}) VALUES ({','.join('?' * len(COLS))})",
                [res.get(c) for c in COLS])
    con.commit()


def _empty(v) -> bool:
    return v is None or not str(v).strip()


def load_jobs(src_db: str, tiers, pilot: bool, seed: int, limit: int | None) -> list[Job]:
    con = sqlite3.connect(f"file:{src_db}?mode=ro", uri=True)
    rows = con.execute("SELECT id, sinta_score, url, frequency, fee, contact_info FROM journals "
                       "WHERE sinta_score IN (%s) ORDER BY id" % ",".join("?" * len(tiers)), tiers).fetchall()
    con.close()
    jobs = []
    for id_, s, url, *vals in rows:
        need = tuple(f for f, v in zip(FIELDS, vals) if _empty(v))
        if need and not _empty(url):
            jobs.append(Job(id_, s, url.strip(), need))
    if pilot:
        rnd = random.Random(seed)
        out = []
        for tier, n in (("S1", 200), ("S2", 100)):
            pool = [j for j in jobs if j.sinta == tier]
            out += rnd.sample(pool, min(n, len(pool)))
        jobs = out
    if limit:
        jobs = jobs[:limit]
    return jobs


def host_key(url: str) -> str:
    u = clean_url(url) or url
    return urlsplit(u).netloc.lower() or u


async def run(jobs: list[Job], out: sqlite3.Connection, run_id: int, workers: int, delay: float,
              transport: httpx.AsyncBaseTransport | None = None, quiet: bool = False) -> int:
    groups: dict[str, list[Job]] = defaultdict(list)
    for j in jobs:
        groups[host_key(j.url)].append(j)
    queue: asyncio.Queue = asyncio.Queue()
    for _, g in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        queue.put_nowait(g)
    total, done = len(jobs), 0
    stat = Counter()
    limits = httpx.Limits(max_connections=workers * 2, max_keepalive_connections=workers)
    async with httpx.AsyncClient(
            headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1",
                     "Accept-Language": "id,en;q=0.8"},
            timeout=httpx.Timeout(TIMEOUT), follow_redirects=False, limits=limits,
            transport=transport, verify=True) as client:
        cr = Crawler(client, delay=delay, jitter=JITTER if delay >= 1 else 0)

        async def worker():
            nonlocal done
            while True:
                try:
                    group = queue.get_nowait()
                except asyncio.QueueEmpty:
                    return
                streak, kind = 0, None  # blokir bot berturut-turut di host ini
                for job in group:
                    if streak >= BLOCK_AFTER:
                        # host jelas menolak bot: hormati, jangan kirim request lagi
                        res = _finish({"journal_id": job.id, "sinta": job.sinta, "url": job.url,
                                       "need": ",".join(job.need), "status": "gagal", "error_type": kind,
                                       "error": f"dilewati: host memblokir bot ({BLOCK_AFTER}x berturut-turut)",
                                       "pages": []}, {}, cr, time.monotonic(), None)
                        res["requests"] = 0
                        save(out, res, run_id)
                        done += 1
                        stat[res["status"]] += 1
                        continue
                    try:
                        res = await scrape_journal(cr, job)
                    except Exception as exc:  # noqa: BLE001 - satu jurnal rusak tak boleh hentikan run
                        res = _finish({"journal_id": job.id, "sinta": job.sinta, "url": job.url,
                                       "need": ",".join(job.need), "status": "gagal", "error_type": "lain",
                                       "error": f"{type(exc).__name__}: {exc}"[:300], "pages": []},
                                      {}, cr, time.monotonic(), None)
                    if res["error_type"] in BLOCK_KINDS and res["status"] == "gagal":
                        streak, kind = streak + 1, res["error_type"]
                    else:
                        streak = 0
                    save(out, res, run_id)
                    done += 1
                    stat[res["status"]] += 1
                    if not quiet and (done % 10 == 0 or done == total):
                        print(f"[{done}/{total}] " + ", ".join(f"{k} {v}" for k, v in sorted(stat.items())),
                              flush=True)

        await asyncio.gather(*(worker() for _ in range(min(workers, len(groups)) or 1)))
        return cr.requests


# ------------------------------------------------------------------ laporan


def report(out_path: str, src_db: str, samples: int, seed: int, workers: int, delay: float):
    con = sqlite3.connect(f"file:{out_path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    rows = con.execute("SELECT * FROM results").fetchall()
    runs = con.execute("SELECT * FROM runs ORDER BY id").fetchall()
    if not rows:
        print("Belum ada hasil.")
        return
    src = sqlite3.connect(f"file:{src_db}?mode=ro", uri=True)
    names = dict(src.execute("SELECT id, nama_jurnal FROM journals"))
    print(f"== {len(rows)} jurnal ==")
    by_tier = Counter(r["sinta"] for r in rows)
    print("Per tier:", dict(sorted(by_tier.items())))
    print("\nStatus:")
    for k, v in Counter(r["status"] for r in rows).most_common():
        print(f"  {k:16} {v:5}  ({v / len(rows):.0%})")
    print("\nJenis kegagalan (status gagal):")
    for k, v in Counter(r["error_type"] for r in rows if r["status"] == "gagal").most_common():
        print(f"  {k:16} {v:5}")
    print("\nTingkat temuan per kolom (ditemukan / kolom yang masih kosong):")
    reach = [r for r in rows if r["status"] != "gagal"]
    for f in FIELDS:
        need = [r for r in rows if f in (r["need"] or "").split(",")]
        need_r = [r for r in reach if f in (r["need"] or "").split(",")]
        got = [r for r in need if r[f]]
        print(f"  {f:13} {len(got):4}/{len(need):4} = {len(got) / max(1, len(need)):.0%} semua"
              f" | {len(got) / max(1, len(need_r)):.0%} dari situs yang terjangkau")
        if f in ("frequency", "fee"):
            vals = Counter(r[f] for r in got)
            print("      terbanyak:", "; ".join(f"{v} ×{n}" for v, n in vals.most_common(6)))
    for t in sorted(by_tier):
        sub = [r for r in rows if r["sinta"] == t]
        print(f"  {t}: " + ", ".join(
            f"{f} {sum(1 for r in sub if r[f] and f in (r['need'] or ''))}/"
            f"{sum(1 for r in sub if f in (r['need'] or ''))}" for f in FIELDS))

    pool = [(r, f) for r in rows for f in FIELDS if r[f] and f in (r["need"] or "").split(",")]
    rnd = random.Random(seed)
    pick = rnd.sample(pool, min(samples, len(pool)))
    print(f"\n== {len(pick)} contoh acak (seed {seed}) ==")
    for i, (r, f) in enumerate(pick, 1):
        print(f"{i:2}. #{r['journal_id']} {r['sinta']} {names.get(r['journal_id'], '?')[:70]}")
        print(f"    {f} = {r[f]}")
        print(f"    sumber: {r[f + '_src']}")
        print(f"    bukti : {r[f + '_evidence']}")

    reqs = sum(r["requests"] or 0 for r in rows)
    busy = sum(r["elapsed"] or 0 for r in rows)
    print(f"\n== Waktu ==\nrequest total {reqs}, rata-rata {reqs / len(rows):.1f}/jurnal, "
          f"{busy / max(1, reqs):.2f} detik/request (termasuk jeda per host)")
    for ru in runs:
        if ru["wall_seconds"]:
            print(f"run #{ru['id']}: {ru['journals']} jurnal, {ru['requests']} request, "
                  f"{ru['wall_seconds'] / 60:.1f} menit, workers {ru['workers']}")
    done = {r["journal_id"] for r in rows}
    rest = [j for j in load_jobs(src_db, TIERS, False, 0, None) if j.id not in done]
    sec_per_j = busy / len(rows)
    hosts = Counter(host_key(j.url) for j in rest)
    loads = sorted((n * sec_per_j for n in hosts.values()), reverse=True)
    lanes = [0.0] * workers
    for x in loads:
        lanes[lanes.index(min(lanes))] += x
    biggest = hosts.most_common(5)
    print(f"Sisa S1–S5: {len(rest)} jurnal di {len(hosts)} host; host terbesar: "
          + ", ".join(f"{h} ({n})" for h, n in biggest))
    print(f"Perkiraan run penuh dengan {workers} worker: ~{max(lanes) / 3600:.1f} jam "
          f"(batas bawah karena host terbesar: {loads[0] / 3600:.1f} jam)" if loads else "Tidak ada sisa.")


# --------------------------------------------------------------------- main


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="jurnal.db", help="jurnal.db sumber (dibuka read-only)")
    ap.add_argument("--out", default="scrape_ojs.db")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--pilot", action="store_true", help="200 jurnal S1 + 100 jurnal S2 acak")
    g.add_argument("--tiers", help="mis. S1,S2,S3,S4,S5 (run penuh)")
    g.add_argument("--report", action="store_true")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--seed", type=int, default=20261224)
    ap.add_argument("--workers", type=int, default=15)
    ap.add_argument("--delay", type=float, default=HOST_DELAY)
    ap.add_argument("--samples", type=int, default=20)
    ap.add_argument("--retry-failed", action="store_true", help="ulangi baris berstatus gagal")
    a = ap.parse_args(argv)
    if a.delay < 1.0:
        ap.error("--delay minimal 1 detik")
    if not 1 <= a.workers <= 20:
        ap.error("--workers 1..20")
    if a.report:
        report(a.out, a.db, a.samples, a.seed, a.workers, a.delay)
        return
    tiers = TIERS if a.pilot else tuple(t.strip().upper() for t in a.tiers.split(","))
    if set(tiers) - set(TIERS):
        ap.error("tier harus di antara S1..S5")
    jobs = load_jobs(a.db, tiers, a.pilot, a.seed, a.limit)
    out = open_out(a.out)
    skip = {r[0] for r in out.execute(
        "SELECT journal_id FROM results" + (" WHERE status <> 'gagal'" if a.retry_failed else ""))}
    todo = [j for j in jobs if j.id not in skip]
    print(f"{len(jobs)} jurnal terpilih, {len(jobs) - len(todo)} sudah ada (dilewati), {len(todo)} dikerjakan.",
          flush=True)
    if not todo:
        return
    cur = out.execute("INSERT INTO runs (args, started_at, workers, delay) VALUES (?, datetime('now'), ?, ?)",
                      (" ".join(sys.argv[1:]), a.workers, a.delay))
    out.commit()
    run_id = cur.lastrowid
    t0 = time.monotonic()
    try:
        nreq = asyncio.run(run(todo, out, run_id, a.workers, a.delay))
    finally:
        n = out.execute("SELECT count(*) FROM results WHERE run_id=?", (run_id,)).fetchone()[0]
        out.execute("UPDATE runs SET finished_at=datetime('now'), journals=?, wall_seconds=?, requests="
                    "(SELECT coalesce(sum(requests),0) FROM results WHERE run_id=?) WHERE id=?",
                    (n, round(time.monotonic() - t0, 1), run_id, run_id))
        out.commit()
    print(f"Selesai: {n} jurnal, {nreq} request, {(time.monotonic() - t0) / 60:.1f} menit.")


if __name__ == "__main__":
    main()
