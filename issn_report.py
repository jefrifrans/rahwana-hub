"""Laporan DRY-RUN ISSN/E-ISSN yang tidak berformat NNNN-NNNN di jurnal.db.

Hanya membaca: jurnal.db (mode=ro), garuda.db (immutable). Tidak ada UPDATE.

Kategori:
  x_kecil            NNNN-NNNx  -> cukup huruf X kapital (format sudah benar)
  tanpa_tanda_hubung 8 karakter tanpa '-'  -> sisipkan '-'
  terpotong          kurang dari 8 digit (mis. "2089", "2088647")
  isbn               10/13 digit yang lolos checksum ISBN (atau prefiks 978/979)
  lainnya            placeholder ("-", "0", "0000"), 9 digit, campuran, dll.

Usulan perbaikan (urut keyakinan):
  tinggi  cek digit ISSN valid dan tak berubah maknanya (x_kecil / tanpa_tanda_hubung),
          atau baris SINTA ditemukan lewat ISSN lain yang valid di baris yang sama
          / URL situs yang sama, lalu nilai SINTA cocok dengan sisa digit (awalan).
  sedang  SINTA ditemukan lewat nama persis (unik) dan nilainya cocok dengan awalan digit,
          atau lewat ISSN/URL tapi tanpa bukti awalan.
  rendah  hanya nama persis (unik), tanpa bukti awalan.
  -       tak ada usulan; perlu cek manual.
Usulan yang bentrok dengan jurnal lain di jurnal.db diberi tanda.

Pemakaian: python issn_report.py [--out CSV]
"""
from __future__ import annotations

import argparse
import csv
import re
import sqlite3
from collections import Counter, defaultdict
from urllib.parse import urlsplit

FULL = re.compile(r"^\d{4}-\d{3}[\dX]$")
OUT_DEFAULT = "/home/jeff/OpenBot/Shared/rahwana-data/issn-dryrun.csv"


def issn_check_ok(k: str) -> bool:
    """k = 8 karakter tanpa '-'. Cek digit ISSN (mod 11)."""
    if not re.fullmatch(r"\d{7}[\dX]", k):
        return False
    s = sum(int(c) * w for c, w in zip(k[:7], range(8, 1, -1)))
    c = (11 - s % 11) % 11
    return k[7] == ("X" if c == 10 else str(c))


def isbn_ok(d: str) -> bool:
    if re.fullmatch(r"\d{9}[\dX]", d):
        s = sum((10 - i) * (10 if c == "X" else int(c)) for i, c in enumerate(d))
        return s % 11 == 0
    if re.fullmatch(r"\d{13}", d):
        s = sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(d))
        return s % 10 == 0
    return False


def fmt(k: str) -> str:
    return f"{k[:4]}-{k[4:]}"


def key(v) -> str | None:
    k = (v or "").replace("-", "").strip().upper()
    return k if len(k) == 8 and k != "00000000" and re.fullmatch(r"\d{7}[\dX]", k) else None


def categorize(v: str) -> tuple[str, str | None]:
    """-> (kategori, usulan format-saja bila ada)."""
    s = v.strip()
    raw = s.replace("-", "").replace(" ", "").upper()
    if re.fullmatch(r"\d{4}-\d{3}x", s):
        return "x_kecil", s.upper()
    if re.fullmatch(r"\d{7}[\dX]", raw) and "-" not in s:
        return "tanpa_tanda_hubung", fmt(raw)
    if re.fullmatch(r"\d{4}-\d{3}[\dX]", s.upper()):
        return "x_kecil", s.upper()
    if re.fullmatch(r"[\dX]{10}|\d{13}", raw) and (isbn_ok(raw) or raw[:3] in ("978", "979")):
        return "isbn", None
    if not raw.strip("0-") or not re.search(r"\d", raw):
        return "lainnya", None
    if re.fullmatch(r"\d{1,7}", raw):
        return "terpotong", None
    return "lainnya", None


def check_digit(k7: str) -> str:
    c = (11 - sum(int(x) * w for x, w in zip(k7, range(8, 1, -1))) % 11) % 11
    return "X" if c == 10 else str(c)


