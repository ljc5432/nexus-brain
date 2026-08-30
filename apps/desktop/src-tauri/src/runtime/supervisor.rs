use std::collections::VecDeque;
use std::env;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use futures_util::StreamExt;
use reqwest::{Client, Method};
use serde_json::{json, Value};
use tauri::ipc::Channel;
use tauri::{AppHandle, Manager};
use tokio::sync::Mutex as AsyncMutex;
use tokio::time::{sleep, timeout};
use uuid::Uuid;

use super::model::{
    LocalApiRequest, LocalApiResponse, LocalApiUploadRequest, RuntimeLogLine, RuntimeSnapshot,
    ServiceSnapshot, ServiceStatus,
};
use super::ports::allocate_loopback_port;
use super::process::{spawn_process, ManagedProcess};

const READY_TIMEOUT: Duration = Duration::from_secs(30);
const SHUTDOWN_TIMEOUT: Duration = Duration::from_secs(4);
const QDRANT_VERSION: &str = "1.19.0";

struct RuntimeInner {
    api: ServiceSnapshot,
    qdrant: ServiceSnapshot,
    worker: ServiceSnapshot,
    api_process: Option<ManagedProcess>,
    qdrant_process: Option<ManagedProcess>,
    worker_process: Option<ManagedProcess>,
    token: String,
    data_dir: PathBuf,
    first_run_completed: bool,
    last_error: Option<String>,
}

pub struct RuntimeSupervisor {
    inner: AsyncMutex<RuntimeInner>,
    logs: Arc<Mutex<VecDeque<RuntimeLogLine>>>,
    http: Client,
}

impl RuntimeSupervisor {
    pub fn new(app: &AppHandle) -> Result<Self, String> {
        let data_dir = app
            .path()
            .app_data_dir()
            .map_err(|error| format!("cannot resolve app data directory: {error}"))?;
        std::fs::create_dir_all(&data_dir)
            .map_err(|error| format!("cannot create app data directory: {error}"))?;

        let first_run_completed = first_run_marker(&data_dir).exists();
        Ok(Self {
            inner: AsyncMutex::new(RuntimeInner {
                api: ServiceSnapshot::stopped("api"),
                qdrant: ServiceSnapshot::stopped("qdrant"),
                worker: ServiceSnapshot::stopped("worker"),
                api_process: None,
                qdrant_process: None,
                worker_process: None,
                token: Uuid::new_v4().to_string(),
                data_dir,
                first_run_completed,
                last_error: None,
            }),
            logs: Arc::new(Mutex::new(VecDeque::new())),
            // Do not place a short global timeout on the shared client. S3 model generation can
            // legitimately run longer than a readiness probe; lifecycle probes set their own
            // per-request timeout below.
            // RuntimeSupervisor only calls loopback API/Worker/Qdrant endpoints. Never inherit
            // desktop/system proxy settings for these local sidecars; a proxy can turn a healthy
            // 127.0.0.1 readiness probe into a misleading 502 response.
            http: Client::builder()
                .no_proxy()
                .build()
                .map_err(|error| format!("cannot create runtime HTTP client: {error}"))?,
        })
    }

    pub async fn start_all(&self) -> Result<RuntimeSnapshot, String> {
        // Starting twice from the same app instance must be idempotent.
        if self.snapshot().await.overall_ready {
            return Ok(self.snapshot().await);
        }

        {
            let mut guard = self.inner.lock().await;
            guard.last_error = None;
        }

        let result = self.start_all_inner().await;
        if let Err(error) = result {
            // A partial boot is never left behind. Keep the error after cleanup so the desktop
            // UI can explain why a service did not become ready.
            self.stop_all().await;
            let mut guard = self.inner.lock().await;
            guard.last_error = Some(error.clone());
            return Err(error);
        }
        Ok(self.snapshot().await)
    }

