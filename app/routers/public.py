"""Router area publik: pencarian & detail jurnal.

Pengunjung tanpa login dapat FREE_SEARCHES pencarian (maks FREE_PAGES halaman
scroll); setelah itu hasil diganti ajakan daftar/masuk (dicek di server).
"""
from types import SimpleNamespace
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from sqlalchemy.orm import Session

from .. import antibot, auth, crud, seo
from ..database import get_db
from ..templating import template_exists, templates

router = APIRouter(tags=["public"])

PAGE_SIZE = 12
FREE_SEARCHES = 3  # pencarian ber-kata-kunci/filter gratis per sesi (cookie, 8 jam)
FREE_PAGES = 3     # halaman infinite scroll gratis
# Selain cookie, kuota tamu juga dihitung per IP (antibot.GUEST_IP_MULTIPLIER x kuota,
# jendela 8 jam), jadi menghapus cookie tidak mereset jatah.

CONTACT_FIELDS = ("contact_person", "contact_info")

BIDANG_OPTIONS = [
    "Teknik", "Sains", "Kedokteran", "Sosial Humaniora",
    "Ekonomi", "Pendidikan", "Hukum", "Pertanian",
]
SINTA_OPTIONS = ["S1", "S2", "S3", "S4", "S5", "S6"]


@router.get("/", response_class=HTMLResponse)
def landing_page(request: Request, db: Session = Depends(get_db)):
    return templates.TemplateResponse(
        request,
        "user/landing.html",
        {
            "current_user": auth.get_current_user(request, db),
            "sinta_options": SINTA_OPTIONS,
            "bidang_options": BIDANG_OPTIONS,
            "bidang_count": len(BIDANG_OPTIONS),
            "total": crud.count_journals(db),
        },
    )


@router.get("/sumbangan", include_in_schema=False)
def donation_old():
    return RedirectResponse("/donasi", status_code=301)  # tautan lama


@router.get("/donasi", response_class=HTMLResponse)
def donation_page(request: Request, db: Session = Depends(get_db)):
    return templates.TemplateResponse(
        request, "user/donasi.html",
        {"current_user": auth.get_current_user(request, db)},
    )


@router.get("/cari", response_class=HTMLResponse)
def search_page(request: Request, db: Session = Depends(get_db)):
    return templates.TemplateResponse(
        request,
        "user/search.html",
        {
            "current_user": auth.get_current_user(request, db),
            # Query selain bidang/sinta → UI pasang <meta name="robots" content="noindex,follow">.
            "noindex": seo.search_noindex(request),
            "sinta_options": SINTA_OPTIONS,
            "bidang_options": BIDANG_OPTIONS,
        },
    )


@router.get("/journals/{journal_id}", response_class=HTMLResponse)
def journal_detail(journal_id: int, request: Request, db: Session = Depends(get_db)):
    journal = crud.get_journal(db, journal_id)
    if journal is None:
        new_id = crud.journal_alias(db, journal_id)
        if new_id is not None:  # jurnal dobel yang sudah digabung: jaga link lama (Google, bookmark luar)
            return RedirectResponse(f"/journals/{new_id}", status_code=301)
    current_user = auth.get_current_user(request, db)
    if journal is None:
        return templates.TemplateResponse(
            request, "user/not_found.html",
            {"current_user": current_user}, status_code=404
        )
    is_bookmarked = bool(
        current_user and journal_id in crud.bookmarked_ids(db, current_user.id)
    )
    # Kontak redaksi hanya untuk yang login. Untuk tamu, template menerima salinan
    # tanpa kontak, jadi kontak tidak bisa bocor ke HTML maupun JSON-LD.
    show_contact = bool(current_user or auth.get_current_admin(request, db))
    return templates.TemplateResponse(
        request, "user/detail.html",
        {"journal": journal if show_contact else public_journal(journal),
         "current_user": current_user, "is_bookmarked": is_bookmarked,
         "show_contact": show_contact},
    )


def public_journal(journal) -> SimpleNamespace:
    """Salinan baca-saja tanpa kontak (objek ORM tidak diubah, jadi tak ada risiko tersimpan)."""
    data = {c.name: getattr(journal, c.name) for c in journal.__table__.columns}
    data["has_contact"] = any(data[f] for f in CONTACT_FIELDS)
    data.update(dict.fromkeys(CONTACT_FIELDS))
    return SimpleNamespace(**data)


@router.get("/ketentuan", response_class=HTMLResponse)
def terms_page(request: Request, db: Session = Depends(get_db)):
    if not template_exists("user/ketentuan.html"):
        return PlainTextResponse("Ketentuan penggunaan Rahwana sedang disiapkan.")
    return templates.TemplateResponse(
        request, "user/ketentuan.html", {"current_user": auth.get_current_user(request, db)},
    )


