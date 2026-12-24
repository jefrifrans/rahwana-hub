"""Gabungkan jurnal dobel keyakinan "tinggi" ke jurnal.db (dipakai setelah disetujui).

Alur:
1. Hitung ulang pasangan dari jurnal.db SAAT INI (dedupe_report.build), ambil keyakinan=tinggi.
   Kalau --approved CSV diberikan, hanya pasangan (id_simpan, id_hapus) yang ada di CSV itu
   (dan masih tinggi sekarang) yang diproses; pasangan tinggi baru dilaporkan, tidak disentuh.
2. Backup jurnal.db dengan sqlite3 backup API ke jurnal.db.bak-<keterangan> (aman saat app jalan).
3. Satu transaksi per run:
   - kolom kosong di id_simpan diisi dari id_hapus (nilai yang sudah ada tidak ditimpa);
   - bookmark dipindah ke id_simpan (yang bentrok/duplikat user dihapus);
   - alias lama -> baru dicatat di journal_aliases (alias berantai ikut diarahkan ulang);
   - id_hapus dihapus. FTS ikut sinkron lewat trigger journals_fts_au/ad.
   id yang menjadi id_simpan di baris mana pun tidak pernah dihapus.
4. integrity_check + cek FTS, laporan CSV per baris.

Tanpa --apply: dry-run (tidak menulis apa pun ke jurnal.db).
Pemakaian: python dedupe_apply.py --approved dobel-dryrun.csv [--apply] [--out hasil.csv]
"""
from __future__ import annotations

import argparse
import csv
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import dedupe_report as dr

ALIAS_DDL = """CREATE TABLE IF NOT EXISTS journal_aliases (
    old_id INTEGER PRIMARY KEY,
    new_id INTEGER NOT NULL REFERENCES journals(id) ON DELETE CASCADE,
    created_at DATETIME DEFAULT (CURRENT_TIMESTAMP)
)"""
ALIAS_IDX = "CREATE INDEX IF NOT EXISTS ix_journal_aliases_new_id ON journal_aliases (new_id)"


def select_rows(rows: list[dict], approved: set[tuple[int, int]] | None):
    """-> (yang diproses, pasangan tinggi baru yang tidak disetujui, yang disetujui tapi tidak tinggi lagi)."""
    tinggi = [r for r in rows if r["keyakinan"] == "tinggi"]
    if approved is None:
        return tinggi, [], []
    now = {(int(r["id_simpan"]), int(r["id_hapus"])) for r in tinggi}
    todo = [r for r in tinggi if (int(r["id_simpan"]), int(r["id_hapus"])) in approved]
    extra = [r for r in tinggi if (int(r["id_simpan"]), int(r["id_hapus"])) not in approved]
    gone = sorted(approved - now)
    return todo, extra, gone


def backup(db_path: str, label: str) -> Path:
    dest = Path(f"{db_path}.bak-{label}")
    if dest.exists():
        dest = Path(f"{db_path}.bak-{label}-{datetime.now():%Y%m%d-%H%M%S}")
    src = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=30)
    dst = sqlite3.connect(dest)
    try:
        src.backup(dst)
        if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("backup rusak")
    finally:
        dst.close()
        src.close()
    return dest


