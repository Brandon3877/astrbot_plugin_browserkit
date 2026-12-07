"""Typed, serialized adapter for agent-browser 0.39.1. No model SDK required."""

from __future__ import annotations

import asyncio
import base64
import shlex
from contextlib import suppress
import hashlib
import json
import os
import re
import shutil
import struct
import time
import logging
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .snapshot_refs import scope_snapshot_references, snapshot_references
from .regions import scan_script, check_script
from .foreground import FOREGROUND_JS, foreground_identity
from .annotations import install_script, collect_script
from .chrome import ChromeError, ManagedChrome, browser_environment

VERSION = "0.39.1"
PAGE_INFO = """JSON.stringify({url:location.href,title:document.title,
width:innerWidth,height:innerHeight,x:scrollX,y:scrollY,document:performance.timeOrigin,
canvas:document.querySelectorAll('canvas').length,
layout:Array.from(document.querySelectorAll('button,a,input,select,textarea,canvas,[role="button"],[role="link"]')).filter(e=>e.getBoundingClientRect().width>0).slice(0,100).map(e=>{let r=e.getBoundingClientRect();return [Math.round(r.x),Math.round(r.y),Math.round(r.width),Math.round(r.height),(e.getAttribute('aria-label')||e.textContent||'').slice(0,80)]}),
text:(document.body?.innerText||'').slice(0,4000),foreground:__FOREGROUND__})""".replace(
    "__FOREGROUND__", FOREGROUND_JS
)


class BrowserError(Exception):
    def __init__(self, message, *, uncertain=False):
        super().__init__(message)
        self.uncertain = uncertain


@dataclass
class Session:
    key: str
    directory: Path
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    view: str = ""
    refs: set[str] = field(default_factory=set)
    page: dict = field(default_factory=dict)
    tabs: list = field(default_factory=list)
    image_size: tuple[int, int] | None = None
    crop: tuple[int, int, int, int] | None = None
    ready: bool = False
    last_activity: float = field(default_factory=time.monotonic)
    pending_requests: int = 0
    active_runs: int = 0
    control_generation: int = 0
    controller_order: int = 0
    chat_origin: str | None = None
    keep_open: bool = False
    last_close_reason: str = ""
    idle_cleanup_error: str = ""
    process: asyncio.subprocess.Process | None = None
    chrome: ManagedChrome | None = None
    backend_started: bool = False
    startup_error: str = ""
    last_snapshot: str = ""
    broadcast_boxes: tuple | None = None
    broadcast_point: tuple | None = None
    pointer_down: bool = False
    pointer_cleanup_error: str = ""
    shutdown_pending: bool = False
    regions: dict = field(default_factory=dict)
    marker_registry: str = field(
        default_factory=lambda: "__bk_markers_" + uuid.uuid4().hex
    )
    region_registry: str = field(
        default_factory=lambda: "__bk_regions_" + uuid.uuid4().hex
    )


