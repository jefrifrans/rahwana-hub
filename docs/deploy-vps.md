# Deploy ke VPS (Ubuntu 24.04)

Gambaran: Nginx (TLS) → uvicorn di `127.0.0.1:8000` (systemd).

- `rahwanahub.com` publik, boleh lewat Cloudflare (awan oranye).
- `admin.rahwanahub.com` **DNS-only** (awan abu), wajib sertifikat klien (mTLS), hanya meneruskan
  `/api/admin/v1/`. Admin web (`/admin`) ditutup: `ADMIN_WEB_ENABLED=0`.

`passenger_wsgi.py` hanya untuk cPanel; di VPS tidak dipakai (jangan diubah).

## 1. Paket & user

```bash
sudo apt update && sudo apt install -y python3-venv python3-pip nginx certbot sqlite3 ufw jq
sudo adduser --system --group --home /srv/rahwana rahwana
sudo -u rahwana mkdir -p /srv/rahwana/app
# salin kode (git clone / rsync) ke /srv/rahwana/app, lalu:
cd /srv/rahwana/app
sudo -u rahwana python3 -m venv /srv/rahwana/venv
sudo -u rahwana /srv/rahwana/venv/bin/pip install -r requirements.txt
sudo -u rahwana mkdir -p logs backups app/static/uploads/covers
```

Data dari mesin lama (jurnal.db TIDAK ada di git). Ambil salinan konsisten dengan sqlite3
`.backup`, jangan `cp` saat app jalan:

```bash
# di mesin lama
sqlite3 jurnal.db ".backup jurnal-kirim.db"
scp jurnal-kirim.db VPS:/tmp/ && rsync -a app/static/uploads/covers/ VPS:/tmp/covers/
# di VPS
sudo -u rahwana cp /tmp/jurnal-kirim.db /srv/rahwana/app/jurnal.db
sudo -u rahwana rsync -a /tmp/covers/ /srv/rahwana/app/app/static/uploads/covers/
sudo -u rahwana sqlite3 /srv/rahwana/app/jurnal.db "PRAGMA integrity_check;"   # harus: ok
sudo chmod 600 /srv/rahwana/app/jurnal.db
```

Tabel baru (`admin_tokens`, `journal_aliases`) dibuat otomatis saat app start
(lihat docs/migrasi-journal-aliases.md).

## 2. Env produksi

`/srv/rahwana/app/.env` (pemilik `rahwana`, `chmod 600`). Jangan tampilkan isinya di log/chat.

```ini
SECRET_KEY=<hasil: python3 -c "import secrets; print(secrets.token_urlsafe(48))">
DATABASE_URL=sqlite:////srv/rahwana/app/jurnal.db
SITE_URL=https://rahwanahub.com
# IP klien dari X-Forwarded-For yang diset Nginx (entri paling kanan)
TRUST_PROXY=1
# CF-Connecting-IP hanya dipercaya kalau hop = IP Cloudflare
TRUST_CLOUDFLARE=1
# Admin web ditutup; admin lewat aplikasi desktop
ADMIN_WEB_ENABLED=0
# API admin hanya dari Nginx (127.0.0.1) dengan sertifikat klien terverifikasi
ADMIN_REQUIRE_MTLS=1
ADMIN_API_HOST=admin.rahwanahub.com
# IP admin (tetap dicek untuk /api/admin). IP dinamis? isi 0.0.0.0/0,::/0 = mengandalkan
# mTLS + password; itu keputusan sadar, catat alasannya.
ADMIN_ALLOWED_IPS=203.0.113.4
```

Jangan set `COOKIE_INSECURE` di produksi (cookie wajib Secure, HSTS aktif).

Buat akun admin (password jangan masuk history shell):

```bash
cd /srv/rahwana/app && read -rs PW && sudo -u rahwana /srv/rahwana/venv/bin/python seed_admin.py admin "$PW"; unset PW
```

## 3. systemd

`/etc/systemd/system/rahwana.service`:

```ini
[Unit]
Description=Rahwana (FastAPI)
After=network.target

[Service]
User=rahwana
Group=rahwana
WorkingDirectory=/srv/rahwana/app
# --no-proxy-headers WAJIB: IP klien dibaca app sendiri (TRUST_PROXY), dan peer
# 127.0.0.1 dipakai gerbang mTLS. Tanpa flag ini uvicorn menimpa peer dengan
# X-Forwarded-For dan API admin selalu 404.
ExecStart=/srv/rahwana/venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 \
  --workers 1 --no-proxy-headers --no-server-header
Restart=always
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=/srv/rahwana/app

[Install]
WantedBy=multi-user.target
```

`--workers 1`: lockout login & anti-bot disimpan per proses. Kalau worker ditambah, batasnya
ikut berlipat (5 percobaan × N worker).

```bash
sudo systemctl daemon-reload && sudo systemctl enable --now rahwana
curl -sI http://127.0.0.1:8000/ | head -1        # HTTP/1.1 200 OK
```

## 4. CA sendiri & sertifikat klien (.p12)

