"""Fungsi CRUD untuk Journal & Admin.

Semua akses DB lewat sini supaya router tetap tipis dan mudah dites.
"""
import re

from sqlalchemy import case, func, or_, select, text
from sqlalchemy.orm import Session

from . import models
from .database import IS_SQLITE
from .utils.text import QUOTES, clean_title

# Karakter di depan nama yang dilewati saat urut nama (A-Z / Z-A).
SORT_IGNORE_LEADING = QUOTES + "("

# Field jurnal yang boleh di-set dari form (cover ditangani terpisah).
JOURNAL_FIELDS = (
    "nama_jurnal",
    "penerbit",
    "issn",
    "e_issn",
    "sinta_score",
    "bidang_ilmu",
    "frequency",
    "url",
    "fee",
    "contact_person",
    "contact_info",
    "akreditasi_no",
)


# ---------- Journal ----------

def get_journal(db: Session, journal_id: int) -> models.Journal | None:
    return db.get(models.Journal, journal_id)


def journal_alias(db: Session, journal_id: int) -> int | None:
    """id baru untuk jurnal yang sudah digabung (lihat dedupe_apply.py), atau None."""
    alias = db.get(models.JournalAlias, journal_id)
    return alias.new_id if alias else None


# Urutan yang boleh dipilih user (whitelist). Nilai lain = urutan acak default.
SORT_OPTIONS = ("nama", "-nama", "sinta", "-sinta")


def clean_sort(sort: str | None) -> str | None:
    sort = (sort or "").strip()
    return sort if sort in SORT_OPTIONS else None


def _sort_order(sort: str) -> tuple:
    """Klausa ORDER BY untuk nilai `sort` yang sudah lolos whitelist."""
    J = models.Journal
    desc = sort.startswith("-")
    if sort.lstrip("-") == "nama":
        # Petik (transliterasi 'ain, mis. 'Arabiyya) dan kurung buka di depan
        # ("(ETTLI) …") diabaikan saat urut, supaya masuk ke huruf A / E, bukan
        # menumpuk di paling atas. Nama yang tampil tidak berubah.
        # ltrim(teks, karakter) ada di SQLite & PostgreSQL.
        key = func.ltrim(func.lower(J.nama_jurnal), SORT_IGNORE_LEADING)
        return (key.desc() if desc else key.asc(), J.id)
    # sinta: jurnal tanpa skor selalu paling akhir, naik maupun turun.
    # Pakai CASE (bukan NULLS LAST) supaya sama di SQLite & PostgreSQL.
    no_score = case(
        (or_(J.sinta_score.is_(None), J.sinta_score == ""), 1), else_=0
    )
    key = J.sinta_score
    return (no_score, key.desc() if desc else key.asc(), J.id)


# ---------- Parser kalimat bebas ----------

# "sinta 2", "sinta2", "sinta-2", "s2", "S 2" (1–6). Harus berdiri sendiri: tidak
# menempel ke huruf/angka/tanda hubung di kiri-kanan (jadi "ps2", "s23", "s2-x",
# ISSN, atau kata seperti "kurs 2025" tidak kena).
_SINTA_RE = re.compile(r"(?<![\w-])(?:sinta[\s-]*|s ?)([1-6])(?![\w-])", re.IGNORECASE)
STOPWORDS = frozenset({"jurnal", "journal", "of", "the", "dan", "and", "ilmiah"})
_EDGE_PUNCT = ".,;:!?()[]{}\"'"


def parse_query(q: str | None) -> tuple[str | None, str | None]:
    """Pecah kalimat bebas jadi (sisa_q, sinta).

    "jurnal teknik kimia sinta 2" -> ("teknik kimia", "S2"). Kata umum dibuang;
    kalau tidak ada kata tersisa, sisa_q = None.
    """
    if not q:
        return None, None
    found = _SINTA_RE.findall(q)
    sinta = f"S{found[0]}" if found else None
    rest = _SINTA_RE.sub(" ", q)
    words = []
    for w in rest.split():
        w = w.strip(_EDGE_PUNCT)
        if w and w.lower() not in STOPWORDS:
            words.append(w)
    return (" ".join(words) or None), sinta


