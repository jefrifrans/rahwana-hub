# Rahwana Admin (desktop)

Aplikasi admin Rahwana. Ini satu-satunya pintu admin: `/admin` di web ditutup di produksi.
Tauri v2 (Rust) + HTML/CSS/JS polos. Bicara ke Admin API v1 (`docs/admin-api.md`).

## Keamanan singkat

- Semua HTTP lewat command Rust (`reqwest` + rustls). Webview tidak punya akses jaringan,
  fs, atau shell (CSP ketat, capability hanya `core:default`).
- Produksi wajib sertifikat klien `.p12` (mTLS) dan `https`. `http` hanya untuk `127.0.0.1`/`localhost`.
- Token Bearer hanya di memori proses Rust, tidak pernah dikirim ke webview, hilang saat app ditutup
  atau Keluar (token dicabut lewat `/logout`).
- Password dan passphrase `.p12` tidak disimpan dan tidak dicetak ke log. Config hanya berisi URL server
  dan path `.p12` (opsi "Ingat lokasi file"):
  - Linux: `~/.config/com.rahwanahub.admin/config.json`
  - Windows: `%APPDATA%\com.rahwanahub.admin\config.json`
- Redirect tidak diikuti, timeout 30 detik.

## Fitur (paritas admin web)

| Halaman | Isi |
|---|---|
| Masuk | URL server, username, password, file `.p12` + passphrase (opsional untuk server lokal) |
| Dasbor | Total jurnal, total pengguna, jumlah per SINTA, jurnal tanpa SINTA, pengunjung web (kartu + grafik 30 hari, tersembunyi di server lama) |
| Daftar Jurnal | Tabel 50 per halaman, cari (nama/penerbit/ISSN), filter SINTA, edit, hapus dengan konfirmasi |
| Tambah/Edit Jurnal | Semua field admin web, cover JPG/PNG/WEBP maks 2 MB, hapus cover |
| Pengguna | Daftar + jumlah bookmark, hapus dengan konfirmasi |
| Keluar | Cabut token di server, kembali ke Masuk |

Jurnal yang sudah digabung (404 + `moved_to`) otomatis dibuka dengan id barunya.

## Prasyarat build

### Linux (Ubuntu 24.04)

```bash
sudo apt install -y build-essential curl wget file pkg-config libssl-dev \
  libwebkit2gtk-4.1-dev libsoup-3.0-dev libjavascriptcoregtk-4.1-dev \
  libayatana-appindicator3-dev librsvg2-dev libxdo-dev
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y   # tanpa sudo
```

Node 18+ untuk CLI Tauri. Lalu sekali: `cd desktop && npm install`.

### Windows

1. Microsoft C++ Build Tools ("Desktop development with C++").
2. WebView2 (bawaan Windows 10/11).
3. Rust dari https://rustup.rs (toolchain `stable-msvc`) dan Node 18+.
4. `cd desktop && npm install`.

Build `.msi` harus dijalankan di Windows (WiX diunduh otomatis oleh Tauri).

## Menjalankan & build

```bash
cd desktop
npm run dev                          # = cargo tauri dev
npx tauri build --bundles deb        # Linux .deb
npx tauri build --bundles appimage   # Linux .AppImage (unduh linuxdeploy saat pertama)
npx tauri build --bundles msi        # Windows .msi (di Windows)
```

Hasil ada di `src-tauri/target/release/bundle/{deb,appimage,msi}/`.

## Tes

```bash
cd desktop/src-tauri
cargo test                           # unit: URL server, path aman
# ujung-ke-ujung ke server dev (ADMIN_REQUIRE_MTLS=0), password dibaca dari file:
RW_SERVER=http://127.0.0.1:8000 RW_USER=<admin> RW_PW_FILE=<file-password> \
  cargo test -- --ignored e2e
# .p12 -> mTLS ke server TLS uji yang mewajibkan sertifikat klien (lihat komentar mtls_p12):
RW_TLS_DIR=<dir> RW_P12_PASS=<passphrase> cargo test -- --ignored mtls
```

Tes e2e membuat jurnal uji, mengubahnya, memasang lalu menghapus cover, lalu menghapus jurnal itu.
Jalankan hanya ke salinan database, bukan `jurnal.db` utama:

```bash
cp jurnal.db /tmp/uji.db
DATABASE_URL=sqlite:////tmp/uji.db python seed_admin.py <admin> <password>
DATABASE_URL=sqlite:////tmp/uji.db ADMIN_REQUIRE_MTLS=0 uvicorn app.main:app --port 8000
```

## Memasang sertifikat klien

Sertifikat dibuat per perangkat oleh pengelola server (`docs/deploy-vps.md` bagian 4).

1. Terima file `admin-<perangkat>.p12` dan passphrase-nya lewat jalur terpisah
   (mis. file lewat flashdisk, passphrase lewat password manager).
2. Simpan di folder pribadi, izin hanya untuk user sendiri:
   - Linux: `mkdir -p ~/.config/rahwana && mv admin-*.p12 ~/.config/rahwana/ && chmod 600 ~/.config/rahwana/*.p12`
   - Windows: `%USERPROFILE%\Documents\Rahwana\` (bukan folder bersama)
3. Tidak perlu impor ke sistem/browser. Aplikasi membaca file `.p12` langsung.
4. Format `.p12` OpenSSL 3 (AES) dan `-legacy` sama-sama didukung, kunci RSA maupun EC.
5. Laptop hilang: minta pengelola server mencabut sertifikat itu dan mengganti password admin.

## Cara masuk

1. Buka **Rahwana Admin**.
2. Server: `https://admin.rahwanahub.com` (path `/api/admin/v1` ditambah otomatis).
3. Isi username dan password admin.
4. Buka **Sertifikat klien**, klik **Pilih**, pilih file `.p12`, isi passphrase.
5. **Masuk**. Token berlaku 8 jam. Setelah itu app kembali ke layar Masuk.

Pesan yang mungkin muncul:

| Pesan | Arti |
|---|---|
| Sertifikat atau passphrase salah. | File `.p12` rusak atau passphrase keliru |
| Tidak bisa terhubung ke server. Cek URL dan sertifikat. | Jaringan, DNS, atau Nginx menolak sertifikat |
| Tidak ditemukan. | Gerbang mTLS/IP server menolak (API membalas 404) |
| Terlalu banyak percobaan. Coba lagi dalam N detik. | Lockout 5 gagal / 5 menit |

Mode lokal (pengembangan): server `http://127.0.0.1:8000`, sertifikat dikosongkan.

## Struktur

```
desktop/
  src/                 frontend (index.html, base.css = salinan tema web, app.css, app.js)
  src-tauri/src/lib.rs command Tauri
  src-tauri/src/api.rs klien Admin API, .p12 -> identitas rustls, tes
  src-tauri/src/config.rs config non-rahasia
  src-tauri/tauri.conf.json  CSP, jendela, bundle
```

`base.css` disalin dari `app/static/css/style.css` (variabel `:root`, tombol, badge SINTA,
sidebar, tabel, form). Kalau tema web berubah, salin ulang bagian itu.
