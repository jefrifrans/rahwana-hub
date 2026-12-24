//! Klien Admin API v1 (docs/admin-api.md). reqwest + rustls, identitas klien dari .p12.

use base64::Engine;
use reqwest::{Client, Method, StatusCode};
use serde::Serialize;
use serde_json::{json, Value};
use std::time::Duration;
use tokio::sync::Mutex;
use url::Url;
use zeroize::Zeroizing;

const API_PATH: &str = "/api/admin/v1";
const MAX_COVER: u64 = 2 * 1024 * 1024;

#[derive(Default)]
pub struct AppState(Mutex<Option<Session>>);

struct Session {
    client: Client,
    base: Url,
    site: Url,
    token: Option<Zeroizing<String>>,
}

/// Error yang dikirim ke webview. Tidak pernah memuat rahasia.
#[derive(Debug, Serialize)]
pub struct ApiError {
    pub status: u16,
    pub detail: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub moved_to: Option<i64>,
}

impl ApiError {
    fn local(detail: impl Into<String>) -> Self {
        Self { status: 0, detail: detail.into(), moved_to: None }
    }
}

fn net_error(e: reqwest::Error) -> ApiError {
    // Pesan reqwest bisa memuat URL; tidak ada token/password di URL kita.
    let detail = if e.is_timeout() {
        "Server tidak merespons.".to_string()
    } else if e.is_connect() {
        "Tidak bisa terhubung ke server. Cek URL dan sertifikat.".to_string()
    } else {
        "Koneksi gagal.".to_string()
    };
    ApiError::local(detail)
}

fn is_local_host(u: &Url) -> bool {
    matches!(u.host_str(), Some("127.0.0.1") | Some("localhost") | Some("::1") | Some("[::1]"))
}

/// "https://admin.rahwanahub.com" -> base API + situs publik untuk cover.
fn parse_server(server: &str) -> Result<(Url, Url), ApiError> {
    let raw = server.trim().trim_end_matches('/');
    let mut u = Url::parse(raw).map_err(|_| ApiError::local("URL server tidak valid."))?;
    match u.scheme() {
        "https" => {}
        "http" if is_local_host(&u) => {}
        "http" => return Err(ApiError::local("Server non-lokal wajib https.")),
        _ => return Err(ApiError::local("URL server tidak valid.")),
    }
    if !u.username().is_empty() || u.password().is_some() || u.query().is_some() {
        return Err(ApiError::local("URL server tidak valid."));
    }
    let p = u.path().trim_end_matches('/').to_string();
    let base_path = if p.ends_with(API_PATH) { p } else { format!("{p}{API_PATH}") };
    u.set_path(&format!("{base_path}/"));

    let mut site = u.clone();
    site.set_path("/");
    if let Some(h) = site.host_str().and_then(|h| h.strip_prefix("admin.")).map(str::to_string) {
        let _ = site.set_host(Some(&h));
    }
    Ok((u, site))
}

/// .p12 -> PEM (kunci PKCS#8 + rantai sertifikat) untuk reqwest::Identity (rustls).
fn identity_from_p12(path: &str, pass: &str) -> Result<reqwest::Identity, ApiError> {
    let data = Zeroizing::new(
        std::fs::read(path).map_err(|_| ApiError::local("File sertifikat tidak bisa dibaca."))?,
    );
    let ks = p12_keystore::KeyStore::from_pkcs12(&data, pass)
        .map_err(|_| ApiError::local("Sertifikat atau passphrase salah."))?;
    let (_, chain) = ks
        .private_key_chain()
        .ok_or_else(|| ApiError::local("Sertifikat tidak berisi kunci privat."))?;
    let b64 = base64::engine::general_purpose::STANDARD;
    let mut pem = Zeroizing::new(String::new());
    let mut push = |label: &str, der: &[u8]| {
        let enc = Zeroizing::new(b64.encode(der));
        pem.push_str(&format!("-----BEGIN {label}-----\n"));
        for line in enc.as_bytes().chunks(64) {
            pem.push_str(std::str::from_utf8(line).unwrap_or_default());
            pem.push('\n');
        }
        pem.push_str(&format!("-----END {label}-----\n"));
    };
    push("PRIVATE KEY", chain.key());
    for c in chain.chain() {
        push("CERTIFICATE", c.as_der());
    }
    reqwest::Identity::from_pem(pem.as_bytes())
        .map_err(|_| ApiError::local("Format sertifikat tidak didukung."))
}