    async fn start_all_inner(&self) -> Result<(), String> {
        let project_root = project_root()?;
        let python = python_executable(&project_root)?;

        let api_port = allocate_loopback_port().map_err(|error| error.to_string())?;
        let worker_port = allocate_loopback_port().map_err(|error| error.to_string())?;
        let qdrant_http_port = allocate_loopback_port().map_err(|error| error.to_string())?;
        let qdrant_grpc_port = allocate_loopback_port().map_err(|error| error.to_string())?;

        let (token, data_dir) = {
            let guard = self.inner.lock().await;
            (guard.token.clone(), guard.data_dir.clone())
        };
        std::fs::create_dir_all(data_dir.join("vector/qdrant"))
            .map_err(|error| format!("cannot create qdrant data directory: {error}"))?;

        let pythonpath = format!(
            "{};{};{};{}",
            project_root.join("apps/api/src").display(),
            project_root.join("apps/worker/src").display(),
            project_root.join("packages/core/src").display(),
            project_root.join("packages/agent_runtime/src").display()
        );

        let qdrant_url = format!("http://127.0.0.1:{qdrant_http_port}");

        self.mark_starting("api", format!("http://127.0.0.1:{api_port}"))
            .await;
        let api = spawn_process(
            "api",
            &python,
            &["-m".into(), "nexus_api.server".into()],
            &project_root,
            &[
                ("PYTHONPATH".into(), pythonpath.clone()),
                ("NEXUS_PROFILE".into(), "dev".into()),
                ("NEXUS_API_HOST".into(), "127.0.0.1".into()),
                ("NEXUS_API_PORT".into(), api_port.to_string()),
                ("NEXUS_DATA_DIR".into(), data_dir.display().to_string()),
                ("NEXUS_RUNTIME_TOKEN".into(), token.clone()),
                ("NEXUS_QDRANT_URL".into(), qdrant_url.clone()),
            ],
            Arc::clone(&self.logs),
        )?;
        self.store_process("api", api).await;
        self.wait_ready("api", &format!("http://127.0.0.1:{api_port}/health/ready"))
            .await?;

        // S4 starts Qdrant before the worker because the durable ingestion consumer performs a
        // vector-index readiness check during its own startup.
        let qdrant_binary = qdrant_executable(&project_root)?;
        self.mark_starting("qdrant", qdrant_url.clone()).await;
        let qdrant = spawn_process(
            "qdrant",
            &qdrant_binary,
            &[],
            qdrant_binary.parent().unwrap_or(&project_root),
            &[
                ("QDRANT__SERVICE__HOST".into(), "127.0.0.1".into()),
                (
                    "QDRANT__SERVICE__HTTP_PORT".into(),
                    qdrant_http_port.to_string(),
                ),
                (
                    "QDRANT__SERVICE__GRPC_PORT".into(),
                    qdrant_grpc_port.to_string(),
                ),
                (
                    "QDRANT__STORAGE__STORAGE_PATH".into(),
                    data_dir.join("vector/qdrant/storage").display().to_string(),
                ),
                (
                    "QDRANT__STORAGE__SNAPSHOTS_PATH".into(),
                    data_dir
                        .join("vector/qdrant/snapshots")
                        .display()
                        .to_string(),
                ),
                ("QDRANT__TELEMETRY_DISABLED".into(), "true".into()),
            ],
            Arc::clone(&self.logs),
        )?;
        self.store_process("qdrant", qdrant).await;
        self.wait_ready("qdrant", &format!("{qdrant_url}/readyz"))
            .await?;

        self.mark_starting("worker", format!("http://127.0.0.1:{worker_port}"))
            .await;
        let worker = spawn_process(
            "worker",
            &python,
            &["-m".into(), "nexus_worker.server".into()],
            &project_root,
            &[
                ("PYTHONPATH".into(), pythonpath),
                ("NEXUS_PROFILE".into(), "dev".into()),
                ("NEXUS_WORKER_HOST".into(), "127.0.0.1".into()),
                ("NEXUS_WORKER_PORT".into(), worker_port.to_string()),
                ("NEXUS_DATA_DIR".into(), data_dir.display().to_string()),
                ("NEXUS_RUNTIME_TOKEN".into(), token.clone()),
                ("NEXUS_QDRANT_URL".into(), qdrant_url),
            ],
            Arc::clone(&self.logs),
        )?;
        self.store_process("worker", worker).await;
        self.wait_ready(
            "worker",
            &format!("http://127.0.0.1:{worker_port}/health/ready"),
        )
        .await?;

        self.write_runtime_metadata().await?;
        Ok(())
    }

