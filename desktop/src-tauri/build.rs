// The app's commands get permissions (`allow-<command>`), so capabilities/default.json can
// grant them to the local page, which Tauri treats as a remote origin.
const COMMANDS: &[&str] = &[
    "boot_state",
    "boot_retry",
    "codex_status",
    "codex_login",
    "codex_start_thread",
    "codex_open_thread",
    "codex_threads",
    "codex_call",
    "codex_respond",
    "app_focus",
    "permission_begin",
    "permission_end",
    "permission_drag",
    "open_external",
    "update_check",
    "update_install",
    "update_restart",
    "onboard_continue",
    "debug_state",
    "debug_skip_setup",
    "debug_reset_data",
    "setup_done",
    "setup_skip",
    "report_crash",
    "save_artifact",
    "reveal_artifact",
];

fn main() {
    println!("cargo:rerun-if-env-changed=POWERPACKS_RC");
    println!("cargo:rerun-if-env-changed=POWERPACKS_DEBUG_MENU");
    tauri_build::try_build(
        tauri_build::Attributes::new()
            .app_manifest(tauri_build::AppManifest::new().commands(COMMANDS)),
    )
    .expect("tauri build");
}
