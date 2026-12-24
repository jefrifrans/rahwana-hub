//! Aplikasi admin Rahwana: semua HTTP ke Admin API lewat sisi Rust.
//!
//! Aturan rahasia: token hanya di memori, password & passphrase .p12 tidak
//! disimpan dan tidak pernah dicetak. Config hanya berisi URL server dan path sertifikat.

mod api;
mod config;

use api::{ApiError, AppState};
use serde_json::Value;
use tauri::{Manager, State};

#[tauri::command]
async fn load_config(app: tauri::AppHandle) -> config::Config {
    config::load(&app)
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
async fn login(
    app: tauri::AppHandle,
    state: State<'_, AppState>,
    server: String,
    username: String,
    password: String,
    cert_path: Option<String>,
    cert_pass: Option<String>,
    remember_cert: bool,
) -> Result<Value, ApiError> {
    let cert_path = cert_path.filter(|p| !p.trim().is_empty());
    let out = api::login(&state, &server, &username, password, cert_path.clone(), cert_pass).await?;
    let cfg = config::Config {
        server: Some(server.trim().to_string()),
        cert_path: if remember_cert { cert_path } else { None },
    };
    let _ = config::save(&app, &cfg);
    Ok(out)
}

#[tauri::command]
async fn logout(state: State<'_, AppState>) -> Result<(), ApiError> {
    api::logout(&state).await;
    Ok(())
}

#[tauri::command]
async fn api_call(
    state: State<'_, AppState>,
    method: String,
    path: String,
    query: Option<Vec<(String, String)>>,
    body: Option<Value>,
) -> Result<Value, ApiError> {
    api::call(&state, &method, &path, query.unwrap_or_default(), body).await
}

#[tauri::command]
async fn upload_cover(
    state: State<'_, AppState>,
    id: i64,
    file_path: String,
) -> Result<Value, ApiError> {
    api::upload_cover(&state, id, &file_path).await
}

#[tauri::command]
async fn fetch_image(state: State<'_, AppState>, path: String) -> Result<String, ApiError> {
    api::fetch_image(&state, &path).await
}

/// Dialog pilih file di sisi Rust, jadi webview tidak butuh izin plugin dialog.
#[tauri::command]
async fn pick_file(app: tauri::AppHandle, kind: String) -> Option<String> {
    use tauri_plugin_dialog::DialogExt;
    let mut d = app.dialog().file();
    d = match kind.as_str() {
        "p12" => d.add_filter("Sertifikat klien", &["p12", "pfx"]),
        _ => d.add_filter("Gambar", &["jpg", "jpeg", "png", "webp"]),
    };
    d.blocking_pick_file()
        .and_then(|p| p.into_path().ok())
        .map(|p| p.to_string_lossy().into_owned())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .setup(|app| {
            app.manage(AppState::default());
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            load_config,
            login,
            logout,
            api_call,
            upload_cover,
            fetch_image,
            pick_file
        ])
        .run(tauri::generate_context!())
        .expect("gagal menjalankan aplikasi");
}
