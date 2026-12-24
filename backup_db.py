"""Backup harian jurnal.db untuk cPanel (aman saat aplikasi berjalan).

Memakai sqlite3 backup API (salinan konsisten walau ada koneksi lain yang menulis),
lalu gzip ke backups/jurnal-YYYYmmdd-HHMMSS.db.gz dan menyimpan 14 file terbaru.
Folder backups/ dibuat dengan izin 700 dan berisi .htaccess "Require all denied"
supaya tidak bisa diakses dari web, walau folder aplikasi ada di dalam public_html.

Pemakaian: python backup_db.py [--db jurnal.db] [--dir backups] [--keep 14]
Cron cPanel: lihat docs/backup-cron.md
"""
from __future__ import annotations

import argparse
import gzip
import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
PREFIX, SUFFIX = "jurnal-", ".db.gz"
HTACCESS = "# Folder backup: jangan pernah bisa diakses dari web\nRequire all denied\nDeny from all\n"


def protect(dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(dest, 0o700)
    except OSError:
        pass
    ht = dest / ".htaccess"
    if not ht.exists() or ht.read_text() != HTACCESS:
        ht.write_text(HTACCESS)


def backup(db: Path, dest: Path, keep: int = 14, now: datetime | None = None) -> Path:
    db, dest = Path(db), Path(dest)
    if not db.is_file():
        raise FileNotFoundError(f"database tidak ditemukan: {db}")
    protect(dest)
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    out = dest / f"{PREFIX}{stamp}{SUFFIX}"
    n = 1
    while out.exists():  # dua backup dalam detik yang sama
        out = dest / f"{PREFIX}{stamp}-{n}{SUFFIX}"
        n += 1
    fd, tmp_db = tempfile.mkstemp(prefix=".backup-", suffix=".db", dir=dest)
    os.close(fd)
    tmp_gz = out.with_name("." + out.name + ".part")
    try:
        src = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
        dst = sqlite3.connect(tmp_db)
        try:
            src.backup(dst, pages=1024, sleep=0.05)
            ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
            if ok != "ok":
                raise RuntimeError(f"integrity_check gagal: {ok}")
        finally:
            dst.close()
            src.close()
        with open(tmp_db, "rb") as fi, gzip.open(tmp_gz, "wb", compresslevel=6) as fo:
            shutil.copyfileobj(fi, fo, 1 << 20)
        os.chmod(tmp_gz, 0o600)
        os.replace(tmp_gz, out)  # file .gz hanya muncul kalau sudah utuh
    finally:
        for p in (tmp_db, tmp_gz):
            try:
                os.unlink(p)
            except FileNotFoundError:
                pass
    prune(dest, keep)
    return out


def prune(dest: Path, keep: int) -> list[Path]:
    files = sorted(p for p in Path(dest).glob(f"{PREFIX}*{SUFFIX}") if p.is_file())
    old = files[:-keep] if keep > 0 else []
    for p in old:
        p.unlink()
    return old


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Backup jurnal.db (gzip, simpan N terbaru)")
    ap.add_argument("--db", default=str(BASE / "jurnal.db"))
    ap.add_argument("--dir", default=str(BASE / "backups"))
    ap.add_argument("--keep", type=int, default=14)
    a = ap.parse_args(argv)
    try:
        out = backup(Path(a.db), Path(a.dir), a.keep)
    except Exception as e:  # noqa: BLE001
        print(f"{datetime.now():%Y-%m-%d %H:%M:%S} GAGAL backup: {e}", file=sys.stderr)
        return 1
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} OK {out.name} ({out.stat().st_size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