def apply(db_path: str, todo: list[dict]) -> list[dict]:
    keep_ids = {int(r["id_simpan"]) for r in todo}
    con = sqlite3.connect(db_path, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    out = []
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute(ALIAS_DDL)
        con.execute(ALIAS_IDX)
        for r in todo:
            keep, drop = int(r["id_simpan"]), int(r["id_hapus"])
            res = dict(r, hasil="", kolom_diisi="", bookmark_pindah=0, bookmark_hapus=0)
            out.append(res)
            if drop in keep_ids:
                res["hasil"] = "dilewati: id_hapus adalah id_simpan pasangan lain"
                continue
            k = con.execute("SELECT * FROM journals WHERE id=?", (keep,)).fetchone()
            d = con.execute("SELECT * FROM journals WHERE id=?", (drop,)).fetchone()
            if k is None or d is None:
                res["hasil"] = "dilewati: " + ("id_simpan" if k is None else "id_hapus") + " tidak ada"
                continue
            filled = []
            for f in dr.MOVABLE:
                if not dr.filled(k[f]) and dr.filled(d[f]):
                    cur = con.execute(f"UPDATE journals SET {f}=? WHERE id=? AND ({f} IS NULL OR trim({f})='')",
                                      (d[f], keep))
                    if cur.rowcount:
                        filled.append(f)
            if filled:
                con.execute("UPDATE journals SET updated_at=CURRENT_TIMESTAMP WHERE id=?", (keep,))
            moved = con.execute("UPDATE OR IGNORE bookmarks SET journal_id=? WHERE journal_id=?",
                                (keep, drop)).rowcount
            dup = con.execute("DELETE FROM bookmarks WHERE journal_id=?", (drop,)).rowcount
            con.execute("UPDATE journal_aliases SET new_id=? WHERE new_id=?", (keep, drop))
            con.execute("INSERT OR REPLACE INTO journal_aliases (old_id, new_id) VALUES (?, ?)", (drop, keep))
            con.execute("DELETE FROM journals WHERE id=?", (drop,))
            res.update(hasil="digabung", kolom_diisi=", ".join(filled), bookmark_pindah=moved, bookmark_hapus=dup)
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    return out


def checks(db_path: str, dropped: list[int], kept: list[int]) -> dict:
    # koneksi biasa: FTS 'integrity-check' butuh handle tulis (tidak mengubah data)
    con = sqlite3.connect(db_path, timeout=30)
    try:
        res = {"integrity": con.execute("PRAGMA integrity_check").fetchone()[0],
               "journals": con.execute("SELECT COUNT(*) FROM journals").fetchone()[0]}
        has_fts = con.execute("SELECT 1 FROM sqlite_master WHERE name='journals_fts'").fetchone()
        if has_fts:
            res["fts_rows"] = con.execute("SELECT COUNT(*) FROM journals_fts").fetchone()[0]
            try:
                con.execute("INSERT INTO journals_fts(journals_fts, rank) VALUES ('integrity-check', 1)")
                res["fts_integrity"] = "ok"
            except sqlite3.DatabaseError as e:
                res["fts_integrity"] = str(e)
            q = ",".join("?" * len(dropped)) or "NULL"
            res["fts_sisa_id_hapus"] = con.execute(
                f"SELECT COUNT(*) FROM journals_fts WHERE rowid IN ({q})", dropped).fetchone()[0]
        q = ",".join("?" * len(dropped)) or "NULL"
        res["sisa_id_hapus"] = con.execute(f"SELECT COUNT(*) FROM journals WHERE id IN ({q})", dropped).fetchone()[0]
        q = ",".join("?" * len(kept)) or "NULL"
        res["id_simpan_ada"] = con.execute(f"SELECT COUNT(*) FROM journals WHERE id IN ({q})", kept).fetchone()[0]
        res["alias"] = con.execute("SELECT COUNT(*) FROM journal_aliases").fetchone()[0] if con.execute(
            "SELECT 1 FROM sqlite_master WHERE name='journal_aliases'").fetchone() else 0
        res["bookmark_yatim"] = con.execute(
            "SELECT COUNT(*) FROM bookmarks WHERE journal_id NOT IN (SELECT id FROM journals)").fetchone()[0]
        return res
    finally:
        con.close()


def read_approved(path: str) -> set[tuple[int, int]]:
    with open(path, newline="", encoding="utf-8") as fh:
        return {(int(r["id_simpan"]), int(r["id_hapus"])) for r in csv.DictReader(fh) if r["keyakinan"] == "tinggi"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="jurnal.db")
    ap.add_argument("--garuda", default="garuda.db")
    ap.add_argument("--issn-csv", default=dr.ISSN_CSV_DEFAULT)
    ap.add_argument("--approved", help="CSV dry-run yang disetujui (hanya baris keyakinan=tinggi dipakai)")
    ap.add_argument("--out", default="dobel-applied.csv")
    ap.add_argument("--label", default="sebelum-dedupe-tinggi")
    ap.add_argument("--exclude", default="", help="pasangan yang dikecualikan, mis. 3126:22158,10:11")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)

    rows = dr.build(a.db, a.garuda, a.issn_csv)
    todo, extra, gone = select_rows(rows, read_approved(a.approved) if a.approved else None)
    excl = {tuple(int(x) for x in p.split(":")) for p in a.exclude.split(",") if p.strip()}
    skipped = [r for r in todo if (int(r["id_simpan"]), int(r["id_hapus"])) in excl]
    todo = [r for r in todo if (int(r["id_simpan"]), int(r["id_hapus"])) not in excl]
    before = checks(a.db, [], [])["journals"]
    print(f"jurnal sebelum: {before}; diproses {len(todo)} pasangan tinggi"
          + (f"; tinggi BARU tidak disetujui (tidak disentuh): {len(extra)}; disetujui tapi tidak tinggi lagi: "
             f"{len(gone)}" if a.approved else ""))
    if not a.apply:
        out = [dict(r, hasil="dry-run", kolom_diisi="", bookmark_pindah="", bookmark_hapus="") for r in todo]
    else:
        bak = backup(a.db, a.label)
        print(f"backup: {bak}")
        out = apply(a.db, todo)
    out += [dict(r, hasil="dikecualikan: cek manual", kolom_diisi="", bookmark_pindah="", bookmark_hapus="")
            for r in skipped]
    out += [dict(r, hasil="tidak disentuh: tinggi baru, belum disetujui", kolom_diisi="", bookmark_pindah="",
                 bookmark_hapus="") for r in extra]
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    with open(a.out, "w", newline="", encoding="utf-8") as fh:
        cols = list(out[0]) if out else ["id_simpan", "id_hapus", "hasil"]
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows(out)
    done = [r for r in out if r["hasil"] == "digabung"]
    if a.apply:
        c = checks(a.db, [int(r["id_hapus"]) for r in done], sorted({int(r["id_simpan"]) for r in done}))
        print(f"digabung {len(done)}, dilewati {sum(r['hasil'].startswith('dilewati') for r in out)}; "
              f"jurnal sesudah: {c['journals']} (selisih {before - c['journals']})")
        print("cek:", c)
        if c["integrity"] != "ok" or c.get("fts_integrity", "ok") != "ok" or c["sisa_id_hapus"]:
            print("PERINGATAN: cek gagal", file=sys.stderr)
            return 1
    else:
        print("DRY-RUN: jurnal.db tidak diubah. Pakai --apply.")
    print(f"Laporan: {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
