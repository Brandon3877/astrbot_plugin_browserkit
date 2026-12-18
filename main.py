from __future__ import annotations

import base64
import json
import time
from copy import copy
from pathlib import Path

from mcp.types import CallToolResult, ImageContent, TextContent
from jsonschema import validate, ValidationError
from astrbot.api import AstrBotConfig, FunctionTool
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, StarTools

from .broadcast import Broadcast
from .backend import BrowserBackend
from .specs import definitions
from .identity import IdentityError, owner_key


class BrowserTool(FunctionTool):
    def __init__(self, plugin, action, name, description, parameters):
        super().__init__(name=name, description=description, parameters=parameters)
        self.plugin = plugin
        self.action = action

    async def call(self, context, **kwargs):
        try:
            validate(kwargs, self.parameters)
        except ValidationError as exc:
            hint = (
                "工具参数不符合格式："
                if self.plugin.language == "zh-CN"
                else "Invalid tool arguments: "
            )
            return CallToolResult(
                content=[TextContent(type="text", text=hint + exc.message)],
                isError=True,
            )
        event = context.context.event
        try:
            owner = self.plugin.owner(event)
        except IdentityError as exc:
            return CallToolResult(
                content=[
                    TextContent(
                        type="text",
                        text=json.dumps(
                            {"error": str(exc), "action_status": "not_completed"}
                        ),
                    )
                ],
                isError=True,
            )
        session = self.plugin.backend.session(owner)
        generation = event.get_extra("browserkit_generation")
        if generation is None:
            generation = session.control_generation
            event.set_extra("browserkit_generation", generation)
        admission = self.plugin.claim_browser(event, owner, session, generation)
        if admission:
            result, image = {"error": admission, "action_status": "not_completed"}, None
        elif event.get_extra("agent_stop_requested"):
            result, image = (
                {"error": "This agent run was stopped; no browser action was sent."},
                None,
            )
        else:
            # Watcher faults must not consume, repeat, or change a browser command.
            room = None
            try:
                room = self.plugin.broadcast.admit(session, event, self.action)
                if room:
                    record = room.begin(self.action, kwargs)
            except Exception as exc:
                self.plugin.broadcast.fault(session.key, room, exc)
                room = None
            result, image = await self.plugin.backend.execute(
                owner,
                self.action,
                kwargs,
                generation=generation,
                run_order=event.get_extra("browserkit_run_order"),
                origin=event.unified_msg_origin,
            )
            if room:
                try:
                    room.observed(self.action, kwargs, result, record)
                except Exception as exc:
                    self.plugin.broadcast.fault(session.key, room, exc)
        if self.plugin.language == "zh-CN":
            if "recovery" in result:
                result["recovery"] = (
                    "请用 /browserkit status 检查状态，必要时再次关闭。没有重新打开浏览器。"
                    if "closed" in result
                    else "先观察当前页面，再决定是否重试。状态不确定不等于操作失败，请勿盲目重复提交。"
                )
            if isinstance(result.get("image"), dict):
                result["image"]["labels"] = (
                    "可见数字 N 对应元素 "
                    + result["view"]
                    + ":eN；隐藏部分标记不会改变其他编号。"
                    if result["image"].get("annotated", True)
                    else "此图没有数字标签；请使用 DOM 引用或图片坐标。"
                )
        parts = [TextContent(type="text", text=json.dumps(result, ensure_ascii=False))]
        if image:
            parts.append(
                ImageContent(
                    type="image",
                    data=base64.b64encode(image).decode(),
                    mimeType="image/png",
                )
            )
        return CallToolResult(content=parts, isError="error" in result)