fn build_client(base: &Url, identity: Option<reqwest::Identity>) -> Result<Client, ApiError> {
    let mut b = Client::builder()
        .use_rustls_tls()
        .https_only(!is_local_host(base))
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(30))
        .connect_timeout(Duration::from_secs(10))
        .user_agent(concat!("RahwanaAdmin/", env!("CARGO_PKG_VERSION")));
    if let Some(id) = identity {
        b = b.identity(id);
    }
    b.build().map_err(|_| ApiError::local("Gagal menyiapkan koneksi."))
}

/// Ambil `detail` dari body error. 422 FastAPI = daftar objek {msg, loc}.
async fn into_error(resp: reqwest::Response) -> ApiError {
    let status = resp.status();
    let retry = resp
        .headers()
        .get("retry-after")
        .and_then(|v| v.to_str().ok())
        .map(str::to_string);
    let body: Value = resp.json().await.unwrap_or(Value::Null);
    let moved_to = body.get("moved_to").and_then(Value::as_i64);
    let mut detail = match body.get("detail") {
        Some(Value::String(s)) => s.clone(),
        Some(Value::Array(items)) => items
            .iter()
            .map(|i| {
                let field = i
                    .get("loc")
                    .and_then(Value::as_array)
                    .and_then(|l| l.last())
                    .and_then(Value::as_str)
                    .unwrap_or("");
                let msg = i.get("msg").and_then(Value::as_str).unwrap_or("tidak valid");
                if field.is_empty() { msg.to_string() } else { format!("{field}: {msg}") }
            })
            .collect::<Vec<_>>()
            .join("; "),
        _ => String::new(),
    };
    if status == StatusCode::NOT_FOUND && (detail.is_empty() || detail == "Not Found") {
        detail = "Tidak ditemukan.".into();
    }
    if detail.is_empty() {
        detail = match status {
            StatusCode::UNAUTHORIZED => "Sesi berakhir. Masuk lagi.".into(),
            StatusCode::TOO_MANY_REQUESTS => "Terlalu banyak percobaan.".into(),
            s if s.is_server_error() => "Server error.".into(),
            s => format!("Gagal ({}).", s.as_u16()),
        };
    }
    if status == StatusCode::TOO_MANY_REQUESTS {
        if let Some(r) = retry {
            detail = format!("Terlalu banyak percobaan. Coba lagi dalam {r} detik.");
        }
    }
    ApiError { status: status.as_u16(), detail, moved_to }
}

async fn into_json(resp: reqwest::Response) -> Result<Value, ApiError> {
    if resp.status().is_success() {
        let bytes = resp.bytes().await.map_err(net_error)?;
        if bytes.is_empty() {
            return Ok(json!({}));
        }
        serde_json::from_slice(&bytes).map_err(|_| ApiError::local("Respons server tidak valid."))
    } else {
        Err(into_error(resp).await)
    }
}

/// Path relatif aman: hanya huruf, angka, '/', '_' dan '-'.
fn safe_path(path: &str) -> Result<&str, ApiError> {
    let p = path.strip_prefix('/').unwrap_or(path);
    let ok = !p.is_empty()
        && !p.contains("//")
        && p.chars().all(|c| c.is_ascii_alphanumeric() || matches!(c, '/' | '_' | '-'));
    if ok { Ok(p) } else { Err(ApiError::local("Path tidak valid.")) }
}

