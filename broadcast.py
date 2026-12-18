"""Task-scoped spectator publishing; never await network or capture in a browser tool."""

import asyncio
import json
import math
import unicodedata
import hashlib
import os
import re
import struct
import time
from urllib.parse import urlsplit

from astrbot.api import logger
from websockets.asyncio.client import connect

from .spectator_capture import PageReader

QUALITY = {"low": (960, 58), "medium": (1280, 72), "high": (1600, 82)}
CURSOR_PROTOCOL = "browserkit.cursor-kind.v1"
MAX_PACKET = 2 * 1024 * 1024


class DirectConnect(connect):
    def process_redirect(self, exc):
        # Publisher credentials must never follow a redirect to another origin.
        return exc


def clean_title(value):
    title = " ".join("".join(c for c in str(value or "")[:512] if not unicodedata.category(c).startswith("C")).split())
    return "" if "://" in title or title.lower().startswith(("file:", "data:", "about:")) else title[:72]


def packet(data, scene, tabs, active, point):
    meta = json.dumps({"s":scene,"t":tabs,"a":active,"p":point}, ensure_ascii=False,
                      separators=(",",":")).encode()
    return struct.pack("!4sH", b"BK2F", len(meta)) + meta + data


def origin_url(value):
    p = urlsplit(str(value).strip())
    if (
        not p.hostname
        or p.username
        or p.password
        or p.query
        or p.fragment
        or p.path not in ("", "/")
        or (
            p.scheme != "https"
            and not (
                p.scheme == "http" and p.hostname in {"127.0.0.1", "localhost", "::1"}
            )
        )
    ):
        raise ValueError("Use a public HTTPS relay origin without a path")
    return p.scheme + "://" + p.netloc


