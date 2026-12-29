use serde::{Deserialize, Serialize};
use serde_json::Value;

#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum ServiceStatus {
    Stopped,
    Starting,
    Ready,
    Failed,
}

#[derive(Debug, Clone, Serialize)]
pub struct ServiceSnapshot {
    pub name: String,
    pub status: ServiceStatus,
    pub pid: Option<u32>,
    pub base_url: Option<String>,
    pub detail: Option<String>,
}

impl ServiceSnapshot {
    pub fn stopped(name: &str) -> Self {
        Self {
            name: name.to_string(),
            status: ServiceStatus::Stopped,
            pid: None,
            base_url: None,
            detail: None,
        }
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct RuntimeSnapshot {
    pub overall_ready: bool,
    pub first_run_completed: bool,
    pub data_dir: String,
    pub last_error: Option<String>,
    pub api: ServiceSnapshot,
    pub qdrant: ServiceSnapshot,
    pub worker: ServiceSnapshot,
}

#[derive(Debug, Clone, Serialize)]
pub struct RuntimeLogLine {
    pub service: String,
    pub stream: String,
    pub line: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct LocalApiRequest {
    pub method: String,
    pub path: String,
    pub body: Option<Value>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct LocalApiUploadRequest {
    pub path: String,
    pub workspace_id: String,
    pub filename: String,
    pub media_type: Option<String>,
    pub bytes: Vec<u8>,
}

#[derive(Debug, Clone, Serialize)]
pub struct LocalApiResponse {
    pub status: u16,
    pub retry_after_seconds: Option<u64>,
    pub body: Value,
}
