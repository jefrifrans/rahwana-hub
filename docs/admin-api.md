# Admin API v1 (aplikasi desktop)

Base URL produksi: `https://admin.rahwanahub.com/api/admin/v1`
Dev lokal: `http://127.0.0.1:8000/api/admin/v1` (dengan `ADMIN_REQUIRE_MTLS=0`).

Semua request & respons JSON (UTF-8), kecuali upload cover (multipart).
Waktu dalam UTC ISO 8601 dengan akhiran `Z`, contoh `2026-12-24T18:30:00Z`.

## Keamanan

| Lapisan | Aturan |
|---|---|
| mTLS | Produksi (`ADMIN_REQUIRE_MTLS=1`, default): Nginx wajib memverifikasi sertifikat klien. App hanya menerima request dari peer `127.0.0.1` dengan header `X-Client-Verify: SUCCESS`; selain itu **404**. |
| Host | Opsional `ADMIN_API_HOST=admin.rahwanahub.com`: Host lain langsung **404**. |
| Allowlist IP | `ADMIN_ALLOWED_IPS` tetap berlaku untuk `/api/admin/*` (IP lain **404**). |
| Auth | Hanya `Authorization: Bearer <token>`. Tanpa cookie, jadi tidak ada CSRF. Request yang membawa cookie sesi admin web ditolak **400**. Respons API tidak pernah memasang cookie. |
| Token | 32 byte acak (base64url, ±43 karakter). Server hanya menyimpan SHA-256-nya. Berlaku 8 jam sejak login (tidak diperpanjang otomatis). Bisa dicabut lewat `/logout`. |
| Lockout | Login gagal 5 kali dalam 5 menit dari IP yang sama: **429** + `Retry-After` (detik), juga untuk password yang benar. Sama dengan lockout login admin web. |

Aplikasi desktop: kirim request dari sisi Rust (mis. `reqwest` dengan identitas klien), bukan
`fetch` webview. Server tidak memasang CORS.

## Format error

```json
{"detail": "Pesan dalam Bahasa Indonesia."}
```

| Kode | Arti |
|---|---|
| 400 | Validasi gagal (lihat `detail`) atau cookie sesi admin ikut terkirim |
| 401 | Token tidak ada/salah/kedaluwarsa/dicabut. Header `WWW-Authenticate: Bearer`. Login ulang. |
| 404 | Data tidak ada, **atau** gerbang mTLS/Host/IP menolak (`{"detail":"Not Found"}`) |
| 422 | Bentuk body/parameter salah (format FastAPI: `detail` berupa daftar) |
| 429 | Terlalu banyak percobaan login, lihat `Retry-After` |

Jurnal yang sudah digabung (tabel `journal_aliases`) membalas 404 dengan id penggantinya:

```json
{"detail": "Jurnal ini sudah digabung ke id 9985.", "moved_to": 9985}
```

## Endpoint

### POST /login
Body `{"username": "...", "password": "..."}` → 200:
```json
{"token": "…", "token_type": "Bearer", "expires_at": "2026-12-25T02:30:00Z",
 "admin": {"id": 1, "username": "admin"}}
```
401 salah, 429 terkunci.

### POST /logout
Mencabut token yang dipakai. → `{"ok": true}`

### GET /me
→ `{"id": 1, "username": "admin", "expires_at": "…Z"}`. Cocok untuk cek token saat app dibuka.

### GET /stats
```json
{"total_journals": 29240, "total_users": 0,
 "by_sinta": {"Tanpa SINTA": 12524, "S1": 262, "S2": 1626},
 "sinta_options": ["S1","S2","S3","S4","S5","S6"],
 "visitors": {"today": 12, "today_views": 40, "last_7d": 80, "last_30d": 310,
              "total": 310, "total_views": 1020,
              "daily": [{"date": "2026-11-29", "visitors": 0, "views": 0}, "… 30 baris …",
                        {"date": "2026-12-28", "visitors": 12, "views": 40}]}}
```
`visitors`: pengunjung unik per hari (tanggal Asia/Jakarta). `last_7d`/`last_30d`/`total` =
jumlah pengunjung unik harian (kunjungan, orang yang sama di 2 hari = 2). `daily` selalu 30
baris, urut lama → baru, hari kosong = 0. Yang dihitung: GET halaman HTML publik status 200,
tanpa bot, /static, /api, /admin, robots/sitemap, jebakan antibot. Detail: `app/visitors.py`.

