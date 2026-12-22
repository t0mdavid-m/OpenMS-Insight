//! The engine as a child process: `python -m openms_insight.hosts.desktop`, or
//! the same frozen into a folder that ships in the app's resources.
//!
//! The child prints `OPENMS_INSIGHT_READY {"url": ..., "title": ...}` once it
//! listens, and exits when its stdin closes, so it stops with the shell even
//! when the shell is killed.

use std::collections::VecDeque;
use std::io::{BufRead, BufReader, Read};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, ExitStatus, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc;
use std::sync::{Arc, Mutex};
use std::thread;

use serde::Deserialize;

const READY: &str = "OPENMS_INSIGHT_READY ";
/// The bundled engine: a folder in the app's resources (desktop/sidecar/build.py).
const BUNDLED: &str = "engine/openms-insight-server";
/// Lines of the child's stderr kept to show when it fails.
const LOG_LINES: usize = 80;

/// What the child announced once it was listening.
#[derive(Debug, Deserialize)]
pub struct Ready {
    pub url: String,
    #[serde(default)]
    pub title: String,
}

/// How the child ended, with the end of its stderr.
pub struct Exit {
    pub status: String,
    pub log: String,
}

/// How to start the engine.
pub enum Launch {
    /// `python -m openms_insight.hosts.desktop APP [options]`
    Python { python: String, args: Vec<String> },
    /// The frozen engine, with its app built in, and the folder it keeps
    /// its caches in (`OPENMS_INSIGHT_DATA`, `hosts.desktop.data_dir`).
    Bundled {
        path: PathBuf,
        args: Vec<String>,
        data: Option<PathBuf>,
    },
}

impl Launch {
    /// The engine this shell should start:
    ///
    /// 1. an app named on the command line or in `OPENMS_INSIGHT_APP`
    ///    (`module:attribute` or `file.py:attribute`), run with
    ///    `OPENMS_INSIGHT_PYTHON` (default `python3`, `python` on Windows);
    /// 2. the bundled engine in `resources`, in a packaged app, keeping its
    ///    caches in `data`;
    /// 3. in a debug build, the repository's `examples/server_app.py`.
    ///
    /// Further command-line arguments (`--elements`, `--lib DIR`) go to the
    /// engine.
    pub fn resolve(resources: Option<PathBuf>, data: Option<PathBuf>) -> Result<Self, String> {
        let mut args: Vec<String> = std::env::args()
            .skip(1)
            // macOS before 10.9 added a process serial number to apps it opened
            .filter(|a| !a.starts_with("-psn_"))
            .collect();
        let app_from_env = std::env::var("OPENMS_INSIGHT_APP")
            .ok()
            .filter(|a| !a.is_empty());
        let names_app = args.first().is_some_and(|a| !a.starts_with('-'));
        let python = || {
            std::env::var("OPENMS_INSIGHT_PYTHON")
                .ok()
                .filter(|p| !p.is_empty())
                .unwrap_or_else(|| if cfg!(windows) { "python" } else { "python3" }.into())
        };

        if !names_app {
            if let Some(app) = app_from_env {
                args.insert(0, app);
            }
        }
        if args.first().is_some_and(|a| !a.starts_with('-')) {
            return Ok(Launch::Python {
                python: python(),
                args,
            });
        }
        if let Some(path) = resources.and_then(bundled) {
            return Ok(Launch::Bundled { path, args, data });
        }
        if cfg!(debug_assertions) {
            let example =
                PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../examples/server_app.py");
            let example = example.canonicalize().unwrap_or(example);
            args.insert(0, format!("{}:app", example.display()));
            return Ok(Launch::Python {
                python: python(),
                args,
            });
        }
        Err("Start it with an app, as in\n\n    \
             openms-insight-desktop path/to/app.py:app\n\n\
             or set OPENMS_INSIGHT_APP. The app is an InsightServer, or a function \
             that returns one (openms_insight.hosts.desktop)."
            .into())
    }

    /// The loading page's status line while the engine starts.
    pub fn status(&self) -> String {
        "Starting the server".into()
    }

    /// What failed, for the error page.
    pub fn describe(&self) -> String {
        match self {
            Launch::Python { python, args } => format!(
                "{} -m openms_insight.hosts.desktop {} stopped before it served the app",
                python,
                args.join(" ")
            ),
            Launch::Bundled { path, .. } => {
                format!("{} stopped before it served the app", path.display())
            }
        }
    }