def search_journals(
    db: Session,
    q: str | None = None,
    sinta: str | None = None,
    bidang: str | None = None,
    fee: str | None = None,
    limit: int = 12,
    offset: int = 0,
    newest: bool = False,
    seed: int = 0,
    sort: str | None = None,
) -> tuple[list[models.Journal], int]:
    """Cari jurnal dengan filter + pagination. Mengembalikan (rows, total).

    `sort` (nama, -nama, sinta, -sinta) menimpa urutan default; nilai lain diabaikan.
    """
    sort = clean_sort(sort)
    stmt = select(models.Journal)

    words = (q or "").split()
    if words:
        # Per kata, digabung AND (urutan bebas). Trigram butuh minimal 3 karakter;
        # kata lebih pendek (dan semua kata di non-SQLite) pakai ILIKE.
        fts_words = [w for w in words if IS_SQLITE and len(w) >= 3]
        if fts_words:
            m = " ".join('"' + w.replace('"', '""') + '"' for w in fts_words)
            fts = text("SELECT rowid FROM journals_fts WHERE journals_fts MATCH :m").bindparams(m=m)
            stmt = stmt.where(models.Journal.id.in_(fts))
        for w in words:
            if w in fts_words:
                continue
            like = "%" + w.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            stmt = stmt.where(or_(*(
                col.ilike(like, escape="\\") for col in (
                    models.Journal.nama_jurnal, models.Journal.penerbit,
                    models.Journal.issn, models.Journal.e_issn,
                )
            )))
    if sinta:
        stmt = stmt.where(models.Journal.sinta_score == sinta)
    if bidang:
        stmt = stmt.where(models.Journal.bidang_ilmu.ilike(f"%{bidang}%"))
    if fee:
        # "gratis" cocok dengan variasi teks (Gratis/gratis/Free); selain itu berbayar.
        gratis_cond = or_(
            models.Journal.fee.ilike("%gratis%"),
            models.Journal.fee.ilike("%free%"),
        )
        if fee == "gratis":
            stmt = stmt.where(gratis_cond)
        elif fee == "berbayar":
            stmt = stmt.where(~gratis_cond, models.Journal.fee.isnot(None))

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0

    # newest: id autoincrement = urutan input, pakai PK supaya tidak sort 29rb baris.
    if sort:
        order = _sort_order(sort)
    elif newest:
        order = (models.Journal.id.desc(),)
    else:
        # Acak stabil per seed (halaman berikutnya konsisten), selang-seling
        # 7 berfee : 3 tanpa fee. Rank acak dalam tiap kelompok dibagi bobotnya.
        # ponytail: hash LCG sederhana, bukan acak kriptografis; cukup untuk urutan tampil.
        J = models.Journal
        nofee = J.fee.is_(None)
        h = (J.id * 2654435761 + seed * 40503) % 1000003
        rank = func.row_number().over(partition_by=nofee, order_by=h)
        order = (rank * 1.0 / case((nofee, 3.0), else_=7.0), J.id)
    stmt = stmt.order_by(*order).limit(limit).offset(offset)
    rows = list(db.scalars(stmt).all())
    return rows, total


CLEAN_TITLE_FIELDS = ("nama_jurnal", "penerbit")


def _clean_journal_data(data: dict) -> dict:
    out = dict(data)
    for k in CLEAN_TITLE_FIELDS:
        if isinstance(out.get(k), str):
            # nama_jurnal wajib: kalau hasil bersih kosong, simpan apa adanya.
            out[k] = clean_title(out[k]) or (out[k].strip() if k == "nama_jurnal" else None)
    return out


def create_journal(db: Session, data: dict, cover_image: str | None) -> models.Journal:
    data = _clean_journal_data(data)
    journal = models.Journal(
        **{k: data.get(k) for k in JOURNAL_FIELDS},
        cover_image=cover_image,
    )
    db.add(journal)
    db.flush()
    # SQLite bisa memakai ulang id tertinggi yang pernah dihapus: alias lama dengan id itu
    # jangan sampai menimpa jurnal baru.
    db.query(models.JournalAlias).filter_by(old_id=journal.id).delete()
    db.commit()
    db.refresh(journal)
    return journal


def update_journal(
    db: Session, journal: models.Journal, data: dict, cover_image: str | None
) -> models.Journal:
    data = _clean_journal_data(data)
    for k in JOURNAL_FIELDS:
        if k in data:
            setattr(journal, k, data[k])
    if cover_image is not None:
        journal.cover_image = cover_image
    db.commit()
    db.refresh(journal)
    return journal


def delete_journal(db: Session, journal: models.Journal) -> None:
    # SQLite tanpa PRAGMA FK: bersihkan baris terkait secara manual (FTS lewat trigger).
    db.query(models.JournalAlias).filter_by(new_id=journal.id).delete()
    db.query(models.Bookmark).filter_by(journal_id=journal.id).delete()
    db.delete(journal)
    db.commit()


def count_journals(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(models.Journal)) or 0


