# Migrasi manual: statistik pengunjung (visitor_daily, visitor_hashes, visitor_salts)

Tidak ada Alembic. Tiga tabel BARU, tidak mengubah tabel lama, `journals` maupun FTS
(`journals_fts` + trigger tetap). Dipakai `app/visitors.py` dan field `visitors` di
`GET /api/admin/v1/stats`.

## Produksi (cPanel)
1. Backup dulu: `python backup_db.py` (atau `cp jurnal.db jurnal.db.bak-sebelum-visitor`).
2. Tabel dibuat otomatis oleh `Base.metadata.create_all` saat app start
   (restart Passenger: `touch tmp/restart.txt`). Atau manual (SQLite & PostgreSQL sama):
   ```sql
   CREATE TABLE IF NOT EXISTS visitor_daily (
     day DATE PRIMARY KEY,
     visitors INTEGER NOT NULL,
     views INTEGER NOT NULL,
     logged_in INTEGER NOT NULL
   );
   CREATE TABLE IF NOT EXISTS visitor_hashes (
     day DATE NOT NULL,
     visitor_hash VARCHAR(64) NOT NULL,
     logged_in BOOLEAN NOT NULL,
     PRIMARY KEY (day, visitor_hash)
   );
   CREATE TABLE IF NOT EXISTS visitor_salts (
     day DATE PRIMARY KEY,
     salt VARCHAR(64) NOT NULL
   );
   ```
3. Tidak ada data lama yang perlu diisi: hitungan mulai dari 0 sejak deploy.

## Privasi
- Disimpan hanya SHA-256(garam harian acak + IP + User-Agent), tidak ada IP/UA mentah.
- Garam hari lalu dihapus otomatis; hash dihapus setelah lewat 2 hari. `visitor_daily`
  hanya angka per tanggal.

## Rollback
Kembalikan kode lama; tabel boleh dibiarkan atau
`DROP TABLE visitor_daily; DROP TABLE visitor_hashes; DROP TABLE visitor_salts;`.