    fn command(&self) -> Command {
        let mut command = match self {
            Launch::Python { python, args } => {
                let mut c = Command::new(python);
                c.args(["-m", "openms_insight.hosts.desktop"]).args(args);
                c
            }
            Launch::Bundled { path, args, data } => {
                let mut c = Command::new(path);
                c.args(args);
                if let Some(data) = data {
                    c.env("OPENMS_INSIGHT_DATA", data);
                }
                c
            }
        };
        command
            .arg("--exit-with-stdin")
            .env("PYTHONUNBUFFERED", "1")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            command.creation_flags(CREATE_NO_WINDOW);
        }
        command
    }
}

fn bundled(resources: PathBuf) -> Option<PathBuf> {
    let path = resources.join(format!("{BUNDLED}{}", std::env::consts::EXE_SUFFIX));
    path.is_file().then_some(path)
}

/// The running engine.
#[derive(Default)]
pub struct Sidecar {
    child: Arc<Mutex<Option<Child>>>,
    /// Kept open for the child's lifetime: closing it tells the child to exit.
    stdin: Mutex<Option<ChildStdin>>,
    stopping: Arc<AtomicBool>,
}

impl Sidecar {
    /// Start the engine and wait until it serves; `on_exit` runs if it stops
    /// afterwards on its own (not when the shell stops it).
    pub fn start(
        &self,
        launch: &Launch,
        on_exit: impl FnOnce(Exit) + Send + 'static,
    ) -> Result<Ready, Exit> {
        let mut child = launch.command().spawn().map_err(|err| Exit {
            status: "could not start".into(),
            log: err.to_string(),
        })?;
        let stdout = child.stdout.take().expect("piped stdout");
        let stderr = child.stderr.take().expect("piped stderr");
        *self.stdin.lock().unwrap() = child.stdin.take();
        *self.child.lock().unwrap() = Some(child);

        // stderr: echoed to the shell's, its end kept for the error page
        let log = Arc::new(Mutex::new(VecDeque::with_capacity(LOG_LINES)));
        let log_writer = Arc::clone(&log);
        let stderr_done = thread::spawn(move || {
            for line in lines(stderr) {
                eprintln!("{line}");
                let mut log = log_writer.lock().unwrap();
                if log.len() == LOG_LINES {
                    log.pop_front();
                }
                log.push_back(line);
            }
        });

        // stdout: the ready line, then echoed until the child exits
        let (ready_tx, ready_rx) = mpsc::channel::<Result<Ready, Exit>>();
        let child = Arc::clone(&self.child);
        let stopping = Arc::clone(&self.stopping);
        thread::spawn(move || {
            let mut ready_tx = Some(ready_tx);
            for line in lines(stdout) {
                match line.strip_prefix(READY) {
                    Some(json) if ready_tx.is_some() => {
                        let ready = serde_json::from_str::<Ready>(json).map_err(|err| Exit {
                            status: "announced no address".into(),
                            log: format!("{READY}{json}\n{err}"),
                        });
                        let _ = ready_tx.take().unwrap().send(ready);
                    }
                    _ => println!("{line}"),
                }
            }
            // stdout closed: the child has exited (or is about to)
            let _ = stderr_done.join();
            let status = child
                .lock()
                .unwrap()
                .take()
                .map(|mut c| c.wait())
                .map(|s| describe(s.ok()))
                .unwrap_or_else(|| "stopped".into());
            let exit = Exit {
                status,
                log: log
                    .lock()
                    .unwrap()
                    .iter()
                    .cloned()
                    .collect::<Vec<_>>()
                    .join("\n"),
            };
            match ready_tx {
                Some(tx) => drop(tx.send(Err(exit))),
                None if !stopping.load(Ordering::SeqCst) => on_exit(exit),
                None => {}
            }
        });

        ready_rx.recv().unwrap_or_else(|_| {
            Err(Exit {
                status: "stopped".into(),
                log: String::new(),
            })
        })
    }

    /// Stop the engine: close its stdin, which ends it, and kill it to be sure.
    pub fn stop(&self) {
        self.stopping.store(true, Ordering::SeqCst);
        drop(self.stdin.lock().unwrap().take());
        if let Some(mut child) = self.child.lock().unwrap().take() {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

/// Lines of a pipe, lossily decoded, until it closes.
fn lines(pipe: impl Read) -> impl Iterator<Item = String> {
    BufReader::new(pipe)
        .split(b'\n')
        .map_while(Result::ok)
        .map(|bytes| {
            String::from_utf8_lossy(&bytes)
                .trim_end_matches('\r')
                .to_string()
        })
}

fn describe(status: Option<ExitStatus>) -> String {
    match status.and_then(|s| s.code()) {
        Some(code) => format!("exit code {code}"),
        None => "a signal".into(),
    }
}
