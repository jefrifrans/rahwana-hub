"""robots.txt dan sitemap XML (sitemap index + potongan jurnal per 10 ribu)."""
from datetime import datetime
from urllib.parse import urlencode
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, Request
from fastapi.responses import PlainTextResponse, Response
from sqlalchemy.orm import Session

from .. import antibot, crud, seo
from ..database import get_db
from .public import BIDANG_OPTIONS

router = APIRouter(tags=["seo"], include_in_schema=False)

SITEMAP_CHUNK = 10_000
CACHE_HEADERS = {"Cache-Control": "public, max-age=3600"}
XML_HEAD = '<?xml version="1.0" encoding="UTF-8"?>\n'
NS = 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'

# /admin sengaja tidak disebut (admin web ditutup; jangan beri petunjuk). Tetap noindex via header.
ROBOTS_DISALLOW = ("/akun", "/api/", "/masuk", "/daftar", "/keluar", antibot.TRAP_PATH)


def _xml(body: str) -> Response:
    return Response(XML_HEAD + body, media_type="application/xml", headers=CACHE_HEADERS)


def _url(loc: str, lastmod: datetime | None = None) -> str:
    mod = f"<lastmod>{lastmod.date().isoformat()}</lastmod>" if lastmod else ""
    return f"<url><loc>{escape(loc)}</loc>{mod}</url>"


@router.get("/robots.txt", response_class=PlainTextResponse)
def robots(request: Request):
    lines = ["User-agent: *", "Allow: /"]
    lines += [f"Disallow: {p}" for p in ROBOTS_DISALLOW]
    lines += ["", f"Sitemap: {seo.absolute_url(request, '/sitemap.xml')}", ""]
    return PlainTextResponse("\n".join(lines), headers=CACHE_HEADERS)


@router.get("/sitemap.xml")
def sitemap_index(request: Request, db: Session = Depends(get_db)):
    chunks = max(1, -(-crud.count_journals(db) // SITEMAP_CHUNK))
    paths = ["/sitemap-pages.xml"] + [f"/sitemap-journals-{n}.xml" for n in range(1, chunks + 1)]
    items = "".join(
        f"<sitemap><loc>{escape(seo.absolute_url(request, p))}</loc></sitemap>" for p in paths
    )
    return _xml(f"<sitemapindex {NS}>{items}</sitemapindex>")


@router.get("/sitemap-pages.xml")
def sitemap_pages(request: Request):
    paths = ["/", "/cari", "/donasi", "/ketentuan"]
    paths += ["/cari?" + urlencode({"bidang": b}) for b in BIDANG_OPTIONS]
    items = "".join(_url(seo.absolute_url(request, p)) for p in paths)
    return _xml(f"<urlset {NS}>{items}</urlset>")


@router.get("/sitemap-journals-{n:int}.xml")
def sitemap_journals(n: int, request: Request, db: Session = Depends(get_db)):
    rows = crud.journal_sitemap_rows(db, SITEMAP_CHUNK, (n - 1) * SITEMAP_CHUNK) if n >= 1 else []
    if not rows:
        return Response("Not Found", status_code=404, media_type="text/plain")
    items = "".join(_url(seo.absolute_url(request, f"/journals/{jid}"), mod) for jid, mod in rows)
    return _xml(f"<urlset {NS}>{items}</urlset>")
