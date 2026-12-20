//! OpenMS-Insight as a desktop app (ADR 0002, "Hosts").
//!
//! A native window around the server host. The shell starts the Python engine
//! as a child process (`openms_insight.hosts.desktop`), shows a loading page
//! until the child prints the address it serves, and then loads that page: the
//! same views, the same view protocol and the same WebSocket as in a browser.
//! The shell adds what a browser tab does not have: one process to start,
//! downloads into the Downloads folder, links to other sites in the system
//! browser, and a server that stops with the window.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod sidecar;

use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock};

use tauri::webview::{DownloadEvent, PageLoadEvent};
use tauri::{Manager, RunEvent, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

/// What the loading page shows: a status line, or why the server stopped.
#[derive(Clone)]
enum Notice {
    Status(String),
    Error {
        heading: &'static str,
        summary: String,
        log: String,
    },
}

impl Notice {
    fn script(&self) -> String {
        let quote = |text: &str| serde_json::to_string(text).unwrap_or_default();
        match self {
            Notice::Status(text) => format!("window.insightStatus({})", quote(text)),
            Notice::Error {
                heading,
                summary,
                log,
            } => {
                let (h, s, l) = (quote(heading), quote(summary), quote(log));
                format!("window.insightError({h}, {s}, {l})")
            }
        }
    }
}

const NOT_STARTED: &str = "The server did not start";

/// The window's state between the loading page and the server's page.
#[derive(Default)]
struct Shell {
    /// The server's origin once it is ready, e.g. http://127.0.0.1:53817
    origin: Mutex<Option<Url>>,
    /// Whether the loading page has loaded (a notice before that waits).
    loading_page: Mutex<bool>,
    /// The last notice for the loading page.
    notice: Mutex<Option<Notice>>,
}

impl Shell {
    /// Show a notice on the loading page, now or once it has loaded.
    fn notify(&self, window: &WebviewWindow, notice: Notice) {
        let loaded = *self.loading_page.lock().unwrap();
        *self.notice.lock().unwrap() = Some(notice.clone());
        if loaded {
            let _ = window.eval(notice.script());
        }
    }

    /// Whether a URL belongs to the app: its loading page or its server.
    fn is_app_url(&self, url: &Url) -> bool {
        if is_loading_page(url) || matches!(url.scheme(), "blob" | "data" | "about") {
            return true;
        }
        let origin = self.origin.lock().unwrap();
        origin.as_ref().is_some_and(|server| {
            url.scheme() == server.scheme()
                && url.host_str() == server.host_str()
                && url.port_or_known_default() == server.port_or_known_default()
        })
    }
}

/// Where the loading page is served: tauri://localhost on macOS and Linux,
/// http://tauri.localhost on Windows, and the Tauri CLI's devUrl under
/// `tauri dev`.
static LOADING_PAGE: OnceLock<Url> = OnceLock::new();

fn is_loading_page(url: &Url) -> bool {
    let page = loading_page_url();
    url.scheme() == page.scheme()
        && url.host_str() == page.host_str()
        && url.port_or_known_default() == page.port_or_known_default()
}

/// The loading page's address.
fn loading_page_url() -> &'static Url {
    LOADING_PAGE.get_or_init(|| {
        let page = if cfg!(windows) {
            "http://tauri.localhost/index.html"
        } else {
            "tauri://localhost/index.html"
        };
        Url::parse(page).expect("a valid URL")
    })
}