class BrowserBackend:
    def __init__(self, directory: Path, config: dict):
        self.root = directory.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        # Namespace the daemon, not the profile directory: existing logins stay
        # at their original paths when upgrading from 0.1.3.
        self.namespace = (
            "abk-" + hashlib.sha256(str(self.root).encode()).hexdigest()[:12]
        )
        self.config = config
        self.sessions: dict[str, Session] = {}
        self.binary = os.path.expanduser(
            config.get("backend_path") or "~/.local/bin/agent-browser"
        )
        self.closed = False
        self.idle_task = None
        self.launch_mode = config.get("launch_mode", "minimal")
        if self.launch_mode not in {"minimal", "standard"}:
            raise ValueError("launch_mode must be minimal or standard")

    def session(self, owner: str) -> Session:
        key = hashlib.sha256(owner.encode()).hexdigest()[:24]
        if key not in self.sessions:
            directory = self.root / "sessions" / key
            directory.mkdir(parents=True, exist_ok=True)
            (directory / "downloads").mkdir(exist_ok=True)
            (directory / "shots").mkdir(exist_ok=True)
            (directory / "backend.json").write_text("{}", encoding="utf-8")
            self.sessions[key] = Session(key, directory)
        return self.sessions[key]

    async def command(self, s: Session, *args: str, mutation=False):
        if args == ("close",):
            return await self.close_session(s)
        return await self._command(s, *args, mutation=mutation)

    async def _command(self, s: Session, *args: str, mutation=False):
        if args == ("close",):
            return await self.close_daemon(s)
        if self.closed:
            raise BrowserError(
                "Plugin is stopping. Reload it before using the browser."
            )
        if s.shutdown_pending:
            await self.wait_for_shutdown(s)
        binary = shutil.which(self.binary) or (
            self.binary if Path(self.binary).is_file() else None
        )
        if not binary:
            raise BrowserError(
                f"agent-browser missing: {self.binary}. Run setup/install_runtime.py."
            )
        try:
            env = browser_environment(self.config)
            if self.launch_mode == "minimal" and args != ("close",):
                if s.startup_error:
                    raise ChromeError(
                        s.startup_error
                        + " Use /browserkit close before trying a new launch."
                    )
                if s.chrome is None:
                    if any(path.exists() for path in self.daemon_markers(s)):
                        raise ChromeError(
                            "A previous BrowserKit daemon still holds this session. Use /browserkit close before launching the new mode."
                        )
                    s.chrome = ManagedChrome(s.directory, self.config)
                    try:
                        await s.chrome.start()
                        try:
                            self.reset_tab_binding_for_new_browser(s)
                        except BrowserError as exc:
                            try:
                                await s.chrome.close()
                            except Exception as cleanup_error:
                                raise BrowserError(
                                    f"{exc}; new Chrome cleanup failed: {cleanup_error}"
                                ) from exc
                            raise
                    except (Exception, asyncio.CancelledError) as exc:
                        s.startup_error = str(exc) or "Chrome startup was canceled"
                        raise
                elif not s.chrome.running:
                    raise ChromeError(
                        "Owned Chrome has exited. Use /browserkit close to reset this session, then reopen the page."
                    )
        except ChromeError as exc:
            raise BrowserError(str(exc)) from exc
        env["AGENT_BROWSER_DOWNLOAD_PATH"] = str(s.directory / "downloads")
        env["AGENT_BROWSER_DEFAULT_TIMEOUT"] = str(
            int(self.config.get("action_timeout", 20)) * 1000
        )
        argv = [
            binary,
            "--json",
            "--config",
            str(s.directory / "backend.json"),
            "--namespace",
            self.namespace,
            "--session",
            s.key,
            "--pin-tab",
            "--no-auto-dialog",
        ]
        if self.launch_mode == "minimal":
            if s.chrome and args != ("close",):
                argv += ["--cdp", s.chrome.endpoint]
        else:
            argv += [
                "--profile",
                str(s.directory / "profile"),
                "--headed",
                str(bool(self.config.get("headed", True))).lower(),
                "--allow-file-access",
            ]
            if self.config.get("chrome_path"):
                argv += [
                    "--executable-path",
                    os.path.expanduser(self.config["chrome_path"]),
                ]
            if self.config.get(
                "display_mode", "desktop"
            ) == "virtual" and self.config.get("headed", True):
                argv += ["--args", "--ozone-platform=x11"]
        argv += [str(a) for a in args]
        proc = await asyncio.create_subprocess_exec(
            *argv,
            env=env,
            cwd=s.directory,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        s.process = proc
        s.backend_started = True
        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=int(self.config.get("command_timeout", 45))
            )
        except (asyncio.TimeoutError, asyncio.CancelledError) as exc:
            if proc.returncode is None:
                proc.kill()
            await proc.communicate()
            s.view = ""
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise BrowserError(
                "Backend timed out. The browser may still finish this command; observe before retrying.",
                uncertain=mutation,
            ) from exc
        finally:
            s.process = None
        raw = stdout.decode(errors="replace").strip()
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            # Some startup builds write a diagnostic before their final JSON.
            payload = None
            for line in reversed(raw.splitlines()):
                try:
                    item = json.loads(line)
                    if isinstance(item, dict) or (
                        args and args[0] == "batch" and isinstance(item, list)
                    ):
                        payload = item
                        break
                except json.JSONDecodeError:
                    pass
            if payload is None:
                diagnostic = (raw or stderr.decode(errors="replace"))[:1800]
                raise BrowserError(
                    "Invalid backend response: " + diagnostic, uncertain=mutation
                )
        if args and args[0] == "batch" and isinstance(payload, list):
            # Pinned CLI batches return an array, even on a partial failure.
            # Our only batch is observation setup / screenshot / cleanup. The
            # caller validates every entry and never retries a user action.
            return {"results": payload, "batch_failed": bool(proc.returncode)}
        if not isinstance(payload, dict):
            raise BrowserError(
                "Backend response must be a JSON object", uncertain=mutation
            )
        if proc.returncode or not payload.get("success", False):
            error = payload.get("error", "Browser command failed")
            raise BrowserError(str(error)[:2000], uncertain=mutation)
        data = payload.get("data", {})
        return data

    async def close_daemon(self, s):
        """Send only `close` to the existing pinned daemon, without CLI launch setup.

        agent-browser 0.39.1's CLI sends `launch` before even `close` when a
        download path or other launch option is present. Its daemon's normal
        `close` action explicitly skips auto-launch. Use that same action over
        the session's Unix socket; don't start a daemon, reconnect CDP, or kill
        anything identified only by a PID file.
        """
        pid_path, socket_path = self.daemon_markers(s)
        if not socket_path.exists():
            if pid_path.exists():
                raise BrowserError(
                    f"Daemon PID marker remains but its control socket is missing: {socket_path}. "
                    "No browser was launched and no markers were deleted."
                )
            s.backend_started = False
            s.shutdown_pending = False
            return {
                "closed": True,
                "daemon_shutdown_complete": True,
                "already_stopped": True,
            }
        writer = None
        request_id = "bk-close-" + uuid.uuid4().hex
        try:
            async with asyncio.timeout(int(self.config.get("command_timeout", 45))):
                reader, writer = await asyncio.open_unix_connection(str(socket_path))
                writer.write(
                    (json.dumps({"id": request_id, "action": "close"}) + "\n").encode()
                )
                # Once queued, a lost response must not trigger another send.
                s.shutdown_pending = True
                await writer.drain()
                line = await reader.readline()
                if not line:
                    raise BrowserError(
                        "Daemon close response was lost (EOF); shutdown is uncertain and was not resent."
                    )
                response = json.loads(line)
                if not isinstance(response, dict) or response.get("id") != request_id:
                    raise BrowserError(
                        "Daemon close returned an invalid response identity; shutdown is uncertain."
                    )
                data = response.get("data", {})
                if (
                    not response.get("success")
                    or not isinstance(data, dict)
                    or data.get("closed") is not True
                ):
                    s.shutdown_pending = False
                    detail = response.get("error") or data
                    raise BrowserError(
                        "Daemon did not acknowledge shutdown: " + str(detail)[:2000]
                    )
        except (OSError, ValueError, asyncio.TimeoutError) as exc:
            raise BrowserError(
                "Daemon shutdown communication failed; no command was retried: "
                + (str(exc) or type(exc).__name__)
            ) from exc
        finally:
            if writer:
                writer.close()
                try:
                    await asyncio.wait_for(writer.wait_closed(), 1)
                except (OSError, asyncio.TimeoutError):
                    pass
        # The daemon acknowledges before its delayed exit. Retain the existing
        # marker barrier so an immediate reopen cannot reuse the old daemon.
        await self.wait_for_shutdown(s)
        return dict(data, daemon_shutdown_complete=True)

    def daemon_markers(self, s):
        """Match agent-browser 0.39.1 get_socket_dir and our --namespace."""
        if override := os.environ.get("AGENT_BROWSER_SOCKET_DIR"):
            base = Path(override)
        elif runtime := os.environ.get("XDG_RUNTIME_DIR"):
            base = Path(runtime) / "agent-browser"
        else:
            base = Path.home() / ".agent-browser"
        if not base.is_absolute():
            # The CLI runs with this session directory as its working directory.
            base = s.directory / base
        run = base / "namespaces" / self.namespace / "run"
        return run / f"{s.key}.pid", run / f"{s.key}.sock"

    def reset_tab_binding_for_new_browser(self, s):
        """Retire a previous Chrome lifetime's target, never a live tab pin.

        agent-browser 0.39.1 keeps <session>.target when its daemon closes.
        That is appropriate for reattaching to the SAME Chrome, but target IDs
        cannot be restored into our newly started Chrome process. Run this once
        after a successful owned launch and before the first CLI attachment.
        --pin-tab stays enabled; the backend creates/binds a fresh tab normally.
        """
        pid_path, socket_path = self.daemon_markers(s)
        if s.backend_started or pid_path.exists() or socket_path.exists():
            raise BrowserError(
                "Cannot reset a tab binding while its backend daemon may be active."
            )
        if s.chrome is None or not s.chrome.running:
            raise BrowserError(
                "A tab binding can only be reset after starting a new owned Chrome."
            )
        binding = pid_path.with_suffix(".target")
        try:
            binding.unlink(missing_ok=True)
        except OSError as exc:
            raise BrowserError(
                f"Cannot reset the previous Chrome tab binding at {binding}: {exc}"
            ) from exc

    async def wait_for_shutdown(self, s, timeout=10.0):
        """Wait for native daemon cleanup; never start or replay a command."""
        pid_path, socket_path = self.daemon_markers(s)
        deadline = asyncio.get_running_loop().time() + timeout
        while pid_path.exists() or socket_path.exists():
            if asyncio.get_running_loop().time() >= deadline:
                raise BrowserError(
                    "Browser close was requested, but daemon shutdown did not "
                    f"finish within {timeout:g}s. Pending markers: {pid_path}, {socket_path}"
                )
            await asyncio.sleep(0.05)
        s.shutdown_pending = False
        s.backend_started = False

    async def close_session(self, s):
        """Detach the backend, then close our Chrome even if detachment failed."""
        result = {"closed": True, "daemon_shutdown_complete": True}
        errors = []
        try:
            if s.shutdown_pending:
                await self.wait_for_shutdown(s)
            elif (
                s.backend_started
                or s.ready
                or any(p.exists() for p in self.daemon_markers(s))
            ):
                result = await self._command(s, "close")
        except Exception as exc:
            errors.append(str(exc))
        finally:
            if s.chrome:
                try:
                    result["chrome_shutdown"] = await s.chrome.close()
                    s.chrome = None
                except Exception as exc:
                    errors.append("Owned Chrome shutdown: " + str(exc))
            s.ready = False
            s.view = ""
            s.refs.clear()
            s.image_size = None
            s.last_snapshot = ""
            s.page.clear()
            s.tabs.clear()
            s.crop = None
            s.regions.clear()
            s.pointer_down = False
            s.pointer_cleanup_error = ""
        if errors:
            raise BrowserError("; ".join(errors))
        s.startup_error = ""
        return result

    def is_open(self, s):
        return bool(
            s.chrome
            or s.ready
            or s.backend_started
            or s.shutdown_pending
            or any(p.exists() for p in self.daemon_markers(s))
        )

    def status(self, s):
        return {
            "browser_open": self.is_open(s),
            "profile_retained": True,
            "idle_timeout_minutes": max(
                0, int(self.config.get("idle_timeout_minutes", 0))
            ),
            "keep_open": s.keep_open,
            "idle_seconds": round(max(0, time.monotonic() - s.last_activity)),
            "active_runs": s.active_runs,
            "busy": bool(s.pending_requests or s.lock.locked()),
            "last_close_reason": s.last_close_reason,
            "idle_cleanup_error": s.idle_cleanup_error,
        }

    async def close_result(self, s, reason):
        # No ensure(), observation, or automatic relaunch on this path.
        was_open = self.is_open(s)
        try:
            result = await self.close_session(s)
            s.last_close_reason = reason
            s.idle_cleanup_error = ""
            return {
                "closed": True,
                "already_closed": not was_open,
                "profile_retained": True,
                "reason": reason,
                "action_status": "completed",
                **result,
            }, None
        except Exception as exc:
            return {
                "error": str(exc),
                "closed": False,
                "profile_retained": True,
                "action_status": "uncertain",
                "recovery": "Check /browserkit status, then close again if needed. No browser was reopened.",
            }, None

    def start_idle_cleanup(self):
        if (
            self.idle_task is None
            and int(self.config.get("idle_timeout_minutes", 0)) > 0
        ):
            self.idle_task = asyncio.create_task(self._idle_loop())

    async def _idle_loop(self):
        try:
            while not self.closed:
                await asyncio.sleep(
                    30
                )  # Housekeeping cadence, never a page/action wait.
                for outcome in await self.cleanup_idle():
                    if "error" in outcome:
                        logging.getLogger(__name__).warning(
                            "BrowserKit idle cleanup: %s", outcome["error"]
                        )
        except asyncio.CancelledError:
            pass

    async def cleanup_idle(self, now=None):
        timeout = max(0, int(self.config.get("idle_timeout_minutes", 0))) * 60
        if not timeout or self.closed:
            return []
        now = time.monotonic() if now is None else now
        outcomes = []
        for s in tuple(self.sessions.values()):
            if (
                s.keep_open
                or s.active_runs
                or s.pending_requests
                or s.lock.locked()
                or not self.is_open(s)
                or now - s.last_activity < timeout
            ):
                continue
            async with s.lock:
                if (
                    s.keep_open
                    or s.active_runs
                    or s.pending_requests
                    or now - s.last_activity < timeout
                ):
                    continue
                # Native Chrome writes .crdownload while a transfer is pending.
                # Also honor the kit's temporary download suffix. Never touch files.
                try:
                    if any(
                        p.suffix in (".crdownload", ".tmp")
                        for p in (s.directory / "downloads").iterdir()
                    ):
                        continue
                except OSError as exc:
                    s.idle_cleanup_error = str(exc)
                    continue
                s.control_generation += 1
                result, _ = await self.close_result(s, "idle")
                s.last_activity = time.monotonic()  # Bound retries if shutdown fails.
                s.idle_cleanup_error = result.get("error", "")
                outcomes.append(result)
        return outcomes

    def diagnostic(self, s):
        env = browser_environment(self.config)
        return {
            **self.status(s),
            "launch_mode": self.launch_mode,
            "display_mode": self.config.get("display_mode", "desktop"),
            "effective_display": env.get("DISPLAY", ""),
            "effective_wayland_display": env.get("WAYLAND_DISPLAY", ""),
            "profile": str(s.directory / "profile"),
            "chrome": s.chrome.diagnostic() if s.chrome else None,
        }

    async def ensure(self, s):
        if not s.ready:
            await self.command(
                s,
                "set",
                "viewport",
                str(self.config.get("viewport_width", 1280)),
                str(self.config.get("viewport_height", 800)),
            )
            s.ready = True

    async def page_info(self, s):
        data = await self.command(s, "eval", PAGE_INFO)
        value = data.get("result", data) if isinstance(data, dict) else data
        if isinstance(value, str):
            value = json.loads(value)
        if not isinstance(value, dict) or "url" not in value:
            raise BrowserError("Could not read page identity.")
        return value

    async def tabs(self, s):
        data = await self.command(s, "tab", "list")
        return data.get("tabs", []) if isinstance(data, dict) else data

    @staticmethod
    def active_tab(tabs):
        return next(
            (
                t.get("targetId", t.get("id"))
                for t in tabs
                if t.get("active") or t.get("current")
            ),
            None,
        )

    async def region(self, s, target):
        match = re.fullmatch(r"(v[0-9a-f]{8}):(r\d+)", str(target))
        if not match:
            raise BrowserError("Use a region target from bk_observe(region='list').")
        await self.validate_view(s, match[1])
        entry = s.regions.get(match[2])
        if not entry:
            raise BrowserError("Unknown region; request bk_observe(region='list').")
        await self.check_region(s, entry)
        return entry

    async def check_region(self, s, entry):
        result = await self.command(s, "eval", check_script(s.region_registry, entry))
        if result.get("result") is not True:
            raise BrowserError(
                "STALE_REGION: region moved or disappeared; list regions again."
            )

    async def release_pointer(self, s):
        if s.pointer_down:
            try:
                await self.command(s, "mouse", "up", mutation=True)
            except Exception as exc:
                s.pointer_cleanup_error = str(exc)
                raise
            s.pointer_down = False
            s.pointer_cleanup_error = ""

    async def filtered_screenshot(self, s, path, ref_info, position="auto", crop=None):
        """One CLI invocation; immediate setup, capture, then observer cleanup."""
        encode = lambda script: "eval -b " + base64.b64encode(script.encode()).decode()
        commands = [
            encode(install_script(s.marker_registry, ref_info, position, crop)),
            shlex.join(["screenshot", str(path)]),
            encode(collect_script(s.marker_registry)),
        ]
        try:
            # 0.39.1 parses --annotate globally, once, before dispatching batch.
            # Inside a subcommand it becomes a positional CSS selector instead.
            data = await self.command(s, "batch", "--annotate", *commands)
        except BaseException:
            # If the CLI died before the third subcommand, retire its observer.
            with suppress(Exception):
                await self.command(s, "eval", collect_script(s.marker_registry))
            raise
        entries = data.get("results", [])

        def obj(value):
            return value if isinstance(value, dict) else {}

        def records(value):
            return isinstance(value, list) and all(
                isinstance(a, dict) and isinstance(a.get("ref"), str) for a in value
            )

        receipt, annotations, warning = None, [], "Annotation filter was not confirmed."
        if (
            isinstance(entries, list)
            and len(entries) == 3
            and all(isinstance(e, dict) for e in entries)
        ):
            install, shot, cleanup = entries
            annotations = obj(shot.get("result")).get("annotations", [])
            raw = obj(cleanup.get("result")).get("result")
            try:
                receipt = json.loads(raw) if isinstance(raw, str) else raw
            except (ValueError, TypeError):
                receipt = None
            failed = next(
                (
                    (stage, e)
                    for stage, e in zip(("setup", "screenshot", "cleanup"), entries)
                    if not e.get("success")
                ),
                None,
            )
            installed = (
                obj(obj(install.get("result")).get("result")).get("installed") is True
            )
            if failed:
                stage, entry = failed
                warning = (
                    "Annotation "
                    + stage
                    + " failed: "
                    + str(entry.get("error") or "No error details returned.")[:500]
                )
            elif not installed:
                warning = "Annotation setup did not confirm installation."
            elif not isinstance(receipt, dict):
                warning = "Annotation cleanup returned no valid filter receipt."
            elif receipt.get("error"):
                warning = "Annotation filter failed: " + str(receipt["error"])[:500]
            elif receipt.get("version") != 1:
                warning = "Annotation receipt has an unsupported version."
            elif not all(
                records(value)
                for value in (
                    annotations,
                    receipt.get("kept"),
                    receipt.get("suppressed"),
                )
            ):
                warning = "Annotation response contains malformed marker records."
            elif data.get("batch_failed"):
                warning = "Annotation batch exited with an error."
            ok = (
                all(e.get("success") for e in entries)
                and installed
                and isinstance(receipt, dict)
                and receipt.get("version") == 1
                and records(annotations)
                and records(receipt.get("kept"))
                and records(receipt.get("suppressed"))
                and not receipt.get("error")
                and not data.get("batch_failed")
            )
            if ok:
                actual = {a.get("ref") for a in annotations}
                kept = {a.get("ref") for a in receipt.get("kept", [])}
                suppressed = {a.get("ref") for a in receipt.get("suppressed", [])}
                if (
                    kept.isdisjoint(suppressed)
                    and kept | suppressed == actual
                    and (receipt.get("applied") or not actual)
                ):
                    return receipt, annotations, None
                warning = (
                    "Annotation receipt does not account for the screenshot markers."
                    if kept & suppressed or kept | suppressed != actual
                    else "Annotation overlay was not observed by the filter."
                )
        else:
            warning = (
                "Annotation batch did not return the expected three stage results."
            )
        # This is a fresh raw observation, not an interaction retry. Never
        # publish an unverified image containing the old unfiltered overlay.
        if not isinstance(receipt, dict):
            with suppress(Exception):
                await self.command(s, "eval", collect_script(s.marker_registry))
        await self.command(s, "screenshot", str(path))
        return None, [], warning

    async def observe(
        self,
        s,
        mode="auto",
        crop=None,
        region=None,
        labels=None,
        label_position=None,
        marker_details=False,
    ):
        await self.ensure(s)
        dialog = await self.command(s, "dialog", "status")
        if dialog.get("hasDialog"):
            s.view = ""
            s.image_size = None
            return {"dialog": dialog, "next_tool": "bk_dialog"}, None
        effective = (
            self.config.get("observation_mode", "auto") if mode == "auto" else mode
        )
        if effective not in ("auto", "dom", "vision", "hybrid"):
            raise BrowserError("mode must be auto, dom, vision, or hybrid")
        page = await self.page_info(s)
        foreground = page.get("foreground")
        labels = labels or self.config.get("screenshot_labels", "auto")
        if labels not in ("auto", "on", "off"):
            raise BrowserError("labels must be auto, on, or off")
        position = label_position or self.config.get(
            "screenshot_label_position", "auto"
        )
        if position not in ("auto", "above", "inside"):
            raise BrowserError("label_position must be auto, above, or inside")
        if crop is not None:
            if not isinstance(crop, (list, tuple)) or len(crop) != 4:
                raise BrowserError(
                    "crop must contain x, y, width, height in CSS pixels"
                )
            try:
                crop = [int(v) for v in crop]
            except (TypeError, ValueError, OverflowError):
                raise BrowserError(
                    "crop must contain finite pixel coordinates"
                ) from None
            x, y, w, h = crop
            if (
                min(x, y) < 0
                or min(w, h) <= 0
                or x + w > page["width"]
                or y + h > page["height"]
            ):
                raise BrowserError("Crop lies outside the viewport")
        tabs = await self.tabs(s)
        regions, region_limited, selected = {}, False, None
        if region == "list":
            found = await self.command(s, "eval", scan_script(s.region_registry))
            found = found.get("result", {})
            if isinstance(found, str):
                found = json.loads(found)
            regions = {r["id"]: r for r in found.get("regions", [])}
            region_limited = found.get("limited", False)
        elif region:
            selected = await self.region(s, region)
            regions = {selected["id"]: selected}
        snapshot_args = ["snapshot", "-c", "-d", "10"]
        if selected:
            snapshot_args += ["-s", selected["selector"]]
        focus_selector = (foreground or {}).get("selector")
        popup_scoped = bool(
            not selected
            and labels != "on"
            and foreground
            and foreground.get("modal")
            and focus_selector
        )
        if popup_scoped:
            snapshot_args += ["-s", focus_selector]
        data = await self.command(s, *snapshot_args)
        snapshot = data.get("snapshot", "")
        refs = set((data.get("refs") or {}).keys())
        refs.update(snapshot_references(snapshot))
        # First observation and canvas pages get visual context automatically.
        want_image = (
            effective in ("vision", "hybrid")
            or label_position is not None
            or marker_details
            or crop is not None
            or (
                effective == "auto"
                and (
                    not s.last_snapshot
                    or page.get("canvas")
                    or foreground_identity(page) != foreground_identity(s.page)
                    or not refs
                    or page.get("document") != s.page.get("document")
                )
            )
        )
        image = None
        size = None
        annotated = not selected and labels != "off"
        filtered = annotated and labels == "auto"
        marker_receipt, marker_annotations, marker_warning = None, [], None
        if want_image:
            path = s.directory / "shots" / (uuid.uuid4().hex + ".png")
            # A regional tree cannot describe every number on a full-page
            # annotated screenshot. Keep regional images unnumbered.
            shot_args = (
                ["screenshot"] + (["--annotate"] if annotated else []) + [str(path)]
            )
            if filtered:
                visible_refs = list(dict.fromkeys(snapshot_references(snapshot)))[:200]
                raw_refs = data.get("refs") or {}
                ref_info, byte_budget = {}, 60000
                for ref in visible_refs:
                    meta = {
                        "role": raw_refs.get(ref, {}).get("role", "generic"),
                        "name": (raw_refs.get(ref, {}).get("name") or "")[:256],
                    }
                    byte_budget -= len(
                        json.dumps({ref: meta}, ensure_ascii=False).encode()
                    )
                    if byte_budget < 0:
                        break  # Keep base64 eval below Linux's per-argument size limit.
                    ref_info[ref] = meta
                (
                    marker_receipt,
                    marker_annotations,
                    marker_warning,
                ) = await self.filtered_screenshot(s, path, ref_info, position, crop)
                annotated = bool(marker_receipt and marker_receipt.get("kept"))
            else:
                await self.command(s, *shot_args)
            image = path.read_bytes()
            if image[:8] != b"\x89PNG\r\n\x1a\n":
                raise BrowserError("Expected PNG screenshot.")
            size = struct.unpack(">II", image[16:24])
            if crop:
                from PIL import Image
                import io

                x, y, w, h = crop
                sx, sy = size[0] / page["width"], size[1] / page["height"]
                im = Image.open(io.BytesIO(image)).crop(
                    (
                        round(x * sx),
                        round(y * sy),
                        round((x + w) * sx),
                        round((y + h) * sy),
                    )
                )
                buf = io.BytesIO()
                im.save(buf, format="PNG")
                image = buf.getvalue()
                size = im.size
            # Keep a bounded local diagnostic cache; images are returned to AstrBot itself.
            for old in sorted(
                (s.directory / "shots").glob("*.png"), key=lambda p: p.stat().st_mtime
            )[:-8]:
                old.unlink(missing_ok=True)
            # Annotated screenshots internally take an interactive-only snapshot.
            # Restore the complete tree/ref map before publishing either modality.
            data = await self.command(s, *snapshot_args)
            snapshot = data.get("snapshot", "")
            refs = set((data.get("refs") or {}).keys())
            refs.update(snapshot_references(snapshot))
        after = await self.page_info(s)
        if any(page.get(k) != after.get(k) for k in ("url", "document")):
            s.view = ""
            raise BrowserError("Page navigated while observing. Observe again.")
        if foreground_identity(page) != foreground_identity(after):
            s.view = ""
            raise BrowserError(
                "Foreground popup changed while observing. Observe again."
            )
        if selected:
            await self.check_region(s, selected)
        if selected or popup_scoped:
            refs = set(snapshot_references(snapshot))
        s.view = "v" + uuid.uuid4().hex[:8]
        # Reuse the already-confirmed visual receipt; no additional command, snapshot or ref lookup.
        s.broadcast_boxes = (s.view, marker_receipt["kept"]) if marker_receipt and marker_receipt.get("kept") else None
        s.refs, s.page, s.tabs, s.image_size = refs, page, tabs, size
        s.crop = tuple(crop) if crop else None
        s.regions = regions
        limit = int(self.config.get("max_observation_chars", 14000))
        clipped = len(snapshot) > limit
        snapshot = snapshot[:limit]
        snapshot = scope_snapshot_references(snapshot, s.view)
        changed = snapshot.replace(s.view, "VIEW") != s.last_snapshot
        s.last_snapshot = snapshot.replace(s.view, "VIEW")
        out = {
            "view": s.view,
            **(
                {
                    "foreground": {
                        k: v for k, v in foreground.items() if k != "selector"
                    },
                    "snapshot_scope": "foreground popup" if popup_scoped else "page",
                }
                if foreground
                else {}
            ),
            "url": page["url"],
            "title": page["title"],
            "tabs": tabs,
            "viewport": {"width": page["width"], "height": page["height"]},
            "snapshot": snapshot,
            "truncated": clipped,
            "changed": changed,
            "changed_during_observation": any(
                page.get(k) != after.get(k)
                for k in ("width", "height", "x", "y", "layout")
            ),
            "download_directory": str(s.directory / "downloads"),
        }
        if image:
            out["image"] = {
                "width": size[0],
                "height": size[1],
                "crop_css": crop,
                "annotated": bool(annotated),
                "labels": "No numbered labels; use snapshot targets or image coordinates."
                if not annotated
                else "Each image label N corresponds to " + s.view + ":eN",
            }
        if image and filtered:
            raw_by_ref = {a["ref"]: a for a in marker_annotations}
            kept = marker_receipt.get("kept", []) if marker_receipt else []
            hidden = marker_receipt.get("suppressed", []) if marker_receipt else []
            # Screenshot metadata describes the returned crop, not off-crop markers.
            if crop:
                x, y, w, h = crop
                kept = [
                    a
                    for a in kept
                    if a["box"]["x"] < x + w
                    and a["box"]["x"] + a["box"]["width"] > x
                    and a["box"]["y"] < y + h
                    and a["box"]["y"] + a["box"]["height"] > y
                ]
            out["image"]["annotated"] = bool(kept)
            out["image"]["labels"] = (
                "Each visible image label N corresponds to "
                + s.view
                + ":eN; hidden markers are not renumbered."
                if kept
                else "No numbered labels in this image; use snapshot targets or image coordinates."
            )
            out["annotation_filter"] = {
                "mode": "reachable",
                "applied": bool(marker_receipt),
                "marked_targets": [s.view + ":" + a["ref"] for a in kept],
                "partial_targets": [
                    s.view + ":" + a["ref"] for a in kept if a.get("partial")
                ],
                "suppressed_count": len(hidden),
                "suppressed_context": [
                    {
                        "role": raw_by_ref.get(a["ref"], {}).get("role", "unknown"),
                        "name": raw_by_ref.get(a["ref"], {}).get("name", "")[:120],
                        "reason": a["reason"],
                    }
                    for a in hidden[:20]
                ],
                "context_limited": len(hidden) > 20,
                "scan_limited": bool(
                    marker_receipt and marker_receipt.get("scan_limited")
                ),
                "geometry": {
                    reason: sum(a.get("geometry_reason") == reason for a in kept)
                    for reason in (
                        "full",
                        "rounded_corners",
                        "clipped",
                        "occluded_patch",
                    )
                },
                "label_placement": {
                    "requested": position,
                    "above": sum(a.get("label_position") == "above" for a in kept),
                    "inside": sum(a.get("label_position") == "inside" for a in kept),
                    "right": sum(a.get("label_position") == "right" for a in kept),
                    "left": sum(a.get("label_position") == "left" for a in kept),
                    "below": sum(a.get("label_position") == "below" for a in kept),
                    "fallbacks": sum(
                        position == "above" and a.get("label_position") != "above"
                        for a in kept
                    ),
                    "content_overlap": sum(
                        bool(a.get("content_overlap")) for a in kept
                    ),
                    "badge_collisions": sum(
                        bool(a.get("badge_collision")) for a in kept
                    ),
                    "small_badges": sum(bool(a.get("small_badge")) for a in kept),
                    "content_limited": bool(
                        marker_receipt and marker_receipt.get("content_limited")
                    ),
                },
            }
            if marker_warning:
                out["annotation_filter"]["warning"] = marker_warning
            if marker_details:
                out["annotation_filter"]["marker_details"] = {
                    "coordinates": "viewport CSS pixels, before image scaling or crop translation",
                    "limited": len(kept) > 40,
                    "targets": [
                        {
                            "target": s.view + ":" + a["ref"],
                            **{
                                key: a.get(key)
                                for key in (
                                    "source_box",
                                    "dom_box",
                                    "clipped_box",
                                    "box",
                                    "geometry_reason",
                                    "rounded_adjustments",
                                    "rounded_check_supported",
                                )
                            },
                        }
                        for a in kept[:40]
                    ],
                }
        elif image and label_position is not None:
            out["image"]["label_position_note"] = (
                "label_position applies to filtered full-page observations with labels='auto'; regional/off images stay unmarked and labels='on' keeps the legacy layout."
            )
        if marker_details and not (image and filtered):
            out["marker_details_note"] = (
                "Marker geometry requires a non-regional image with labels='auto'."
            )
        if region:
            out["regions"] = [
                {
                    "target": s.view + ":" + r["id"],
                    "name": r["name"],
                    "scrollable": r["scrollable"],
                }
                for r in regions.values()
            ]
            out["regions_limited"] = region_limited
            if selected:
                out["snapshot_scope"] = selected["name"]
        return out, image

    async def validate_view(self, s, view, pointer=False):
        if not view or view != s.view:
            raise BrowserError(
                "STALE_VIEW: use the latest observation and its view/reference"
            )
        page = await self.page_info(s)
        tabs = await self.tabs(s)
        identity = (page["url"], page["document"], self.active_tab(tabs))
        expected = (s.page["url"], s.page["document"], self.active_tab(s.tabs))
        if identity != expected:
            raise BrowserError(
                "STALE_PAGE: active tab or document changed; observe again"
            )
        if foreground_identity(page) != foreground_identity(s.page):
            code = "STALE_IMAGE" if pointer else "STALE_VIEW"
            raise BrowserError(code + ": foreground popup changed; observe again")
        if pointer and any(
            page.get(k) != s.page.get(k)
            for k in ("width", "height", "x", "y", "layout")
        ):
            raise BrowserError(
                "STALE_IMAGE: page content, viewport, or scroll changed; request a fresh image"
            )

    async def target(self, s, target):
        match = re.fullmatch(r"(v[0-9a-f]{8}):(e\d+)", str(target))
        if not match:
            raise BrowserError("Use a complete observed target such as v1234abcd:e7")
        await self.validate_view(s, match[1])
        if match[2] not in s.refs:
            raise BrowserError(
                "Unknown reference. Observe or read a narrower page region."
            )
        return "@" + match[2]

    async def execute(
        self, owner, action, p, *, generation=None, run_order=None, origin=None
    ):
        s = self.session(owner)
        # Count queued requests too, so housekeeping cannot close between them.
        s.pending_requests += 1
        try:
            return await self._execute(
                s, action, p, generation=generation, run_order=run_order, origin=origin
            )
        finally:
            s.pending_requests -= 1
            s.last_activity = time.monotonic()

    async def _execute(
        self, s, action, p, *, generation=None, run_order=None, origin=None
    ):
        async with s.lock:
            if generation is not None and generation != s.control_generation:
                return {
                    "error": "Browser session was closed by the user. This older run cannot reopen it; send a new request.",
                    "action_status": "not_completed",
                }, None
            if run_order is not None and run_order != s.controller_order:
                return {
                    "error": "BROWSER_RUN_SUPERSEDED: a newer request controls your shared browser; no action was sent.",
                    "action_status": "not_completed",
                }, None
            if origin is not None and origin != s.chat_origin:
                # The profile/tab continues, but references from another chat's
                # old observation must not be applied to the shared page.
                s.chat_origin = origin
                s.view = ""
                s.refs.clear()
                s.image_size = None
                s.crop = None
                s.regions.clear()
                s.last_snapshot = ""
            if action == "close":
                return await self.close_result(s, "requested")
            dispatched = False
            try:
                if action == "dialog":
                    kind = p.get("action", "status")
                    if kind not in ("status", "accept", "dismiss"):
                        raise BrowserError("Invalid dialog action")
                    args = ["dialog", kind]
                    if kind == "accept" and p.get("text") is not None:
                        args.append(p["text"])
                    result = await self.command(s, *args, mutation=kind != "status")
                    if kind == "status":
                        return result, None
                    dispatched = True
                    await self.release_pointer(s)
                    s.view = ""
                    observation, image = await self.observe(s, "hybrid")
                    observation["action_result"] = result
                    return observation, image
                await self.ensure(s)
                if s.pointer_down:
                    # Recover uncertain held input before any new gesture. Do
                    # not combine cleanup with an unobserved requested action.
                    await self.release_pointer(s)
                    raise BrowserError(
                        "Released an uncertain held mouse button. The requested operation was not sent; inspect the fresh observation."
                    )
                result = None
                mode = "auto"
                if action == "observe":
                    return await self.observe(
                        s,
                        p.get("mode", "auto"),
                        p.get("crop"),
                        p.get("region"),
                        p.get("labels"),
                        p.get("label_position"),
                        p.get("marker_details", False),
                    )
                if action == "open":
                    result = await self.command(s, "open", p["url"], mutation=True)
                    mode = (
                        "hybrid"
                        if self.config.get("observation_mode", "auto") == "auto"
                        else "auto"
                    )
                elif action == "click":
                    ref = await self.target(s, p["target"])
                    result = await self.command(s, "click", ref, mutation=True)
                elif action == "fill":
                    ref = await self.target(s, p["target"])
                    result = await self.command(
                        s, "fill", ref, p["text"], mutation=True
                    )
                elif action == "select":
                    ref = await self.target(s, p["target"])
                    result = await self.command(
                        s, "select", ref, p["value"], mutation=True
                    )
                elif action == "press":
                    await self.validate_view(s, p["view"])
                    result = await self.command(s, "press", p["key"], mutation=True)
                elif action == "type":
                    await self.validate_view(s, p["view"])
                    if not p["text"]:
                        raise BrowserError("type requires nonempty text")
                    result = await self.command(
                        s,
                        "keyboard",
                        "inserttext",
                        p["text"],
                        mutation=True,
                    )
                elif action == "scroll":
                    await self.validate_view(s, p["view"])
                    direction = p.get("direction", "down")
                    if direction not in ("up", "down", "left", "right"):
                        raise BrowserError("Invalid scroll direction")
                    args = [
                        "scroll",
                        direction,
                        str(max(1, min(int(p.get("pixels", 600)), 3000))),
                    ]
                    if p.get("target"):
                        if p["target"].split(":")[-1].startswith("r"):
                            entry = await self.region(s, p["target"])
                            selector = entry["selector"]
                        else:
                            selector = await self.target(s, p["target"])
                        args += ["--selector", selector]
                    result = await self.command(s, *args, mutation=True)
                elif action == "pointer":
                    await self.validate_view(s, p["view"], pointer=True)
                    if not s.image_size:
                        raise BrowserError(
                            "Request an image with observe(mode='vision') first"
                        )
                    kind = p.get("action", "click")
                    if kind not in ("click", "hover", "drag"):
                        raise BrowserError("Invalid pointer action")
                    if kind == "drag" and ("end_x" not in p or "end_y" not in p):
                        raise BrowserError("drag requires end_x and end_y")

                    def point(x, y):
                        iw, ih = s.image_size
                        if not (0 <= x < iw and 0 <= y < ih):
                            raise BrowserError("Point lies outside the returned image")
                        cx, cy, cw, ch = s.crop or (
                            0,
                            0,
                            s.page["width"],
                            s.page["height"],
                        )
                        # agent-browser 0.39.1 parse_mouse uses Rust i32 for
                        # both coordinates; even "492.0" is rejected. Convert
                        # image/crop coordinates first, then quantize CSS pixels.
                        px = min(s.page["width"] - 1, max(0, round(cx + x * cw / iw)))
                        py = min(s.page["height"] - 1, max(0, round(cy + y * ch / ih)))
                        return str(int(px)), str(int(py))

                    xy = point(p["x"], p["y"])
                    end = point(p.get("end_x", p["x"]), p.get("end_y", p["y"]))
                    await self.command(s, "mouse", "move", *xy, mutation=True)
                    if kind != "hover":
                        s.pointer_down = True
                        gesture_error = None
                        try:
                            await self.command(s, "mouse", "down", mutation=True)
                            if kind == "drag":
                                await self.command(
                                    s, "mouse", "move", *end, mutation=True
                                )
                        except BaseException as exc:
                            gesture_error = exc
                            raise
                        finally:
                            try:
                                await self.release_pointer(s)
                            except Exception:
                                # Preserve the original failure, including
                                # cancellation. Failed cleanup remains pending.
                                if gesture_error is None:
                                    raise
                    mode = "hybrid"
                    dest = end if kind == "drag" else xy
                    s.broadcast_point = (int(dest[0]) / s.page["width"], int(dest[1]) / s.page["height"])
                    result = {"pointer": kind, "dispatched": True}
                elif action == "tabs":
                    kind = p.get("action", "list")
                    if kind == "list":
                        return {"tabs": await self.tabs(s)}, None
                    if kind == "new":
                        result = await self.command(
                            s,
                            "tab",
                            "new",
                            p.get("value") or "about:blank",
                            mutation=True,
                        )
                    elif kind == "switch":
                        result = await self.command(s, "tab", p["value"], mutation=True)
                    elif kind == "close":
                        current = await self.tabs(s)
                        wanted = p.get("value")
                        if not wanted or not any(
                            t.get("tabId") == wanted for t in current
                        ):
                            raise BrowserError(
                                "Use an exact tabId from bk_tabs(action='list')."
                            )
                        if len(current) == 1:
                            return await self.close_result(s, "last_tab")
                        result = await self.command(
                            s, "tab", "close", wanted, mutation=True
                        )
                        if any(
                            t.get("tabId") == wanted
                            and (t.get("active") or t.get("current"))
                            for t in current
                        ):
                            # --pin-tab deliberately leaves a closed active tab
                            # unbound. Don't turn a successful close into a
                            # failing observation or pick another tab silently.
                            s.view = ""
                            s.refs.clear()
                            s.image_size = None
                            s.regions.clear()
                            s.last_snapshot = ""
                            return {
                                "action_result": result,
                                "action_status": "completed",
                                "tabs": await self.tabs(s),
                                "browser_closed": False,
                                "next_action": "Select a remaining tab with bk_tabs(action='switch', value=tabId), or close the browser with bk_close.",
                            }, None
                    else:
                        raise BrowserError("Invalid tab action")
                    mode = "hybrid"
                elif action == "read":
                    ref = (
                        await self.target(s, p["target"]) if p.get("target") else "body"
                    )
                    data = await self.command(s, "get", "text", ref)
                    content = data.get("text", str(data))
                    start = max(0, int(p.get("offset", 0)))
                    length = min(16000, max(500, int(p.get("length", 8000))))
                    return {
                        "text": content[start : start + length],
                        "offset": start,
                        "next_offset": start + length
                        if start + length < len(content)
                        else None,
                    }, None
                elif action == "files":
                    kind = p.get("action", "list")
                    if kind == "list":
                        return {
                            "files": [
                                {
                                    "path": str(f),
                                    "size": f.stat().st_size,
                                    "in_progress": f.suffix in (".crdownload", ".tmp"),
                                }
                                for f in sorted((s.directory / "downloads").iterdir())
                                if f.is_file()
                            ]
                        }, None
                    ref = await self.target(s, p["target"])
                    path = Path(p["path"]).expanduser().resolve()
                    if kind == "upload":
                        if not path.is_file():
                            raise BrowserError("Upload file does not exist")
                        result = await self.command(
                            s, "upload", ref, str(path), mutation=True
                        )
                    elif kind == "download":
                        if path.exists():
                            raise BrowserError(
                                "Destination already exists; choose a new file path"
                            )
                        path.parent.mkdir(parents=True, exist_ok=True)
                        result = await self.command(
                            s, "download", ref, str(path), mutation=True
                        )
                        result = {
                            "backend": result,
                            "file_exists": path.is_file(),
                            "path": str(path),
                            "size": path.stat().st_size if path.is_file() else None,
                        }
                    else:
                        raise BrowserError("Invalid file action")
                else:
                    raise BrowserError("Unknown action")
                # A successful command is not proof of task completion.
                dispatched = True
                s.view = ""
                observed, image = await self.observe(s, mode)
                observed["action_result"] = result
                observed["action_status"] = "dispatched_and_observed"
                return observed, image
            except asyncio.CancelledError:
                s.view = ""
                s.image_size = None
                raise
            except (BrowserError, KeyError, ValueError, OSError) as exc:
                old_view = s.view
                s.view = ""
                out = {
                    "error": str(exc),
                    "action_status": "uncertain"
                    if dispatched or getattr(exc, "uncertain", False)
                    else "not_completed",
                    "recovery": "Observe the current page before retrying. Do not assume an uncertain action failed.",
                    "previous_view": old_view,
                }
                if s.pointer_down:
                    out["input_state"] = {
                        "mouse_button": "possibly_held",
                        "cleanup_error": s.pointer_cleanup_error,
                    }
                # Recovery observation only: never repeat the failed action automatically.
                try:
                    fresh, image = await self.observe(s, "hybrid")
                    out["observation"] = fresh
                    return out, image
                except Exception as observation_error:
                    out["observation_error"] = str(observation_error)
                    return out, None

    async def close(self):
        self.closed = True
        if self.idle_task:
            self.idle_task.cancel()
            with suppress(asyncio.CancelledError):
                await self.idle_task
            self.idle_task = None
        outcomes = []
        errors = []
        for s in self.sessions.values():
            async with s.lock:
                if (
                    s.ready
                    or s.shutdown_pending
                    or s.backend_started
                    or s.chrome
                    or any(path.exists() for path in self.daemon_markers(s))
                ):
                    try:
                        result = await self.close_session(s)
                        outcomes.append({"session": s.key, "result": result})
                        if warning := result.get("chrome_shutdown", {}).get("warning"):
                            errors.append(f"{s.key}: {warning}")
                    except Exception as exc:
                        errors.append(f"{s.key}: {exc}")
        self.closed = True
        if errors:
            raise BrowserError("Browser shutdown failed: " + "; ".join(errors))
        return outcomes