class BrowserKit(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config
        self.active_runs = {}
        self.run_sequence = 0
        self.language = config.get("instruction_language", "zh-CN")
        if self.language not in ("zh-CN", "en-US"):
            self.language = "en-US"
        self.backend = BrowserBackend(
            StarTools.get_data_dir("astrbot_plugin_browserkit"), dict(config)
        )
        self.prompt = (
            Path(__file__).parent / "prompts" / (self.language + ".txt")
        ).read_text(encoding="utf-8")
        self._guide = "\n\n[BrowserKit]\n" + self.prompt
        self.broadcast = Broadcast(config, self.language == "zh-CN")
        self.tools = [BrowserTool(self, *item) for item in definitions(self.language)]
        self._order = {tool.name: i for i, tool in enumerate(self.tools)}
        self.context.add_llm_tools(*self.tools)

    @filter.on_llm_request(priority=-10)
    async def instructions(self, event: AstrMessageEvent, req):
        # Run after routing. A prefix match alone does not establish ownership.
        browser, others = [], []
        for tool in req.func_tool or ():
            raw = getattr(tool, "_wrapped", tool)
            if (
                isinstance(raw, BrowserTool)
                and raw.plugin is self
                and raw.active
                and tool.active
                and tool.name in self._order
            ):
                browser.append(tool)
            else:
                others.append(tool)

        prompt = req.system_prompt or ""
        if not browser:
            # A retry of this event may have handed the browser to a worker.
            if event.get_extra("browserkit_guide_added") and self._guide in prompt:
                req.system_prompt = prompt.replace(self._guide, "", 1)
            return

        # Keep one stable group for providers that use registration order.
        # Never mutate the shared set or replace a permission wrapper with its tool.
        browser.sort(key=lambda tool: self._order[tool.name])
        ordered = others + browser
        if any(a is not b for a, b in zip(ordered, req.func_tool)):
            req.func_tool = copy(req.func_tool)
            req.func_tool.tools = ordered

        if "[BrowserKit]" not in prompt:
            req.system_prompt = prompt + self._guide
            event.set_extra("browserkit_guide_added", True)

    @staticmethod
    def owner(event):
        return owner_key(event)

    def claim_browser(self, event, owner, session, generation):
        if event.get_extra("agent_stop_requested") or event.get_extra(
            "browserkit_finished"
        ):
            return "BROWSER_RUN_STOPPED: this run ended or was stopped; send a new request."
        if generation != session.control_generation:
            return "BROWSER_CLOSED: this older run cannot reopen a browser closed by the user."
        order = event.get_extra("browserkit_run_order")
        if order is None:
            self.run_sequence += 1
            order = self.run_sequence
            event.set_extra("browserkit_run_order", order)
        if order < session.controller_order:
            return "BROWSER_RUN_SUPERSEDED: a newer request controls your shared browser; no action was sent."
        if order > session.controller_order:
            # Synchronous claim before queuing: older tools recheck this token
            # under the same browser lock, after any in-flight command finishes.
            session.controller_order = order
            for running in tuple(self.active_runs.get(owner, set())):
                if running is not event and running.get_extra("browserkit_claimed"):
                    running.set_extra("agent_stop_requested", True)
        event.set_extra("browserkit_claimed", True)
        return None

    async def initialize(self):
        self.backend.start_idle_cleanup()

    @filter.on_agent_begin()
    async def run_begin(self, event: AstrMessageEvent, run_context):
        try:
            owner = self.owner(event)
        except IdentityError:
            return  # Ordinary chat does not require browser identity.
        s = self.backend.session(owner)
        event.set_extra("browserkit_generation", s.control_generation)
        self.run_sequence += 1
        event.set_extra("browserkit_run_order", self.run_sequence)
        event.set_extra("browserkit_finished", False)
        event.set_extra("browserkit_claimed", False)
        active = self.active_runs.setdefault(owner, set())
        active.add(event)
        s.active_runs = len(active)
        s.last_activity = time.monotonic()

    @filter.on_agent_done()
    async def run_done(self, event: AstrMessageEvent, run_context, response):
        event.set_extra("browserkit_finished", True)
        try:
            owner = self.owner(event)
        except IdentityError:
            return
        session = self.backend.session(owner)
        room = self.broadcast.rooms.get(session.key)
        if room and room.event is event:
            self.broadcast.stop(session.key)
        active = self.active_runs.get(owner, set())
        active.discard(event)
        s = self.backend.session(owner)
        s.active_runs = len(active)
        s.last_activity = time.monotonic()
        if not active:
            self.active_runs.pop(owner, None)

    @filter.regex(r"^/browserkit(?:\s+.*)?$")
    async def literal_command(self, event: AstrMessageEvent):
        """Handle the literal slash command when '/' was not a wake prefix."""
        parts = event.get_message_str().strip().split()
        action = " ".join(parts[1:]) if len(parts) > 1 else "status"
        async for reply in self.command(event, action):
            yield reply

    @filter.command("browserkit")
    async def command(
        self, event: AstrMessageEvent, action: str = "status", option: str = ""
    ):
        """Browser status, close, keep, auto, or help / 浏览器状态、关闭、保留、自动清理。"""
        if event.get_extra("browserkit_command_handled"):
            return
        event.set_extra("browserkit_command_handled", True)
        try:
            owner = self.owner(event)
        except IdentityError as exc:
            yield event.plain_result(str(exc))
            event.stop_event()
            return
        s = self.backend.session(owner)
        action = (action + " " + option).strip().lower()
        zh = self.language == "zh-CN"
        if action == "broadcast stop":
            self.broadcast.stop(s.key)
            # Do not restart on another tool call from an already active task.
            for running in tuple(self.active_runs.get(owner, set())):
                running.set_extra("bk_live_attempted", True)
            yield event.plain_result(
                "直播已停止；浏览器保持打开。"
                if zh
                else "Broadcast is off; the browser stays open."
            )
        elif action == "broadcast share":
            room = self.broadcast.rooms.get(s.key)
            shared = (
                room
                and room.origin == event.unified_msg_origin
                and not s.lock.locked()
                and not s.pending_requests
                and room.share()
            )
            yield event.plain_result(
                (
                    "当前任务已共享此标签页。"
                    if zh
                    else "This task is now sharing this tab."
                )
                if shared
                else (
                    "请在当前群的浏览器任务观察网页后使用。"
                    if zh
                    else "Use this in the active task’s group after it observes a web page."
                )
            )
        elif action == "close":
            self.broadcast.stop(s.key)
            # Invalidate queued tools BEFORE waiting for the current operation.
            # The accepted operation may finish; it is never blindly replayed.
            s.control_generation += 1
            for running in tuple(self.active_runs.get(owner, set())):
                running.set_extra("agent_stop_requested", True)
            yield event.plain_result(
                "正在关闭你的跨会话共享浏览器；当前操作结束后关闭，保留登录资料。"
                if zh
                else "Closing your shared browser across chats after any current operation; profile will be retained."
            )
            result, _ = await self.backend.execute(owner, "close", {})
            if "error" in result:
                message = (
                    "关闭未完成：" if zh else "Close did not complete: "
                ) + result["error"]
            else:
                message = (
                    "浏览器已关闭；登录资料保留。"
                    if zh
                    else "Browser closed; profile retained."
                )
                if warning := result.get("chrome_shutdown", {}).get("warning"):
                    message += "\n" + warning
            yield event.plain_result(message)
        elif action in ("keep", "auto"):
            s.keep_open = action == "keep"
            s.last_activity = time.monotonic()
            yield event.plain_result(
                (
                    "你的共享浏览器暂停空闲自动清理。使用 /browserkit auto 恢复。"
                    if zh
                    else "Idle cleanup paused for your shared browser. Use /browserkit auto to restore it."
                )
                if s.keep_open
                else (
                    "你的共享浏览器恢复 WebUI 中配置的空闲清理规则（0 表示关闭）。"
                    if zh
                    else "Your shared browser now follows the WebUI idle timeout (0 means disabled)."
                )
            )
        elif action == "status":
            yield event.plain_result(
                json.dumps(
                    {
                        "version": "1.1.4",
                        "broadcast": self.broadcast.state,
                        "broadcast_quality": self.broadcast.quality,
                        "broadcast_fps": getattr(self.broadcast, "fps", None),
                        "last_broadcast_error": self.broadcast.last_error,
                        "broadcast_for_this_sender": s.key in self.broadcast.rooms,
                        "profile_scope": "sender across chats within this platform instance",
                        "backend": "agent-browser 0.39.1",
                        "binary": self.backend.binary,
                        "namespace": self.backend.namespace,
                        "headed": self.config.get("headed", True),
                        **self.backend.diagnostic(s),
                        "downloads": str(s.directory / "downloads"),
                        "instruction_language": self.language,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            yield event.plain_result(
                "/browserkit status | close | keep | auto | broadcast stop | broadcast share | help"
            )
        # Consume the direct command; don't turn it into another model request.
        event.stop_event()

    async def terminate(self):
        await self.broadcast.shutdown()
        await self.backend.close()