def related(old: str, k: str) -> bool:
    """Digit lama = ISSN k yang terpotong di belakang, kehilangan 1 karakter
    (mis. 0 di depan / X di akhir), atau berlebih 1 karakter (digit dobel)."""
    if len(old) >= 4 and k.startswith(old):
        return True
    dels = lambda x: {x[:i] + x[i + 1:] for i in range(len(x))}  # noqa: E731
    return (len(old) == 7 and old in dels(k)) or (len(old) == 9 and k in dels(old))


def name_sim(a: str, b: str) -> float:
    ta, tb = set(norm_name(a).split()) - {"jurnal", "journal", "of", "dan", "and", "the"}, \
        set(norm_name(b).split()) - {"jurnal", "journal", "of", "dan", "and", "the"}
    return len(ta & tb) / max(1, min(len(ta), len(tb))) if ta and tb else 0.0


def norm_name(n: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (n or "").lower()).strip()


def norm_url(u: str) -> str | None:
    if not u:
        return None
    try:
        p = urlsplit(u.strip() if "//" in u else "http://" + u.strip())
    except ValueError:
        return None
    path = re.sub(r"/(index|about.*)$", "", p.path.rstrip("/")).rstrip("/")
    return (p.netloc.lower().removeprefix("www.") + path.lower()) or None


def load_sinta(gdb):
    rows = gdb.execute("SELECT sinta_id, nama, issn, eissn, website FROM sinta_journals").fetchall()
    by_key, by_name, by_url = defaultdict(list), defaultdict(list), defaultdict(list)
    for r in rows:
        for k in (key(r["issn"]), key(r["eissn"])):
            if k:
                by_key[k].append(r)
        by_name[norm_name(r["nama"])].append(r)
        u = norm_url(r["website"])
        if u:
            by_url[u].append(r)
    return by_key, by_name, by_url


def digits(v: str) -> str:
    return re.sub(r"[^0-9X]", "", v.upper())


def algo(d: str, why: str):
    """Tanpa sumber: 7 digit = karakter terakhir (cek digit) hilang -> hitung ulang."""
    if d and re.fullmatch(r"\d{7}", d):
        k = d + check_digit(d)
        note = why + "; cek digit dihitung ulang (asumsi karakter terakhir hilang)"
        if issn_check_ok("0" + d):
            return fmt(k), "hitung cek digit", "rendah", note + f"; bisa juga {fmt('0' + d)} (0 di depan hilang)"
        return fmt(k), "hitung cek digit", "rendah", note
    return "", "", "-", why