Buat CA di laptop admin (bukan di VPS). Kunci CA tidak boleh sampai ke server; VPS cukup menerima
`ca.crt` dan `crl.pem`.

```bash
mkdir -p ~/rahwana-ca/{newcerts,private} && cd ~/rahwana-ca && chmod 700 private
touch index.txt && echo 1000 > serial && echo 1000 > crlnumber
cat > ca.cnf <<'EOF'
[ ca ]
default_ca = rahwana
[ rahwana ]
dir              = .
database         = $dir/index.txt
new_certs_dir    = $dir/newcerts
certificate      = $dir/ca.crt
private_key      = $dir/private/ca.key
serial           = $dir/serial
crlnumber        = $dir/crlnumber
default_md       = sha256
default_days     = 365
default_crl_days = 3650
policy           = policy_any
unique_subject   = no
copy_extensions  = none
[ policy_any ]
commonName = supplied
[ client_ext ]
basicConstraints = critical,CA:FALSE
keyUsage         = critical,digitalSignature
extendedKeyUsage = clientAuth
EOF

# CA (kunci dienkripsi, simpan passphrase di password manager)
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -aes256 -out private/ca.key
openssl req -x509 -new -key private/ca.key -sha256 -days 3650 -subj "/CN=Rahwana Admin CA" \
  -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
  -addext "keyUsage=critical,keyCertSign,cRLSign" -out ca.crt
openssl ca -config ca.cnf -gencrl -out crl.pem          # CRL awal (kosong)

# Sertifikat klien per perangkat (satu nama per laptop)
N=admin-laptop-1
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out private/$N.key
openssl req -new -key private/$N.key -subj "/CN=$N" -out $N.csr
openssl ca -config ca.cnf -batch -extensions client_ext -in $N.csr -out $N.crt
# .p12 untuk aplikasi desktop (diminta password ekspor). -legacy kalau pustaka TLS
# di aplikasi (mis. macOS/native-tls) menolak .p12 format baru OpenSSL 3.
openssl pkcs12 -export -inkey private/$N.key -in $N.crt -certfile ca.crt -name "$N" -out $N.p12
```

Kirim `.p12` ke perangkat lewat jalur aman (bukan chat/email), passphrase terpisah.
Salin ke VPS: `scp ca.crt crl.pem VPS:/tmp/` lalu:

```bash
sudo install -d -m 755 /etc/nginx/rahwana-ca
sudo install -m 644 /tmp/ca.crt /tmp/crl.pem /etc/nginx/rahwana-ca/
```

## 5. Let's Encrypt

DNS: `rahwanahub.com`, `www` → IP VPS (Cloudflare proxied boleh), `admin` → IP VPS (**DNS only**).
Cloudflare SSL/TLS mode: **Full (strict)**.

```bash
sudo install -d /var/www/letsencrypt
# pasang dulu blok port 80 di langkah 6 (cukup dua server {listen 80}), reload nginx, lalu:
sudo certbot certonly --webroot -w /var/www/letsencrypt -d rahwanahub.com -d www.rahwanahub.com
sudo certbot certonly --webroot -w /var/www/letsencrypt -d admin.rahwanahub.com
# perpanjangan otomatis lewat timer certbot; reload nginx setelah perpanjang:
echo -e '#!/bin/sh\nsystemctl reload nginx' | sudo tee /etc/letsencrypt/renewal-hooks/deploy/nginx.sh
sudo chmod +x /etc/letsencrypt/renewal-hooks/deploy/nginx.sh
sudo certbot renew --dry-run
```

## 6. Nginx

`/etc/nginx/snippets/rahwana-proxy.conf`:

```nginx
proxy_pass http://127.0.0.1:8000;
proxy_http_version 1.1;
proxy_set_header Host $host;
# Ditimpa, bukan ditambah: entri paling kanan = IP yang dilihat Nginx (anti-spoof).
proxy_set_header X-Forwarded-For $remote_addr;
proxy_set_header X-Forwarded-Proto $scheme;
proxy_read_timeout 60s;
```

`/etc/nginx/sites-available/rahwana` (lalu `ln -s` ke `sites-enabled`, hapus `default`):