pub async fn login(
    state: &AppState,
    server: &str,
    username: &str,
    password: String,
    cert_path: Option<String>,
    cert_pass: Option<String>,
) -> Result<Value, ApiError> {
    let password = Zeroizing::new(password);
    let cert_pass = Zeroizing::new(cert_pass.unwrap_or_default());
    let (base, site) = parse_server(server)?;
    let identity = match cert_path.as_deref() {
        Some(p) => Some(identity_from_p12(p, &cert_pass)?),
        None => None,
    };
    if identity.is_none() && !is_local_host(&base) {
        return Err(ApiError::local("Server produksi butuh sertifikat .p12."));
    }
    let client = build_client(&base, identity)?;
    let url = base.join("login").map_err(|_| ApiError::local("URL tidak valid."))?;
    let resp = client
        .post(url)
        .json(&json!({ "username": username.trim(), "password": password.as_str() }))
        .send()
        .await
        .map_err(net_error)?;
    let mut out = into_json(resp).await?;
    let token = out
        .get("token")
        .and_then(Value::as_str)
        .map(|t| Zeroizing::new(t.to_string()))
        .ok_or_else(|| ApiError::local("Respons login tidak valid."))?;
    if let Some(o) = out.as_object_mut() {
        o.remove("token"); // token tidak pernah sampai ke webview
    }
    *state.0.lock().await = Some(Session { client, base, site, token: Some(token) });
    Ok(out)
}

pub async fn logout(state: &AppState) {
    let sess = state.0.lock().await.take();
    if let Some(s) = sess {
        if let (Some(t), Ok(url)) = (s.token.as_ref(), s.base.join("logout")) {
            let _ = s.client.post(url).bearer_auth(t.as_str()).send().await;
        }
    }
}

/// Ambil klien + token tanpa menahan lock selama request berjalan.
async fn session(state: &AppState) -> Result<(Client, Url, Url, Zeroizing<String>), ApiError> {
    let g = state.0.lock().await;
    let s = g.as_ref().ok_or_else(|| ApiError { status: 401, detail: "Belum masuk.".into(), moved_to: None })?;
    let t = s.token.clone().ok_or_else(|| ApiError { status: 401, detail: "Belum masuk.".into(), moved_to: None })?;
    Ok((s.client.clone(), s.base.clone(), s.site.clone(), t))
}

async fn forget_token_if_401(state: &AppState, r: &Result<Value, ApiError>) {
    if matches!(r, Err(e) if e.status == 401) {
        if let Some(s) = state.0.lock().await.as_mut() {
            s.token = None;
        }
    }
}

pub async fn call(
    state: &AppState,
    method: &str,
    path: &str,
    query: Vec<(String, String)>,
    body: Option<Value>,
) -> Result<Value, ApiError> {
    let method = match method {
        "GET" => Method::GET,
        "POST" => Method::POST,
        "PATCH" => Method::PATCH,
        "DELETE" => Method::DELETE,
        _ => return Err(ApiError::local("Metode tidak didukung.")),
    };
    let p = safe_path(path)?;
    if p == "login" || p == "logout" {
        return Err(ApiError::local("Path tidak valid."));
    }
    let (client, base, _, token) = session(state).await?;
    let url = base.join(p).map_err(|_| ApiError::local("Path tidak valid."))?;
    let query: Vec<_> = query.into_iter().filter(|(_, v)| !v.is_empty()).collect();
    let mut req = client.request(method, url).bearer_auth(token.as_str()).query(&query);
    if let Some(b) = body {
        req = req.json(&b);
    }
    let r = match req.send().await {
        Ok(resp) => into_json(resp).await,
        Err(e) => Err(net_error(e)),
    };
    forget_token_if_401(state, &r).await;
    r
}

pub async fn upload_cover(state: &AppState, id: i64, file_path: &str) -> Result<Value, ApiError> {
    let path = std::path::Path::new(file_path);
    let ext = path
        .extension()
        .and_then(|e| e.to_str())
        .map(str::to_ascii_lowercase)
        .unwrap_or_default();
    let mime = match ext.as_str() {
        "jpg" | "jpeg" => "image/jpeg",
        "png" => "image/png",
        "webp" => "image/webp",
        _ => return Err(ApiError::local("Cover harus JPG, PNG, atau WEBP.")),
    };
    let meta = std::fs::metadata(path).map_err(|_| ApiError::local("File cover tidak bisa dibaca."))?;
    if meta.len() > MAX_COVER {
        return Err(ApiError::local("Cover maksimal 2 MB."));
    }
    let bytes = std::fs::read(path).map_err(|_| ApiError::local("File cover tidak bisa dibaca."))?;
    let name = format!("cover.{ext}");
    let part = reqwest::multipart::Part::bytes(bytes)
        .file_name(name)
        .mime_str(mime)
        .map_err(|_| ApiError::local("Cover tidak valid."))?;
    let form = reqwest::multipart::Form::new().part("cover", part);

    let (client, base, _, token) = session(state).await?;
    let url = base
        .join(&format!("journals/{id}/cover"))
        .map_err(|_| ApiError::local("Path tidak valid."))?;
    let r = match client.put(url).bearer_auth(token.as_str()).multipart(form).send().await {
        Ok(resp) => into_json(resp).await,
        Err(e) => Err(net_error(e)),
    };
    forget_token_if_401(state, &r).await;
    r
}

