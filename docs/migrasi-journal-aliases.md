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
