"""Bersihkan nama_jurnal & penerbit (karakter tak terlihat, spasi, kutip lepas).

Penggunaan:
    python clean_names.py                 # dry-run (default): laporan saja
    python clean_names.py --apply         # simpan perubahan
    python clean_names.py --out DIR       # folder laporan CSV

Aturan pembersihan: app/utils/text.py (clean_title). Bisa dijalankan ulang:
baris yang sudah bersih dilewati. Hanya kolom nama_jurnal & penerbit yang diubah
(lewat UPDATE langsung, jadi updated_at tidak ikut berubah). Trigger journals_fts_au
memperbarui indeks FTS otomatis. Backup jurnal.db dulu sebelum --apply.
Laporan: clean-names-dryrun.csv / clean-names-applied.csv + clean-names-review.csv.
"""
import argparse
import csv
from pathlib import Path

from sqlalchemy import text

from app.database import SessionLocal
from app.utils.text import clean_title, review_reason

FIELDS = ("nama_jurnal", "penerbit")
DEFAULT_OUT = Path("/home/jeff/OpenBot/Shared/rahwana-data")


def plan(db):
    """(perubahan, tinjau). perubahan: [{id, kolom, lama, baru}]."""
    changes, review = [], []
    rows = db.execute(text("SELECT id, nama_jurnal, penerbit FROM journals ORDER BY id"))
    for jid, *vals in rows:
        for col, old in zip(FIELDS, vals):
            if old is None:
                continue
            new = clean_title(old)
            if col == "nama_jurnal" and not new:
                review.append({"id": jid, "kolom": col, "nilai": old, "alasan": "hasil bersih kosong"})
                continue
            if new != old:
                changes.append({"id": jid, "kolom": col, "lama": old, "baru": new})
            reason = review_reason(old)
            if reason:
                review.append({"id": jid, "kolom": col, "nilai": new, "alasan": reason})
    return changes, review


def write_csv(path, rows, fields):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def main(apply=False, out=DEFAULT_OUT):
    db = SessionLocal()
    try:
        total_before = db.scalar(text("SELECT COUNT(*) FROM journals"))
        changes, review = plan(db)
        name = "clean-names-applied.csv" if apply else "clean-names-dryrun.csv"
        write_csv(out / name, changes, ["id", "kolom", "lama", "baru"])
        write_csv(out / "clean-names-review.csv", review, ["id", "kolom", "nilai", "alasan"])
        if apply and changes:
            for c in changes:
                # Nama kolom dari whitelist FIELDS, nilai lewat bind param.
                assert c["kolom"] in FIELDS
                db.execute(text(f"UPDATE journals SET {c['kolom']} = :v WHERE id = :id"),
                           {"v": c["baru"], "id": c["id"]})
            db.commit()
        total_after = db.scalar(text("SELECT COUNT(*) FROM journals"))
        assert total_before == total_after
        ids = {c["id"] for c in changes}
        print(f"{'[apply]' if apply else '[dry-run]'} perubahan={len(changes)} "
              f"baris_jurnal={len(ids)} tinjau={len(review)} total={total_after} "
              f"laporan={out / name}")
    finally:
        db.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--apply", action="store_true", help="simpan perubahan (default dry-run)")
    p.add_argument("--dry-run", action="store_true", help="laporan saja (default)")
    p.add_argument("--out", type=Path, default=DEFAULT_OUT)
    a = p.parse_args()
    main(apply=a.apply and not a.dry_run, out=a.out)
