export interface Workspace {
  id: string;
  name: string;
  description: string | null;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
}

export interface WorkspaceListResponse {
  items: Workspace[];
}

export interface WorkspaceContext {
  workspace_id: string | null;
  workspace: Workspace | null;
}

export interface StorageStatus {
  ready: boolean;
  database_path: string;
  journal_mode: string;
  foreign_keys: boolean;
  migration_revision: string | null;
}
