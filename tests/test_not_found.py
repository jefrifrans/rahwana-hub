"""404 umum: path ngawur → halaman HTML (noindex); API & statis tetap JSON."""


def test_path_ngawur_html_404(client):
    r = client.get("/halaman-ngawur")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("text/html")
    assert "Halaman tidak ditemukan" in r.text
    assert 'name="robots" content="noindex' in r.text
    assert r.headers.get("X-Robots-Tag") == "noindex"
    assert 'action="/cari"' in r.text and 'href="/"' in r.text
    assert "<script>" not in r.text and "onclick=" not in r.text and 'style="' not in r.text


def test_api_ngawur_json_404(client):
    r = client.get("/api/ngawur")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/json")
    assert r.json() == {"detail": "Not Found"}


def test_static_ngawur_bukan_html(client):
    r = client.get("/static/tidak-ada.css")
    assert r.status_code == 404
    assert not r.headers["content-type"].startswith("text/html")


def test_jurnal_tidak_ada_tetap_halaman_jurnal(client):
    r = client.get("/journals/999999")
    assert r.status_code == 404
    assert "Jurnal yang kamu cari tidak ditemukan" in r.text


def test_metode_salah_bukan_404(client):
    r = client.post("/cari")
    assert r.status_code == 405


def test_404_header_ikut_status_login(client):
    client.post("/daftar", data={"nama_lengkap": "Tes Empat", "email": "t404@contoh.id",
                                  "password": "rahasia-panjang-123"}, follow_redirects=False)
    r = client.get("/halaman-ngawur")
    assert r.status_code == 404
    assert "Tes Empat" in r.text and 'href="/masuk"' not in r.text
