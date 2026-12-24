"""Setup tes: DB SQLite sementara (bukan jurnal.db) + TestClient.

Env diset SEBELUM app diimpor, karena database.py & main.py membaca env saat import.
load_dotenv() tidak menimpa env yang sudah ada, jadi .env tidak ikut terpakai di sini.
"""
import os
import secrets
import tempfile
from pathlib import Path

import pytest

_TMP = tempfile.mkdtemp(prefix="rahwana-test-")
os.environ["DATABASE_URL"] = f"sqlite:///{Path(_TMP) / 'test.db'}"
os.environ["SECRET_KEY"] = secrets.token_urlsafe(32)
os.environ["COOKIE_INSECURE"] = "1"  # TestClient pakai http://
# Tes lama memakai admin web; tes admin API mengubah flag ini lewat monkeypatch.
os.environ["ADMIN_WEB_ENABLED"] = "1"
os.environ["ADMIN_REQUIRE_MTLS"] = "0"
os.environ.pop("ADMIN_API_HOST", None)

from fastapi.testclient import TestClient  # noqa: E402

from app import models  # noqa: E402
from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture()
def db():
    Base.metadata.drop_all(bind=engine)
    with engine.begin() as conn:  # FTS dibuat ulang oleh listener after_create
        conn.exec_driver_sql("DROP TABLE IF EXISTS journals_fts")
    Base.metadata.create_all(bind=engine)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def client(db):
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def journals(db):
    """Data contoh: campuran huruf besar/kecil, skor SINTA, dan tanpa skor."""
    rows = [
        ("delta", "S3", "Rp 500.000"),
        ("Alpha", "S5", None),
        ("charlie", None, "Gratis"),
        ("Bravo", "S1", "Rp 1.000.000"),
        ("echo", "S6", None),
        ("Foxtrot", None, "Rp 250.000"),
        ("golf", "S1", "Gratis"),
    ]
    for nama, sinta, fee in rows:
        db.add(models.Journal(nama_jurnal=nama, sinta_score=sinta, fee=fee))
    db.commit()
    return rows


@pytest.fixture(autouse=True)
def _reset_antibot():
    """State rate limit/kuota IP/jebakan in-memory: bersihkan di tiap tes."""
    from app import antibot
    antibot.reset()
    yield
    antibot.reset()
