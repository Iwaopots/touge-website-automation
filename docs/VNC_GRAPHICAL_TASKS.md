# VNC 图形化任务 — 可复用客户端

日期：2026-12-06。状态：参考实现 + 离线 fixture 验证通过；真机试点待下一轮。
设计稿见 `docs/GRAPHICAL-DESIGN.md`（两条 lane，一个状态机）。

## 从哪来

a25 何青钰 4288087「第二次进程切换过程分析」那一轮（DSH 会话
a13d6253，约 66 分钟，182 步 / 201 调用），agent 自主写了这套客户端
并用它在 VM 里跑 gdb 得答案、0→300（平台两次独立重读确认，过程见
`TEST-a25-20261206.md` 第 363–368 行附近）。当时文件落在 live 工作区
的任务目录里（`EduCoder/tasks/935dcdbb-…-1f11a45d-…/`），是一次性脚本。
本轮把它原样沉淀成可复用能力：测试记录里叫它 `vnc_run.mjs`，磁盘上的
真名是 `vnc_client.mjs` + `vnc_action.mjs` + `core_des.mjs`，以磁盘为准。

## 文件（两份，一致）

- 服务器参考副本：`docs/vnc_client.mjs`、`docs/vnc_action.mjs`、
  `docs/core_des.mjs`（只读参考，不直接跑）。
- live 实例工具路径：`/srv/educoder-live/workspace/EduCoder/tools/` 下
  同名三文件（容器内 `/workspace/EduCoder/tools/`），DSH agent 下一轮
  直接引用。另有 `tools/test_vnc_fixture.mjs`（离线自检，见下）。

对参考副本只做了一处改动：在 `vnc_client.mjs` 末尾加了
`export { Vnc };`，让 fixture 测试能直接 import 这个类；协议逻辑、
握手、帧解析、输入编码一字未动。

## VNC 地址格式（实测，别猜）

- 图形题 tab_type=3 的 `start.json` 返回的是一个 **noVNC 网页**，不是
  裸 RFB 地址：`https://<实例>.vnc.educoder.net/vnc_lite.html`（实测
  a18 4288065，2026-11-16）。
- 任务详情 JSON 里的 `vnc_url` 只是布尔值 `true`，不是地址；真实地址
  只在 `start.json` 里。
- 客户端的取法（`vnc_client.mjs` 的 `loadConfig`）：读 `vnc.json` 的
  `link_url`，取其中的 `password` 参数和 `path` 参数（默认
  `websockify`），拼成 `ws://` / `wss://<host>/<path>` 再连。
- **vncdotool 只会裸 TCP RFB，接不上**，必须走 websockify 桥接或支持
  RFB-over-WebSocket 的客户端（就是这套）。CLI 测试夹具里的
  `vnc://example.invalid:5901` 是假数据，别当成平台真实格式。
- CLI 的 WebSSH 客户端遇到这个地址会直接报“不支持的 WebSocket 地址”
  （scheme 不是 ws/wss），别用它连 VNC。

## 客户端能力（`vnc_client.mjs`，193 行，Node 24）

- 握手：RFB 3.8 版本协商；安全类型 None（1）或 VNC 认证（2，DES，
  `core_des.mjs`，noVNC 的 DES 实现）；共享标志；ServerInit 读宽高。
- 帧缓冲：SetPixelFormat 32bpp 真彩；SetEncodings 只 Raw；处理
  FramebufferUpdate（Raw、CopyRect、DesktopSize；光标伪编码会停下
  报错，不静默跳过）、SetColourMap、Bell、ServerCutText。
- 输入：`key` / `tap` / `typeText`（只 ASCII，`\n`、`\t` 有映射）、
  `pointer` / `click` / `ctrlAlt`。
- 截图：`screenshot(path)` 经 sharp 写 PNG（RGB 转换按 shift16 小端）。
- 依赖：`./core_des.mjs`（同目录）、sharp（容器内 `/runtime/node_modules`）。
  只在容器里跑，别在宿主机上直接 node 它（宿主机没有 `/runtime`）。

## 动作驱动（`vnc_action.mjs`，23 行）

读一个 plan JSON，流程：连 VNC → 全量请求 → 等初始帧 → 可选初始截图 →
按顺序执行 actions → 可选终截图。action 类型：

```json
{"cfg": "vnc.json", "initialWait": 4000, "initialShot": "start.png",
 "actions": [
   {"type": "shot", "path": "s1.png", "wait": 3000},
   {"type": "text", "text": "gdb /path/to/prog\n", "delay": 25},
   {"type": "key", "keysym": 65293},
   {"type": "combo", "mods": [65513], "keysym": 99},
   {"type": "click", "x": 120, "y": 40, "button": 1},
   {"type": "move", "x": 10, "y": 10},
   {"type": "sleep", "ms": 1000},
   {"type": "refresh", "wait": 3000}
 ],
 "finalShot": "end.png", "finalWait": 3000}
```

keysym 是 X keysym 数值（`0xff0d` 回车、`0xffe3` 左 Ctrl 等）。

## 离线验证（已跑通）

`tools/test_vnc_fixture.mjs`：在容器内跑，不碰真实平台、不碰账号。

```sh
podman exec educoder-live node /workspace/EduCoder/tools/test_vnc_fixture.mjs
```

它用一个 stub WebSocket 喂合成的 RFB 握手（3.8 + None 认证 +
ServerInit 4×2）与一个 Raw 矩形更新，断言：

1. 握手完成，宽高读对（4×2）；
2. 帧缓冲像素与喂入的矩形一致；
3. 按键 / 指针消息按 RFB 编码发出；
4. sharp 截图写出正确尺寸的 PNG。

这证明客户端的握手、帧解析、输入编码、截图四段在离线是通的。
**不证明**真机握手——那一段在 a25 那轮已经真机跑通过（见上）。
下一轮真机试点（mysh 4288088）时，先在 fixture 里跑一遍，再上真机。

## 已知 quirks

- 客户端把版本串 RFB 003.008 用 parseFloat 算成 3.008，所以
  version >= 3.8 的分支永远不走，不读 SecurityResult。这与 a25
  那轮真机行为一致（当时就是这么跑通的）；fixture 测试也按这个
  顺序喂数据。如果以后某台服务器真的发 SecurityResult，握手会对
  不齐（宽高读成 0），修法是按 3.8 无条件读一次 SecurityResult，
  不要改别的。
- handleMessages 遇到光标伪编码（-239/-240）会停下报错，不静默
  跳过；遇到未知编码直接抛错。真机上如果卡在这里，先看是不是
  服务器发了光标更新。

## 使用约定

- manual 关一键转 VNC 任务时，plan JSON + 帧快照 + 输入日志 + 命令
  输出进回执附件；没有证据的图形化通过不认。
- 每关评测次数是硬预算（与代码题同一笔账），超了停。
- VNC 里真跑了就是真跑了；某一步是本地算好再放进去的，按项目规矩
  原样写进回执，不让人误以为全程手敲。
- 一次只一个窗口/会话在 educoder.net 上动手（同站互锁）。
