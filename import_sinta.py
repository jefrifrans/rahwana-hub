"""Isi peringkat SINTA jurnal dari daftar akreditasi resmi (CSV).

Penggunaan:
    python import_sinta.py daftar.csv            # simpan
    python import_sinta.py daftar.csv --dry-run  # cuma laporan

CSV (pemisah , atau ;) wajib punya kolom ISSN dan peringkat; nama kolom
dikenali longgar: "issn"/"p-issn", "e-issn"/"eissn", "peringkat"/"sinta"/"grade",
"sk"/"akreditasi_no"/"no sk". Peringkat boleh "S2", "Sinta 2", "Peringkat 2", "2".
Dicocokkan lewat ISSN/E-ISSN saja (nama jurnal banyak kembar). Kalau ada kolom
nama, baris bernama "--disable--..." (jurnal nonaktif) dilewati dan dihitung. Data resmi
menimpa sinta_score lama; jurnal yang tidak ada di file tidak disentuh.
"""
import csv
import re
import sys

from app.database import SessionLocal
from app.models import Journal
from app.utils.text import is_disabled_name
from import_garuda import issn_key

COLS = {
    "issn": ("p-issn", "pissn", "issn cetak", "issn"),
    "e_issn": ("e-issn", "eissn", "issn online", "issn elektronik"),
    "peringkat": ("peringkat", "sinta", "grade", "akreditasi"),
    "sk": ("akreditasi_no", "no sk", "nomor sk", "sk"),
    "nama": ("nama jurnal", "nama", "judul", "title"),
}


def peringkat(v):
    m = re.search(r"([1-6])", v or "")
    return f"S{m.group(1)}" if m else None


def map_header(header):
    """Kolom CSV -> nama internal; pola paling spesifik menang (e-issn sebelum issn)."""
    out, low = {}, [h.strip().lower() for h in header]
    for key in ("e_issn", "issn", "sk", "peringkat", "nama"):
        for pat in COLS[key]:
            i = next((i for i, h in enumerate(low) if pat in h and i not in out.values()), None)
            if i is not None:
                out[key] = i
                break
    return out


def read_rows(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        sample = f.read(4096)
        f.seek(0)
        rows = list(csv.reader(f, csv.Sniffer().sniff(sample, delimiters=",;\t")))
    cols = map_header(rows[0])
    if "peringkat" not in cols or not ({"issn", "e_issn"} & cols.keys()):
        sys.exit(f"Header tidak dikenali: {rows[0]}\nButuh kolom ISSN/E-ISSN dan peringkat.")
    get = lambda r, k: r[cols[k]].strip() if k in cols and cols[k] < len(r) else ""
    for r in rows[1:]:
        # Satu sel kadang berisi dua ISSN ("1234-5678 / 8765-4321").
        keys = {issn_key(x) for k in ("issn", "e_issn") for x in re.findall(r"[\dXx]{4}-?[\dXx]{4}", get(r, k))}
        yield {k for k in keys if k}, peringkat(get(r, "peringkat")), get(r, "sk") or None, get(r, "nama")


def main(path, dry_run=False):
    db = SessionLocal()
    by_issn = {}
    for j in db.query(Journal):
        for k in (issn_key(j.issn), issn_key(j.e_issn)):
            if k:
                by_issn.setdefault(k, []).append(j)

    stat = dict(baris=0, cocok=0, berubah=0, tanpa_issn=0, tanpa_peringkat=0, tidak_ketemu=0,
                dilewati_disable=0)
    for keys, skor, sk, nama in read_rows(path):
        stat["baris"] += 1
        if is_disabled_name(nama):
            stat["dilewati_disable"] += 1
            continue
        if not skor:
            stat["tanpa_peringkat"] += 1
            continue
        if not keys:
            stat["tanpa_issn"] += 1
            continue
        hits = {j.id: j for k in keys for j in by_issn.get(k, [])}
        if not hits:
            stat["tidak_ketemu"] += 1
            continue
        stat["cocok"] += 1
        for j in hits.values():
            if j.sinta_score != skor or (sk and j.akreditasi_no != sk):
                stat["berubah"] += 1
                j.sinta_score = skor
                j.akreditasi_no = sk or j.akreditasi_no

    if dry_run:
        db.rollback()
    else:
        db.commit()
    print(("[dry-run] " if dry_run else "") + " · ".join(f"{k}={v}" for k, v in stat.items()))


def _selftest():
    assert peringkat("Sinta 2") == "S2" and peringkat("Peringkat 6") == "S6" and peringkat("-") is None
    assert map_header(["No", "Nama Jurnal", "P-ISSN", "E-ISSN", "Peringkat", "No SK"]) == \
        {"e_issn": 3, "issn": 2, "sk": 5, "peringkat": 4, "nama": 1}


if __name__ == "__main__":
    _selftest()
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    main(sys.argv[1], "--dry-run" in sys.argv)
