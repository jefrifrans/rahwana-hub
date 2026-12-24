"""Laporan DRY-RUN jurnal dobel di jurnal.db. Tidak menghapus/mengubah apa pun.

Pasangan dobel dicari dari:
  issn   ISSN/E-ISSN sama (kolom mana pun, format NNNN-NNNN)
  nama   nama sama persis setelah normalisasi (huruf kecil, tanpa tanda baca)
  csv    usulan ISSN yang bentrok di laporan issn-dryrun.csv (mis. id 84 vs 29239)
Pasangan dihubungkan jadi grup (union-find). Per grup dipilih satu id yang DISIMPAN:
ISSN tercatat di SINTA (garuda.db sinta_journals) > punya peringkat SINTA > kolom terisi
paling banyak > ISSN berformat benar > bookmark > id terkecil.

Keyakinan:
  tinggi  ISSN sama (atau usulan CSV ISSN) + nama mirip (>= 50% kata) / host URL sama,
          atau nama sama + host URL sama
  sedang  ISSN sama tapi nama beda (bisa salah ISSN), atau nama sama + penerbit sama
  rendah  hanya nama sama, salah satu tanpa ISSN valid
  ambigu  jurnal tanpa ISSN yang namanya cocok ke beberapa jurnal ber-ISSN berbeda
Nama sama tapi keduanya punya ISSN valid yang berbeda TIDAK dianggap dobel.

Output CSV per pasangan (id_simpan, id_hapus): kolom yang dipindah ke id_simpan, bookmark
yang dipindah (dan yang bentrok karena user sudah mem-bookmark keduanya), keyakinan, alasan.

Pemakaian: python dedupe_report.py [--out CSV] [--issn-csv issn-dryrun.csv]
"""
from __future__ import annotations

import argparse
import csv
import re
import sqlite3
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlsplit

OUT_DEFAULT = "/home/jeff/OpenBot/Shared/rahwana-data/dobel-dryrun.csv"
ISSN_CSV_DEFAULT = "/home/jeff/OpenBot/Shared/rahwana-data/issn-dryrun.csv"
FIELDS = ("nama_jurnal", "cover_image", "penerbit", "issn", "e_issn", "sinta_score", "bidang_ilmu", "frequency",
          "url", "fee", "contact_person", "contact_info", "akreditasi_no")
MOVABLE = tuple(f for f in FIELDS if f != "nama_jurnal")
STOP = {"jurnal", "journal", "of", "dan", "and", "the", "ilmiah", "indonesia", "indonesian", "international", "j"}
ISSN_RX = re.compile(r"^\d{4}-\d{3}[\dX]$")


def norm_name(n: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (n or "").lower()).strip()


def words(n: str) -> set[str]:
    return set(norm_name(n).split()) - STOP


def name_sim(a: str, b: str) -> float:
    wa, wb = words(a), words(b)
    if not wa or not wb:
        return 1.0 if norm_name(a) == norm_name(b) else 0.0
    return len(wa & wb) / min(len(wa), len(wb))


def issn_key(v) -> str | None:
    v = (v or "").strip().upper()
    return v.replace("-", "") if ISSN_RX.match(v) and v != "0000-0000" else None


def host(u: str) -> str | None:
    if not u:
        return None
    try:
        p = urlsplit(u.strip() if "//" in u else "http://" + u.strip())
    except ValueError:
        return None
    path = re.sub(r"/(index|about.*)$", "", p.path.rstrip("/")).rstrip("/").lower()
    return (p.netloc.lower().removeprefix("www.") + path) or None


def near(a: str, b: str) -> bool:
    """Dua ISSN beda <= 2 digit (salah ketik / tertukar)."""
    return len(a) == len(b) and a[:4] == b[:4] and sum(x != y for x, y in zip(a, b)) <= 2


def filled(v) -> bool:
    return v is not None and str(v).strip() not in ("", "-")


class DSU:
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        self.p[self.find(a)] = self.find(b)


def sinta_keys(garuda: str) -> set[str]:
    if not Path(garuda).exists():
        return set()
    g = sqlite3.connect(f"file:{garuda}?immutable=1", uri=True)
    out = set()
    for a, b in g.execute("SELECT issn, eissn FROM sinta_journals"):
        for v in (a, b):
            k = (v or "").replace("-", "").strip().upper()
            if len(k) == 8:
                out.add(k)
    g.close()
    return out


