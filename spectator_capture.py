"""Private, fixed-operation CDP reader. No shared browser reference map or input channel."""

import asyncio
import base64
import io
import json
import uuid
from contextlib import suppress

from PIL import Image
from websockets.asyncio.client import connect

# The receiver gets only geometry. No keyboard contents, values or element text.
STATE = """(()=>[performance.timeOrigin,location.href,innerWidth,innerHeight,scrollX,scrollY,
 document.visibilityState==='visible'&&!document.getElementById('__agent_browser_annotations__')])()"""
INSTALL = """(()=>{if(globalThis.bkOff)return;
 const kinds=['pointerdown','click','focusin','input','change','keydown'];
 const notice=e=>{
   const el=e.composedPath()[0];
   if(!el||document.visibilityState!=='visible'||document.getElementById('__agent_browser_annotations__'))return;
   const pt=e.type==='pointerdown'||e.type==='click';
   if(!e.isTrusted && e.type!=='click' && !(['change','input'].includes(e.type)&&el.matches?.('select,textarea,input,[contenteditable]')))return;
   let x,y;
   if((pt&&e.isTrusted&&e.detail!==0)||e.type==='pointerdown'){x=e.clientX;y=e.clientY}
   else {if(el===document.body||el===document.documentElement||!el.getBoundingClientRect)return;
    const r=el.getBoundingClientRect(),l=Math.max(0,r.left),t=Math.max(0,r.top),
      b=Math.min(innerHeight,r.bottom),d=Math.min(innerWidth,r.right);
    if(b<=t||d<=l)return;x=(l+d)/2;y=(t+b)/2;}
   if(x>=0&&x<innerWidth&&y>=0&&y<innerHeight)
     globalThis.bkViewerGeometry?.(JSON.stringify([Date.now(),performance.timeOrigin,location.href,innerWidth,innerHeight,scrollX,scrollY,e.type,x/innerWidth,y/innerHeight]));
 };
 for(const k of kinds)addEventListener(k,notice,{capture:true,passive:true});
 globalThis.bkOff=()=>{for(const k of kinds)removeEventListener(k,notice,true);delete globalThis.bkOff};
})()"""
CLEANUP = "globalThis.bkOff?.()"

def encode_frame(data, width, quality):
    raw = base64.b64decode(data, validate=True)
    with Image.open(io.BytesIO(raw)) as im:
        if im.width * im.height > 16000000:
            raise ValueError("Viewport too large for broadcast")
        if im.width <= width:
            return raw
        im.thumbnail(
            (width, max(1, round(im.height * width / im.width))),
            Image.Resampling.LANCZOS,
        )
        out = io.BytesIO()
        im.save(out, format="JPEG", quality=quality)
        return out.getvalue()


class PageReader:
    def __init__(self, on_point=None):
        self.world_name = "BrowserKit spectator " + uuid.uuid4().hex
        self.on_point = on_point
        self.receive_task = None
        self.pending = {}
        self.ws = None
        self.bound = None
        self.serial = 0
        self.sid = None
        self.world = None
        self.loader = None
        self.painted_epoch = None

    async def request(self, method, params=None, *, local=True):
        self.serial += 1
        req = {"id": self.serial, "method": method, "params": params or {}}
        if local:
            req["sessionId"] = self.sid
        ident = req["id"]
        f = self.pending[ident] = asyncio.get_running_loop().create_future()
        try:
            await self.ws.send(json.dumps(req))
            res = await f
            if "error" in res:
                raise RuntimeError("Capture command unavailable")
            return res.get("result", {})
        finally:
            self.pending.pop(ident, None)

    async def receive(self):
        try:
            async for raw in self.ws:
                msg = json.loads(raw)
                f = self.pending.get(msg.get("id"))
                if f is not None and not f.done():
                    f.set_result(msg)
                elif msg.get("method") == "Runtime.bindingCalled" and msg.get("sessionId") == self.sid:
                    event = msg["params"]
                    if (self.on_point and event.get("executionContextId") == self.world
                        and event.get("name") == "bkViewerGeometry"):
                        self.on_point(self.bound, json.loads(event["payload"]))
        finally:
            for f in self.pending.values():
                if not f.done():
                    f.set_exception(ConnectionError("Spectator connection closed"))

    async def close(self):
        if self.ws:
            with suppress(Exception):
                async with asyncio.timeout(0.25):
                    if self.world:
                        await self.evaluate(CLEANUP)
            await self.ws.close()
        if self.receive_task:
            self.receive_task.cancel()
            await asyncio.gather(self.receive_task, return_exceptions=True)
            self.receive_task = None
        self.ws = self.sid = self.world = self.loader = self.bound = None

    async def evaluate(self, js, await_promise=False):
        r = await self.request(
            "Runtime.evaluate",
            {
                "expression": js,
                "contextId": self.world,
                "returnByValue": True,
                "awaitPromise": await_promise,
            },
        )
        if "exceptionDetails" in r:
            raise RuntimeError("Page not available")
        return r["result"].get("value")

    async def sample(self, binding, width, quality, valid, epoch):
        endpoint, target, document, url = binding
        async with asyncio.timeout(2.5):
            if self.bound != (endpoint, target):
                await self.close()
                self.ws = await connect(
                    endpoint,
                    proxy=None,
                    open_timeout=2,
                    close_timeout=0.3,
                    max_size=12 * 1024 * 1024,
                    compression=None,
                )
                self.receive_task = asyncio.create_task(self.receive())
                self.sid = (
                    await self.request(
                        "Target.attachToTarget",
                        {"targetId": target, "flatten": True},
                        local=False,
                    )
                )["sessionId"]
                self.bound = (endpoint, target)
                await self.request("Runtime.enable")
                await self.request("Runtime.addBinding", {"name":"bkViewerGeometry","executionContextName":self.world_name})
            frame = (await self.request("Page.getFrameTree"))["frameTree"]["frame"]
            if frame.get("loaderId") != self.loader or not self.world:
                self.world = (
                    await self.request(
                        "Page.createIsolatedWorld",
                        {"frameId": frame["id"], "worldName": self.world_name},
                    )
                )["executionContextId"]
                self.listening = False
                self.loader = frame["loaderId"]
                self.painted_epoch = None
            before = await self.evaluate(STATE)
            if not valid() or before[:2] != [document, url] or not before[6]:
                return None
            if not self.listening:
                await self.evaluate(INSTALL)
                self.listening = True
            if self.painted_epoch != epoch:
                # A removed DOM overlay may have a final composited frame. Wait
                # for a paint only on this spectator connection, never in tools.
                await self.evaluate(
                    "new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true))))",
                    True,
                )
                if not valid() or before[:7] != (await self.evaluate(STATE))[:7]:
                    return None
                self.painted_epoch = epoch
            shot = await self.request(
                "Page.captureScreenshot",
                {
                    "format": "jpeg",
                    "quality": quality,
                    "fromSurface": True,
                    "captureBeyondViewport": False,
                },
            )
            after = await self.evaluate(STATE)
            if not valid() or before[:7] != after[:7]:
                return None
            data = await asyncio.to_thread(encode_frame, shot["data"], width, quality)
            return (data, tuple(after[2:6])) if valid() else None
