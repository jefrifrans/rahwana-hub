import gzip
import sqlite3
from datetime import datetime, timedelta

import backup_db


def _make_db(path, rows=50):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE journals (id INTEGER PRIMARY KEY, nama TEXT)")
    con.executemany("INSERT INTO journals (nama) VALUES (?)", [(f"J{i}",) for i in range(rows)])
    con.commit()
    return con


def _restore(gz, tmp_path):
    out = tmp_path / "restored.db"
    out.write_bytes(gzip.decompress(gz.read_bytes()))
    con = sqlite3.connect(out)
    try:
        return con.execute("SELECT COUNT(*) FROM journals").fetchone()[0]
    finally:
        con.close()


def test_backup_creates_valid_gzip_and_protects_dir(tmp_path):
    db = tmp_path / "jurnal.db"
    _make_db(db).close()
    dest = tmp_path / "backups"
    out = backup_db.backup(db, dest, now=datetime(2026, 12, 24, 3, 0, 0))
    assert out.name == "jurnal-20261224-030000.db.gz"
    assert _restore(out, tmp_path) == 50
    assert "Require all denied" in (dest / ".htaccess").read_text()
    assert (dest.stat().st_mode & 0o777) == 0o700
    assert [p.name for p in dest.iterdir() if p.name.startswith(".backup-") or p.suffix == ".part"] == []


def test_backup_while_connection_holds_uncommitted_write(tmp_path):
    db = tmp_path / "jurnal.db"
    con = _make_db(db)
    con.execute("INSERT INTO journals (nama) VALUES ('belum-commit')")  # transaksi terbuka
    out = backup_db.backup(db, tmp_path / "b")
    assert _restore(out, tmp_path) == 50  # hanya data yang sudah commit
    con.commit()
    out2 = backup_db.backup(db, tmp_path / "b")
    assert out2 != out
    assert _restore(out2, tmp_path) == 51
    con.close()


def test_keeps_only_newest_14(tmp_path):
    db = tmp_path / "jurnal.db"
    _make_db(db, 3).close()
    dest = tmp_path / "backups"
    start = datetime(2026, 12, 1, 3, 0, 0)
    for d in range(20):
        backup_db.backup(db, dest, keep=14, now=start + timedelta(days=d))
    names = sorted(p.name for p in dest.glob("jurnal-*.db.gz"))
    assert len(names) == 14
    assert names[0] == "jurnal-20261207-030000.db.gz"
    assert names[-1] == "jurnal-20261220-030000.db.gz"
    (dest / "catatan.txt").write_text("bukan backup")
    backup_db.prune(dest, 2)
    assert (dest / "catatan.txt").exists()


def test_main_missing_db_returns_error(tmp_path, capsys):
    assert backup_db.main(["--db", str(tmp_path / "tidak-ada.db"), "--dir", str(tmp_path / "b")]) == 1
    assert "GAGAL" in capsys.readouterr().err


def test_backups_dir_not_served_by_app(client):
    for path in ("/backups/", "/static/../backups/", "/backups/.htaccess"):
        assert client.get(path).status_code in (404, 403, 405)
