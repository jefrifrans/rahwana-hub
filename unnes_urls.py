"""DRY-RUN: usulan URL baru jurnal UNNES yang pindah ke OJS 3.4.

Pola lama  https://journal.unnes.ac.id/(nju|sju)/[index.php/]<X>[/...]
Pola baru  https://journal.unnes.ac.id/journals/<X>

jurnal.db hanya dibaca (mode=ro). Opsi --check mengecek URL baru dengan GET sopan:
satu request bersamaan, jeda >= 2 detik, timeout 15 detik, 1 ulang kalau timeout,
User-Agent "RahwanaBot/1.0", hanya membaca sebagian kecil isi halaman (judul), patuh robots.txt.
Tidak ada yang ditulis ke jurnal.db.

Pemakaian: python unnes_urls.py [--check] [--limit N] [--out CSV]
"""
from __future__ import annotations

import argparse
import csv
import html
import random
import re
import sqlite3
import time
from urllib.robotparser import RobotFileParser

HOST = "journal.unnes.ac.id"
OLD = re.compile(r"^https?://(?:www\.)?journal\.unnes\.ac\.id/(?:nju|sju)/(?:index\.php/)?([A-Za-z0-9_.-]+)", re.I)
UA = "RahwanaBot/1.0"
DELAY = 2.0
TIMEOUT = 15
OUT_DEFAULT = "/home/jeff/OpenBot/Shared/rahwana-data/unnes-url-dryrun.csv"


def propose(url: str | None) -> str | None:
    m = OLD.match((url or "").strip())
    if not m or m.group(1).lower() in ("index", "index.php", "pages", "public", "plugins"):
        return None
    return f"https://{HOST}/journals/{m.group(1)}"


def same_journal(nama: str, title: str) -> bool:
    """Judul halaman cocok dengan nama jurnal? (kasar: kemiripan atau kata pertama sama)"""
    import difflib
    a, b = (re.sub(r"[^a-z0-9 ]", " ", (x or "").lower()).split() for x in (nama, title))
    if not a or not b:
        return True  # tidak bisa dinilai
    return difflib.SequenceMatcher(None, " ".join(a), " ".join(b)).ratio() >= 0.5 or b[0] in a or a[0] in b


def title_of(body: str) -> str:
    m = re.search(r"<title[^>]*>(.*?)</title>", body, re.I | re.S)
    return re.sub(r"\s+", " ", html.unescape(m.group(1))).strip()[:150] if m else ""


def check(client, url: str, robots: RobotFileParser) -> tuple[str, str, str]:
    """-> (status, url akhir, judul). Status: kode HTTP, 'robots', 'timeout', 'error'."""
    if not robots.can_fetch(UA, url):
        return "robots", "", ""
    for attempt in range(2):
        try:
            with client.stream("GET", url) as r:
                body = b""
                if r.status_code == 200 and "html" in r.headers.get("content-type", ""):
                    for chunk in r.iter_bytes():
                        body += chunk
                        if len(body) > 64_000 or b"</title>" in body.lower():
                            break
                final = str(r.url)
                if final.split("//", 1)[-1].split("/", 1)[0].lower() != HOST:
                    return f"{r.status_code} (host lain)", final, ""
                return str(r.status_code), final, title_of(body.decode("utf-8", "replace"))
        except Exception as e:  # noqa: BLE001
            kind = "timeout" if "Timeout" in type(e).__name__ else "error"
            if kind == "timeout" and attempt == 0:
                time.sleep(DELAY)
                continue
            return kind, "", type(e).__name__
    return "error", "", ""


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="jurnal.db")
    ap.add_argument("--out", default=OUT_DEFAULT)
    ap.add_argument("--check", action="store_true", help="cek URL baru (GET sopan, berjeda)")
    ap.add_argument("--limit", type=int, help="cek hanya N jurnal acak (seed tetap)")
    ap.add_argument("--prev", help="CSV hasil sebelumnya: URL yang sudah dicek tidak di-request ulang")
    a = ap.parse_args(argv)
    db = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    rows = [(i, n, s, u, propose(u)) for i, n, s, u in db.execute(
        "SELECT id, nama_jurnal, sinta_score, url FROM journals WHERE url LIKE ? ORDER BY id", (f"%{HOST}/%",))]
    db.close()
    todo = [r for r in rows if r[4]]
    sample = set(r[0] for r in todo)
    if a.limit:
        sample = set(r[0] for r in random.Random(20261225).sample(todo, min(a.limit, len(todo))))
    results = {}
    if a.check and todo:
        import httpx
        robots = RobotFileParser(f"https://{HOST}/robots.txt")
        with httpx.Client(headers={"User-Agent": UA}, timeout=TIMEOUT, follow_redirects=True,
                          max_redirects=5) as client:
            try:
                rr = client.get(f"https://{HOST}/robots.txt")
                if rr.status_code in (401, 403):
                    robots.disallow_all = True
                elif rr.status_code < 300:
                    robots.parse(rr.text.splitlines())
                else:
                    robots.allow_all = True
            except Exception:  # noqa: BLE001
                robots.allow_all = True
            # beberapa jurnal berbagi slug (mis. URL halaman berbeda): cek tiap URL baru sekali saja
            cache = {}
            if a.prev:
                with open(a.prev, newline="", encoding="utf-8") as fh:
                    for r in csv.DictReader(fh):
                        if r["url_baru"] and r["status_cek"]:
                            cache[r["url_baru"].lower()] = (r["status_cek"], r["url_akhir"], r["judul_halaman"])
            for n, (i, _, _, _, new) in enumerate(t for t in todo if t[0] in sample):
                if new.lower() not in cache:
                    time.sleep(DELAY + random.uniform(0, 0.5))
                    cache[new.lower()] = check(client, new, robots)
                results[i] = cache[new.lower()]
                if (n + 1) % 25 == 0:
                    print(f"  {n + 1}/{len(sample)} dicek", flush=True)
    with open(a.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "nama_jurnal", "sinta", "url_lama", "url_baru", "status_cek", "url_akhir", "judul_halaman",
                    "keterangan"])
        for i, n, s, u, new in rows:
            st, final, title = results.get(i, ("", "", ""))
            note = ("pola lama tidak cocok (bukan nju/sju)" if not new else
                    "200 tapi judul halaman beda dari nama jurnal: URL lama kemungkinan salah jurnal, cek manual"
                    if st == "200" and not same_journal(n, title) else
                    "terkonfirmasi" if st == "200" else
                    "slug tidak ada di alamat baru, cek manual" if st == "404" else
                    "belum dicek" if not st else "gagal cek")
            w.writerow([i, n, s or "", u, new or "", st, final, title, note])
    stat = {}
    for st, *_ in results.values():
        stat[st] = stat.get(st, 0) + 1
    print(f"{len(rows)} URL UNNES di jurnal.db, {len(todo)} berpola nju/sju (punya usulan), "
          f"{len(rows) - len(todo)} pola lain.")
    if results:
        ok = sum(1 for i, n, *_ in rows if results.get(i, ("",))[0] == "200" and same_journal(n, results[i][2]))
        print(f"Terkonfirmasi (200 + judul cocok): {ok}")
        print(f"Dicek {len(results)}: " + ", ".join(f"{k} {v}" for k, v in sorted(stat.items())))
    print(f"Laporan: {a.out}\nDRY-RUN: jurnal.db tidak diubah.")
    return rows, results


if __name__ == "__main__":
    main()
