//! The Powerpacks desktop app: the local Powerpacks page in a native window, with Codex as the
//! in-app agent. Everything it needs ships inside it (uv, Codex, the Powerpacks source).
//!
//! The window opens on the bundled splash (`desktop/splash`); `boot` installs and starts
//! Powerpacks and navigates the window to it; `onboard` runs setup; `codex` runs the agent.
//! Links that leave the local page open in the system browser, where Google, ChatGPT and
//! LinkedIn allow sign-in.

mod artifacts;
mod boot;
mod children;
mod codex;
mod crash;
mod onboard;
mod paths;
mod permission;
mod qa;
mod restart;
mod scopes;
mod source;
mod tools;
mod update;

use std::sync::Arc;

use serde_json::Value;
use tauri::webview::NewWindowResponse;
use tauri::{AppHandle, Manager, State, Url, WebviewUrl, WebviewWindowBuilder};
use tauri_plugin_opener::OpenerExt;

use boot::{Boot, BootState};
use codex::Codex;

pub(crate) const MAIN_WINDOW: &str = "main";

/// The app's build-time context (its config, capabilities and icons); minted once per crate.
pub(crate) fn context() -> tauri::Context<tauri::Wry> {
    tauri::generate_context!()
}
const SPLASH_PAGE: &str = "index.html";
const WINDOW_SIZE: (f64, f64) = (1360.0, 860.0);
const WINDOW_MIN_SIZE: (f64, f64) = (960.0, 640.0);

#[tauri::command]
fn boot_state(boot: State<'_, Arc<Boot>>) -> BootState {
    boot.snapshot()
}

#[tauri::command]
fn boot_retry(app: AppHandle) {
    boot::launch(app);
}

#[tauri::command]
async fn codex_status(
    app: AppHandle,
    boot: State<'_, Arc<Boot>>,
    codex: State<'_, Codex>,
) -> Result<Value, String> {
    codex.status(&app, boot.root().as_deref()).await
}

/// Starts ChatGPT sign-in; the page opens `authUrl` in the system browser.
#[tauri::command]
async fn codex_login(
    app: AppHandle,
    boot: State<'_, Arc<Boot>>,
    codex: State<'_, Codex>,
) -> Result<Value, String> {
    codex.login(&app, boot.root().as_deref()).await
}

/// Bring the window forward, after a sign-in that had to happen in the browser.
#[tauri::command]
fn app_focus(app: AppHandle) {
    show_main(&app);
}