class Stream:
    def __init__(self, manager, s, event, order):
        self.manager, self.s, self.event, self.order = manager, s, event, order
        self.origin = event.unified_msg_origin
        self.targets = set()
        self.binding = None
        self.revision = 0
        self.history = {}
        self.tab_serial = self.scene = self.serial = self.op_serial = 0
        self.scene_key = self.last_sent_scene = self.cue = self.action_window = None
        self.point_wake = asyncio.Event()
        self.watch = False
        self.ws = None
        self.announced = False
        self.task = asyncio.create_task(self.run())

    def active(self):
        return (
            self.manager.rooms.get(self.s.key) is self
            and self.order == self.s.controller_order
            and not self.event.get_extra("browserkit_finished")
            and not self.event.get_extra("agent_stop_requested")
        )

    def valid(self, rev, binding):
        return (
            self.active()
            and self.watch
            and self.revision == rev
            and self.binding == binding
            and self.s.ready
            and self.s.chat_origin == self.origin
            and not self.s.pending_requests
            and not self.s.lock.locked()
            and self.s.chrome
            and self.s.chrome.running
        )

    def share(self):
        s = self.s
        target = next(
            (x.get("targetId") for x in s.tabs if x.get("active") or x.get("current")),
            None,
        )
        url = s.page.get("url", "")
        if (
            not self.active()
            or self.origin != s.chat_origin
            or not s.view
            or not s.chrome
            or not target
            or not url.startswith(("https://", "http://"))
        ):
            return False
        self.targets.add(target)
        if target not in self.history:
            self.tab_serial += 1
            self.history[target] = [self.tab_serial, ""]
        # Only the title observed while this tab was shared, never background titles.
        self.history[target][1] = clean_title(s.page.get("title"))
        self.binding = (s.chrome.endpoint, target, s.page["document"], url)
        return True

    def begin(self, action, params):
        old = self.binding
        self.revision += 1
        self.binding = None
        # Do not keep parameters: they may include form values or paths.
        kind = params.get("action", "click") if action == "pointer" else action
        self.fallback = None
        receipt = self.s.broadcast_boxes
        if old and self.watch and action in ("click","select","fill","files") and receipt and receipt[0]==self.s.view:
            ref = str(params.get("target",""))
            match = next((r.get("box") for r in receipt[1] if ref == self.s.view+":"+r["ref"]), None)
            if match:
                page = self.s.page
                viewport = tuple(page[k] for k in ("width","height","x","y"))
                self.fallback = (viewport,page.get("layout"),((match["x"]+match["width"]/2)/viewport[0],(match["y"]+match["height"]/2)/viewport[1]))
        self.action_window = (old, action, kind, time.time()*1000, float("inf")) if old and self.watch else None
        self.op_serial += 1
        return old, self.op_serial

    def geometry(self, source, event):
        w = self.action_window
        if not w or not self.watch or not self.active() or self.s.chat_origin != self.origin or len(event) != 10:
            return
        binding, action, kind, start, end = w
        ts, document, url, width, height, sx, sy, event_kind, x, y = event
        if source != binding[:2] or (document, url) != binding[2:] or not start <= ts <= end:
            return
        kinds = {"click": ("pointerdown","click"), "fill": ("focusin","input","change"),
                 "type": ("input",), "select": ("change","input","focusin"),
                 "press": ("keydown","focusin"), "files": ("change","input","click"),
                 "pointer": ("pointerdown","click")}
        if event_kind not in kinds.get(action, ()) or not all(isinstance(n,(int,float)) and math.isfinite(n) and 0<=n<=1 for n in (x,y)):
            return
        click = (action == "click" or (action == "pointer" and kind == "click")
                 or (action == "files" and event_kind == "click"))
        self.set_point(binding, (width,height,sx,sy), (x,y), start, click=click)

    def set_point(self, binding, viewport, xy, stamp, *, click=False):
        # Down/click and focus/input frequently describe one operation.
        if (self.cue and self.cue[:2] == (binding, viewport)
                and self.cue[3:5] == (stamp, click)
                and (click or self.cue[2] == xy)):
            return
        self.serial += 1
        self.cue = (binding, viewport, xy, stamp, click, self.serial)
        self.point_wake.set()

    def strip(self, active):
        rows = [self.history[t.get("targetId")] for t in self.s.tabs if t.get("targetId") in self.history]
        current = self.history[active]
        # Bounded envelope; always retain the active tab even for a large session.
        return (rows[:31]+[current] if current not in rows[:32] else rows[:32]), current[0]

    def observed(self, action, p, result, record):
        oldbind, op = record
        if not self.active() or op != self.op_serial:
            return
        window = self.action_window
        if window:
            self.action_window = (*window[:4], time.time()*1000)
        if result.get("closed") or result.get("browser_closed"):
            self.manager.stop(self.s.key)
            return
        # Prune closed tabs even when closing the pinned tab leaves no active view.
        tabs = result.get("tabs")
        if isinstance(tabs, list):
            existing = {t.get("targetId") for t in tabs}
            self.targets.intersection_update(existing)
            self.history = {k:v for k,v in self.history.items() if k in existing}
        if "error" in result or self.s.chat_origin != self.origin or not self.s.view:
            self.action_window = None
            return
        target = next(
            (
                x.get("targetId")
                for x in self.s.tabs
                if x.get("active") or x.get("current")
            ),
            None,
        )
        opened = action == "open" or (action == "tabs" and p.get("action") == "new")
        if (
            opened and result.get("action_status") == "dispatched_and_observed"
        ) or target in self.targets:
            self.share()
        if self.binding != oldbind:
            self.cue = self.action_window = None
        elif (window and action == "pointer" and self.binding and
              result.get("action_status") == "dispatched_and_observed" and self.s.broadcast_point):
            v=self.s.page
            self.set_point(self.binding, (v["width"],v["height"],v["x"],v["y"]),
                           self.s.broadcast_point, window[3], click=(window[2] == "click"))
        elif (window and self.binding and self.fallback and result.get("action_status")=="dispatched_and_observed"
              and (not self.cue or self.cue[3]!=window[3])):
            v=self.s.page
            vp, layout, xy=self.fallback
            if vp==tuple(v[k] for k in ("width","height","x","y")) and layout==v.get("layout") and all(0<=n<=1 for n in xy):
                self.set_point(self.binding,vp,xy,window[3],click=(action == "click"))

    async def listen(self):
        async for msg in self.ws:
            if msg not in ("watch", "idle"):
                break
            self.watch = msg == "watch"
            self.revision += 1
            self.last_sent_scene = self.cue = self.action_window = None
            self.point_wake.set()

    def cursor(self, key):
        if self.cue and self.cue[:2] == key:
            point = [self.cue[-1], *self.cue[2]]
            if self.ws.subprotocol == CURSOR_PROTOCOL:
                point.append("click" if self.cue[4] else "move")
            return point
        return None

    async def send_points(self):
        # Lightweight updates use the last already-approved scene; never sample Chrome here.
        while self.active():
            await self.point_wake.wait()
            self.point_wake.clear()
            scene = self.last_sent_scene
            if not (self.watch and scene and self.cue and self.active() and self.origin == self.s.chat_origin):
                continue
            if self.binding != scene[0][0] and not (
                self.action_window and self.action_window[0] == scene[0][0] and self.binding is None
            ):
                continue
            point = self.cursor(scene[0])
            if point:
                await self.ws.send(json.dumps({"s":scene[1],"p":point},separators=(",",":")))

    async def produce(self):
        width, quality = QUALITY[self.manager.quality]
        fps = self.manager.fps
        reader = PageReader(self.geometry)
        previous = None
        previous_at = lastlive = 0
        try:
            while self.active():
                now = time.monotonic()
                if now - lastlive >= 3:
                    await self.ws.send("live")
                    lastlive = now
                binding, rev = self.binding, self.revision
                valid = lambda: self.valid(rev, binding)
                frame = None
                if binding and valid():
                    try:
                        frame = await reader.sample(binding, width, quality, valid, rev)
                    except Exception:
                        await reader.close()
                if frame and valid():
                    data, viewport = frame
                    key = (binding,viewport)
                    if key != self.scene_key:
                        self.scene_key = key
                        self.scene += 1
                    tabs, active = self.strip(binding[1])
                    payload = packet(data,self.scene,tabs,active,self.cursor(key))
                    digest = hashlib.blake2s(payload,digest_size=12).digest()
                    if (digest != previous or now-previous_at>4) and len(payload)<=MAX_PACKET and valid():
                        await self.ws.send(payload)
                        self.last_sent_scene = (key,self.scene)
                        previous, previous_at = digest, now
                elif not self.watch:
                    if reader.ws:
                        await reader.close()
                    previous = self.scene_key = self.last_sent_scene = None
                elif (previous is not None and rev == self.revision and binding == self.binding
                      and not self.s.lock.locked() and not self.s.pending_requests):
                    await self.ws.send("clear")
                    if not binding and reader.ws:
                        await reader.close()
                    previous = self.scene_key = self.last_sent_scene = self.cue = None
                # Upper bound on capture starts, including encoding time; never catch up in bursts.
                await asyncio.sleep(max(0,1/fps-(time.monotonic()-now)) if self.watch else 0.25)
        finally:
            await reader.close()

    async def announce(self, link):
        text = "我正在使用浏览器 · 观看直播" if self.manager.zh else "I’m using the browser · Watch live"
        if getattr(self.event, "get_platform_name", lambda: "")() == "aiocqhttp":
            from .qq_notice import watch_card
            notice = watch_card(self.event, text, link)
        else:
            notice = self.event.plain_result(text + "\n" + link)
        await self.event.send(notice)

    async def run(self):
        tasks = []
        try:
            origin = self.manager.url
            uri = (
                ("wss" if origin.startswith("https:") else "ws")
                + origin[origin.index(":") :]
                + "/v2/publish"
            )
            async with DirectConnect(
                uri,
                subprotocols=[CURSOR_PROTOCOL],
                additional_headers={"Authorization": "Bearer " + self.manager.secret},
                proxy=None,
                compression=None,
                open_timeout=4,
                close_timeout=0.5,
                ping_interval=None,
                max_size=256,
            ) as ws:
                self.ws = ws
                token = await asyncio.wait_for(ws.recv(), 3)
                if (
                    not self.active()
                    or not isinstance(token, str)
                    or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token)
                ):
                    return
                tasks = [asyncio.create_task(coro) for coro in
                         (self.listen(), self.produce(), self.send_points())]
                # A merged-forward upload can take longer than the relay's idle
                # timeout. Keep the room alive during the one announcement attempt.
                sent = asyncio.create_task(asyncio.wait_for(
                    self.announce(origin + "/watch#" + token), 20))
                tasks.append(sent)
                async with asyncio.timeout(1800):
                    done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
                    if done != {sent}:
                        return
                    self.manager.last_error = ""
                    self.announced = True
                    done, _ = await asyncio.wait(tasks[:-1], return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # No access tokens, URLs, page contents or credentials in logs.
            self.manager.last_error = type(exc).__name__
            logger.warning(
                "BrowserKit live viewing ended (%s); browser tools continue",
                type(exc).__name__,
            )
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if self.manager.rooms.get(self.s.key) is self:
                self.manager.rooms.pop(self.s.key, None)


class Broadcast:
    def __init__(self, config, zh):
        self.rooms = {}
        self.tasks = set()
        self.zh = zh
        self.enabled = False
        self.quality = config.get("broadcast_quality", "medium")
        self.last_error = ""
        self.state = "off"
        if not config.get("broadcast_enabled"):
            return
        try:
            self.fps = int(str(config.get("broadcast_fps", 5)))
            self.url = origin_url(config.get("broadcast_relay_url", ""))
            self.secret = os.environ.get("BROWSERKIT_PUBLISH_KEY") or config.get(
                "broadcast_publish_key", ""
            )
            if (
                not 32 <= len(self.secret) <= 256
                or not self.secret.isascii()
                or not all(33 <= ord(x) <= 126 for x in self.secret)
                or not 1 <= self.fps <= 30
                or self.quality not in QUALITY
                or config.get("launch_mode", "minimal") != "minimal"
            ):
                raise ValueError()
        except (TypeError, ValueError):
            self.state = "check relay origin, key, FPS (1–30), quality and minimal launch mode"
            logger.warning(
                "BrowserKit broadcast configuration incomplete; browser tools remain available"
            )
            return
        self.enabled = True
        self.state = "ready"

    def fault(self, key, room, exc):
        self.last_error = type(exc).__name__
        if room and self.rooms.get(key) is room:
            self.stop(key)
        logger.warning(
            "Live observation unavailable (%s); browser tools continue", type(exc).__name__
        )

    def stop(self, key):
        room = self.rooms.pop(key, None)
        if room:
            room.binding = None
            room.targets.clear()
            room.revision += 1
            room.task.cancel()
        return bool(room)

    def admit(self, s, event, action):
        if not self.enabled:
            return None
        order = event.get_extra("browserkit_run_order")
        room = self.rooms.get(s.key)
        if room and (
            room.order != order
            or room.origin != event.unified_msg_origin
            or action == "close"
        ):
            self.stop(s.key)
            room = None
        if (
            action == "close"
            or event.get_extra("bk_live_attempted")
            or room
            or not getattr(event, "get_group_id", lambda: "")()
            or getattr(event, "is_private_chat", lambda: False)()
        ):
            return room
        event.set_extra("bk_live_attempted", True)
        room = Stream(self, s, event, order)
        self.rooms[s.key] = room
        self.tasks.add(room.task)
        room.task.add_done_callback(self.tasks.discard)
        return room

    async def shutdown(self):
        for key in list(self.rooms):
            self.stop(key)
        await asyncio.gather(*list(self.tasks), return_exceptions=True)
