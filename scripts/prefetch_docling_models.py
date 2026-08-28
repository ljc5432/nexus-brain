from __future__ import annotations

import argparse
import os
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages" / "core" / "src"))

from nexus_core.config import Settings  # noqa: E402

_PHASE3_MODELS: Final[tuple[str, ...]] = (
    "layout",
    "tableformer",
    "code_formula",
    "rapidocr",
)
_PROXY_KEYS: Final[tuple[str, ...]] = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "no_proxy",
)


@dataclass(frozen=True, slots=True)
class ExplicitProxy:
    """Mixed local proxy endpoint used by Nexus-Brain model bootstrap.

    The user's proxy port must support both SOCKS5 and HTTP CONNECT on the same
    host/port. Hugging Face uses SOCKS5 because that path is compatible with
    huggingface_hub/httpx on the target Windows setup. RapidOCR/ModelScope uses
    the HTTP proxy path because RapidOCR downloads through requests.
    """

    host: str
    port: int

    @property
    def huggingface_url(self) -> str:
        return f"socks5://{self.host}:{self.port}"

    @property
    def requests_url(self) -> str:
        return f"http://{self.host}:{self.port}"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Prefetch the local Docling models used by Nexus-Brain advanced PDF parsing. "
            "Downloads are performed one model family at a time so completed artifacts "
            "remain reusable after a transient network failure."
        )
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help=(
            "Nexus-Brain data root. For the Tauri dev app on Windows use "
            r"%APPDATA%\com.nexusbrain.desktop."
        ),
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force Docling to redownload model artifacts.",
    )
    parser.add_argument(
        "--network-mode",
        choices=("auto", "direct", "system"),
        default="auto",
        help=(
            "Network policy used only when --proxy is not provided. 'direct' bypasses "
            "proxy environment variables, 'system' preserves them, and 'auto' tries "
            "direct first and then system."
        ),
    )
    parser.add_argument(
        "--proxy",
        default=None,
        help=(
            "Explicit mixed proxy endpoint, for example 127.0.0.1:7897. "
            "Hugging Face is routed through SOCKS5 while RapidOCR/ModelScope is routed "
            "through HTTP CONNECT on the same host/port. This takes precedence over "
            "--network-mode."
        ),
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=3,
        help="Attempts per model family and network mode (default: 3).",
    )
    return parser.parse_args()


def _parse_explicit_proxy(value: str) -> ExplicitProxy:
    raw = value.strip()
    if not raw:
        raise ValueError("proxy must not be empty")

    parsed = urlparse(raw if "://" in raw else f"proxy://{raw}")
    host = parsed.hostname
    port = parsed.port
    if host is None or port is None:
        raise ValueError("proxy must be in host:port form, e.g. 127.0.0.1:7897")
    if not 1 <= port <= 65535:
        raise ValueError("proxy port must be between 1 and 65535")
    return ExplicitProxy(host=host, port=port)


def _network_modes(requested: str, proxy: ExplicitProxy | None) -> tuple[str, ...]:
    if proxy is not None:
        return ("proxy",)
    if requested == "auto":
        return ("direct", "system")
    return (requested,)


@contextmanager
def _temporary_environment(updates: dict[str, str | None]) -> Iterator[None]:
    previous = {key: os.environ.get(key) for key in updates}
    try:
        for key, value in updates.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _environment_updates(
    mode: str, *, model: str, proxy: ExplicitProxy | None
) -> dict[str, str | None]:
    updates: dict[str, str | None] = {
        "HF_HUB_DOWNLOAD_TIMEOUT": "120",
        "HF_HUB_ETAG_TIMEOUT": "30",
    }

    if mode == "direct":
        updates.update({key: None for key in _PROXY_KEYS})
        updates["NO_PROXY"] = "*"
        updates["no_proxy"] = "*"
        return updates

    if mode == "proxy":
        assert proxy is not None
        updates.update({key: None for key in _PROXY_KEYS})
        updates["NO_PROXY"] = "127.0.0.1,localhost"
        updates["no_proxy"] = "127.0.0.1,localhost"
        if model == "rapidocr":
            # RapidOCR downloads via requests. The tested local mixed proxy accepts
            # HTTP CONNECT on the same port used for SOCKS5.
            updates["HTTP_PROXY"] = proxy.requests_url
            updates["HTTPS_PROXY"] = proxy.requests_url
            updates["http_proxy"] = proxy.requests_url
            updates["https_proxy"] = proxy.requests_url
        return updates

    # system mode intentionally keeps inherited proxy variables untouched.
    return updates


