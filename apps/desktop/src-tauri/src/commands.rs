use tauri::State;

use crate::runtime::model::{RuntimeLogLine, RuntimeSnapshot};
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