### Objek jurnal
```json
{"id": 9985, "nama_jurnal": "…", "penerbit": null, "issn": null, "e_issn": "1234-5678",
 "sinta_score": "S2", "bidang_ilmu": null, "frequency": null, "url": "https://…",
 "fee": "Rp 500.000", "contact_person": null, "contact_info": null, "akreditasi_no": null,
 "cover_image": "a1b2c3d4e5f60708.png", "cover_url": "/static/uploads/covers/a1b2c3d4e5f60708.png",
 "public_url": "/journals/9985", "created_at": "…Z", "updated_at": "…Z"}
```
`cover_url` & `public_url` relatif ke situs publik (`https://rahwanahub.com`).

### GET /journals?q=&sinta=&page=1&per_page=50
- `q`: teks bebas (nama, penerbit, ISSN, e-ISSN; pencarian FTS sama dengan admin web).
- `sinta`: `S1`–`S6` (lain → 400). `per_page` 1–100 (lain → 422). Urut id terbaru dulu.

→ `{"items": [jurnal…], "total": 1234, "page": 1, "per_page": 50, "pages": 25}`

### POST /journals → 201 + objek jurnal
### GET /journals/{id} → objek jurnal
### PATCH /journals/{id} → objek jurnal
Field yang bisa diisi: `nama_jurnal, penerbit, issn, e_issn, sinta_score, bidang_ilmu, frequency,
url, fee, contact_person, contact_info, akreditasi_no`. Field lain → 422.

Aturan (sama dengan admin web):
- Teks di-trim; string kosong atau `null` = kosongkan field.
- `nama_jurnal` wajib saat POST, dan tidak boleh dikosongkan saat PATCH.
- `url` harus diawali `http://` atau `https://`.
- `sinta_score` hanya `S1`–`S6` atau kosong.
- `nama_jurnal`/`penerbit` dirapikan otomatis (`clean_title`).

PATCH hanya mengubah field yang dikirim.

### DELETE /journals/{id} → `{"ok": true}`
Ikut menghapus file cover, bookmark ke jurnal itu, dan alias yang menunjuk ke id itu. Indeks
pencarian ikut sinkron lewat trigger.

### PUT /journals/{id}/cover (multipart, field `cover`) → objek jurnal
JPG/PNG/WEBP, maksimal 2 MB (validasi di `app/utils/upload.py`). Cover lama dihapus.
### DELETE /journals/{id}/cover → objek jurnal (cover kosong)

### GET /users?page=1
50 per halaman, terbaru dulu:
```json
{"items": [{"id": 3, "nama_lengkap": "…", "email": "…", "created_at": "…Z", "bookmarks": 2}],
 "total": 1, "page": 1, "per_page": 50, "pages": 1}
```
### DELETE /users/{id} → `{"ok": true}` (ikut menghapus bookmark & pencarian tersimpan)

## Contoh curl

Produksi (sertifikat klien; `admin.crt`/`admin.key` dari `.p12`, lihat docs/deploy-vps.md):

```bash
API=https://admin.rahwanahub.com/api/admin/v1
C="--cert admin.crt --key admin.key"
read -rs PW   # ketik password, tidak tampil & tidak masuk history
TOKEN=$(curl -s $C -H 'Content-Type: application/json' \
  -d "{\"username\":\"admin\",\"password\":\"$PW\"}" $API/login | jq -r .token); unset PW
H="Authorization: Bearer $TOKEN"

curl -s $C -H "$H" $API/stats
curl -s $C -H "$H" "$API/journals?q=pendidikan&sinta=S2&per_page=20"
curl -s $C -H "$H" -H 'Content-Type: application/json' \
  -d '{"nama_jurnal":"Jurnal Contoh","sinta_score":"S3","url":"https://contoh.ac.id/j"}' $API/journals
curl -s $C -H "$H" -H 'Content-Type: application/json' -X PATCH \
  -d '{"fee":"Rp 300.000"}' $API/journals/123
curl -s $C -H "$H" -X PUT -F "cover=@cover.png;type=image/png" $API/journals/123/cover
curl -s $C -H "$H" -X DELETE $API/journals/123
curl -s $C -H "$H" "$API/users?page=1"
curl -s $C -H "$H" -X DELETE $API/users/7
curl -s $C -H "$H" -X POST $API/logout
```

Dev lokal: `API=http://127.0.0.1:8000/api/admin/v1`, tanpa `$C`, `.env` berisi
`ADMIN_REQUIRE_MTLS=0` (allowlist default hanya localhost).