def _configure_huggingface_client(proxy: ExplicitProxy | None) -> None:
    if proxy is None:
        return

    import httpx
    from huggingface_hub import close_session, set_client_factory

    proxy_url = proxy.huggingface_url

    def client_factory() -> httpx.Client:
        return httpx.Client(
            proxy=proxy_url,
            timeout=httpx.Timeout(120.0, connect=30.0),
            trust_env=False,
            follow_redirects=True,
        )

    close_session()
    set_client_factory(client_factory)


def _download_model(target: Path, model: str, *, force: bool, proxy: ExplicitProxy | None) -> None:
    from docling.utils.model_downloader import download_models

    if model != "rapidocr":
        _configure_huggingface_client(proxy)

    common = {
        "output_dir": target,
        "force": force,
        "progress": True,
        "with_layout": False,
        "with_tableformer": False,
        "with_code_formula": False,
        "with_picture_classifier": False,
        "with_rapidocr": False,
    }

    if model == "layout":
        common["with_layout"] = True
    elif model == "tableformer":
        common["with_tableformer"] = True
    elif model == "code_formula":
        common["with_code_formula"] = True
    elif model == "rapidocr":
        common["with_rapidocr"] = True
        common["rapidocr_models"] = ["torch:ch"]
    else:  # pragma: no cover - guarded by _PHASE3_MODELS
        raise ValueError(f"Unsupported Docling model family: {model}")

    download_models(**common)


def _run_model_download(
    target: Path,
    model: str,
    *,
    force: bool,
    network_mode: str,
    retries: int,
    proxy: ExplicitProxy | None,
) -> None:
    last_error: Exception | None = None

    for mode in _network_modes(network_mode, proxy):
        for attempt in range(1, retries + 1):
            print(
                f"\n[{model}] network={mode} attempt={attempt}/{retries}\n"
                "Existing completed files are kept; Hugging Face downloads resume when possible."
            )
            try:
                updates = _environment_updates(mode, model=model, proxy=proxy)
                with _temporary_environment(updates):
                    _download_model(
                        target,
                        model,
                        force=force,
                        proxy=proxy if mode == "proxy" else None,
                    )
                print(f"[{model}] complete.")
                return
            except Exception as error:
                last_error = error
                if attempt < retries:
                    delay = min(2**attempt, 8)
                    print(
                        f"[{model}] download failed ({type(error).__name__}); "
                        f"retrying in {delay}s..."
                    )
                    time.sleep(delay)

        if network_mode == "auto" and mode == "direct":
            print(
                f"[{model}] direct mode did not complete. "
                "Trying the inherited system/proxy environment next."
            )

    assert last_error is not None
    raise last_error


def main() -> int:
    args = parse_args()
    if args.retries < 1:
        raise SystemExit("--retries must be at least 1.")

    explicit_proxy: ExplicitProxy | None = None
    if args.proxy is not None:
        try:
            explicit_proxy = _parse_explicit_proxy(args.proxy)
        except ValueError as error:
            raise SystemExit(f"Invalid --proxy: {error}") from error

    paths = Settings(data_dir=args.data_dir).app_paths()
    paths.ensure()
    target = paths.models_dir / "docling"
    target.mkdir(parents=True, exist_ok=True)

    print(f"Docling model directory: {target}")
    if explicit_proxy is not None:
        print("Network mode: explicit proxy")
        print(f"Hugging Face route: {explicit_proxy.huggingface_url}")
        print(f"RapidOCR route:      {explicit_proxy.requests_url}")
    else:
        print(f"Network mode: {args.network_mode}")
    print(
        "Phase 3 model families: " + ", ".join(_PHASE3_MODELS) + ".\n"
        "The downloader runs each family independently so a later failure does not "
        "invalidate models that already completed."
    )

    completed: list[str] = []
    try:
        for model in _PHASE3_MODELS:
            _run_model_download(
                target,
                model,
                force=args.force,
                network_mode=args.network_mode,
                retries=args.retries,
                proxy=explicit_proxy,
            )
            completed.append(model)
    except Exception as error:
        pending = [model for model in _PHASE3_MODELS if model not in completed]
        print("\nDocling model prefetch stopped before completion.", file=sys.stderr)
        print(f"Completed: {completed or ['none']}", file=sys.stderr)
        print(f"Pending/current: {pending}", file=sys.stderr)
        print(f"Failure: {type(error).__name__}: {error}", file=sys.stderr)
        print(
            "Do not delete the model directory. Re-run this command without --force; "
            "completed artifacts are reused and resumable Hub downloads continue from "
            "their local state.",
            file=sys.stderr,
        )
        return 1

    print("\nDocling model prefetch completed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
