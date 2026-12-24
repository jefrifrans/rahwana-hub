# Migrasi manual: tabel journal_aliases (redirect 301 id jurnal lama)

Tidak ada Alembic. Tabel ini dipakai `/journals/<id>`: id yang sudah digabung -> 301 ke id_simpan.

## Produksi (cPanel)
1. Backup dulu: `python backup_db.py` (atau `cp jurnal.db jurnal.db.bak-sebelum-alias`).
2. Tabel dibuat otomatis oleh `Base.metadata.create_all` saat app start (restart Passenger: `touch tmp/restart.txt`).
   Atau manual (SQLite & PostgreSQL sama):
   ```sql
   CREATE TABLE IF NOT EXISTS journal_aliases (
     old_id INTEGER PRIMARY KEY,
     new_id INTEGER NOT NULL REFERENCES journals(id) ON DELETE CASCADE,
     created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
   );
   CREATE INDEX IF NOT EXISTS ix_journal_aliases_new_id ON journal_aliases(new_id);
   ```
3. FTS (`journals_fts` + trigger) tidak berubah; penghapusan jurnal disinkronkan trigger `journals_fts_ad`.
4. Penggabungan dobel: `python dedupe_apply.py --approved <csv> [--exclude a:b] --apply`
   (backup otomatis `jurnal.db.bak-<label>`, satu transaksi, cek integrity + FTS di akhir; exit 1 kalau gagal).

## Rollback
Kembalikan backup `jurnal.db.bak-sebelum-dedupe-tinggi`. Tabel alias boleh dibiarkan (kosong = tak berefek) atau `DROP TABLE journal_aliases;`.

# Migrasi manual: tabel admin_tokens (API admin desktop, /api/admin/v1)

Dibuat otomatis oleh `create_all` saat app start. Manual (SQLite & PostgreSQL):

```sql
CREATE TABLE IF NOT EXISTS admin_tokens (
  id INTEGER PRIMARY KEY,            -- PostgreSQL: id SERIAL PRIMARY KEY
  admin_id INTEGER NOT NULL REFERENCES admins(id) ON DELETE CASCADE,
  token_hash VARCHAR(64) NOT NULL UNIQUE,   -- SHA-256 hex; token mentah tidak disimpan
  created_at TIMESTAMP NOT NULL,            -- UTC
  expires_at TIMESTAMP NOT NULL,
  revoked_at TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_admin_tokens_admin_id ON admin_tokens(admin_id);
CREATE INDEX IF NOT EXISTS ix_admin_tokens_expires_at ON admin_tokens(expires_at);
```

Tidak menyentuh `journals`, jadi FTS tidak berubah. Rollback: `DROP TABLE admin_tokens;`
(semua token desktop jadi tidak berlaku). Cabut semua token tanpa drop:
`UPDATE admin_tokens SET revoked_at=CURRENT_TIMESTAMP WHERE revoked_at IS NULL;`
