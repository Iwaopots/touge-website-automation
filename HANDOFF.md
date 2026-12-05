# 当前交接

更新日期 2026-12-06。

## 当前进度

- P0 第一轮迭代（2026-12-06，只读 + 骨架，不做提交）已推上 GitHub：分支 `p0-readonly-educoder-adapter`，PR #2（未合并）。执行层用 blueforst 插件 + 自愈 CLI，面板层用本仓库 pilot，Python educoder-cli 做对照和兜底；新增 `app/educoder_adapter.py`（四个只读接口）、`/api/view` 里的头歌三级清单、勾选 UI 和选择计算、平台账号登记表；授权 MIT、保留出处；待评审算完成、默认重试 12 次、图像题只传文本这三处不照搬，按 Muse 规则来。
- P1 第二轮迭代（2026-12-06，单关提交）本地完成、待推：`app/educoder_adapter.py` 加 `submit_single_task` / `submit_choices`（game-directed，满分/待评审/迟交登记 0 拒绝，轮询 2 秒×30 秒，超时报 unknown 不重交，重试上限 2 次）；`app/pilot.py` 加 `educoder_receipts` 回执表、`/api/educoder/preview`、`/api/educoder/submit`；`app/index.html` 加单关“执行这关”按钮和回执显示；新增 `docs/BLUEFORST_INTEGRATION.md` 和 `app/blueforst_bridge.py`（对照表和映射，版本 0.2.10、提交 ea777ee）。测试 51 项全过。分支 `p1-single-submit`，draft PR 以 `p0-readonly-educoder-adapter` 为 base。
- 工作区交接入口和原有资料索引已建立。
- 服务器已有真实私有试点，可通过 SSH 隧道访问。已验收自有 Python 题的真实 DSH 会话、测试结果与持久回执。
- 旧模拟试点独立运行。正式 HTTPS 和备案最终结果待核实。

## 下一项工作

1. 从 [STATUS.md](STATUS.md) 和[复跑与验收](docs/复跑与验收.md)读取真实回执。在本地运行 `python -B -m unittest discover -s tests -v` 检查站点登录、任务归属、去重、额度、取消和旧数据迁移。
2. 新版私有试点的邀请、密码、双身份隔离、真实单项与批量、额度和运行中取消已验收。项目所有者可在私有面板创建协作者、设置额度和停用用户。短信真实发送需配置已审核的腾讯云短信应用，见[试点操作与部署](app/README.md)。
3. 用户将自行完成头歌和 PTA 的真实平台授权接入。获得平台认可的授权后，优先通过私有服务器只读核对一门课和一项作业。正式域名已后置。
4. GitHub Actions 与 Edge 私有验收均已跑通，见 [状态](STATUS.md) 和[实测回执](docs/复跑与验收.md#2026-12-05-私有浏览器验收)。下一次服务变更按 [发布与回退说明](docs/发布与回退.md) 操作。
5. P2 批量 + 权限 + 定时在 P1 的 draft PR 之后开始，准备改：面板入队写 blueforst 的 `queue.sqlite`（同一张表取任务，去重键是站点身份 + 头歌账号 + 作业 + 关卡）、批量选择计算服务端化、协作者额度按批结算、定时任务按账号隔离、单关重试走回执；不碰 P1 已过的单关提交和只读接口。

新聊天可用以下指令接手。

> 请先读根目录的 AGENTS.md、HANDOFF.md 和 STATUS.md，再结合我这次的请求继续头歌项目。