    pub async fn stop_all(&self) {
        // API/worker get a graceful HTTP shutdown request first. If they fail to exit within
        // SHUTDOWN_TIMEOUT, ManagedProcess is forcibly killed below.
        let (api_url, worker_url, token) = {
            let guard = self.inner.lock().await;
            (
                guard.api.base_url.clone(),
                guard.worker.base_url.clone(),
                guard.token.clone(),
            )
        };

        // Ask API and worker to shut down in parallel. The worker is allowed to finish its
        // current request, but the force-kill fallback below guarantees that closing the desktop
        // never leaves Python processes or Qdrant holding AppData/WAL locks.
        let api_shutdown = async {
            if let Some(url) = api_url {
                let _ = self
                    .http
                    .post(format!("{url}/runtime/shutdown"))
                    .timeout(Duration::from_secs(2))
                    .header("X-Nexus-Runtime-Token", &token)
                    .send()
                    .await;
            }
        };
        let worker_shutdown = async {
            if let Some(url) = worker_url {
                let _ = self
                    .http
                    .post(format!("{url}/runtime/shutdown"))
                    .timeout(Duration::from_secs(2))
                    .header("X-Nexus-Runtime-Token", &token)
                    .send()
                    .await;
            }
        };
        tokio::join!(api_shutdown, worker_shutdown);

        // Take child handles out of the shared state before awaiting process exit. This avoids
        // holding the runtime mutex across OS/process waits and keeps UI snapshot commands responsive.
        let (api_process, worker_process, qdrant_process, data_dir) = {
            let mut guard = self.inner.lock().await;
            (
                guard.api_process.take(),
                guard.worker_process.take(),
                guard.qdrant_process.take(),
                guard.data_dir.clone(),
            )
        };

        stop_process(worker_process, SHUTDOWN_TIMEOUT).await;
        stop_process(api_process, SHUTDOWN_TIMEOUT).await;
        // Qdrant has no Nexus runtime shutdown endpoint. Kill it immediately and wait for the
        // process handle to be reaped so its collection WAL lock is released before app exit.
        stop_process(qdrant_process, Duration::ZERO).await;

        let mut guard = self.inner.lock().await;
        guard.api = ServiceSnapshot::stopped("api");
        guard.worker = ServiceSnapshot::stopped("worker");
        guard.qdrant = ServiceSnapshot::stopped("qdrant");
        let _ = std::fs::remove_file(data_dir.join("runtime/runtime.json"));
    }

    pub async fn restart_all(&self) -> Result<RuntimeSnapshot, String> {
        self.stop_all().await;
        self.start_all().await
    }

    pub async fn api_request(&self, request: LocalApiRequest) -> Result<LocalApiResponse, String> {
        self.validate_product_request(&request)?;

        let method = match request.method.to_ascii_uppercase().as_str() {
            "GET" => Method::GET,
            "POST" => Method::POST,
            "PUT" => Method::PUT,
            "PATCH" => Method::PATCH,
            "DELETE" => Method::DELETE,
            _ => return Err("local API method is not allowed".into()),
        };

        let (base_url, token) = self.api_access().await?;
        let mut builder = self
            .http
            .request(method, format!("{base_url}{}", request.path))
            .header("X-Nexus-Runtime-Token", token);
        if let Some(body) = request.body {
            builder = builder.json(&body);
        }

        let response = builder
            .send()
            .await
            .map_err(|error| format!("local API request failed: {error}"))?;
        let status = response.status().as_u16();
        let text = response
            .text()
            .await
            .map_err(|error| format!("cannot read local API response: {error}"))?;
        let body = if text.trim().is_empty() {
            Value::Null
        } else {
            serde_json::from_str(&text)
                .map_err(|error| format!("local API returned invalid JSON: {error}"))?
        };

        Ok(LocalApiResponse { status, body })
    }