/// Cover dari situs publik -> data URL, jadi CSP webview tidak perlu membuka host lain.
pub async fn fetch_image(state: &AppState, path: &str) -> Result<String, ApiError> {
    let rest = path
        .strip_prefix("/static/uploads/covers/")
        .filter(|r| !r.is_empty() && r.chars().all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '-')) && !r.contains(".."))
        .ok_or_else(|| ApiError::local("Path cover tidak valid."))?;
    let (client, _, site, _) = session(state).await?;
    let url = site
        .join(&format!("static/uploads/covers/{rest}"))
        .map_err(|_| ApiError::local("Path cover tidak valid."))?;
    let resp = client.get(url).send().await.map_err(net_error)?;
    if !resp.status().is_success() {
        return Err(ApiError { status: resp.status().as_u16(), detail: "Cover tidak ada.".into(), moved_to: None });
    }
    let mime = resp
        .headers()
        .get("content-type")
        .and_then(|v| v.to_str().ok())
        .filter(|m| matches!(*m, "image/jpeg" | "image/png" | "image/webp"))
        .unwrap_or("image/png")
        .to_string();
    let bytes = resp.bytes().await.map_err(net_error)?;
    if bytes.len() as u64 > MAX_COVER * 2 {
        return Err(ApiError::local("Cover terlalu besar."));
    }
    let b64 = base64::engine::general_purpose::STANDARD.encode(&bytes);
    Ok(format!("data:{mime};base64,{b64}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn server_url() {
        let (b, s) = parse_server("https://admin.rahwanahub.com").unwrap();
        assert_eq!(b.as_str(), "https://admin.rahwanahub.com/api/admin/v1/");
        assert_eq!(s.as_str(), "https://rahwanahub.com/");
        let (b, s) = parse_server("http://127.0.0.1:8000/api/admin/v1/").unwrap();
        assert_eq!(b.as_str(), "http://127.0.0.1:8000/api/admin/v1/");
        assert_eq!(s.as_str(), "http://127.0.0.1:8000/");
        assert!(parse_server("http://admin.rahwanahub.com").is_err());
        assert!(parse_server("ftp://x").is_err());
        assert!(parse_server("https://u:p@x.com").is_err());
    }

    /// Uji ke server dev sungguhan (ADMIN_REQUIRE_MTLS=0). Jalankan:
    /// RW_SERVER=http://127.0.0.1:8000 RW_USER=admin RW_PW_FILE=/path/pw cargo test -- --ignored e2e
    #[test]
    #[ignore]
    fn e2e_local() {
        tauri::async_runtime::block_on(async {
            let server = std::env::var("RW_SERVER").unwrap_or("http://127.0.0.1:8000".into());
            let user = std::env::var("RW_USER").expect("RW_USER");
            let pw = std::fs::read_to_string(std::env::var("RW_PW_FILE").expect("RW_PW_FILE")).unwrap();
            let st = AppState::default();

            let bad = login(&st, &server, &user, "salah-sekali".into(), None, None).await.unwrap_err();
            assert_eq!(bad.status, 401);

            let out = login(&st, &server, &user, pw.trim().into(), None, None).await.unwrap();
            assert!(out.get("token").is_none(), "token tidak boleh sampai ke webview");
            assert_eq!(out["admin"]["username"], user.as_str());

            let s = call(&st, "GET", "/stats", vec![], None).await.unwrap();
            assert!(s["total_journals"].as_i64().unwrap() >= 0);

            let l = call(&st, "GET", "/journals", vec![("sinta".into(), "S2".into()), ("per_page".into(), "5".into()), ("q".into(), String::new())], None).await.unwrap();
            assert!(l["items"].as_array().unwrap().iter().all(|j| j["sinta_score"] == "S2"));

            let bad = call(&st, "POST", "/journals", vec![], Some(json!({"nama_jurnal": "X", "url": "javascript:alert(1)"}))).await.unwrap_err();
            assert_eq!(bad.status, 400);

            let j = call(&st, "POST", "/journals", vec![], Some(json!({"nama_jurnal": "Jurnal Uji Desktop", "sinta_score": "S3"}))).await.unwrap();
            let id = j["id"].as_i64().unwrap();
            let j = call(&st, "PATCH", &format!("/journals/{id}"), vec![], Some(json!({"fee": "Gratis", "sinta_score": null}))).await.unwrap();
            assert_eq!(j["fee"], "Gratis");
            assert!(j["sinta_score"].is_null());

            // PNG 1x1
            let png = base64::engine::general_purpose::STANDARD.decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==").unwrap();
            let f = std::env::temp_dir().join("rw-e2e-cover.png");
            std::fs::write(&f, png).unwrap();
            let j = upload_cover(&st, id, f.to_str().unwrap()).await.unwrap();
            let img = fetch_image(&st, j["cover_url"].as_str().unwrap()).await.unwrap();
            assert!(img.starts_with("data:image/png;base64,"));
            let j = call(&st, "DELETE", &format!("/journals/{id}/cover"), vec![], None).await.unwrap();
            assert!(j["cover_image"].is_null());

            call(&st, "DELETE", &format!("/journals/{id}"), vec![], None).await.unwrap();
            let gone = call(&st, "GET", &format!("/journals/{id}"), vec![], None).await.unwrap_err();
            assert_eq!(gone.status, 404);

            let u = call(&st, "GET", "/users", vec![("page".into(), "1".into())], None).await.unwrap();
            assert!(u["items"].is_array());

            logout(&st).await;
            let after = call(&st, "GET", "/stats", vec![], None).await.unwrap_err();
            assert_eq!(after.status, 401);
        });
    }

    /// Uji .p12 -> identitas rustls terhadap server TLS yang mewajibkan sertifikat klien.
    /// RW_TLS_DIR berisi ca.crt, cli.p12, cli-legacy.p12, ec.p12 (passphrase di RW_P12_PASS),
    /// server di https://127.0.0.1:8443 membalas CN sertifikat klien sebagai username.
    #[test]
    #[ignore]
    fn mtls_p12() {
        tauri::async_runtime::block_on(async {
            let dir = std::path::PathBuf::from(std::env::var("RW_TLS_DIR").expect("RW_TLS_DIR"));
            let pass = std::env::var("RW_P12_PASS").expect("RW_P12_PASS");
            let ca = reqwest::Certificate::from_pem(&std::fs::read(dir.join("ca.crt")).unwrap()).unwrap();
            let p = |n: &str| dir.join(n).to_string_lossy().into_owned();

            let e = identity_from_p12(&p("cli.p12"), "salah").unwrap_err();
            assert_eq!(e.detail, "Sertifikat atau passphrase salah.");

            for (file, cn) in [("cli.p12", "admin-desktop"), ("cli-legacy.p12", "admin-desktop"), ("ec.p12", "admin-ec")] {
                let id = identity_from_p12(&p(file), &pass).unwrap_or_else(|e| panic!("{file}: {}", e.detail));
                let c = Client::builder().use_rustls_tls().add_root_certificate(ca.clone()).identity(id).build().unwrap();
                let v: Value = c.post("https://127.0.0.1:8443/login").send().await.unwrap().json().await.unwrap();
                assert_eq!(v["admin"]["username"], cn, "{file}");
            }

            // Tanpa sertifikat klien: handshake ditolak.
            let c = Client::builder().use_rustls_tls().add_root_certificate(ca).build().unwrap();
            assert!(c.post("https://127.0.0.1:8443/login").send().await.is_err());
        });
    }

    #[test]
    fn paths() {
        assert_eq!(safe_path("/journals/12").unwrap(), "journals/12");
        assert!(safe_path("/../etc").is_err());
        assert!(safe_path("//evil.com/x").is_err());
        assert!(safe_path("/journals?x=1").is_err());
        assert!(safe_path("https://evil").is_err());
    }
}
