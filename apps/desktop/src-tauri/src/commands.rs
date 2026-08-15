use tauri::State;

use crate::runtime::model::{LocalApiRequest, LocalApiResponse, RuntimeLogLine, RuntimeSnapshot};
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
    // The webview never receives the ephemeral runtime shutdown token. Product REST requests are
    // forwarded through this narrow /api/v1 bridge instead of enabling permissive browser CORS.
    supervisor.api_request(request).await
}