def journal_sitemap_rows(db: Session, limit: int, offset: int = 0) -> list[tuple]:
    """(id, updated_at) jurnal urut id, untuk sitemap. Hanya 2 kolom supaya ringan."""
    stmt = (
        select(models.Journal.id, models.Journal.updated_at)
        .order_by(models.Journal.id).limit(limit).offset(offset)
    )
    return [tuple(r) for r in db.execute(stmt).all()]


def count_users(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(models.User)) or 0


def count_by_sinta(db: Session) -> dict[str, int]:
    stmt = (
        select(models.Journal.sinta_score, func.count())
        .group_by(models.Journal.sinta_score)
    )
    return {(score or "Tanpa SINTA"): n for score, n in db.execute(stmt).all()}


# ---------- Admin ----------

def get_admin_by_username(db: Session, username: str) -> models.Admin | None:
    return db.scalar(select(models.Admin).where(models.Admin.username == username))


# ---------- User reguler (Fase 2) ----------

def get_user_by_email(db: Session, email: str) -> models.User | None:
    return db.scalar(select(models.User).where(models.User.email == email))


def create_user(
    db: Session, nama_lengkap: str, email: str, password_hash: str
) -> models.User:
    user = models.User(
        nama_lengkap=nama_lengkap, email=email, password_hash=password_hash
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def list_users_with_counts(db: Session) -> list[tuple[models.User, int]]:
    """Daftar user + jumlah bookmark, terbaru dulu."""
    stmt = (
        select(models.User, func.count(models.Bookmark.id))
        .outerjoin(models.Bookmark, models.Bookmark.user_id == models.User.id)
        .group_by(models.User.id)
        .order_by(models.User.created_at.desc())
    )
    return [(u, n) for u, n in db.execute(stmt).all()]


def list_users_page(db: Session, limit: int, offset: int) -> list[tuple[models.User, int]]:
    """Satu halaman user + jumlah bookmark, terbaru dulu."""
    stmt = (
        select(models.User, func.count(models.Bookmark.id))
        .outerjoin(models.Bookmark, models.Bookmark.user_id == models.User.id)
        .group_by(models.User.id)
        .order_by(models.User.created_at.desc(), models.User.id.desc())
        .limit(limit).offset(offset)
    )
    return [(u, n) for u, n in db.execute(stmt).all()]


def delete_user(db: Session, user: models.User) -> None:
    # SQLite tanpa PRAGMA FK: hapus data terkait secara manual.
    db.query(models.Bookmark).filter_by(user_id=user.id).delete()
    db.query(models.SavedSearch).filter_by(user_id=user.id).delete()
    db.delete(user)
    db.commit()


# ---------- Bookmark ----------

def toggle_bookmark(db: Session, user_id: int, journal_id: int) -> bool:
    """Tambah/hapus bookmark. Mengembalikan True jika sekarang ter-bookmark."""
    existing = db.scalar(
        select(models.Bookmark).where(
            models.Bookmark.user_id == user_id,
            models.Bookmark.journal_id == journal_id,
        )
    )
    if existing:
        db.delete(existing)
        db.commit()
        return False
    db.add(models.Bookmark(user_id=user_id, journal_id=journal_id))
    db.commit()
    return True


def bookmarked_ids(db: Session, user_id: int) -> set[int]:
    stmt = select(models.Bookmark.journal_id).where(models.Bookmark.user_id == user_id)
    return set(db.scalars(stmt).all())


def list_bookmarks(db: Session, user_id: int) -> list[models.Journal]:
    stmt = (
        select(models.Journal)
        .join(models.Bookmark, models.Bookmark.journal_id == models.Journal.id)
        .where(models.Bookmark.user_id == user_id)
        .order_by(models.Bookmark.created_at.desc())
    )
    return list(db.scalars(stmt).all())


# ---------- Saved search ----------

def save_search(
    db: Session, user_id: int, q, sinta, bidang, fee
) -> models.SavedSearch:
    def clean(v):
        return v.strip() if isinstance(v, str) and v.strip() else None

    search = models.SavedSearch(
        user_id=user_id, q=clean(q), sinta=clean(sinta),
        bidang=clean(bidang), fee=clean(fee),
    )
    db.add(search)
    db.commit()
    db.refresh(search)
    return search


def list_saved_searches(db: Session, user_id: int) -> list[models.SavedSearch]:
    stmt = (
        select(models.SavedSearch)
        .where(models.SavedSearch.user_id == user_id)
        .order_by(models.SavedSearch.created_at.desc())
    )
    return list(db.scalars(stmt).all())


def delete_saved_search(db: Session, user_id: int, search_id: int) -> bool:
    search = db.get(models.SavedSearch, search_id)
    if search is None or search.user_id != user_id:
        return False
    db.delete(search)
    db.commit()
    return True
