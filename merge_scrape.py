"""Gabungkan hasil scrape_ojs.db ke jurnal.db: HANYA kolom yang masih kosong.

    python merge_scrape.py                  # dry-run (default): laporan CSV, jurnal.db tidak disentuh
    python merge_scrape.py --apply          # backup dulu, lalu isi kolom kosong
    python merge_scrape.py --fields fee     # batasi kolom (frequency,fee,contact_info)

Aturan:
- Data yang sudah ada tidak pernah ditimpa: UPDATE ... WHERE kolom NULL/kosong,
  dicek ulang di dalam transaksi (aman bila jurnal.db berubah sejak scraping).
- --apply selalu membuat backup jurnal.db lebih dulu (sqlite backup API, konsisten
  walau app sedang jalan), nama: jurnal.db.bak-sebelum-merge-scrape-<waktu>.
- updated_at ikut diperbarui untuk baris yang berubah (sitemap lastmod).
- Kolom FTS (nama/penerbit/ISSN) tidak berubah; trigger journals_fts_au tetap aman.
"""
from __future__ import annotations

import argparse
import csv
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

FIELDS = ("frequency", "fee", "contact_info")
REPORT_DIR = Path("/home/jeff/OpenBot/Shared/rahwana-data")


def _empty(v) -> bool:
    return v is None or not str(v).strip()


def plan(jurnal_db: str, scrape_db: str, fields=FIELDS, only_ojs: bool = False):
    """-> list of (id, nama, kolom, nilai baru, sumber, bukti). Baca saja, tanpa menulis."""
    sc = sqlite3.connect(f"file:{scrape_db}?mode=ro", uri=True)
    sc.row_factory = sqlite3.Row
    rows = sc.execute("SELECT * FROM results WHERE status = 'ok'"
                      + (" AND is_ojs = 1" if only_ojs else "")).fetchall()
    sc.close()
    jd = sqlite3.connect(f"file:{jurnal_db}?mode=ro", uri=True)
    cur = {r[0]: dict(zip(("frequency", "fee", "contact_info", "nama"), r[1:]))
           for r in jd.execute("SELECT id, frequency, fee, contact_info, nama_jurnal FROM journals")}
    jd.close()
    out = []
    for r in rows:
        now = cur.get(r["journal_id"])
        if now is None:  # jurnal sudah dihapus
            continue
        ragu = set(((r["tinjau"] if "tinjau" in r.keys() else None) or "").split(","))
        for f in fields:
            if f in ragu:  # status "tinjau": perlu dicek manual, jangan di-merge
                continue
            new = (r[f] or "").strip()
            if new and _empty(now[f]):
                out.append((r["journal_id"], now["nama"], f, new, r[f + "_src"], r[f + "_evidence"]))
    return out


def write_csv(path: Path, items):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "nama_jurnal", "kolom", "nilai_baru", "sumber", "bukti"])
        w.writerows(items)


def backup(jurnal_db: str) -> str:
    dst = f"{jurnal_db}.bak-sebelum-merge-scrape-{datetime.now():%Y%m%d-%H%M%S}"
    src = sqlite3.connect(jurnal_db)
    try:
        with sqlite3.connect(dst) as d:
            src.backup(d)
    finally:
        src.close()
    return dst


def apply(jurnal_db: str, items) -> int:
    con = sqlite3.connect(jurnal_db)
    n = 0
    try:
        with con:  # satu transaksi
            for id_, _, f, new, _, _ in items:
                assert f in FIELDS
                c = con.execute(f"UPDATE journals SET {f} = ?, updated_at = CURRENT_TIMESTAMP "
                                f"WHERE id = ? AND ({f} IS NULL OR trim({f}) = '')", (new, id_))
                n += c.rowcount
    finally:
        con.close()
    return n


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="jurnal.db")
    ap.add_argument("--scrape", default="scrape_ojs.db")
    ap.add_argument("--fields", default=",".join(FIELDS))
    ap.add_argument("--only-ojs", action="store_true", help="abaikan nilai dari situs yang bukan OJS")
    ap.add_argument("--report-dir", default=str(REPORT_DIR))
    ap.add_argument("--apply", action="store_true", help="tulis ke jurnal.db (setelah backup)")
    a = ap.parse_args(argv)
    fields = tuple(f.strip() for f in a.fields.split(",") if f.strip())
    if set(fields) - set(FIELDS):
        ap.error(f"kolom harus di antara {FIELDS}")
    for p in (a.db, a.scrape):
        if not Path(p).exists():
            ap.error(f"tidak ada: {p}")
    items = plan(a.db, a.scrape, fields, a.only_ojs)
    per = {f: sum(1 for x in items if x[2] == f) for f in fields}
    rep = Path(a.report_dir) / ("merge-scrape-applied.csv" if a.apply else "merge-scrape-dryrun.csv")
    write_csv(rep, items)
    print(f"{len(items)} nilai akan diisi ke {len({x[0] for x in items})} jurnal: "
          + ", ".join(f"{f} {n}" for f, n in per.items()))
    print(f"Laporan: {rep}")
    if not a.apply:
        print("DRY-RUN: jurnal.db tidak diubah. Pakai --apply untuk menulis (backup otomatis).")
        return 0
    if not items:
        print("Tidak ada yang perlu diisi.")
        return 0
    bak = backup(a.db)
    print(f"Backup: {bak}")
    n = apply(a.db, items)
    print(f"Diterapkan: {n} kolom (yang ternyata sudah terisi dilewati: {len(items) - n}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
