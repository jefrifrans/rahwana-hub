//! Config non-rahasia: URL server dan path sertifikat. Tidak pernah berisi password/passphrase.

use serde::{Deserialize, Serialize};
use std::path::PathBuf;
use tauri::Manager;

#[derive(Debug, Default, Clone, Serialize, Deserialize)]
pub struct Config {
    pub server: Option<String>,
    pub cert_path: Option<String>,
}

fn path(app: &tauri::AppHandle) -> Option<PathBuf> {
    app.path().app_config_dir().ok().map(|d| d.join("config.json"))
}

pub fn load(app: &tauri::AppHandle) -> Config {
    path(app)
        .and_then(|p| std::fs::read(p).ok())
        .and_then(|b| serde_json::from_slice(&b).ok())
        .unwrap_or_default()
}

pub fn save(app: &tauri::AppHandle, cfg: &Config) -> std::io::Result<()> {
    let p = path(app).ok_or_else(|| std::io::Error::other("config dir"))?;
    if let Some(dir) = p.parent() {
        std::fs::create_dir_all(dir)?;
    }
    let data = serde_json::to_vec_pretty(cfg).map_err(std::io::Error::other)?;
    std::fs::write(p, data)
}
