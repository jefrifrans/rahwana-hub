"""Helper URL absolut untuk SEO (canonical, og:url, sitemap, robots).

SITE_URL (env, mis. https://domain.tld tanpa garis miring akhir) jadi sumber utama.
Kalau kosong, pakai base URL request; skema dipaksa https jika proxy mengirim
X-Forwarded-Proto=https (cPanel/LiteSpeed meneruskan HTTP polos ke app).
Catatan: tanpa SITE_URL, host diambil dari header Host. Set SITE_URL di produksi.
"""
import os
from urllib.parse import urlencode

from starlette.requests import Request

# Query /cari yang layak diindeks (halaman kategori); query lain = noindex.
INDEXABLE_SEARCH_PARAMS = ("bidang", "sinta")


def site_url(request: Request | None = None) -> str:
    env = os.getenv("SITE_URL", "").strip().rstrip("/")
    if env:
        return env
    if request is None:
        return ""
    base = str(request.base_url).rstrip("/")
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    if proto == "https" and base.startswith("http://"):
        base = "https://" + base[len("http://"):]
    return base


def absolute_url(request: Request | None, path: str = "/") -> str:
    if path.startswith(("http://", "https://")):
        return path
    return site_url(request) + "/" + path.lstrip("/")


def canonical_path(request: Request) -> str:
    """Path kanonik: tanpa query, kecuali bidang/sinta di /cari."""
    path = request.url.path
    if path == "/cari":
        keep = [(k, v) for k, v in request.query_params.multi_items()
                if k in INDEXABLE_SEARCH_PARAMS and v.strip()]
        if keep:
            return path + "?" + urlencode(sorted(keep))
    return path


def search_noindex(request: Request) -> bool:
    """True kalau /cari punya query selain bidang/sinta (hasil tak layak diindeks)."""
    return any(k not in INDEXABLE_SEARCH_PARAMS for k in request.query_params.keys())
