"""API admin JSON untuk aplikasi desktop: /api/admin/v1 (kontrak: docs/admin-api.md).

Auth hanya header `Authorization: Bearer <token>`, tanpa cookie, jadi tidak perlu CSRF.
Token acak 32 byte; DB hanya menyimpan SHA-256-nya (tabel admin_tokens), umur 8 jam,
bisa dicabut lewat /logout. Gerbang mTLS & allowlist IP ada di middleware app/main.py.
"""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .. import auth, crud, models, visitors
from ..database import get_db
from ..utils import upload
from .admin import SINTA_OPTIONS, clean_journal_fields

PREFIX = "/api/admin/v1"
TOKEN_TTL = timedelta(hours=8)
MAX_PER_PAGE = 100
USERS_PER_PAGE = 50

router = APIRouter(prefix=PREFIX, tags=["admin-api"])


def utcnow() -> datetime:
    """UTC tanpa tzinfo: disimpan sama di SQLite & PostgreSQL (kolom DateTime polos)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _iso(dt: datetime | None) -> str | None:
    return dt.replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z") if dt else None


class ApiError(Exception):
    def __init__(self, status: int, detail: str, headers: dict | None = None, **extra):
        self.status, self.detail, self.headers, self.extra = status, detail, headers, extra


def _unauthorized(detail: str = "Token tidak valid atau kedaluwarsa.") -> ApiError:
    return ApiError(401, detail, {"WWW-Authenticate": "Bearer"})


def require_token(request: Request, db: Session = Depends(get_db)) -> models.AdminToken:
    # Cookie sesi admin web tidak boleh ikut: API ini murni Bearer.
    if request.session.get(auth.SESSION_KEY) is not None:
        raise ApiError(400, "Cookie sesi admin tidak diizinkan di API ini.")
    raw = request.headers.get("authorization", "")
    scheme, _, token = raw.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise _unauthorized("Perlu header Authorization: Bearer.")
    row = db.scalar(select(models.AdminToken).where(
        models.AdminToken.token_hash == hash_token(token.strip())
    ))
    if row is None or row.revoked_at is not None or row.expires_at <= utcnow():
        raise _unauthorized()
    if db.get(models.Admin, row.admin_id) is None:
        raise _unauthorized()
    return row


# ---------- Skema ----------

class LoginIn(BaseModel):
    username: str
    password: str


class JournalIn(BaseModel):
    """Semua field opsional di skema; aturan wajib/format di clean_journal_fields."""
    model_config = ConfigDict(extra="forbid")

    nama_jurnal: str | None = None
    penerbit: str | None = None
    issn: str | None = None
    e_issn: str | None = None
    sinta_score: str | None = None
    bidang_ilmu: str | None = None
    frequency: str | None = None
    url: str | None = None
    fee: str | None = None
    contact_person: str | None = None
    contact_info: str | None = None
    akreditasi_no: str | None = None


def journal_json(j: models.Journal) -> dict:
    data = {k: getattr(j, k) for k in ("id", *crud.JOURNAL_FIELDS, "cover_image")}
    data["cover_url"] = f"/static/uploads/covers/{j.cover_image}" if j.cover_image else None
    data["public_url"] = f"/journals/{j.id}"
    data["created_at"] = _iso(j.created_at)
    data["updated_at"] = _iso(j.updated_at)
    return data


def _get_journal_or_404(db: Session, journal_id: int) -> models.Journal:
    journal = crud.get_journal(db, journal_id)
    if journal is not None:
        return journal
    new_id = crud.journal_alias(db, journal_id)
    if new_id is not None:
        raise ApiError(404, f"Jurnal ini sudah digabung ke id {new_id}.", moved_to=new_id)
    raise ApiError(404, "Jurnal tidak ditemukan.")


# ---------- Auth ----------

@router.post("/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    ip = auth.client_ip(request)
    wait = auth.login_blocked(ip)
    if wait:
        raise ApiError(429, f"Terlalu banyak percobaan. Coba lagi dalam {wait} detik.",
                       {"Retry-After": str(wait)})
    admin = auth.authenticate_admin(db, body.username, body.password)
    if admin is None:
        auth.record_login_failure(ip)
        raise ApiError(401, "Username atau password salah.")
    auth.reset_login_attempts(ip)
    now = utcnow()
    # Rapikan token lama yang sudah lewat masa berlaku > 1 hari.
    db.query(models.AdminToken).filter(
        models.AdminToken.expires_at < now - timedelta(days=1)
    ).delete()
    token = secrets.token_urlsafe(32)  # 32 byte acak
    row = models.AdminToken(admin_id=admin.id, token_hash=hash_token(token),
                            created_at=now, expires_at=now + TOKEN_TTL)
    db.add(row)
    db.commit()
    return {"token": token, "token_type": "Bearer", "expires_at": _iso(row.expires_at),
            "admin": {"id": admin.id, "username": admin.username}}


@router.post("/logout")
def logout(tok: models.AdminToken = Depends(require_token), db: Session = Depends(get_db)):
    db.execute(update(models.AdminToken).where(models.AdminToken.id == tok.id)
               .values(revoked_at=utcnow()))
    db.commit()
    return {"ok": True}


@router.get("/me")
def me(tok: models.AdminToken = Depends(require_token), db: Session = Depends(get_db)):
    admin = db.get(models.Admin, tok.admin_id)
    return {"id": admin.id, "username": admin.username, "expires_at": _iso(tok.expires_at)}


# ---------- Statistik ----------

@router.get("/stats")
def stats(_tok=Depends(require_token), db: Session = Depends(get_db)):
    return {
        "total_journals": crud.count_journals(db),
        "total_users": crud.count_users(db),
        "by_sinta": crud.count_by_sinta(db),
        "sinta_options": SINTA_OPTIONS,
        "visitors": visitors.summary(db),
    }


# ---------- Jurnal ----------

@router.get("/journals")
def list_journals(
    q: str | None = None,
    sinta: str | None = None,
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1, le=MAX_PER_PAGE),
    _tok=Depends(require_token),
    db: Session = Depends(get_db),
):
    q = (q or "").strip() or None
    sinta = (sinta or "").strip() or None
    if sinta and sinta not in SINTA_OPTIONS:
        raise ApiError(400, "Skor SINTA harus S1 sampai S6.")
    rows, total = crud.search_journals(
        db, q=q, sinta=sinta, limit=per_page, offset=(page - 1) * per_page, newest=True,
    )
    return {"items": [journal_json(j) for j in rows], "total": total, "page": page,
            "per_page": per_page, "pages": max(1, -(-total // per_page))}


@router.post("/journals", status_code=201)
def create_journal(body: JournalIn, _tok=Depends(require_token), db: Session = Depends(get_db)):
    data = clean_journal_fields(body.model_dump())
    return journal_json(crud.create_journal(db, data, None))


@router.get("/journals/{journal_id}")
def get_journal(journal_id: int, _tok=Depends(require_token), db: Session = Depends(get_db)):
    return journal_json(_get_journal_or_404(db, journal_id))


@router.patch("/journals/{journal_id}")
def patch_journal(journal_id: int, body: JournalIn, _tok=Depends(require_token),
                  db: Session = Depends(get_db)):
    journal = _get_journal_or_404(db, journal_id)
    data = clean_journal_fields(body.model_dump(exclude_unset=True), partial=True)
    return journal_json(crud.update_journal(db, journal, data, None))


@router.delete("/journals/{journal_id}")
def delete_journal(journal_id: int, _tok=Depends(require_token), db: Session = Depends(get_db)):
    journal = _get_journal_or_404(db, journal_id)
    cover = journal.cover_image
    crud.delete_journal(db, journal)
    upload.delete_cover(cover)
    return {"ok": True}


@router.put("/journals/{journal_id}/cover")
async def put_cover(journal_id: int, cover: UploadFile, _tok=Depends(require_token),
                    db: Session = Depends(get_db)):
    journal = _get_journal_or_404(db, journal_id)
    name = await upload.save_cover(cover)  # validasi tipe & ukuran di upload.py
    if name is None:
        raise ApiError(400, "File cover wajib dikirim.")
    old = journal.cover_image
    crud.update_journal(db, journal, {}, name)
    if old and old != name:
        upload.delete_cover(old)
    return journal_json(journal)


@router.delete("/journals/{journal_id}/cover")
def delete_cover(journal_id: int, _tok=Depends(require_token), db: Session = Depends(get_db)):
    journal = _get_journal_or_404(db, journal_id)
    old = journal.cover_image
    journal.cover_image = None
    db.commit()
    upload.delete_cover(old)
    return journal_json(journal)


# ---------- Pengguna ----------

@router.get("/users")
def list_users(page: int = Query(1, ge=1), _tok=Depends(require_token),
               db: Session = Depends(get_db)):
    total = crud.count_users(db)
    rows = crud.list_users_page(db, USERS_PER_PAGE, (page - 1) * USERS_PER_PAGE)
    items = [{"id": u.id, "nama_lengkap": u.nama_lengkap, "email": u.email,
              "created_at": _iso(u.created_at), "bookmarks": n} for u, n in rows]
    return {"items": items, "total": total, "page": page, "per_page": USERS_PER_PAGE,
            "pages": max(1, -(-total // USERS_PER_PAGE))}


@router.delete("/users/{user_id}")
def delete_user(user_id: int, _tok=Depends(require_token), db: Session = Depends(get_db)):
    user = db.get(models.User, user_id)
    if user is None:
        raise ApiError(404, "User tidak ditemukan.")
    crud.delete_user(db, user)
    return {"ok": True}


async def api_error_handler(request: Request, exc: ApiError):
    return JSONResponse({"detail": exc.detail, **exc.extra}, status_code=exc.status,
                        headers=exc.headers)