    pub async fn api_upload(
        &self,
        request: LocalApiUploadRequest,
    ) -> Result<LocalApiResponse, String> {
        if request.path != "/api/v1/documents/upload" {
            return Err("local upload path is not allowed".into());
        }
        if request.bytes.len() > 100 * 1024 * 1024 + 1 {
            return Err("local upload exceeds the S4 desktop IPC limit".into());
        }

        let (base_url, token) = self.api_access().await?;
        let mut part = reqwest::multipart::Part::bytes(request.bytes).file_name(request.filename);
        if let Some(media_type) = request.media_type {
            part = part
                .mime_str(&media_type)
                .map_err(|error| format!("invalid upload media type: {error}"))?;
        }
        let form = reqwest::multipart::Form::new()
            .text("workspace_id", request.workspace_id)
            .part("file", part);
        let response = self
            .http
            .post(format!("{base_url}{}", request.path))
            .header("X-Nexus-Runtime-Token", token)
            .multipart(form)
            .send()
            .await
            .map_err(|error| format!("local API upload failed: {error}"))?;
        let status = response.status().as_u16();
        let text = response
            .text()
            .await
            .map_err(|error| format!("cannot read local upload response: {error}"))?;
        let body = if text.trim().is_empty() {
            Value::Null
        } else {
            serde_json::from_str(&text)
                .map_err(|error| format!("local upload returned invalid JSON: {error}"))?
        };
        Ok(LocalApiResponse { status, body })
    }

    pub async fn api_stream(
        &self,
        request: LocalApiRequest,
        on_event: Channel<Value>,
    ) -> Result<(), String> {
        self.validate_product_request(&request)?;
        if !request.method.eq_ignore_ascii_case("POST") {
            return Err("streaming local API only supports POST".into());
        }

        let (base_url, token) = self.api_access().await?;
        let mut builder = self
            .http
            .post(format!("{base_url}{}", request.path))
            .header("X-Nexus-Runtime-Token", token);
        if let Some(body) = request.body {
            builder = builder.json(&body);
        }

        let response = builder
            .send()
            .await
            .map_err(|error| format!("local API stream failed: {error}"))?;
        if !response.status().is_success() {
            return Err(format!(
                "local API stream returned HTTP {}",
                response.status().as_u16()
            ));
        }

        // FastAPI emits one normalized JSON object per line. Buffer raw bytes until a newline so
        // UTF-8 characters are never corrupted when the network splits a code point across chunks.
        let mut stream = response.bytes_stream();
        let mut buffer: Vec<u8> = Vec::new();
        while let Some(chunk) = stream.next().await {
            let chunk = chunk.map_err(|error| format!("cannot read local API stream: {error}"))?;
            buffer.extend_from_slice(&chunk);

            while let Some(position) = buffer.iter().position(|byte| *byte == b'\n') {
                let line: Vec<u8> = buffer.drain(..=position).collect();
                let payload = line[..line.len().saturating_sub(1)].trim_ascii();
                if payload.is_empty() {
                    continue;
                }
                let event: Value = serde_json::from_slice(payload)
                    .map_err(|error| format!("local API stream returned invalid JSON: {error}"))?;
                on_event
                    .send(event)
                    .map_err(|error| format!("cannot send stream event to webview: {error}"))?;
            }
        }

        if !buffer.trim_ascii().is_empty() {
            let event: Value = serde_json::from_slice(buffer.trim_ascii())
                .map_err(|error| format!("local API stream returned invalid JSON: {error}"))?;
            on_event
                .send(event)
                .map_err(|error| format!("cannot send stream event to webview: {error}"))?;
        }
        Ok(())
    }

