from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath

from nexus_core.errors import ApiError
from nexus_core.paths import AppPaths

_WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}


@dataclass(frozen=True, slots=True)
class ResolvedWorkspacePath:
    absolute_path: Path
    relative_path: str


class WorkspaceSandbox:
    """Resolve artifact paths beneath a workspace root and fail closed on escape attempts."""

    def __init__(self, app_paths: AppPaths) -> None:
        self.app_paths = app_paths

    def workspace_root(self, workspace_id: str) -> Path:
        if not workspace_id or any(char in workspace_id for char in ("/", "\\", ":", "\x00")):
            raise self._path_error("Workspace identifier cannot be used as a filesystem segment.")
        root = self.app_paths.artifacts_dir / "workspaces" / workspace_id
        root.mkdir(parents=True, exist_ok=True)
        return root.resolve()

    def resolve(
        self,
        workspace_id: str,
        relative_path: str,
        *,
        create_parent: bool = False,
    ) -> ResolvedWorkspacePath:
        raw = relative_path.strip()
        if not raw or "\x00" in raw:
            raise self._path_error("Artifact path must be a non-empty relative path.")

        windows = PureWindowsPath(raw)
        posix = PurePosixPath(raw.replace("\\", "/"))
        if windows.is_absolute() or windows.drive or posix.is_absolute():
            raise self._path_error("Absolute, drive-qualified, and UNC paths are not allowed.")

        parts = [part for part in posix.parts if part not in {"", "."}]
        if not parts or any(part == ".." for part in parts):
            raise self._path_error("Parent traversal is not allowed.")
        if any(":" in part for part in parts):
            raise self._path_error(
                "Windows alternate data streams and drive syntax are not allowed."
            )
        if any(part.endswith((" ", ".")) for part in parts):
            raise self._path_error("Windows-trimmed path segments are not allowed.")
        if any(part.split(".", 1)[0].upper() in _WINDOWS_RESERVED_NAMES for part in parts):
            raise self._path_error("Windows reserved device names are not allowed.")

        normalized = PurePosixPath(*parts).as_posix()
        root = self.workspace_root(workspace_id)
        candidate = root.joinpath(*parts).resolve(strict=False)
        try:
            candidate.relative_to(root)
        except ValueError as error:
            raise self._path_error(
                "Resolved artifact path escapes the workspace sandbox."
            ) from error

        self._reject_symlink_escape(root, candidate)
        if create_parent:
            candidate.parent.mkdir(parents=True, exist_ok=True)
            # Re-resolve after mkdir because a concurrent symlink/junction replacement must not
            # silently turn a previously safe lexical path into an escape.
            candidate = candidate.resolve(strict=False)
            try:
                candidate.relative_to(root)
            except ValueError as error:
                raise self._path_error(
                    "Resolved artifact path escapes the workspace sandbox."
                ) from error
            self._reject_symlink_escape(root, candidate)

        return ResolvedWorkspacePath(absolute_path=candidate, relative_path=normalized)

    @staticmethod
    def _reject_symlink_escape(root: Path, candidate: Path) -> None:
        current = root
        for part in candidate.relative_to(root).parts[:-1]:
            current = current / part
            if current.exists() and current.is_symlink():
                resolved = current.resolve()
                try:
                    resolved.relative_to(root)
                except ValueError as error:
                    raise WorkspaceSandbox._path_error(
                        "Symlink traversal outside the workspace sandbox is not allowed."
                    ) from error

    @staticmethod
    def _path_error(message: str) -> ApiError:
        return ApiError(
            code="WORKSPACE_PATH_DENIED",
            message=message,
            status_code=403,
        )
