export type ServiceStatus = "stopped" | "starting" | "ready" | "failed";

export interface ServiceSnapshot {
  name: string;
  status: ServiceStatus;
  pid: number | null;
  base_url: string | null;
  detail: string | null;
}

export interface RuntimeSnapshot {
  overall_ready: boolean;
  first_run_completed: boolean;
  data_dir: string;
  last_error: string | null;
  api: ServiceSnapshot;
  qdrant: ServiceSnapshot;
  worker: ServiceSnapshot;
}

export interface RuntimeLogLine {
  service: string;
  stream: string;
  line: string;
}
