# 当前交接

更新日期 2026-12-06。

## 当前进度

- P0 第一轮迭代（2026-12-06，只读 + 骨架，不做提交）已在本地完成：执行层用 blueforst 插件 + 自愈 CLI，面板层用本仓库 pilot，Python educoder-cli 做对照和兜底；新增 `app/educoder_adapter.py`（四个只读接口）、`/api/view` 里的头歌三级清单、勾选 UI 和选择计算、平台账号登记表；授权 MIT、保留出处；待评审算完成、默认重试 12 次、图像题只传文本这三处不照搬，按 Muse 规则来。测试见 `tests/test_educoder_adapter.py`，本地回归全过后才算本轮完。未推 GitHub，等 Codex 权限开了再推。
- 工作区交接入口和原有资料索引已建立。
- 服务器已有真实私有试点，可通过 SSH 隧道访问。已验收自有 Python 题的真实 DSH 会话、测试结果与持久回执。
- 旧模拟试点独立运行。正式 HTTPS 和备案最终结果待核实。

## 下一项工作

1. 从 [STATUS.md](STATUS.md) 和[复跑与验收](docs/复跑与验收.md)读取真实回执。在本地运行 `python -B -m unittest discover -s tests -v` 检查站点登录、任务归属、去重、额度、取消和旧数据迁移。
2. 新版私有试点的邀请、密码、双身份隔离、真实单项与批量、额度和运行中取消已验收。项目所有者可在私有面板创建协作者、设置额度和停用用户。短信真实发送需配置已审核的腾讯云短信应用，见[试点操作与部署](app/README.md)。
3. 用户将自行完成头歌和 PTA 的真实平台授权接入。获得平台认可的授权后，优先通过私有服务器只读核对一门课和一项作业。正式域名已后置。
4. GitHub Actions 与 Edge 私有验收均已跑通，见 [状态](STATUS.md) 和[实测回执](docs/复跑与验收.md#2026-12-05-私有浏览器验收)。下一次服务变更按 [发布与回退说明](docs/发布与回退.md) 操作。
5. P1 单关提交等用户在主聊里确认 P0 第一轮后才开始，准备改：`app/educoder_adapter.py` 加 `submit`（save_code + game_build + 轮询，game-directed，满分不交，交完复核登记分）、`/api/educoder/selection/preview` 服务端预览、单关重试；不碰 P0 已过的只读接口和自有题评分器。

新聊天可用以下指令接手。

> 请先读根目录的 AGENTS.md、HANDOFF.md 和 STATUS.md，再结合我这次的请求继续头歌项目。