def conflicts_from_issn_csv(path: str) -> list[tuple[int, int, str]]:
    """Baris issn-dryrun.csv bercatatan 'sudah dipakai jurnal id X' -> (id, X, nilai usulan)."""
    if not path or not Path(path).exists():
        return []
    out = []
    with open(path, encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            m = re.search(r"sudah dipakai jurnal id ([\d,]+)", r.get("catatan", ""))
            if m:
                for other in m.group(1).split(","):
                    out.append((int(r["id"]), int(other), r["usulan"]))
    return out


def rank(j, in_sinta: set[str], bm: dict[int, int]):
    keys = {issn_key(j["issn"]), issn_key(j["e_issn"])} - {None}
    return (
        bool(keys & in_sinta),                             # ISSN tercatat di SINTA
        filled(j["sinta_score"]),                          # punya peringkat SINTA
        sum(filled(j[f]) for f in FIELDS),                 # kelengkapan
        len(keys),                                         # ISSN berformat benar
        bm.get(j["id"], 0),                                # bookmark user
        -j["id"],                                          # id terlama
    )


def build(db_path: str, garuda: str, issn_csv: str):
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    J = {r["id"]: r for r in db.execute(f"SELECT id, {', '.join(FIELDS)} FROM journals")}
    bm_users = defaultdict(set)
    for uid, jid in db.execute("SELECT user_id, journal_id FROM bookmarks"):
        bm_users[jid].add(uid)
    db.close()
    bm = {k: len(v) for k, v in bm_users.items()}
    in_sinta = sinta_keys(garuda)

    by_issn, by_name = defaultdict(set), defaultdict(set)
    for j in J.values():
        for k in {issn_key(j["issn"]), issn_key(j["e_issn"])} - {None}:
            by_issn[k].add(j["id"])
        n = norm_name(j["nama_jurnal"])
        if n:
            by_name[n].add(j["id"])

    reasons = defaultdict(set)  # (a,b) terurut -> alasan

    def link(a, b, why):
        if a != b and a in J and b in J:
            reasons[(min(a, b), max(a, b))].add(why)

    for k, ids in by_issn.items():
        ids = sorted(ids)
        for b in ids[1:]:
            link(ids[0], b, f"issn {k[:4]}-{k[4:]}")
    def keys(i):
        return {issn_key(J[i]["issn"]), issn_key(J[i]["e_issn"])} - {None}

    for n, ids in by_name.items():
        ids = sorted(ids)
        for i, a in enumerate(ids):
            for b in ids[i + 1:]:
                ka, kb = keys(a), keys(b)
                if ka and kb and not ka & kb:
                    continue  # nama sama tapi ISSN valid berbeda: jurnal berbeda (nama generik)
                link(a, b, "nama sama")
    for a, b, v in conflicts_from_issn_csv(issn_csv):
        link(a, b, f"csv-issn {v}")

    dsu = DSU()
    for a, b in reasons:
        dsu.union(a, b)
    groups = defaultdict(set)
    for a, b in reasons:
        groups[dsu.find(a)].update((a, b))

    rows = []
    for gid, members in groups.items():
        keep = max(members, key=lambda i: rank(J[i], in_sinta, bm))
        k = J[keep]
        for d in sorted(members - {keep}):
            direct = (min(keep, d), max(keep, d)) in reasons
            issn_conflict = bool(keys(d) and keys(keep) and not keys(d) & keys(keep))
            if issn_conflict and not direct:
                continue  # tersambung hanya lewat jurnal lain, tapi ISSN keduanya berbeda: bukan dobel
            x = J[d]
            why = reasons.get((min(keep, d), max(keep, d))) or {"satu grup (lewat jurnal lain)"}
            sim = name_sim(k["nama_jurnal"], x["nama_jurnal"])
            same_host = host(k["url"]) and host(k["url"]) == host(x["url"])
            same_pub = filled(k["penerbit"]) and norm_name(k["penerbit"]) == norm_name(x["penerbit"])
            by_issn_ = any(w.startswith("issn") for w in why)
            by_csv = any(w.startswith("csv") for w in why)
            if (by_issn_ or by_csv) and (sim >= 0.5 or same_host) or ("nama sama" in why and same_host):
                conf = "tinggi"
            elif by_issn_ or by_csv or ("nama sama" in why and same_pub):
                conf = "sedang"
            else:
                conf = "rendah"
            notes = []
            if issn_conflict:
                typo = any(near(a, b) for a in keys(d) for b in keys(keep))
                conf = "sedang" if typo and conf == "tinggi" else "rendah"
                notes.append("ISSN valid berbeda, kemungkinan salah ketik" if typo
                             else "ISSN valid berbeda: bisa jadi jurnal lain, cek manual")
            # jurnal tanpa ISSN yang namanya cocok ke >= 2 jurnal ber-ISSN berbeda: tak jelas milik siapa
            if not keys(d):
                nb = [m for m in members if m != d and keys(m)
                      and (min(m, d), max(m, d)) in reasons]
                if len({frozenset(keys(m)) for m in nb}) >= 2 and not any(keys(a) & keys(b) for a in nb
                                                                         for b in nb if a != b):
                    conf = "ambigu"
            # kolom yang perlu dipindah: kosong di id_simpan, terisi di id_hapus
            move = [f for f in MOVABLE if not filled(k[f]) and filled(x[f])]
            # beda nilai yang perlu dilihat manusia
            diff = [f for f in ("issn", "e_issn", "sinta_score", "url", "penerbit")
                    if filled(k[f]) and filled(x[f]) and str(k[f]).strip().lower() != str(x[f]).strip().lower()]
            users = bm_users.get(d, set())
            clash = users & bm_users.get(keep, set())
            rows.append({
                "grup": min(members), "ukuran_grup": len(members),
                "id_simpan": keep, "nama_simpan": k["nama_jurnal"], "sinta_simpan": k["sinta_score"] or "",
                "issn_simpan": f"{k['issn'] or ''} / {k['e_issn'] or ''}",
                "id_hapus": d, "nama_hapus": x["nama_jurnal"], "sinta_hapus": x["sinta_score"] or "",
                "issn_hapus": f"{x['issn'] or ''} / {x['e_issn'] or ''}",
                "alasan": "; ".join(sorted(why)), "kemiripan_nama": round(sim, 2),
                "host_sama": "ya" if same_host else "", "keyakinan": conf,
                "kolom_dipindah": ", ".join(f"{f}={str(x[f])[:60]}" for f in move),
                "nilai_berbeda": ", ".join(f"{f}: {str(k[f])[:40]} vs {str(x[f])[:40]}" for f in diff),
                "bookmark_dipindah": len(users - clash),
                "bookmark_bentrok": len(clash),
                "catatan": "; ".join(notes),
            })
    rows.sort(key=lambda r: ({"tinggi": 0, "sedang": 1, "rendah": 2, "ambigu": 3}[r["keyakinan"]], r["grup"], r["id_hapus"]))
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="jurnal.db")
    ap.add_argument("--garuda", default="garuda.db")
    ap.add_argument("--issn-csv", default=ISSN_CSV_DEFAULT)
    ap.add_argument("--out", default=OUT_DEFAULT)
    a = ap.parse_args(argv)
    rows = build(a.db, a.garuda, a.issn_csv)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    with open(a.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]) if rows else ["grup"])
        w.writeheader()
        w.writerows(rows)
    from collections import Counter
    c = Counter(r["keyakinan"] for r in rows)
    print(f"{len(rows)} pasangan dobel di {len({r['grup'] for r in rows})} grup: "
          + ", ".join(f"{k} {c[k]}" for k in ("tinggi", "sedang", "rendah", "ambigu")))
    print(f"bookmark yang perlu dipindah: {sum(r['bookmark_dipindah'] for r in rows)}, "
          f"bentrok (user punya keduanya): {sum(r['bookmark_bentrok'] for r in rows)}")
    print(f"Laporan: {a.out}\nDRY-RUN: jurnal.db tidak diubah.")
    return rows


if __name__ == "__main__":
    main()
