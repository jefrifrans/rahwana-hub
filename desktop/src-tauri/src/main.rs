// Tanpa jendela konsol di Windows saat rilis.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    rahwana_admin_lib::run()
}