```nginx
limit_req_zone $binary_remote_addr zone=rahwana_admin_login:10m rate=10r/m;

# Host tak dikenal / akses via IP: putus.
server {
    listen 80 default_server;
    listen [::]:80 default_server;
    listen 443 ssl default_server;
    listen [::]:443 ssl default_server;
    ssl_reject_handshake on;
    return 444;
}

server {
    listen 80;
    listen [::]:80;
    server_name rahwanahub.com www.rahwanahub.com admin.rahwanahub.com;
    location /.well-known/acme-challenge/ { root /var/www/letsencrypt; }
    location / { return 301 https://$host$request_uri; }
}

# ---------- Situs publik ----------
server {
    listen 443 ssl;
    listen [::]:443 ssl;
    http2 on;
    server_name rahwanahub.com www.rahwanahub.com;
    ssl_certificate     /etc/letsencrypt/live/rahwanahub.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/rahwanahub.com/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    client_max_body_size 3m;

    if ($host = www.rahwanahub.com) { return 301 https://rahwanahub.com$request_uri; }

    # API admin TIDAK lewat situs publik.
    location ^~ /api/admin/ { return 404; }

    location / {
        include snippets/rahwana-proxy.conf;
        # Header ini hanya boleh dari blok admin; kosongkan supaya tak bisa dipalsukan.
        proxy_set_header X-Client-Verify "";
    }
}

# ---------- API admin (mTLS) ----------
server {
    listen 443 ssl;
    listen [::]:443 ssl;
    http2 on;
    server_name admin.rahwanahub.com;
    ssl_certificate     /etc/letsencrypt/live/admin.rahwanahub.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/admin.rahwanahub.com/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;

    ssl_client_certificate /etc/nginx/rahwana-ca/ca.crt;
    ssl_verify_client on;
    ssl_verify_depth 1;
    ssl_crl /etc/nginx/rahwana-ca/crl.pem;
    client_max_body_size 3m;

    location = /api/admin/v1/login {
        limit_req zone=rahwana_admin_login burst=5 nodelay;
        include snippets/rahwana-proxy.conf;
        proxy_set_header X-Client-Verify $ssl_client_verify;
        proxy_set_header CF-Connecting-IP "";
        proxy_set_header Cookie "";
    }
    location /api/admin/v1/ {
        include snippets/rahwana-proxy.conf;
        proxy_set_header X-Client-Verify $ssl_client_verify;
        proxy_set_header CF-Connecting-IP "";
        proxy_set_header Cookie "";
    }
    location / { return 404; }
}
```

```bash
sudo nginx -t && sudo systemctl reload nginx
```

Cek:

```bash
curl -sI https://rahwanahub.com/ | head -1                       # 200
curl -s  https://rahwanahub.com/admin -o /dev/null -w '%{http_code}\n'   # 404
curl -s  https://rahwanahub.com/api/admin/v1/stats -o /dev/null -w '%{http_code}\n'  # 404
curl -s  https://admin.rahwanahub.com/api/admin/v1/me -o /dev/null -w '%{http_code}\n'  # 400 (tanpa sertifikat)
openssl pkcs12 -in admin-laptop-1.p12 -nokeys -out admin.crt   # untuk curl
openssl pkcs12 -in admin-laptop-1.p12 -nocerts -nodes -out admin.key && chmod 600 admin.key
curl -s --cert admin.crt --key admin.key https://admin.rahwanahub.com/api/admin/v1/me   # 401 (belum login) = mTLS lolos
```

Hapus `admin.key` setelah selesai mencoba (`shred -u admin.key`).

## 7. Firewall (ufw)

```bash
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow 22/tcp
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable && sudo ufw status verbose
```

Port 8000 tidak dibuka (uvicorn hanya di 127.0.0.1). SSH: pakai kunci, matikan login password
(`PasswordAuthentication no` di `/etc/ssh/sshd_config.d/`).

## 8. Backup harian

```bash
sudo crontab -u rahwana -e
```
```cron
0 3 * * * cd /srv/rahwana/app && /srv/rahwana/venv/bin/python backup_db.py >> /srv/rahwana/app/logs/backup.log 2>&1
```

Backup tersimpan di `backups/` (14 terakhir, `chmod 600`). Salin juga ke luar VPS secara
berkala (mis. `rsync` tarik dari mesin lain). Detail & cara restore: docs/backup-cron.md.

## 9. Mencabut sertifikat klien (perangkat hilang / pegawai keluar)

Di laptop CA:

```bash
cd ~/rahwana-ca
grep "CN=admin-laptop-1" index.txt          # baris V ... <serial> ... CN=...
openssl ca -config ca.cnf -revoke newcerts/<SERIAL>.pem
openssl ca -config ca.cnf -gencrl -out crl.pem
scp crl.pem VPS:/tmp/
```

Di VPS:

```bash
sudo install -m 644 /tmp/crl.pem /etc/nginx/rahwana-ca/crl.pem
sudo nginx -t && sudo systemctl reload nginx
# cabut juga semua token API yang masih aktif (admin lain cukup login ulang)
sudo -u rahwana sqlite3 /srv/rahwana/app/jurnal.db \
  "UPDATE admin_tokens SET revoked_at=CURRENT_TIMESTAMP WHERE revoked_at IS NULL;"
```

Kalau password admin ikut bocor: ganti password, lalu cabut token seperti di atas.
CRL berlaku 10 tahun (`default_crl_days`), jadi Nginx tidak tiba-tiba menolak semua sertifikat;
buat CRL baru setiap kali mencabut.

## 10. Update aplikasi

```bash
cd /srv/rahwana/app
sudo -u rahwana /srv/rahwana/venv/bin/python backup_db.py
# tarik kode baru (git pull / rsync), lalu:
sudo -u rahwana /srv/rahwana/venv/bin/pip install -r requirements.txt
sudo -u rahwana /srv/rahwana/venv/bin/python -m pytest -q   # opsional, butuh requirements-dev.txt
sudo systemctl restart rahwana && sudo journalctl -u rahwana -n 30 --no-pager
```
