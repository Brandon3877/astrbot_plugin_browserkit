"""Small flat JSON schemas, with explicit bilingual descriptions."""


def definitions(language):
    zh = language == "zh-CN"

    def text(en, cn):
        return cn if zh else en

    def prop(kind, en, cn, **extra):
        return {"type": kind, "description": text(en, cn), **extra}

    target = prop(
        "string",
        "Complete target reference from the latest observation, e.g. v1234abcd:e7.",
        "最新观察中的完整元素引用，例如 v1234abcd:e7。",
    )
    view = prop(
        "string", "View ID from the latest observation.", "最新观察中的 view 标识。"
    )
    string = lambda en, cn: prop("string", en, cn)
    specs = [
        (
            "close",
            "bk_close",
            text(
                "Close the current sender's shared browser and all its tabs across chats. Keeps the saved profile and downloads. Does not reopen or return a screenshot. Use when asked to close the browser or when browser work is finished and the user does not need it left open.",
                "关闭当前发送者跨会话共享的所有标签页和浏览器，保留登录资料与下载文件。不重新打开，也不返回截图。用户要求关闭，或浏览器任务结束且无需保留窗口时使用。",
            ),
            {},
            [],
        ),
        (
            "dialog",
            "bk_dialog",
            text(
                "Inspect or respond to a JavaScript alert, confirmation, or prompt. Use when a page dialog blocks other tools.",
                "检查或处理 JavaScript 提示、确认或输入弹窗。页面弹窗阻碍其他工具时使用。",
            ),
            {
                "action": prop(
                    "string",
                    "Dialog operation.",
                    "弹窗操作。",
                    enum=["status", "accept", "dismiss"],
                ),
                "text": string(
                    "Optional response text for a prompt.", "输入弹窗的可选回复文字。"
                ),
            },
            ["action"],
        ),
        (
            "open",
            "bk_open",
            text(
                "Open a URL and return page state and, in auto mode, a screenshot.",
                "打开网址，返回页面状态；自动模式同时提供截图。",
            ),
            {
                "url": string(
                    "URL including scheme, such as https:// or file://.",
                    "带协议的网址，例如 https:// 或 file://。",
                )
            },
            ["url"],
        ),
        (
            "observe",
            "bk_observe",
            text(
                "Inspect the current page. Use vision/hybrid for graphics. Set region='list' to discover named page sections and scrollable panels, then use a returned v...:r... to inspect only that region's DOM. Does not scroll or wait for content.",
                "观察当前页面；图形控件用 vision/hybrid。region='list' 列出命名区域与可滚动面板，再填返回的 v...:r... 可只查看该区域的 DOM。不会自动滚动或等待内容。",
            ),
            {
                "mode": prop(
                    "string",
                    "auto, dom, vision, or hybrid.",
                    "auto 自动，dom 页面结构，vision 视觉，hybrid 混合。",
                    enum=["auto", "dom", "vision", "hybrid"],
                ),
                "labels": prop(
                    "string",
                    "auto (default): number reachable controls, including popup controls; suppress covered or unavailable markers. off: unmarked image. on: legacy unfiltered markers for diagnosis. Regional images stay unmarked.",
                    "auto（默认）：给当前可操作控件（含弹层内控件）标号，隐藏被遮挡或不可用控件的框；off：无框图片；on：旧版未过滤标记，仅用于诊断。区域观察图片仍不标号。",
                    enum=["auto", "off", "on"],
                ),
                "label_position": prop(
                    "string",
                    "One-observation override with labels='auto': auto prefers a clear roomy inside corner, then above with 2px border overlap; above prefers above with 2px border overlap. Both can try right/left/below if above and inside are unsuitable. inside stays inside. Equally clear inside corners prefer upper-left. Requests a fresh image; omit for WebUI default.",
                    "与 labels='auto' 配合，仅覆盖本次观察：auto 优先宽敞且不挡内容的内部角落，再尝试与上边框重叠2px；above 优先与上边框重叠2px。上方和内部均不合适时，两者可依次尝试右、左、下侧；inside 保持内部。内部角落同样清晰时优先左上。会请求新图片；省略则用 WebUI 默认值。",
                    enum=["auto", "above", "inside"],
                ),
                "marker_details": prop(
                    "boolean",
                    "Optional diagnosis for a too-small rectangle: true requests a fresh image and up to 40 markers' original, clipped, and painted bounds. Use labels='auto' without region. Default false; adds no waits.",
                    "可选的小框诊断：true 请求新图片，并返回最多40个标记的原始、裁剪后和实际绘制边界。使用 labels='auto'，不指定 region。默认 false，不增加等待。",
                ),
                "crop": prop(
                    "array",
                    "Optional [x,y,width,height] in viewport CSS pixels; returned pointer coordinates use the cropped image.",
                    "可选裁剪框 [x,y,宽,高]，单位为视口 CSS 像素；后续指针坐标使用返回的裁剪图片。",
                    items={"type": "integer"},
                    minItems=4,
                    maxItems=4,
                ),
                "region": string(
                    "Omit for the whole page; 'list' discovers regions; a latest v...:r... target narrows the DOM snapshot. Image stays viewport-wide unless crop is supplied.",
                    "省略表示全页；list 发现区域；最新 v...:r... 引用缩小 DOM 观察范围。图片仍为整个视口，可另设 crop。",
                ),
            },
            [],
        ),
        (
            "click",
            "bk_click",
            text(
                "Click an observed target once and inspect the resulting page. Use bk_pointer for image-only targets.",
                "单击观察到的元素，并检查结果页面。仅能通过图片定位的目标使用 bk_pointer。",
            ),
            {"target": target},
            ["target"],
        ),
        (
            "fill",
            "bk_fill",
            text(
                "Replace an input's entire contents. Does not submit it. Inspect returned state before the next action.",
                "替换输入框全部内容，不自动提交。下一步操作前检查返回状态。",
            ),
            {
                "target": target,
                "text": string("New full field contents.", "输入框新的完整内容。"),
            },
            ["target", "text"],
        ),
        (
            "select",
            "bk_select",
            text(
                "Choose a native dropdown option by its value or displayed label.",
                "按选项值或显示文字选择原生下拉框选项。",
            ),
            {
                "target": target,
                "value": string("Option value or visible label.", "选项值或可见文字。"),
            },
            ["target", "value"],
        ),
        (
            "press",
            "bk_press",
            text(
                "Press a key on the current page, e.g. Enter, Tab, Escape, Control+a. Focus a field first when needed.",
                "在当前页面按键，例如 Enter、Tab、Escape、Control+a。必要时先聚焦输入框。",
            ),
            {"view": view, "key": string("Key or key combination.", "按键或组合键。")},
            ["view", "key"],
        ),
        (
            "type",
            "bk_type",
            text(
                "Insert text at the current caret/selection without clearing the field or submitting. First focus the editor with bk_click or bk_pointer. Use bk_fill to replace an entire known field.",
                "在当前光标或选区处输入文字，不清空输入框，也不提交。先用 bk_click 或 bk_pointer 聚焦编辑器。替换已知输入框全部内容请用 bk_fill。",
            ),
            {
                "view": view,
                "text": prop(
                    "string",
                    "Text to insert, including Unicode.",
                    "要输入的文字，支持中文。",
                    minLength=1,
                ),
            },
            ["view", "text"],
        ),
        (
            "scroll",
            "bk_scroll",
            text(
                "Scroll the page or an observed panel and return a fresh observation.",
                "滚动整页或观察到的面板，返回新的页面观察。",
            ),
            {
                "view": view,
                "direction": prop(
                    "string",
                    "Direction.",
                    "方向。",
                    enum=["up", "down", "left", "right"],
                ),
                "pixels": prop(
                    "integer",
                    "Distance in CSS pixels; default 600.",
                    "CSS 像素距离，默认 600。",
                    minimum=1,
                    maximum=3000,
                ),
                "target": string(
                    "Optional latest v...:e... panel reference or v...:r... region target. Omit to scroll the whole page. Discover panels with bk_observe(region='list').",
                    "可选最新 v...:e... 面板引用或 v...:r... 区域引用。省略则滚动整页。用 bk_observe(region='list') 发现面板。",
                ),
            },
            ["view", "direction"],
        ),
        (
            "pointer",
            "bk_pointer",
            text(
                "Use the latest returned screenshot for click, hover, or drag. Coordinates are pixels in that image, including when cropped. Always observe an image first.",
                "根据最新返回的截图执行 click、hover 或 drag。坐标是该图片内的像素，裁剪图片也同样适用。必须先取得截图。",
            ),
            {
                "view": view,
                "action": prop(
                    "string",
                    "Pointer operation.",
                    "指针操作。",
                    enum=["click", "hover", "drag"],
                ),
                "x": prop("number", "Image x coordinate.", "图片内 x 坐标。"),
                "y": prop("number", "Image y coordinate.", "图片内 y 坐标。"),
                "end_x": prop("number", "Drag destination x.", "拖动终点 x。"),
                "end_y": prop("number", "Drag destination y.", "拖动终点 y。"),
            },
            ["view", "action", "x", "y"],
        ),
        (
            "tabs",
            "bk_tabs",
            text(
                "List tabs, open a new tab, switch to a listed tab, or close an exact tabId. Closing the last tab closes this browser and preserves the profile. Use bk_close to close all tabs at once.",
                "列出、创建、切换标签页，或按准确 tabId 关闭标签页。关闭最后一页会关闭浏览器并保留资料。用 bk_close 一次关闭所有标签页。",
            ),
            {
                "action": prop(
                    "string",
                    "Tab operation.",
                    "标签页操作。",
                    enum=["list", "new", "switch", "close"],
                ),
                "value": string(
                    "For new: URL. For switch/close: exact tab ID from list.",
                    "new 使用网址；switch/close 使用列表中的准确标签页 ID。",
                ),
            },
            ["action"],
        ),
        (
            "read",
            "bk_read",
            text(
                "Read visible page text, paginated. Omit target for the whole page; use an observed reference to narrow it.",
                "分页读取页面可见文字。不填 target 表示整个页面，也可用观察到的元素引用缩小范围。",
            ),
            {
                "target": target,
                "offset": prop(
                    "integer",
                    "Start character offset; default 0.",
                    "起始字符偏移，默认 0。",
                    minimum=0,
                ),
                "length": prop(
                    "integer",
                    "Characters to return, default 8000, maximum 16000.",
                    "返回字符数，默认 8000，最多 16000。",
                    minimum=500,
                    maximum=16000,
                ),
            },
            [],
        ),
        (
            "files",
            "bk_files",
            text(
                "List browser downloads; upload a real local file to a file input; or click a download link and save to an absolute path. Download must use an unused destination.",
                "列出浏览器下载；向文件输入框上传真实本地文件；或单击下载链接并保存到绝对路径。下载目标路径必须尚未存在。",
            ),
            {
                "action": prop(
                    "string",
                    "File operation.",
                    "文件操作。",
                    enum=["list", "upload", "download"],
                ),
                "target": target,
                "path": string(
                    "Absolute local file path, required for upload/download.",
                    "本地文件绝对路径；upload/download 必填。",
                ),
            },
            ["action"],
        ),
    ]
    return [
        (
            action,
            name,
            desc,
            {
                "type": "object",
                "properties": props,
                "required": required,
                "additionalProperties": False,
            },
        )
        for action, name, desc, props, required in specs
    ]
