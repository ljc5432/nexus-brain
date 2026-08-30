from __future__ import annotations

import hashlib
from pathlib import Path

from pydantic import BaseModel
from sqlalchemy.orm import Session

from nexus_core.action.mcp import McpToolOutput
from nexus_core.action.repository import ArtifactRepository, TaskRepository
from nexus_core.action.schemas import (
    ArtifactOutput,
    TaskOutput,
    WorkspaceListOutput,
    WorkspaceReadOutput,
    WorkspaceSearchOutput,
)
from nexus_core.errors import ApiError
from nexus_core.paths import AppPaths


class ActionResultVerifier:
    """Deterministic post-execution verification; no model is involved."""

    def verify(
        self,
        *,
        tool_name: str,
        output: BaseModel,
        session: Session,
        workspace_id: str,
        app_paths: AppPaths,
    ) -> str | None:
        if tool_name.startswith("workspace."):
            self._verify_workspace_output(output, workspace_id)
            return None
        if tool_name.startswith("artifact."):
            artifact = ArtifactOutput.model_validate(output.model_dump(mode="python"))
            artifact_row = ArtifactRepository(session).get_for_workspace(
                artifact.artifact_id, workspace_id
            )
            if artifact_row is None or artifact_row.current_version != artifact.version:
                raise self._verification_error(
                    tool_name, "Artifact persistence does not match output."
                )
            path = (
                app_paths.artifacts_dir
                / "workspaces"
                / workspace_id
                / Path(artifact_row.relative_path)
            ).resolve()
            root = (app_paths.artifacts_dir / "workspaces" / workspace_id).resolve()
            try:
                path.relative_to(root)
            except ValueError as error:
                raise self._verification_error(
                    tool_name, "Artifact escaped workspace root."
                ) from error
            if not path.is_file():
                raise self._verification_error(tool_name, "Artifact file does not exist.")
            content = path.read_bytes()
            if len(content) != artifact.byte_size:
                raise self._verification_error(
                    tool_name, "Artifact byte size does not match output."
                )
            if hashlib.sha256(content).hexdigest() != artifact.content_hash:
                raise self._verification_error(
                    tool_name, "Artifact content hash does not match output."
                )
            return artifact.artifact_id
        if tool_name.startswith("mcp."):
            result = McpToolOutput.model_validate(output.model_dump(mode="python"))
            if result.is_error:
                raise self._verification_error(tool_name, "MCP tool returned an error result.")
            canonical = result.model_dump_json(exclude_none=True)
            digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]
            return f"mcp:{digest}"
        if tool_name.startswith("task."):
            task = TaskOutput.model_validate(output.model_dump(mode="python"))
            task_row = TaskRepository(session).get_for_workspace(task.task_id, workspace_id)
            if task_row is None:
                raise self._verification_error(tool_name, "Task persistence does not match output.")
            if task_row.title != task.title or task_row.status != task.status:
                raise self._verification_error(tool_name, "Task state does not match output.")
            return task.task_id
        raise self._verification_error(tool_name, "No deterministic result verifier is registered.")

    @staticmethod
    def _verify_workspace_output(output: BaseModel, workspace_id: str) -> None:
        if isinstance(
            output,
            (WorkspaceListOutput, WorkspaceReadOutput, WorkspaceSearchOutput),
        ):
            observed = output.workspace_id
        else:
            raise ApiError(
                code="TOOL_RESULT_VERIFICATION_FAILED",
                message="Workspace tool returned an unexpected output contract.",
                status_code=500,
            )
        if observed != workspace_id:
            raise ApiError(
                code="TOOL_RESULT_VERIFICATION_FAILED",
                message="Workspace tool output escaped the bound workspace.",
                status_code=500,
            )

    @staticmethod
    def _verification_error(tool_name: str, message: str) -> ApiError:
        return ApiError(
            code="TOOL_RESULT_VERIFICATION_FAILED",
            message=message,
            status_code=500,
            details={"tool_name": tool_name},
        )