    fn validate_product_request(&self, request: &LocalApiRequest) -> Result<(), String> {
        // The bridge cannot be used as a generic localhost/Internet proxy. S4 keeps model and
        // knowledge product requests behind the same allow-listed /api/v1 boundary.
        if !request.path.starts_with("/api/v1/")
            || request.path.contains("..")
            || request.path.contains("://")
            || request.path.contains('\r')
            || request.path.contains('\n')
            || request.path.len() > 2048
        {
            return Err("local API path is not allowed".into());
        }
        Ok(())
    }

    async fn api_access(&self) -> Result<(String, String), String> {
        let guard = self.inner.lock().await;
        if guard.api.status != ServiceStatus::Ready {
            return Err("API runtime is not ready".into());
        }
        let base_url = guard
            .api
            .base_url
            .clone()
            .ok_or_else(|| "API runtime URL is missing".to_string())?;
        Ok((base_url, guard.token.clone()))
    }

    pub async fn snapshot(&self) -> RuntimeSnapshot {
        let guard = self.inner.lock().await;
        RuntimeSnapshot {
            overall_ready: [
                guard.api.status.clone(),
                guard.qdrant.status.clone(),
                guard.worker.status.clone(),
            ]
            .iter()
            .all(|status| status == &ServiceStatus::Ready),
            first_run_completed: guard.first_run_completed,
            data_dir: guard.data_dir.display().to_string(),
            last_error: guard.last_error.clone(),
            api: guard.api.clone(),
            qdrant: guard.qdrant.clone(),
            worker: guard.worker.clone(),
        }
    }

    pub fn logs(&self) -> Vec<RuntimeLogLine> {
        self.logs
            .lock()
            .expect("runtime log mutex poisoned")
            .iter()
            .cloned()
            .collect()
    }

    pub async fn complete_first_run(&self) -> Result<RuntimeSnapshot, String> {
        let mut guard = self.inner.lock().await;
        if ![&guard.api, &guard.qdrant, &guard.worker]
            .iter()
            .all(|service| service.status == ServiceStatus::Ready)
        {
            return Err("runtime is not ready; first-run cannot be completed".into());
        }

        let marker = first_run_marker(&guard.data_dir);
        if let Some(parent) = marker.parent() {
            std::fs::create_dir_all(parent).map_err(|error| error.to_string())?;
        }
        std::fs::write(&marker, r#"{"schema_version":1,"completed":true}"#)
            .map_err(|error| error.to_string())?;
        guard.first_run_completed = true;
        drop(guard);
        Ok(self.snapshot().await)
    }

    async fn mark_starting(&self, service: &str, base_url: String) {
        let mut guard = self.inner.lock().await;
        let target = service_mut(&mut guard, service);
        target.status = ServiceStatus::Starting;
        target.base_url = Some(base_url);
        target.detail = None;
    }

    async fn store_process(&self, service: &str, process: ManagedProcess) {
        let pid = process.pid();
        let mut guard = self.inner.lock().await;
        match service {
            "api" => guard.api_process = Some(process),
            "worker" => guard.worker_process = Some(process),
            "qdrant" => guard.qdrant_process = Some(process),
            _ => unreachable!("unknown service"),
        }
        service_mut(&mut guard, service).pid = pid;
    }

    async fn wait_ready(&self, service: &str, url: &str) -> Result<(), String> {
        let result = timeout(READY_TIMEOUT, async {
            loop {
                if let Ok(response) = self
                    .http
                    .get(url)
                    .timeout(Duration::from_secs(2))
                    .send()
                    .await
                {
                    if response.status().is_success() {
                        return Ok::<(), String>(());
                    }
                }
                sleep(Duration::from_millis(250)).await;
            }
        })
        .await;

        match result {
            Ok(Ok(())) => {
                let mut guard = self.inner.lock().await;
                service_mut(&mut guard, service).status = ServiceStatus::Ready;
                Ok(())
            }
            _ => {
                let mut guard = self.inner.lock().await;
                let target = service_mut(&mut guard, service);
                target.status = ServiceStatus::Failed;
                target.detail = Some(format!("readiness timeout: {url}"));
                Err(format!("{service} failed readiness check: {url}"))
            }
        }
    }

    async fn write_runtime_metadata(&self) -> Result<(), String> {
        let snapshot = self.snapshot().await;
        let runtime_dir = PathBuf::from(snapshot.data_dir.clone()).join("runtime");
        std::fs::create_dir_all(&runtime_dir).map_err(|error| error.to_string())?;
        let payload = json!({
            "schema_version": 1,
            "api": snapshot.api.base_url,
            "qdrant": snapshot.qdrant.base_url,
            "worker": snapshot.worker.base_url,
        });
        std::fs::write(
            runtime_dir.join("runtime.json"),
            serde_json::to_vec_pretty(&payload).map_err(|error| error.to_string())?,
        )
        .map_err(|error| error.to_string())
    }
}

async fn stop_process(process: Option<ManagedProcess>, graceful_timeout: Duration) {
    let Some(mut managed) = process else {
        return;
    };

    if !graceful_timeout.is_zero() {
        if let Ok(Ok(_)) = timeout(graceful_timeout, managed.child.wait()).await {
            return;
        }
    }

    let _ = managed.child.start_kill();
    let _ = managed.child.wait().await;
}

#[cfg(all(test, windows))]
mod tests {
    use std::process::Stdio;
    use std::time::{Duration, Instant};

