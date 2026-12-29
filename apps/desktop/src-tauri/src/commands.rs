use serde_json::Value;
use tauri::ipc::Channel;
use tauri::State;

use crate::runtime::model::{
    LocalApiRequest, LocalApiResponse, LocalApiUploadRequest, RuntimeLogLine, RuntimeSnapshot,
};
use crate::runtime::RuntimeSupervisor;

#[tauri::command]
pub async fn runtime_snapshot(
    supervisor: State<'_, RuntimeSupervisor>,
) -> Result<RuntimeSnapshot, String> {
    Ok(supervisor.snapshot().await)
}

#[tauri::command]
pub async fn runtime_restart(
    supervisor: State<'_, RuntimeSupervisor>,
) -> Result<RuntimeSnapshot, String> {
    supervisor.restart_all().await
}

#[tauri::command]
pub fn runtime_logs(supervisor: State<'_, RuntimeSupervisor>) -> Vec<RuntimeLogLine> {
    supervisor.logs()
}

#[tauri::command]
pub async fn complete_first_run(
    supervisor: State<'_, RuntimeSupervisor>,
) -> Result<RuntimeSnapshot, String> {
    supervisor.complete_first_run().await
}

#[tauri::command]
pub async fn local_api_request(
    supervisor: State<'_, RuntimeSupervisor>,
    request: LocalApiRequest,
) -> Result<LocalApiResponse, String> {
    // Vue never receives the ephemeral runtime token. Rust injects it while forwarding only
    // allow-listed /api/v1 product requests to the dynamic FastAPI loopback address.
    supervisor.api_request(request).await
}

#[tauri::command]
pub async fn local_api_stream(
    supervisor: State<'_, RuntimeSupervisor>,
    request: LocalApiRequest,
    on_event: Channel<Value>,
) -> Result<Option<LocalApiResponse>, String> {
    // A Channel carries normalized NDJSON model events incrementally to Vue. Keeping provider SSE
    // behind FastAPI means the desktop bridge never needs vendor-specific stream parsing.
    supervisor.api_stream(request, on_event).await
}

#[tauri::command]
pub async fn local_api_upload(
    supervisor: State<'_, RuntimeSupervisor>,
    request: LocalApiUploadRequest,
) -> Result<LocalApiResponse, String> {
    supervisor.api_upload(request).await
}
