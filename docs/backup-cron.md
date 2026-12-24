# Backup harian jurnal.db (cPanel)

`backup_db.py` menyalin `jurnal.db` dengan sqlite3 backup API (aman walau aplikasi sedang jalan),
mengecek `PRAGMA integrity_check`, lalu menyimpan `backups/jurnal-YYYYmmdd-HHMMSS.db.gz`.
Hanya 14 file terbaru yang disimpan; yang lebih lama dihapus otomatis.

## Pasang cron (cPanel > Cron Jobs)

Jalan setiap hari jam 03:00 (zona waktu server). Ganti `USER`, `APP` dan versi Python sesuai akun:

```
0 3 * * * cd /home/USER/APP && /home/USER/virtualenv/APP/3.12/bin/python backup_db.py >> /home/USER/APP/logs/backup.log 2>&1
```

- Path Python virtualenv ada di cPanel > Setup Python App (baris "Enter to the virtual environment").
- Buat folder log sekali: `mkdir -p /home/USER/APP/logs && chmod 700 /home/USER/APP/logs`.
- Uji manual dulu: jalankan perintah tanpa `0 3 * * *` lewat Terminal, lalu cek `ls -l backups/`.
- Ubah jumlah simpanan: tambahkan `--keep 30`.

## Keamanan

- `backups/` dibuat dengan izin `700`, file `.gz` izin `600`, dan berisi `.htaccess`
  (`Require all denied`), jadi tidak bisa diunduh dari web walau folder aplikasi ada di `public_html`.
  Lebih baik lagi: taruh folder aplikasi di luar `public_html` (default Setup Python App).
- Aplikasi FastAPI hanya melayani `/static` dari `app/static`, bukan `backups/`.
- File `.db`, `.gz` dan folder `backups/` ada di `.gitignore`.
- Log hanya berisi nama file dan ukuran, tidak ada isi `.env`.

## Pulihkan

```
cd /home/USER/APP
cp jurnal.db jurnal.db.bak-sebelum-restore
gunzip -c backups/jurnal-YYYYmmdd-HHMMSS.db.gz > jurnal.db
```

Lalu restart aplikasi (cPanel > Setup Python App > Restart). Untuk PostgreSQL nanti, ganti isi skrip
dengan `pg_dump | gzip`; pola rotasi 14 file tetap sama.