fn main() {
    tauri::Builder::default()
        .manage(Shell::default())
        .manage(sidecar::Sidecar::default())
        .setup(|app| {
            if let (true, Some(dev)) = (tauri::is_dev(), app.config().build.dev_url.clone()) {
                let _ = LOADING_PAGE.set(dev.join("index.html").unwrap_or(dev));
            }
            let window = open_window(app.handle())?;
            let handle = app.handle().clone();
            // Caches last per app version, so a new version never reads an
            // old version's caches
            let version = app.package_info().version.to_string();
            let data = app.path().app_local_data_dir().ok();
            let data = data.map(|d| d.join(format!("engine-{version}")));
            let resources = app.path().resource_dir().ok();
            let launch = sidecar::Launch::resolve(resources, data).map_err(|e| e.to_string());
            std::thread::spawn(move || start_server(handle, window, launch));
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("could not build the OpenMS-Insight window")
        .run(|app, event| {
            if let RunEvent::Exit = event {
                app.state::<sidecar::Sidecar>().stop();
            }
        });
}

fn open_window(app: &tauri::AppHandle) -> tauri::Result<WebviewWindow> {
    let navigating = app.clone();
    let opening = app.clone();
    let loading = app.clone();
    WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
        .title("OpenMS-Insight")
        .inner_size(1200.0, 860.0)
        .min_inner_size(480.0, 360.0)
        // Links to other sites (documentation, UniProt, ...) open in the
        // system browser; the window stays on the app
        .on_navigation(move |url| {
            let shell = navigating.state::<Shell>();
            if shell.is_app_url(url) {
                return true;
            }
            open_in_browser(url);
            false
        })
        .on_new_window(move |url, _features| {
            if !opening.state::<Shell>().is_app_url(&url) {
                open_in_browser(&url);
            }
            tauri::webview::NewWindowResponse::Deny
        })
        .on_page_load(move |window, payload| {
            if payload.event() != PageLoadEvent::Finished || !is_loading_page(payload.url()) {
                return;
            }
            let shell = loading.state::<Shell>();
            *shell.loading_page.lock().unwrap() = true;
            let notice = shell.notice.lock().unwrap().clone();
            if let Some(notice) = notice {
                let _ = window.eval(notice.script());
            }
        })
        // Exports (CSV, Excel, images) go to the Downloads folder
        .on_download(|_window, event| {
            match event {
                DownloadEvent::Requested { destination, .. } => {
                    let name = destination
                        .file_name()
                        .map(|n| n.to_string_lossy().into_owned())
                        .filter(|n| !n.is_empty())
                        .unwrap_or_else(|| "download".into());
                    let folder = dirs::download_dir()
                        .or_else(|| dirs::home_dir().map(|home| home.join("Downloads")))
                        .filter(|folder| folder.is_dir())
                        .or_else(dirs::home_dir)
                        .unwrap_or_else(std::env::temp_dir);
                    *destination = unused_path(&folder, &name);
                }
                DownloadEvent::Finished { path, success, .. } => {
                    if let (Some(path), true) = (path, success) {
                        eprintln!("Saved {}", path.display());
                    }
                }
                _ => {}
            }
            true
        })
        .build()
}

/// Start the server and show its page in the window, or why it did not start.
fn start_server(
    app: tauri::AppHandle,
    window: WebviewWindow,
    launch: Result<sidecar::Launch, String>,
) {
    let shell = app.state::<Shell>();
    let launch = match launch {
        Ok(launch) => launch,
        Err(message) => {
            let summary = "OpenMS-Insight found no app to show.".to_string();
            let heading = NOT_STARTED;
            shell.notify(
                &window,
                Notice::Error {
                    heading,
                    summary,
                    log: message,
                },
            );
            return;
        }
    };
    shell.notify(&window, Notice::Status(launch.status()));

    let sidecar = app.state::<sidecar::Sidecar>();
    let window_for_exit = window.clone();
    let app_for_exit = app.clone();
    let started = sidecar.start(&launch, move |exit| {
        // The server stopped on its own: say why on the loading page
        let shell = app_for_exit.state::<Shell>();
        *shell.origin.lock().unwrap() = None;
        *shell.loading_page.lock().unwrap() = false;
        let summary = format!(
            "It ended with {}. Restart the app to continue.",
            exit.status
        );
        let heading = "The server stopped";
        shell.notify(
            &window_for_exit,
            Notice::Error {
                heading,
                summary,
                log: exit.log,
            },
        );
        let on_server = window_for_exit
            .url()
            .is_ok_and(|page| !is_loading_page(&page));
        if on_server {
            let _ = window_for_exit.navigate(loading_page_url().clone());
        }
    });

    match started {
        Ok(ready) => {
            let Ok(url) = Url::parse(&ready.url) else {
                let summary = format!(
                    "The server announced an address that is not a URL: {}",
                    ready.url
                );
                let (heading, log) = (NOT_STARTED, String::new());
                shell.notify(
                    &window,
                    Notice::Error {
                        heading,
                        summary,
                        log,
                    },
                );
                return;
            };
            *shell.origin.lock().unwrap() = Some(url.clone());
            if !ready.title.is_empty() {
                let _ = window.set_title(&ready.title);
            }
            let _ = window.navigate(url);
        }
        Err(exit) => {
            let summary = format!("{} ({}).", launch.describe(), exit.status);
            let heading = NOT_STARTED;
            shell.notify(
                &window,
                Notice::Error {
                    heading,
                    summary,
                    log: exit.log,
                },
            );
        }
    }
}

fn open_in_browser(url: &Url) {
    if matches!(url.scheme(), "http" | "https" | "mailto") {
        if let Err(err) = open::that_detached(url.as_str()) {
            eprintln!("Could not open {url}: {err}");
        }
    }
}

/// `folder/name`, or `folder/name (2)` and so on when that exists.
fn unused_path(folder: &Path, name: &str) -> PathBuf {
    let candidate = folder.join(name);
    if !candidate.exists() {
        return candidate;
    }
    let path = Path::new(name);
    let stem = path
        .file_stem()
        .map(|s| s.to_string_lossy().into_owned())
        .unwrap_or_default();
    let ext = path
        .extension()
        .map(|e| format!(".{}", e.to_string_lossy()))
        .unwrap_or_default();
    (2..)
        .map(|n| folder.join(format!("{stem} ({n}){ext}")))
        .find(|p| !p.exists())
        .expect("an unused file name")
}
