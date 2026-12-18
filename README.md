# BrowserKit 1.1.4 · 浏览器工具与只读直播

Give an AstrBot agent a persistent Chrome browser. The agent can read page structure, inspect images, use numbered controls, interact with a canvas, scroll, fill forms, manage tabs and transfer files. English and Simplified Chinese tool descriptions are included. BrowserKit works independently of GoalKeeper. A vision-capable provider is needed for screenshot-based actions.

## Install

Use the BrowserKit ZIP in the AstrBot plugin manager. Enable it for the desired conversations/personas and allow the browser tools. BrowserKit targets AstrBot 4.26.5–4.x and Python 3.11 or later. The packaged Linux runtime installer supports x86-64 and ARM64. Install a system Chrome or Chromium; the default is a visible browser on the AstrBot user's display.

From the installed plugin directory, as the **same Linux account as AstrBot**, run:

```sh
python3 setup/install_runtime.py --skip-browser-download
```

This installs the verified agent-browser 0.39.1 executable into `~/.local/bin`. Existing BrowserKit users with that runtime can skip this step. In the WebUI, set **Chrome executable** (for example `/usr/bin/google-chrome`), leave **launch mode** at `minimal`, select the prompt language, and reload. Ask the bot to open a page. `/browserkit status` shows the plugin version and session settings. Keep the AstrBot data directory when upgrading to preserve existing per-sender profiles. BrowserKit does not require an additional model API key.

For a separate virtual screen, install Xvfb, xauth and Openbox on a Linux host with user systemd. Run the installer with both `--skip-browser-download` and `--install-display-service`; select **virtual** in the WebUI. Otherwise the desktop session must supply AstrBot's display environment. The live viewer captures the web page only in either display mode.

## Browser use

One sender shares their Chrome profile and tabs across private chats and groups within the same platform instance. Other senders use separate profiles. Chat histories do not move between groups. After a private login or a chat handoff, ask the bot to observe the currently open page. An already accepted action may finish when another chat takes over; older queued actions do not regain control.

- `/browserkit close`: close your browser and retain its profile and downloads.
- `/browserkit keep` / `auto`: suspend / restore the configured idle cleanup for your browser. Idle cleanup defaults to off.
- Leave **Screenshot labels** on Auto for numbered, reachable controls. Use **Number badge position** for placement preferences. The model can request an unmarked image or a close crop; a crop does not change the browser viewport.
- Downloads and permitted file uploads use the filesystem of the AstrBot process. Give these tools only to the personas/users you intend to have that access. Profiles separate browser sessions, not OS permissions.

## Prompt caching

BrowserKit supplies one fixed guide in the selected language when the model has direct access to BrowserKit tools. The tools follow a consistent order regardless of plugin load order. Tabs, page state, screenshots and broadcast links stay out of the guide. When Agent Desk reserves the browser for a worker, the worker receives the guide and the main model keeps its own instructions. Changes to permissions, routing or language can change the request prefix.

## Optional live viewing

