"""Own a minimally configured Chrome; agent-browser only attaches to it."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import socket
from pathlib import Path
from urllib.parse import urlsplit

from websockets.asyncio.client import connect


class ChromeError(Exception):
    pass


def browser_environment(config):
    env = os.environ.copy()
    env.pop("BROWSERKIT_PUBLISH_KEY", None)
    mode = config.get("display_mode", "desktop")
    if mode not in {"desktop", "virtual"}:
        raise ChromeError("display_mode must be desktop or virtual")
    if mode == "virtual" and config.get("headed", True):
        env["DISPLAY"] = config.get("display") or ":99"
        authority = config.get("xauthority")
        if authority:
            env["XAUTHORITY"] = os.path.expanduser(authority)
        env.pop("WAYLAND_DISPLAY", None)
        env["XDG_SESSION_TYPE"] = "x11"
    return env


def reserve_port_number():
    # Chrome must receive a nonzero number. Release the reservation before
    # launch; only accept the endpoint printed by our own child, never probe
    # an arbitrary service that may have won the small bind race.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def chrome_arguments(config, directory, port):
    configured = os.path.expanduser(config.get("chrome_path") or "")
    executable = (
        shutil.which(configured)
        if configured
        else next(
            (
                p
                for name in (
                    "google-chrome",
                    "google-chrome-stable",
                    "chromium",
                    "chromium-browser",
                )
                if (p := shutil.which(name))
            ),
            None,
        )
    )
    if not executable:
        raise ChromeError(
            "System Chrome was not found. Set chrome_path to /usr/bin/google-chrome "
            "or your installed executable. Minimal mode does not select a downloaded browser."
        )
    if not 1 <= port <= 65535:
        raise ChromeError("Minimal Chrome requires a nonzero debugging port")
    argv = [
        executable,
        "--user-data-dir=" + str(directory / "profile"),
        "--remote-debugging-address=127.0.0.1",
        f"--remote-debugging-port={port}",
        "--no-first-run",
        "--no-default-browser-check",
        # Preserve the suite's existing local-file capabilities.
        "--allow-file-access-from-files",
        "--allow-file-access",
    ]
    if not config.get("headed", True):
        argv.append("--headless=new")
    elif config.get("display_mode", "desktop") == "virtual":
        argv.append("--ozone-platform=x11")
    return argv + ["about:blank"]


async def cdp_request(endpoint, method, params=None):
    """One lifecycle request. No page evaluation, polling, or action replay."""
    async with asyncio.timeout(5):
        async with connect(endpoint, proxy=None, open_timeout=3, close_timeout=1) as ws:
            await ws.send(
                json.dumps({"id": 1, "method": method, "params": params or {}})
            )
            async for message in ws:
                response = json.loads(message)
                if response.get("id") == 1:
                    if "error" in response:
                        raise ChromeError(f"{method}: {response['error']}")
                    return response.get("result", {})
            raise ChromeError(f"Chrome disconnected before acknowledging {method}")


class ManagedChrome:
    def __init__(self, directory: Path, config: dict):
        self.directory, self.config = directory, config
        self.process = None
        self.endpoint = ""
        self.arguments = []
        self.stderr_tail = ""
        self.reader = None
        self.launch_error = ""

    @property
    def running(self):
        return self.process is not None and self.process.returncode is None

    def diagnostic(self):
        return {
            "launch_mode": "minimal",
            "display_mode": self.config.get("display_mode", "desktop"),
            "pid": self.process.pid if self.process else None,
            "running": self.running,
            "arguments": self.arguments,
            "profile": str(self.directory / "profile"),
            "launch_error": self.launch_error,
            "stderr_tail": self.stderr_tail[-6000:],
        }

    def save_diagnostic(self):
        path = self.directory / "chrome-launch.json"
        # Contains paths and Chrome's diagnostics, not profile/cookie contents.
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(self.diagnostic(), stream, ensure_ascii=False, indent=2)

    async def _read_stderr(self, ready, port):
        try:
            while chunk := await self.process.stderr.read(4096):
                self.stderr_tail = (self.stderr_tail + chunk.decode(errors="replace"))[
                    -16000:
                ]
                if not ready.done():
                    match = re.search(
                        r"DevTools listening on (ws://[^\s]+)\r?\n", self.stderr_tail
                    )
                    if match:
                        endpoint = match[1]
                        parts = urlsplit(endpoint)
                        if (
                            parts.hostname == "127.0.0.1"
                            and parts.port == port
                            and parts.path.startswith("/devtools/browser/")
                            and not parts.username
                            and not parts.password
                        ):
                            ready.set_result(endpoint)
                        else:
                            ready.set_exception(
                                ChromeError(
                                    "Chrome reported an unexpected debugging endpoint"
                                )
                            )
        finally:
            if not ready.done():
                ready.set_exception(
                    ChromeError(
                        "Chrome exited before its debugging endpoint became ready. "
                        "Check chrome-launch.json. If this profile is already open, close that "
                        "BrowserKit window first; do not remove Chrome's profile locks.\n"
                        + self.stderr_tail[-2000:]
                    )
                )

    async def start(self):
        try:
            env = browser_environment(self.config)
            if self.config.get("headed", True) and not (
                env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")
            ):
                raise ChromeError(
                    "No desktop display in AstrBot's environment. Use display_mode=virtual, or start AstrBot in your desktop session."
                )
            port = reserve_port_number()
            self.arguments = chrome_arguments(self.config, self.directory, port)
            (self.directory / "profile").mkdir(mode=0o700, exist_ok=True)
            self.process = await asyncio.create_subprocess_exec(
                *self.arguments,
                env=env,
                cwd=self.directory,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
            ready = asyncio.get_running_loop().create_future()
            self.reader = asyncio.create_task(self._read_stderr(ready, port))
            try:
                self.endpoint = await asyncio.wait_for(ready, timeout=15)
            except asyncio.TimeoutError as exc:
                raise ChromeError(
                    "Chrome did not publish its debugging endpoint within 15s; see chrome-launch.json."
                ) from exc
            if not self.running:
                raise ChromeError("Chrome exited during startup")
            # The pinned backend omits this setup in its CDP attachment branch.
            await cdp_request(
                self.endpoint,
                "Browser.setDownloadBehavior",
                {
                    "behavior": "allow",
                    "downloadPath": str(self.directory / "downloads"),
                    "eventsEnabled": True,
                },
            )
            self.save_diagnostic()
        except BaseException as exc:
            self.launch_error = str(exc) or type(exc).__name__
            try:
                await self.close()
            finally:
                self.save_diagnostic()
            if isinstance(exc, asyncio.CancelledError):
                raise
            if not isinstance(exc, Exception):
                raise
            raise ChromeError(self.launch_error) from exc

    async def close(self, graceful_timeout=5, terminate_timeout=3):
        method = "already_exited"
        diagnostic = ""
        if self.running and self.endpoint:
            try:
                await cdp_request(self.endpoint, "Browser.close")
            except Exception as exc:
                # A normal browser shutdown can close the socket before its ack.
                diagnostic = str(exc)
            try:
                await asyncio.wait_for(self.process.wait(), graceful_timeout)
                method = "Browser.close"
            except asyncio.TimeoutError:
                pass
        if self.running:
            method = "terminate"
            try:
                self.process.terminate()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(self.process.wait(), terminate_timeout)
            except asyncio.TimeoutError:
                method = "kill"
                try:
                    self.process.kill()
                except ProcessLookupError:
                    pass
                await asyncio.wait_for(self.process.wait(), 3)
        if self.reader:
            self.reader.cancel()
            await asyncio.gather(self.reader, return_exceptions=True)
            self.reader = None
        result = {"closed": not self.running, "method": method}
        if method == "already_exited" and self.process and self.process.returncode != 0:
            result["warning"] = (
                f"Chrome had already exited with code {self.process.returncode}; "
                "graceful shutdown was not confirmed."
            )
        if method in {"terminate", "kill"}:
            result["warning"] = (
                "Chrome needed process termination; profile flushing was not confirmed."
            )
            if diagnostic:
                result["detail"] = diagnostic
        self.save_diagnostic()
        return result
