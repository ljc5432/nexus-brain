use std::collections::VecDeque;
use std::path::Path;
use std::process::Stdio;
use std::sync::{Arc, Mutex};

use tokio::io::{AsyncBufReadExt, BufReader};
use tokio::process::{Child, Command};

use super::model::RuntimeLogLine;

const MAX_LOG_LINES: usize = 400;

pub struct ManagedProcess {
    pub child: Child,
}

impl ManagedProcess {
    pub fn pid(&self) -> Option<u32> {
        self.child.id()
    }
}

pub fn spawn_process(
    name: &str,
    executable: &Path,
    args: &[String],
    cwd: &Path,
    envs: &[(String, String)],
    logs: Arc<Mutex<VecDeque<RuntimeLogLine>>>,
) -> Result<ManagedProcess, String> {
    let mut command = Command::new(executable);
    command
        .args(args)
        .current_dir(cwd)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        // If the supervisor drops a child during a controlled failure path, Tokio asks the OS
        // to terminate it rather than silently leaving a detached process behind.
        .kill_on_drop(true);

    for (key, value) in envs {
        command.env(key, value);
    }

    #[cfg(windows)]
    {
        // Prevent Python/Qdrant from opening extra console windows beside the Tauri UI.
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        command.creation_flags(CREATE_NO_WINDOW);
    }

    let mut child = command
        .spawn()
        .map_err(|error| format!("failed to spawn {name}: {error}"))?;

    if let Some(stdout) = child.stdout.take() {
        collect_lines(name.to_string(), "stdout", stdout, Arc::clone(&logs));
    }
    if let Some(stderr) = child.stderr.take() {
        collect_lines(name.to_string(), "stderr", stderr, Arc::clone(&logs));
    }

    Ok(ManagedProcess { child })
}

fn collect_lines<R>(
    service: String,
    stream: &'static str,
    reader: R,
    logs: Arc<Mutex<VecDeque<RuntimeLogLine>>>,
) where
    R: tokio::io::AsyncRead + Unpin + Send + 'static,
{
    tauri::async_runtime::spawn(async move {
        let mut lines = BufReader::new(reader).lines();
        while let Ok(Some(line)) = lines.next_line().await {
            let mut guard = logs.lock().expect("runtime log mutex poisoned");
            guard.push_back(RuntimeLogLine {
                service: service.clone(),
                stream: stream.to_string(),
                line,
            });
            while guard.len() > MAX_LOG_LINES {
                guard.pop_front();
            }
        }
    });
}
