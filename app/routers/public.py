"""Router area publik: pencarian & detail jurnal.

Pengunjung tanpa login dapat FREE_SEARCHES pencarian (maks FREE_PAGES halaman
scroll); setelah itu hasil diganti ajakan daftar/masuk (dicek di server).
"""
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from .. import auth, crud, seo
from ..database import get_db
from ..templating import templates

router = APIRouter(tags=["public"])

PAGE_SIZE = 12
FREE_SEARCHES = 3  # pencarian ber-kata-kunci/filter gratis per sesi (cookie, 8 jam)
FREE_PAGES = 3     # halaman infinite scroll gratis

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
    current_user = auth.get_current_user(request, db)
    if journal is None:
        return templates.TemplateResponse(
            request, "user/not_found.html",
            {"current_user": current_user}, status_code=404
        )
    is_bookmarked = bool(
        current_user and journal_id in crud.bookmarked_ids(db, current_user.id)
    )
    return templates.TemplateResponse(
        request, "user/detail.html",
        {"journal": journal, "current_user": current_user, "is_bookmarked": is_bookmarked},
    )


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
        if over_search or page > FREE_PAGES:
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
