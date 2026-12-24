"""Tes SEO sisi server: robots.txt, sitemap, X-Robots-Tag, 404, noindex /cari."""
import xml.etree.ElementTree as ET
from datetime import datetime

import pytest

from app import models, seo
from app.routers import seo as seo_router

NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}


@pytest.fixture(autouse=True)
def _site_url(monkeypatch):
    monkeypatch.setenv("SITE_URL", "https://contoh.test/")  # garis miring akhir dibuang


def parse(resp):
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/xml")
    assert "max-age=3600" in resp.headers["cache-control"]
    return ET.fromstring(resp.content)  # gagal kalau XML tidak valid


def locs(root, tag):
    return [e.text for e in root.findall(f"sm:{tag}/sm:loc", NS)]


# ---------- robots.txt ----------

def test_robots(client):
    r = client.get("/robots.txt")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    lines = r.text.splitlines()
    assert "Allow: /" in lines
    for p in ("/akun", "/api/", "/masuk", "/daftar", "/keluar"):
        assert f"Disallow: {p}" in lines
    assert "admin" not in r.text  # admin web ditutup: jangan beri petunjuk
    assert "Sitemap: https://contoh.test/sitemap.xml" in lines


# ---------- sitemap ----------

def test_sitemap_index_dan_potongan(client, db, monkeypatch):
    monkeypatch.setattr(seo_router, "SITEMAP_CHUNK", 3)
    for i in range(7):
        db.add(models.Journal(nama_jurnal=f"J{i}", updated_at=datetime(2026, 5, i + 1)))
    db.commit()

    root = parse(client.get("/sitemap.xml"))
    assert root.tag == "{%s}sitemapindex" % NS["sm"]
    assert locs(root, "sitemap") == [
        "https://contoh.test/sitemap-pages.xml",
        "https://contoh.test/sitemap-journals-1.xml",
        "https://contoh.test/sitemap-journals-2.xml",
        "https://contoh.test/sitemap-journals-3.xml",
    ]

    all_urls = []
    for n in (1, 2, 3):
        root = parse(client.get(f"/sitemap-journals-{n}.xml"))
        all_urls += locs(root, "url")
        for url in root.findall("sm:url", NS):
            assert url.find("sm:lastmod", NS).text.startswith("2026-05-")
    assert len(all_urls) == 7 == len(set(all_urls))
    assert all_urls[0].startswith("https://contoh.test/journals/")

    assert client.get("/sitemap-journals-4.xml").status_code == 404
    assert client.get("/sitemap-journals-0.xml").status_code == 404


def test_sitemap_pages_berisi_bidang_dan_escape(client):
    root = parse(client.get("/sitemap-pages.xml"))
    urls = locs(root, "url")
    assert urls[:4] == ["https://contoh.test/", "https://contoh.test/cari", "https://contoh.test/donasi",
                        "https://contoh.test/ketentuan"]
    assert "https://contoh.test/cari?bidang=Sosial+Humaniora" in urls
    assert len(urls) == 4 + 8


def test_sitemap_xml_escape(client, monkeypatch):
    monkeypatch.setenv("SITE_URL", "https://contoh.test/a&b")
    r = client.get("/sitemap-pages.xml")
    assert "a&amp;b" in r.text
    assert locs(parse(r), "url")[0] == "https://contoh.test/a&b/"


# ---------- SITE_URL fallback ----------

def test_site_url_fallback_paksa_https_dari_proxy(client, monkeypatch):
    monkeypatch.delenv("SITE_URL")
    r = client.get("/robots.txt")
    assert "Sitemap: http://testserver/sitemap.xml" in r.text
    r = client.get("/robots.txt", headers={"X-Forwarded-Proto": "https"})
    assert "Sitemap: https://testserver/sitemap.xml" in r.text


def test_template_dapat_site_url_dan_canonical(client):
    r = client.get("/cari", params={"bidang": "Teknik", "q": "x"})
    assert r.context["site_url"] == "https://contoh.test"
    assert r.context["canonical_url"] == "https://contoh.test/cari?bidang=Teknik"


def test_abs_url_global_jinja(client):
    from app.templating import templates
    r = client.get("/donasi")
    tpl = templates.env.from_string("{{ abs_url('/journals/5') }}|{{ site_url }}")
    assert tpl.render(**r.context) == "https://contoh.test/journals/5|https://contoh.test"


# ---------- X-Robots-Tag & noindex ----------

@pytest.mark.parametrize("path", [
    "/admin/login", "/admin", "/akun/bookmark", "/masuk", "/daftar", "/api/search",
])
def test_halaman_privat_noindex(client, path):
    r = client.get(path, follow_redirects=False)
    assert r.headers.get("x-robots-tag") == "noindex", path


@pytest.mark.parametrize("path", [
    "/", "/cari", "/cari?bidang=Teknik", "/donasi", "/robots.txt", "/sitemap.xml",
])
def test_halaman_publik_tidak_noindex(client, path):
    r = client.get(path)
    assert r.status_code == 200
    assert "x-robots-tag" not in r.headers, path


def test_journal_detail_tidak_ada_404_tanpa_noindex_header(client, journals):
    r = client.get("/journals/999999")
    assert r.status_code == 404
    ok = client.get("/journals/1")
    assert ok.status_code == 200 and "x-robots-tag" not in ok.headers


@pytest.mark.parametrize("query,expected", [
    ("", False),
    ("?bidang=Teknik", False),
    ("?sinta=S2&bidang=Hukum", False),
    ("?q=fisika", True),
    ("?bidang=Teknik&fee=gratis", True),
    ("?utm_source=x", True),
])
def test_cari_noindex_flag(client, query, expected):
    r = client.get("/cari" + query)
    assert r.context["noindex"] is expected


def test_search_noindex_helper_tanpa_query():
    from starlette.requests import Request
    req = Request({"type": "http", "path": "/cari", "query_string": b"", "headers": []})
    assert seo.search_noindex(req) is False