Install **BrowserKit Relay 1.1.1** on a separate machine and follow its README to give it a public HTTPS origin. In the plugin WebUI set **Relay public HTTPS origin**, the matching **publisher secret** (or set `BROWSERKIT_PUBLISH_KEY` in AstrBot's environment), and **Broadcast group browser tasks**. Reload. Broadcasting is off by default; ordinary browser use needs no relay. Use a dedicated origin, not a URL path. Only a loopback address may use plain HTTP for local use.

The first eligible browser tool in a group task opens one broadcast and announces its watch link in that group. On QQ (OneBot/aiocqhttp) it sends **one merged-forward card**: the title is **群聊的聊天记录** and the preview line is **BrowserKit: 我正在使用浏览器**. Inside are two entries from the bot: the usual localized announcement and the complete watch URL by itself. Other platforms retain a single text announcement. A QQ bridge that ignores custom preview fields may display its own summary. An inherited tab stays private until the task opens a web page itself or the owner sends **`/browserkit broadcast share`** in that task's group after observing the tab. The broadcast follows observed HTTP(S) pages in tabs shared by that task. Switching to another existing tab does not automatically share it. Private chats never announce or start a broadcast.

**`/browserkit broadcast stop`** stops your broadcast from group or private chat without closing Chrome. Use it *before* physically logging in or displaying private information in an already shared tab. A private browser-tool handoff, a newer task taking browser control, task completion, browser closure, or plugin shutdown ends the old room. Ordinary chat alone is not a browser handoff. Ending a broadcast does not retract images somebody has already seen or saved.

Anyone with the live link can watch, including people it is forwarded to. Links expire after at most 30 minutes, are not reusable after room closure, and are never publisher credentials. The relay sees the page pixels. The viewer has no keyboard, mouse, audio, address bar, file access, recording or replay. Links are posted only once per task; a relay outage stops live viewing, not the browser task. The title follows the plugin language.

Watchers see a read-only strip of the tabs this task shared, with the current tab highlighted. Inactive tabs retain their **last shared title**; private or inherited tabs do not appear until explicitly shared. Switching to an unshared page clears the picture and strip. Up to 32 shared tabs can be shown, including the active one. These are viewer labels, not Chrome controls. A sender has one browser per platform instance: different senders can broadcast independently in different groups; a newer browser task from the **same** sender supersedes its older task and invalidates its link.

| Image quality | Width ceiling | JPEG quality | Average JPEG/frame* |
| --- | ---: | ---: | ---: |
| Low | 960 px | 58 | 35 KB |
| Medium (default) | 1,280 px | 72 | 59 KB |
| High | 1,600 px | 82 | 76 KB |

*Decimal KB; ten local Chromium captures: form, article, table, large illustration and gallery, each at 1280×800 and 1600×1000. Actual size depends on content and viewport. Same encoder settings as 1.0.0; smaller viewports are not enlarged. Tab and cursor messages and network overhead are outside these figures.*

**Broadcast FPS** is a separate integer from **1 to 30** (default **5** at every quality). It is a maximum capture cadence, not a promise of that many new frames. The old 100 MB/10-minute quota and Low pacing are removed. Unchanged pictures are mostly skipped; no spectators means no capture. Raising FPS costs more CPU and upload on changing pages. Browsing takes priority; frames can pause during operations or unavailable pages. The host sends one stream regardless of viewer count; the relay serves one copy per viewer.

The spectator cursor tracks observed pointer events and the visible centers of controls used for fill/select/type/keyboard actions; coordinate gestures use their mapped CSS positions. The receiver animates between known positions (about 70–135 ms), independently of image FPS. The rounded arrow has a Dodger Blue glow. On clicks it finishes its slide, then tilts clockwise and counterclockwise twice around its tip. Other targeting cues only move it. Switching between shared tabs parks the currently drawn cursor; the next action slides from there. Clearing an unshared page or ending the room clears the cursor. The viewer respects the device’s reduced-motion preference. There is no synthetic mouse input, focus change, page overlay, or wait in the bot's action path. An action without reliable geometry (for example an inaccessible nested frame) will not place a new cursor. When a link navigates quickly, its cue belongs only to the old page.

**Upgrade from v1.0.0 or v1.1.0:** upgrade the relay **first**, then update the BrowserKit ZIP and reload the plugin. Keep your hostname, publishing key, profiles, and browser settings. Start a new task and open its new link. Relay 1.1.1 supports click-specific feedback with plugin 1.1.4. If you already run Relay 1.1.1, update only the plugin. The new relay also accepts 1.0/1.1.0 publishers, and the plugin can still stream to a 1.1.0 relay using its older cursor format. Standard whole-host Caddy rules need no change. Path-specific proxies must forward WebSocket upgrades for `/v2/publish` as well as `/v1/view`.

## 中文快速开始

在 AstrBot 插件管理中安装本 ZIP，启用插件和所需工具。Linux 下使用运行 AstrBot 的同一账号，在插件目录执行上面的安装命令；已有 0.39.1 后端可跳过。填写系统 Chrome 路径，选择提示词语言并重载。同一平台实例内，一个用户在私聊和不同群中共用浏览器资料。关闭窗口可用 `/browserkit close`，不会清除登录资料。

**提示词缓存**　模型可直接操作浏览器时，BrowserKit 按固定顺序提供可用工具，并使用所选语言的固定操作指引。页面状态、标签页、截图和直播链接不会写入这段指引。分工助手将浏览器专门分配给子智能体时，只有对应的子智能体收到浏览器指引。更改语言、工具权限或分工方式可能影响缓存命中。

可选直播需另行安装独立中继，配置 HTTPS 根地址、发布密钥，并开启“群任务只读直播”。QQ群（aiocqhttp）只发一张合并转发卡片，卡片标题为“群聊的聊天记录”，预览行为“BrowserKit: 我正在使用浏览器”。卡片里第一条是原公告文字，第二条是完整观看链接。部分协议端会自行生成卡片预览。其他平台仍发一条文字公告。此前在私聊使用的标签页默认不公开；需要时在当前任务的群中观察页面后发送 `/browserkit broadcast share`。手动输入私密资料前，请先发送 `/browserkit broadcast stop`。持有链接即可观看，无法控制浏览器。若已使用 1.1.1 中继，只需升级插件。无需重配域名、发布密钥或浏览器资料。画质沿用原来的宽度与 JPEG 参数，Low/Medium/High 参考平均每帧约 35/59/76 KB；1–30 FPS 单独设置，默认 5，已取消原来的十分钟流量上限。观众只能看当前任务共享过的标签页，活动页会高亮；不同发起人可并行直播，同一发起人在另一群的新浏览器任务会接管其原浏览器并结束旧直播。指针在观众端快速滑动，不移动真实鼠标；没有可靠坐标时不猜测。

观众端的圆角箭头带道奇蓝色外发光。点击目标时先滑到位，再顺时针、逆时针摆动两轮。悬停或输入只移动；切换已共享标签时停在原处，下次操作从这里继续。
