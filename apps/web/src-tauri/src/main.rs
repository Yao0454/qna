#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    // The only HTTP destination is the loopback Agent, including when reached by SSH forwarding.
    // Set both spellings before Tauri starts its worker threads.
    std::env::set_var("NO_PROXY", "127.0.0.1");
    std::env::set_var("no_proxy", "127.0.0.1");
    tauri::Builder::default()
        .plugin(tauri_plugin_http::init())
        .run(tauri::generate_context!())
        .expect("无法启动 QnA 桌面工作台");
}