def propose(j, field, value, cat, fmt_fix, sinta, used):
    """-> (usulan, sumber, keyakinan, catatan)."""
    by_key, by_name, by_url = sinta
    if fmt_fix:
        k = fmt_fix.replace("-", "")
        note = "" if issn_check_ok(k) else "cek digit ISSN tidak valid"
        return fmt_fix, "format", "tinggi" if not note else "sedang", note
    other_field = "e_issn" if field == "issn" else "issn"
    sfield = "issn" if field == "issn" else "eissn"
    sother = "eissn" if field == "issn" else "issn"
    d = digits(value).strip("0") and digits(value)

    cands, via = [], None
    ok = key(j[other_field])
    if ok and by_key.get(ok):
        cands, via = by_key[ok], f"ISSN lain {fmt(ok)}"
    elif norm_url(j["url"]) and by_url.get(norm_url(j["url"])):
        cands, via = by_url[norm_url(j["url"])], "URL situs"
    elif len(by_name.get(norm_name(j["nama_jurnal"]), [])) == 1:
        cands, via = by_name[norm_name(j["nama_jurnal"])], "nama persis"
    if not cands and d and len(d) >= 4:
        hits = {c["sinta_id"]: c for kk, rs in by_key.items() if related(d, kk) for c in rs}
        good = [c for c in hits.values() if name_sim(c["nama"], j["nama_jurnal"]) >= 0.5]
        if len(good) == 1:
            cands, via = good, "awalan digit + nama mirip"
    if not cands:
        return algo(d, "tidak ada padanan di SINTA")
    if len({c["sinta_id"] for c in cands}) > 1:
        return algo(d, f"{via}: {len(cands)} baris SINTA, ambigu")
    c = cands[0]
    src = f"SINTA {c['sinta_id']} via {via}"
    k = key(c[sfield])
    swapped = False
    if not k or k == key(j[other_field]):
        # SINTA kadang mengisi kedua kolom sama / kolom ini kosong: coba kolom satunya
        k2 = key(c[sother])
        if k2 and k2 != key(j[other_field]):
            k, swapped = k2, True
        elif not k or k == key(j[other_field]):
            return algo(d, "SINTA tidak punya nilai berbeda untuk kolom ini")
    prefix = bool(d) and related(d, k)
    if via == "awalan digit + nama mirip":
        conf = "sedang"
    elif via == "nama persis":
        conf = "sedang" if prefix else "rendah"
    else:
        conf = "tinggi" if prefix else "sedang"
    notes = []
    if swapped:
        notes.append(f"diambil dari kolom {sother} SINTA")
    if not prefix and d:
        notes.append("digit lama tidak cocok dengan nilai SINTA")
    if not issn_check_ok(k):
        notes.append("cek digit ISSN tidak valid")
        conf = "rendah"
    clash = [i for i in used.get(k, ()) if i != j["id"]]
    if clash:
        notes.append("nilai ini sudah dipakai jurnal id " + ",".join(map(str, clash[:5]))
                     + " (kemungkinan duplikat, sebaiknya digabung, bukan diisi)")
        conf = "rendah"
    return fmt(k), src, conf, "; ".join(notes)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="jurnal.db")
    ap.add_argument("--garuda", default="garuda.db")
    ap.add_argument("--out", default=OUT_DEFAULT)
    a = ap.parse_args(argv)
    db = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    g = sqlite3.connect(f"file:{a.garuda}?immutable=1", uri=True)
    g.row_factory = sqlite3.Row
    sinta = load_sinta(g)
    jr = db.execute("SELECT id, nama_jurnal, issn, e_issn, url, sinta_score FROM journals").fetchall()
    used = defaultdict(list)
    for j in jr:
        for f in ("issn", "e_issn"):
            k = key(j[f])
            if k:
                used[k].append(j["id"])

    out = []
    for j in jr:
        for f in ("issn", "e_issn"):
            v = (j[f] or "").strip()
            if not v or FULL.match(v):
                continue
            cat, fix = categorize(v)
            usul, src, conf, note = propose(j, f, v, cat, fix, sinta, used)
            out.append({"id": j["id"], "nama_jurnal": j["nama_jurnal"], "sinta": j["sinta_score"] or "",
                        "kolom": f, "nilai_lama": v, "kategori": cat, "usulan": usul,
                        "sumber": src, "keyakinan": conf, "catatan": note})

    with open(a.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(out[0]) if out else ["id"])
        w.writeheader()
        w.writerows(out)

    print(f"{len(out)} nilai bermasalah di {len({r['id'] for r in out})} jurnal "
          f"(issn {sum(r['kolom'] == 'issn' for r in out)}, e_issn {sum(r['kolom'] == 'e_issn' for r in out)})")
    cats = Counter((r["kategori"], r["kolom"]) for r in out)
    print("\nKategori:")
    for c in ("x_kecil", "tanpa_tanda_hubung", "terpotong", "isbn", "lainnya"):
        print(f"  {c:20} issn {cats[(c, 'issn')]:4}  e_issn {cats[(c, 'e_issn')]:4}")
    print("\nKeyakinan usulan per kategori:")
    kc = Counter((r["kategori"], r["keyakinan"]) for r in out)
    for c in ("x_kecil", "tanpa_tanda_hubung", "terpotong", "isbn", "lainnya"):
        print(f"  {c:20} " + "  ".join(f"{k} {kc[(c, k)]}" for k in ("tinggi", "sedang", "rendah", "-")))
    print(f"\nLaporan: {a.out}\nDRY-RUN: jurnal.db tidak diubah.")
    return out


if __name__ == "__main__":
    main()
