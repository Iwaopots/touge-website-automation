# 迭代方案 — 从“手工打通一轮”到“一键完成作业”

2026-12-06。最终目标：面板上一键完成作业（选课 / 作业 / 关 → 执行 → 实时看分），DSH 做题，Muse 只做调度与核对。

## P0 — 下一轮必须做

### P0-1 启动自检 fail-fast（已做两项，余一项）

- 已做（本轮）：launch-live.sh 网络 ensure 段（DNS，备份 `.before-dns-ensure-20261206`）；start-live.sh /native/v1 fail-fast 检查（备份 `.before-native-check-20261206`）。验证：bash -n 通过、读回在位、现状稳态、容器未重起。
- 待做：check-live 加 agent-model 校验（DSH_EDUCODER_TASK_PROVIDER 须是 opencode-go，DSH_EDUCODER_TASK_MODEL 须是 deepseek-v4.1-flash；否则拒绝启动）。
  - 改：`/opt/touge-collab-live/check-live`。
  - 验：用临时 env 文件测，缺失 / 错误值时 exit 非 0，正确值时 exit 0；不动 live.env。

### P0-2 queue_sync 回归测试

- 新 `tests/test_queue_sync.py`：resolve_plugin_accounts 按 user_id 映射；无映射拒绝 POST 留队；load_cookie_file 处理 #HttpOnly_、raw name=value、普通 Netscape 三种；mark_handed_off 清 error。
- 只加新文件，不动现有逻辑。
- 验：`python -B -m unittest discover -s tests -v` 全过（待用户确认后跑，见自审受限说明）。

### P0-3 目录暴露 kind，manual 关入队前就标出来

- 改：服务器 `/opt/touge-real-pilot/educoder_catalog.py`（同步时进仓库 `app/educoder_catalog.py`）。cache_task_context 已算 kind（code / choice），补 environments 检查——只有 tab_type 3（图形化）且无 choice 信号 → kind=manual；preview 里 blocked 原因写“图形化任务，需 VNC / 浏览器路线”。
- 验：a25 只读扫描（不提交），preview 里 manual 关带 blocked 原因；单元测试补 kind 判定。

## P1 — 本轮之后

### P1-1 图形化任务 VNC 路线常态化

- 起点：本轮 agent 自写 vnc_run.mjs（解析 3MB 帧缓冲、处理矩形更新），在 VM 里跑 gdb 得答案——这是图形化任务的迭代起点。
- 做：整理成 DSH skill / 参考实现（`docs/VNC_GRAPHICAL_TASKS.md` + 参考客户端），manual 关一键转 VNC 任务；面板 manual 关显示“转 VNC”入口。
- 验：fixture 图形任务走通一次（不碰学生账号）。

### P1-2 登记分读取

- 调研成绩册页读取（浏览器复核或接口），回执补 registered_score；未建成前保持 NULL + 人工核对，绝不猜 0。

### P1-3 接线一张图 + 验收单

- 把容器网络、nft、桥接、relay、DSH 配置收进 CHANGES 附录 + 启动脚本自检（P0-1 的延续）；以后改接线先改图再动手。

### P1-4 GitHub 同步

- 分支 `p2-server-live-source`（见 `SYNC-PLAN-20261206.md`），合入后服务器只同步、不再手改。

### P1-5 健康监控接告警通道

- 磁盘 85%+、服务 failed 时告警；通道等用户定（目前只有日志）。

## P2 — 以后

### P2-1 批量一键

- 整课 / 整作业一键入队 + 进度看板（preview / enqueue / queue API 已有一半）。

### P2-2 选择题真机验证、图片题附件 + 读回验证

- submit_choices 走一次真机；图片题必须带图 + 读回验证（教训：纯文本过不了图比对）。
