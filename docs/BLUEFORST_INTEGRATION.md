# blueforst 融合对照：面板层 × 执行层

本仓库（`touge-website-automation`，面板层）加 blueforst 的
`dsh-toolkit-educoder`（执行层），合起来才是完整的头歌自动化。
两个项目本来就是上下游：本仓库 `app/model_relay.py` 就是从
blueforst 的 DSH 扩展源码派生的（见 `THIRD_PARTY_NOTICES.md`）。

## 上游实测信息（GitHub 连接器实读核对过，不是只看摘要）

- 仓库：`blueforst/dsh-toolkit-educoder`
- 插件：`@forst/dsh-educoder` 0.2.10
- 核对的提交：`ea777ee40010c5453047c083d7672b8288f27171`
- 授权：MIT。自编插件和接入脚本按 MIT 授权，`NOTICE.md` 保留第三方授权。
- 插件本体在 `plugins/educoder/`：`index.js`、`agent.js`（约 49KB）、
  `client.js`（约 108KB，EduCoder 协议客户端）、`worker.js`、
  `scheduler.js`（约 27KB，队列调度）、`accounts.js`、
  `cli-workspace.js`、`cli/`（自愈 CLI）、
  `skills/educoder-cli/SKILL.md`。
- 部署、凭据隔离、验收记录、作业准确率实测和 `go-model-relay`
  在 `deploy/educoder/` 下，`go-model-relay` 就是我们
  `model_relay.py` 的上游。

## 对照表：我们这边每个概念对应 blueforst 的真实文件和接口

| 我们这边 | blueforst | 真实文件 / 接口 |
| --- | --- | --- |
| 面板任务（一关） | 队列任务 | `queue.sqlite` 任务记录，`plugins/educoder/scheduler.js` |
| 账号与队列存储 | `accounts.sqlite` / `queue.sqlite` | `plugins/educoder/accounts.js`、`scheduler.js` |
| `adapter.list_courses` | `courses` | `plugins/educoder/cli/educoder.mjs courses` |
| `adapter.list_homeworks` | `homeworks` | `plugins/educoder/cli/educoder.mjs homeworks` |
| `adapter.get_task` | `inspect` | `plugins/educoder/cli/educoder.mjs inspect` |
| `adapter.get_score`（分数重读） | `inspect` | 同上，分数以重读为准 |
| 读远程代码 | `read-file` | `plugins/educoder/cli/educoder.mjs read-file` |
| 提交代码 | `save-file` + `evaluate` | `plugins/educoder/cli/educoder.mjs save-file` / `evaluate` |
| 提交选择题 | `submit-choices` | `plugins/educoder/cli/educoder.mjs submit-choices` |
| 虚拟机终端 | `terminal` | `plugins/educoder/cli/educoder.mjs terminal` |
| 浏览器兜底 | `browser` | `plugins/educoder/cli/educoder.mjs browser` |
| 图像题附件 | `images`（最多内联 16 张参考图） | `plugins/educoder/cli/educoder.mjs images` |
| 自愈 CLI | `doctor` / `cli-diff` / `cli-restore` / `.baseline` | `plugins/educoder/cli/` |
| 提交回执 | `queue.sqlite` 里的任务记录 | `plugins/educoder/scheduler.js` |
| 凭据隔离注入 | `ctx.shellEnv` 隔离注入（只在 EduCoder 工作区内） | `plugins/educoder/index.js`、`cli-workspace.js` |
| SKILL.md 注入 | 工作区自动同步 | `plugins/educoder/skills/educoder-cli/SKILL.md` |
| 模型转发上游 | `go-model-relay` | `deploy/educoder/go-model-relay` |
| 协议客户端 | EduCoder 协议客户端 | `plugins/educoder/client.js` |
| 常驻会话 | SessionController（24 小时复用） | `plugins/educoder/agent.js`、`worker.js`，P3 再接 |

命令形态和状态映射的落点是 `app/blueforst_bridge.py`
（`build_cli_command`、`panel_task_to_queue_task`），只拼不跑；
测试在 `tests/test_blueforst_bridge.py`。

## 一条规则：不搞两套队列

面板任务库和 blueforst 队列是同一套任务的两面，不搞两套队列
各跑各的。面板一关对应 blueforst 队列一项，面板一批次对应
blueforst 一次一键通关。真正的 `queue.sqlite` 对接在 P2 做，
这里先把映射和状态定死。

状态映射写死在 `app/blueforst_bridge.py` 的 `STATUS_MAP` 里：
他们的 `pending_review` 到我们这边是 `blocked`（需复核），不是
完成；`full` 的跳过，不执行、不扣额度。

## 三处不照搬（按 Muse 规则来）

1. 待评审 `pending_review` 不算完成：要交完复核登记分，内容分和
   登记分分开记，迟交首交内容满分也可能登记 0，只能等老师改。
2. 默认重试 12 次太高：P1 单关提交最多 2 次尝试（重交 1 次），
   再失败就停，不盲目重试。
3. 图像题只传文本实测失败：图像题必须传图附件（前 16 张），
   不能只传文本。Matplotlib 子图绘制那次就是教训：代码编译过，
   图像比对失败 0/1，补齐读图后三次评测仍未通过。

另外不照搬的：它的模型路由（官方 deepseek-flash）。

## 架构方向：插件主导，pilot 变薄（P1 定死，P3 执行）

从 P1 起，DSH 插件（blueforst）是主导，pilot 变薄。提交只走
`adapter` + `blueforst_bridge` 这条路；pilot 只留网关、SQLite、
额度、取消、回执这几件，不再加新的执行逻辑。

P1 没有动、也没有重构 `run_dsh` 那条执行路径和
`model_relay.py` 的转发逻辑。P3 时再切：执行切到插件的
SessionController，`model_relay` 由 blueforst 的 `go-model-relay`
接替，pilot 的 `run_dsh` 到时再拆。清理单独做一轮，不在本轮
和 P1 的改动撞文件。

## 后续章节（P2、P3，不在本轮动手）

### P2：面板队列与 queue.sqlite 的真实对接

- 面板入队写 `queue.sqlite`，blueforst 调度器从同一张表取任务；
  去重键是站点身份 + 头歌账号 + 作业 + 关卡。
- 额度、取消、单关重试都在同一张表上结算，不再各算各的。
- `doctor` / `cli-diff` / `cli-restore` 的命令形态在 P1 已定死，
  P2 对着真实 CLI 逐条核对。

### P3：SessionController 和部署配方

- 接 SessionController 常驻会话（24 小时复用，做完回 idle 不销毁），
  工具限定只在自动做题回合内，`workspace-write` + `never`。
- 部署按 blueforst 的隔离验收走：替身模型 + 凭据隔离补丁
  （`credential-boundary.patch.yml`）+ smoke，再开真实账号；
  真实账号单独实例、单独卷、单独回环端口，不和试点混在一起。