/// The window, shown and in front: after a sign-in in the browser, a second launch, or a Dock
/// click while the window is closed.
fn show_main(app: &AppHandle) {
    if let Some(window) = app.get_webview_window(MAIN_WINDOW) {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}

/// Open a web page in the system browser: every sign-in (Powerset's for the Mac's passkeys, Google's
/// because it refuses embedded views).
#[tauri::command]
fn open_external(app: AppHandle, url: String) -> Result<(), String> {
    let parsed: Url = url.parse().map_err(|error| format!("Bad URL: {error}"))?;
    if parsed.scheme() != "https" {
        return Err("Only https pages open outside the app.".into());
    }
    if qa::record_opened(&parsed) {
        return Ok(());
    }
    app.opener()
        .open_url(parsed.as_str(), None::<&str>)
        .map_err(|error| error.to_string())
}

/// The latest Powerpacks release against this app's version, for the side nav's update pane.
#[tauri::command]
async fn update_check(app: AppHandle) -> Result<update::Update, String> {
    if DEBUG_MENU {
        return Ok(update::current(&app));
    }
    update::check(&app).await
}

#[tauri::command]
async fn update_install(app: AppHandle) -> Result<(), String> {
    if DEBUG_MENU {
        return Err("A test build does not update itself.".into());
    }
    update::install(&app).await
}

#[tauri::command]
fn update_restart(app: AppHandle) {
    app.request_restart();
}

#[tauri::command]
async fn codex_start_thread(
    app: AppHandle,
    boot: State<'_, Arc<Boot>>,
    codex: State<'_, Codex>,
    scope: Value,
) -> Result<Value, String> {
    codex
        .start_thread(&app, &boot::require_root(&boot)?, scope)
        .await
}

#[tauri::command]
async fn codex_open_thread(
    app: AppHandle,
    boot: State<'_, Arc<Boot>>,
    codex: State<'_, Codex>,
    thread_id: String,
) -> Result<Value, String> {
    codex
        .open_thread(&app, &boot::require_root(&boot)?, &thread_id)
        .await
}

#[tauri::command]
async fn codex_threads(
    app: AppHandle,
    boot: State<'_, Arc<Boot>>,
    codex: State<'_, Codex>,
) -> Result<Value, String> {
    codex.threads(&app, &boot::require_root(&boot)?).await
}

/// Standalone RC build (`POWERPACKS_RC=1`): separate bundle id, port 8766, `~/.powerpacks/app-rc`.
pub(crate) const RC_BUILD: bool = option_env!("POWERPACKS_RC").is_some();

/// Test builds show a debug menu (CI sets POWERPACKS_DEBUG_MENU or POWERPACKS_RC; debug builds always do).
pub(crate) const DEBUG_MENU: bool =
    cfg!(debug_assertions) || option_env!("POWERPACKS_DEBUG_MENU").is_some() || RC_BUILD;

#[derive(serde::Serialize)]
#[serde(rename_all = "camelCase")]
struct DebugState {
    enabled: bool,
    setup_skipped: bool,
    rc: bool,
}

#[tauri::command]
fn debug_state(boot: State<'_, Arc<Boot>>) -> DebugState {
    let setup_skipped = boot.root().is_some_and(|root| onboard::is_skipped(&root));
    DebugState {
        enabled: DEBUG_MENU,
        setup_skipped,
        rc: RC_BUILD,
    }
}

/// Skip for now on an onboarding screen: setup counts as done on later launches; Accounts and
/// Add sources in the nav take it from there.
#[tauri::command]
fn setup_skip(boot: State<'_, Arc<Boot>>) -> Result<(), String> {
    let root = boot::require_root(&boot)?;
    onboard::set_skipped(&root, true)
}

/// Debug menu: skip setup (launch opens Chat), or stop skipping and resume it now.
#[tauri::command]
fn debug_skip_setup(boot: State<'_, Arc<Boot>>, skip: bool) -> Result<(), String> {
    if !DEBUG_MENU {
        return Err("The debug menu is off in this build.".into());
    }
    let root = boot::require_root(&boot)?;
    onboard::set_skipped(&root, skip)?;
    if skip {
        return Ok(());
    }
    onboard::start(&root, onboard::Answer::default())
}

/// Debug menu: forget the app's data and run setup again from the start.
#[tauri::command]
fn debug_reset_data(
    app: AppHandle,
    boot: State<'_, Arc<Boot>>,
    codex: State<'_, Codex>,
) -> Result<(), String> {
    if !DEBUG_MENU {
        return Err("The debug menu is off in this build.".into());
    }
    let root = boot::require_root(&boot)?;
    onboard::stop_running(&root);
    codex.shutdown();
    boot::reset(&app, &boot)
}

/// Whether setup is done (run here, skipped, or imported): the side nav drops Setup then.
#[tauri::command]
fn setup_done(boot: State<'_, Arc<Boot>>) -> bool {
    boot.root()
        .is_some_and(|root| onboard::setup(&root) == onboard::Setup::Done)
}

/// Resumes setup from the install page with what the user answered there.
#[tauri::command]
async fn onboard_continue(
    boot: State<'_, Arc<Boot>>,
    answer: onboard::Answer,
) -> Result<(), String> {
    let root = boot::require_root(&boot)?;
    tauri::async_runtime::spawn_blocking(move || onboard::start(&root, answer))
        .await
        .map_err(|error| error.to_string())?
}

#[tauri::command]
async fn codex_call(
    app: AppHandle,
    boot: State<'_, Arc<Boot>>,
    codex: State<'_, Codex>,
    method: String,
    params: Value,
) -> Result<Value, String> {
    let pipeline = method == "thread/shellCommand"
        && params["command"]
            .as_str()
            .is_some_and(codex::is_pipeline_command);
    if !pipeline && !codex::PAGE_METHODS.contains(&method.as_str()) {
        return Err(format!("{method} is not available to the page."));
    }
    codex
        .call(&app, boot.root().as_deref(), &method, params)
        .await
}

/// Answers a Codex server request (an approval) by its JSON-RPC id.
#[tauri::command]
async fn codex_respond(
    app: AppHandle,
    codex: State<'_, Codex>,
    id: Value,
    result: Value,
) -> Result<(), String> {
    codex.respond(&app, id, result).await
}

/// The local page and the bundled splash stay in the window; everything else opens outside.
fn is_local(url: &Url) -> bool {
    match url.scheme() {
        "tauri" | "about" | "data" | "blob" => true,
        "http" | "https" => {
            url.host_str() == Some("tauri.localhost")
                || (matches!(url.host_str(), Some(boot::HOST) | Some("localhost"))
                    && url.port() == Some(boot::PORT))
        }
        _ => false,
    }
}

fn open_outside(app: &AppHandle, url: &Url) {
    if matches!(url.scheme(), "http" | "https" | "mailto") && !qa::record_opened(url) {
        let _ = app.opener().open_url(url.as_str(), None::<&str>);
    }
}

fn main_window(app: &AppHandle) -> tauri::Result<()> {
    let (navigation_app, popup_app) = (app.clone(), app.clone());
    let builder = WebviewWindowBuilder::new(app, MAIN_WINDOW, WebviewUrl::App(SPLASH_PAGE.into()))
        .title(if RC_BUILD {
            "Powerpacks RC"
        } else {
            "Powerpacks"
        })
        .inner_size(WINDOW_SIZE.0, WINDOW_SIZE.1)
        .min_inner_size(WINDOW_MIN_SIZE.0, WINDOW_MIN_SIZE.1)
        .background_color(tauri::window::Color(0x1a, 0x16, 0x14, 0xff))
        .on_navigation(move |url| {
            let local = is_local(url);
            if !local {
                open_outside(&navigation_app, url);
            }
            local
        })
        .on_new_window(move |url, _features| {
            open_outside(&popup_app, &url);
            NewWindowResponse::Deny
        })
        .on_download(|_webview, event| {
            if let tauri::webview::DownloadEvent::Requested { destination, .. } = event {
                if let Some(downloads_dir) = dirs::download_dir() {
                    let fname = destination
                        .file_name()
                        .map(|n| n.to_string_lossy().to_string())
                        .unwrap_or_else(|| "download".into());
                    *destination = artifacts::unique_download_path(&downloads_dir, &fname);
                }
            }
            true
        });
    #[cfg(target_os = "macos")]
    let builder = builder
        .title_bar_style(tauri::TitleBarStyle::Overlay)
        .hidden_title(true);
    builder.build()?;
    Ok(())
}

/// "Setup is still running": quit anyway, or keep it running.
fn confirm_quit(app: &AppHandle) -> bool {
    use tauri_plugin_dialog::{DialogExt, MessageDialogButtons, MessageDialogKind};
    app.dialog()
        .message("Setup is still importing your contacts. If you quit now it pauses, and picks up from the same step the next time you open Powerpacks.")
        .title("Quit while setup is running?")
        .kind(MessageDialogKind::Warning)
        .buttons(MessageDialogButtons::OkCancelCustom("Quit".into(), "Keep running".into()))
        .blocking_show()
}

/// A termination signal (Terminal, `kill`, the system shutting down) quits the app the normal
/// way, so the exit handler below still stops the server, Codex and setup.
fn quit_on_signal(app: AppHandle) {
    tauri::async_runtime::spawn(async move {
        #[cfg(unix)]
        {
            use tokio::signal::unix::{signal, SignalKind};
            let (Ok(mut term), Ok(mut int)) = (
                signal(SignalKind::terminate()),
                signal(SignalKind::interrupt()),
            ) else {
                return;
            };
            tokio::select! { _ = term.recv() => {}, _ = int.recv() => {} }
        }
        #[cfg(not(unix))]
        {
            let _ = tokio::signal::ctrl_c().await;
        }
        app.exit(0);
    });
}

/// Save a validated `.powerpacks/` artifact via the native Save dialog (defaults to ~/Downloads).
#[tauri::command]
async fn save_artifact(
    app: AppHandle,
    boot: State<'_, Arc<Boot>>,
    path: String,
) -> Result<Option<String>, String> {
    use tauri_plugin_dialog::{DialogExt, FilePath};

    let root = boot::require_root(&boot)?;
    let src = artifacts::resolve_artifact(&root, &path)?;
    let filename = src
        .file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_else(|| "download".into());
    let downloads = dirs::download_dir().unwrap_or_else(|| root.clone());
    let (tx, rx) = tokio::sync::oneshot::channel();
    app.dialog()
        .file()
        .set_directory(downloads)
        .set_file_name(&filename)
        .save_file(move |picked| {
            let _ = tx.send(picked);
        });
    let picked = rx
        .await
        .map_err(|_| "Save dialog was closed unexpectedly.".to_string())?;

    let Some(FilePath::Path(dest)) = picked else {
        return Ok(None);
    };
    let saved = tauri::async_runtime::spawn_blocking(move || {
        artifacts::copy_artifact(&root, &path, &dest)
    })
    .await
    .map_err(|e| format!("Save failed: {e}"))??;
    Ok(Some(saved.display().to_string()))
}

/// Reveal a validated `.powerpacks/` artifact in Finder / Explorer.
#[tauri::command]
fn reveal_artifact(
    app: AppHandle,
    boot: State<'_, Arc<Boot>>,
    path: String,
) -> Result<(), String> {
    let root = boot::require_root(&boot)?;
    let src = artifacts::resolve_artifact(&root, &path)?;
    app.opener()
        .reveal_item_in_dir(&src)
        .map_err(|e| format!("Could not reveal file: {e}"))
}

/// A page threw (the web error boundary): Codex looks into it in the background.
#[tauri::command]
fn report_crash(boot: State<'_, Arc<Boot>>, summary: String, detail: String) -> Result<(), String> {
    let root = boot::require_root(&boot)?;
    let version = boot.version().ok_or("Powerpacks has not started.")?;
    std::thread::spawn(move || {
        let _ = crash::repair(
            &root,
            &version,
            &crash::Crash {
                kind: "page",
                summary,
                detail,
            },
        );
    });
    Ok(())
}

pub fn run() {
    paths::adopt_path();
    if let Ok(root) = paths::root() {
        crash::note_panics(root);
    }
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            show_main(app)
        }))
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .manage(Arc::new(Boot::default()))
        .manage(Codex::default())
        .manage(children::Children::default())
        .manage(permission::Permission::default())
        .invoke_handler(tauri::generate_handler![
            boot_state,
            boot_retry,
            codex_status,
            codex_login,
            codex_start_thread,
            codex_open_thread,
            codex_threads,
            codex_call,
            codex_respond,
            app_focus,
            permission::permission_begin,
            permission::permission_end,
            permission::permission_drag,
            open_external,
            update_check,
            update_install,
            update_restart,
            onboard_continue,
            debug_state,
            debug_skip_setup,
            debug_reset_data,
            setup_done,
            setup_skip,
            save_artifact,
            reveal_artifact,
            report_crash,
        ])
        // On a Mac, closing the window keeps Powerpacks running in the Dock (setup, the page server
        // and Codex carry on); a Dock click brings the window back. Quit is the Powerpacks menu or Cmd-Q.
        .on_window_event(|window, event| {
            #[cfg(target_os = "macos")]
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                if window.label() == MAIN_WINDOW {
                    api.prevent_close();
                    let _ = window.hide();
                }
            }
            #[cfg(not(target_os = "macos"))]
            let _ = (window, event);
        })
        .setup(|app| {
            quit_on_signal(app.handle().clone());
            main_window(app.handle())?;
            boot::launch(app.handle().clone());
            restart::launch(app.handle().clone());
            qa::launch(app.handle().clone());
            Ok(())
        })
        .build(context())
        .expect("Powerpacks failed to start")
        .run(|app, event| {
            #[cfg(target_os = "macos")]
            if let tauri::RunEvent::Reopen {
                has_visible_windows: false,
                ..
            } = event
            {
                show_main(app);
                return;
            }
            // Quitting mid-setup pauses the import until the next launch; ask first.
            if let tauri::RunEvent::ExitRequested { api, code, .. } = &event {
                let mid_setup = code.is_none()
                    && app
                        .state::<Arc<Boot>>()
                        .root()
                        .is_some_and(|root| onboard::is_running(&root));
                if mid_setup && !confirm_quit(app) {
                    api.prevent_exit();
                }
                return;
            }
            // Nothing of Powerpacks outlives the window: the page server, Codex, setup, and
            // any msgvault OAuth callback listener spawned by the server (SIGKILL skips its cleanup).
            if let tauri::RunEvent::Exit = event {
                app.state::<Codex>().shutdown();
                if let Some(root) = app.state::<Arc<Boot>>().root() {
                    onboard::stop_running(&root);
                }
                app.state::<children::Children>().stop_all();
                children::stop_matching("msgvault.*add-(account|quota-app)");
            }
        });
}