TRAP_HTML = ("<!DOCTYPE html><html lang=\"id\"><head><meta charset=\"utf-8\">"
             "<meta name=\"robots\" content=\"noindex,nofollow\"><title>Arsip</title></head>"
             "<body><p>Arsip sedang disiapkan.</p></body></html>")


@router.get(antibot.TRAP_PATH, response_class=HTMLResponse, include_in_schema=False)
def bot_trap():
    """Jebakan bot: dilarang di robots.txt, noindex, tidak di sitemap. Pemblokiran IP
    dilakukan middleware antibot (bot mesin pencari terverifikasi dikecualikan)."""
    return HTMLResponse(TRAP_HTML, headers={"X-Robots-Tag": "noindex, nofollow"})


def too_many_response(request: Request, retry_after: int, blocked: bool = False):
    """429 (rate limit) atau 403 (IP terblokir jebakan) + Retry-After.
    Template user/terlalu_banyak.html (dari UI) bila ada; selain itu teks polos."""
    status = 403 if blocked else 429
    headers = {"Retry-After": str(retry_after), "Cache-Control": "no-store"}
    msg = (f"Akses dari alamat ini diblokir sementara. Coba lagi dalam {retry_after} detik."
           if blocked else f"Terlalu banyak permintaan. Coba lagi dalam {retry_after} detik.")
    if request.url.path.startswith("/api/"):  # potongan HTML untuk fetch() di halaman cari
        return HTMLResponse(f'<p class="rate-limit">{msg}</p>', status_code=status, headers=headers)
    if template_exists("user/terlalu_banyak.html"):
        try:
            return templates.TemplateResponse(
                request, "user/terlalu_banyak.html",
                {"retry_after": retry_after, "diblokir": blocked}, status_code=status, headers=headers,
            )
        except Exception:  # noqa: BLE001 - template rusak jangan bikin 500 saat dibanjiri
            pass
    return PlainTextResponse(msg, status_code=status, headers=headers)


@router.get("/api/search", response_class=HTMLResponse)
def api_search(
    request: Request,
    q: str | None = None,
    sinta: str | None = None,
    bidang: str | None = None,
    fee: str | None = None,
    page: int = Query(1, ge=1),
    seed: int = Query(0, ge=0, le=1_000_000),
    sort: str | None = None,
    db: Session = Depends(get_db),
):
    """Kembalikan potongan HTML grid hasil (dipanggil via fetch dari search.html).

    `sort` hanya mengubah urutan, tidak dihitung sebagai pencarian baru di kuota tamu.
    """
    sort = crud.clean_sort(sort)
    filters = {k: v.strip() for k, v in {"q": q, "sinta": sinta, "bidang": bidang, "fee": fee}.items() if v and v.strip()}

    # Kalimat bebas: "teknik kimia sinta 2" -> q "teknik kimia" + S2. Dropdown menang.
    q_words, q_sinta = crud.parse_query(filters.get("q"))
    detected_sinta = q_sinta if q_sinta and not filters.get("sinta") else None
    effective = {
        "q": q_words.lower() if q_words else None,  # pencarian case-insensitive
        "sinta": filters.get("sinta") or q_sinta,
        "bidang": filters.get("bidang"),
        "fee": filters.get("fee"),
    }
    effective = {k: v for k, v in effective.items() if v}

    logged_in = auth.get_current_user(request, db) or auth.get_current_admin(request, db)
    if not logged_in:
        used = request.session.get("free_searches", [])
        # Key kuota = filter yang benar-benar dijalankan, jadi "kimia s2" dan
        # "kimia" + dropdown S2 dihitung satu pencarian; key sama = hasil sama.
        key = urlencode(sorted(effective.items()))
        over_search = bool(key) and key not in used and len(used) >= FREE_SEARCHES
        over_ip = not (over_search or page > FREE_PAGES) and not antibot.guest_ip_allows(
            auth.client_ip(request), key, page, FREE_SEARCHES, FREE_PAGES)
        if over_search or page > FREE_PAGES or over_ip:
            next_url = "/cari" + ("?" + urlencode(filters) if filters else "")
            return templates.TemplateResponse(request, "user/_wall.html", {"next": next_url})
        if key and key not in used:
            request.session["free_searches"] = used + [key]

    offset = (page - 1) * PAGE_SIZE
    rows, total = crud.search_journals(
        db, q=effective.get("q"), sinta=effective.get("sinta"),
        bidang=effective.get("bidang"), fee=effective.get("fee"),
        limit=PAGE_SIZE, offset=offset, seed=seed, sort=sort,
    )
    has_next = offset + len(rows) < total
    return templates.TemplateResponse(
        request,
        "user/_results.html",
        {
            "journals": rows,
            "total": total,
            "page": page,
            "has_next": has_next,
            "has_prev": page > 1,
            "sort": sort or "",
            "detected_sinta": detected_sinta,
        },
    )
