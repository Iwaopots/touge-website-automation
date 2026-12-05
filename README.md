# 头哥网站自动化

面向协作者的头歌 / PTA 作业面板。服务器上的 DeepSeek Harness（DSH）负责执行，网站管理邀请、任务、额度和回执。

目前在私有服务器上验收了真实 DSH 自有 Python 题、账号密码登录、双身份隔离、任务去重、额度和执行中取消。头歌与 PTA 的平台授权仍由项目所有者完成。正式域名与 HTTPS 待验收。

| 位置 | 用途 |
| --- | --- |
| [app/](app/) | Python 服务、浏览器面板、模型转发与短信适配 |
| [app/README.md](app/README.md) | 私有试点操作、SMS 配置和域名交付 |
| [部署文件](app/touge-real-pilot.service) | 独立站点和[模型转发服务](app/touge-real-model.service) |
| [AGENTS.md](AGENTS.md) | 协作范围与验收口径 |
| [HANDOFF.md](HANDOFF.md) | 当前交接与下一步 |
| [ROADMAP.md](ROADMAP.md) | 目标架构与分阶段验收 |
| [复跑与验收](docs/复跑与验收.md) | 已完成的服务器测试和真实回执 |
| [发布与回退](docs/发布与回退.md) | 发布前核对、状态库备份与版本回退 |

仓库内容包括应用源码和部署定义。服务器继续使用独立的受保护配置、现有 DSH 运行时和 SQLite 状态库。

## 本地回归

在仓库根目录执行以下命令。

```bash
python -B -m unittest discover -s tests -v
```

测试使用临时数据库和执行替身，覆盖任务与额度规则、身份隔离、取消竞态、短信码一次性校验和旧回执迁移。真实模型和部署验收见 [复跑与验收](docs/复跑与验收.md)。
