"""Real DeepSeek Harness runtime bridge."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from frontcraft.harness.models import (
    HarnessEvent,
    HarnessStatus,
    HarnessUnavailableError,
    RpcError,
)
from frontcraft.harness.stdio import StdioJsonRpcSession


@dataclass(frozen=True, slots=True)
class DshConfig:
    """Launch and JSON-RPC options for a local dsh runtime."""

    runtime_bin: str | Path | None = None
    launch_args: tuple[str, ...] | None = None
    cwd: str | Path | None = None
    session_root: str | Path | None = None
    env: dict[str, str] | None = None
    request_timeout_seconds: float = 30.0
    shutdown_timeout_seconds: float = 3.0
    initialize_method: str = "initialize"
    health_method: str = "health"
    provider: str = "deepseek-official"
    model: str = "deepseek-v4-flash"
    max_tokens: int | None = None


class DshHarness:
    """Starts, health-checks, and drives a stdio JSON-RPC dsh runtime."""

    def __init__(self, config: DshConfig | None = None, **kwargs: Any) -> None:
        if config is not None and kwargs:
            raise TypeError("pass either DshConfig or keyword options, not both")
        self.config = config or DshConfig(**kwargs)
        self._session: StdioJsonRpcSession | None = None
        self._status = HarnessStatus(running=False, message="stopped")

    @classmethod
    def is_available(
        cls,
        config: DshConfig | None = None,
        **kwargs: Any,
    ) -> bool:
        if config is not None and kwargs:
            raise TypeError("pass either DshConfig or keyword options, not both")
        resolved = config or DshConfig(**kwargs)
        if resolved.launch_args:
            return True
        if resolved.runtime_bin is not None:
            path = Path(resolved.runtime_bin)
            if path.is_absolute():
                return path.exists()
            return shutil.which(str(resolved.runtime_bin)) is not None
        try:
            from deepseek_harness_runtime import resolve_bundled_launch_args

            return bool(resolve_bundled_launch_args())
        except Exception:
            return shutil.which("dsh") is not None

    def start(self) -> HarnessStatus:
        if self._status.running:
            return self._status

        argv = self._resolve_launch_args()
        env = os.environ.copy()
        if self.config.env:
            env.update(self.config.env)
        cwd = None if self.config.cwd is None else str(Path(self.config.cwd).resolve())
        if cwd is not None:
            env["DSH_CWD"] = cwd
        if self.config.session_root is not None:
            env["DSH_SESSION_ROOT"] = str(
                Path(self.config.session_root).resolve()
            )

        session = StdioJsonRpcSession(
            argv,
            cwd=self.config.cwd,
            env=env,
            request_timeout_seconds=self.config.request_timeout_seconds,
            shutdown_timeout_seconds=self.config.shutdown_timeout_seconds,
        )
        try:
            session.start()
            params: dict[str, Any] = {
                "cwd": cwd or str(Path.cwd().resolve()),
                "provider": self.config.provider,
                "model": self.config.model,
            }
            if self.config.max_tokens is not None:
                params["maxTokens"] = self.config.max_tokens
            result = session.request(
                self.config.initialize_method,
                params,
                timeout_seconds=self.config.request_timeout_seconds,
            )
        except BaseException:
            session.close()
            raise

        self._session = session
        self._status = HarnessStatus(
            running=True,
            healthy=True,
            pid=session.pid,
            version=self._extract_version(result),
            message="dsh runtime started",
        )
        return self._status

    def stop(self) -> None:
        if self._session is not None:
            self._session.close()
        self._session = None
        self._status = HarnessStatus(running=False, message="stopped")

    def health(self) -> HarnessStatus:
        session = self._session
        if (
            not self._status.running
            or session is None
            or not session.running
        ):
            self._status = HarnessStatus(
                running=False,
                healthy=False,
                version=self._status.version,
                message="dsh runtime is not running",
            )
            return self._status

        try:
            result = session.request(
                self.config.health_method,
                timeout_seconds=self.config.request_timeout_seconds,
            )
            status = result.get("status") if isinstance(result, dict) else None
            if status in ("degraded", "error", "stopped"):
                healthy = False
                message = f"runtime reports status: {status}"
            else:
                healthy = True
                message = "ok"
        except RpcError as exc:
            if exc.code == -32601:
                healthy = True
                message = "process alive; runtime does not expose health method"
            else:
                healthy = False
                message = f"health check failed: {exc}"
        except Exception as exc:
            healthy = False
            message = f"health check failed: {exc}"

        self._status = HarnessStatus(
            running=True,
            healthy=healthy,
            pid=session.pid,
            version=self._status.version,
            message=message,
        )
        return self._status

    def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        self._require_session()
        result = self._session.request(
            method,
            params,
            timeout_seconds=timeout_seconds,
        )
        if not isinstance(result, dict):
            raise TypeError(f"{method} response must be a JSON object")
        return result

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        self._require_session()
        self._session.notify(method, params)

    def subscribe(self, callback: Callable[[HarnessEvent], None]) -> Any:
        self._require_session()
        return self._session.subscribe(callback)

    def __enter__(self) -> "DshHarness":
        self.start()
        return self

    def __exit__(self, _exc_type, _exc, _tb) -> None:
        self.stop()

    def _require_session(self) -> None:
        if self._session is None or not self._session.running:
            raise HarnessUnavailableError("dsh runtime has not been started")

    def _resolve_launch_args(self) -> tuple[str, ...]:
        if self.config.launch_args is not None:
            return tuple(str(item) for item in self.config.launch_args)
        if self.config.runtime_bin is not None:
            return (str(self.config.runtime_bin),)
        try:
            from deepseek_harness_runtime import resolve_bundled_launch_args

            return tuple(str(item) for item in resolve_bundled_launch_args())
        except ImportError:
            pass
        command = shutil.which("dsh")
        if command is None:
            raise HarnessUnavailableError(
                "dsh runtime not found; install deepseek-harness-sdk "
                "or pass DshConfig.runtime_bin / launch_args"
            )
        return (command,)

    @staticmethod
    def _extract_version(result: Any) -> str | None:
        if not isinstance(result, dict):
            return None
        server_info = result.get("serverInfo")
        if not isinstance(server_info, dict):
            return None
        version = server_info.get("version")
        return str(version) if version is not None else None


__all__ = ["DshConfig", "DshHarness"]