    use tokio::process::Command;

    use super::{stop_process, ManagedProcess};

    #[tokio::test]
    async fn stop_process_force_kills_a_child_after_the_grace_period() {
        let mut command = Command::new("cmd.exe");
        command
            .args(["/C", "ping -n 30 127.0.0.1 >NUL"])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .kill_on_drop(true);
        let child = command.spawn().expect("spawn long-running Windows child");
        let managed = ManagedProcess { child };

        let started = Instant::now();
        stop_process(Some(managed), Duration::from_millis(50)).await;

        assert!(
            started.elapsed() < Duration::from_secs(3),
            "force-kill fallback must not wait for the long-running child"
        );
    }
}

fn service_mut<'a>(inner: &'a mut RuntimeInner, service: &str) -> &'a mut ServiceSnapshot {
    match service {
        "api" => &mut inner.api,
        "qdrant" => &mut inner.qdrant,
        "worker" => &mut inner.worker,
        _ => unreachable!("unknown service"),
    }
}

fn project_root() -> Result<PathBuf, String> {
    if let Ok(override_root) = env::var("NEXUS_PROJECT_ROOT") {
        return Ok(PathBuf::from(override_root));
    }

    // CARGO_MANIFEST_DIR = <repo>/apps/desktop/src-tauri in development.
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../..")
        .canonicalize()
        .map_err(|error| format!("cannot resolve repository root: {error}"))
}

fn python_executable(project_root: &Path) -> Result<PathBuf, String> {
    let path = project_root.join(".venv/Scripts/python.exe");
    if path.is_file() {
        Ok(path)
    } else {
        Err(format!(
            "Python runtime missing: {}. Run scripts\\bootstrap.cmd first.",
            path.display()
        ))
    }
}

fn qdrant_executable(project_root: &Path) -> Result<PathBuf, String> {
    if let Ok(path) = env::var("NEXUS_QDRANT_BINARY") {
        let candidate = PathBuf::from(path);
        if candidate.is_file() {
            return Ok(candidate);
        }
    }

    let path = project_root
        .join("vendor/qdrant")
        .join(QDRANT_VERSION)
        .join("qdrant.exe");
    if path.is_file() {
        Ok(path)
    } else {
        Err(format!(
            "Qdrant {QDRANT_VERSION} is missing: {}. Run scripts\\bootstrap-runtime.ps1.",
            path.display()
        ))
    }
}

fn first_run_marker(data_dir: &Path) -> PathBuf {
    data_dir.join("config/first-run.json")
}
