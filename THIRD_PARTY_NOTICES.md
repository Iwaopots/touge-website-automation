# 第三方许可

`app/model_relay.py` 和 `app/opencode-go.example.yml` 来源于 blueforst 的 DSH 扩展源码，保留其 [MIT 许可](licenses/dsh-toolkit-MIT.txt)。模型转发器已增加独立试点的端口配置和最高推理档支持。

blueforst/dsh-toolkit-educoder（DSH 插件 `@forst/dsh-educoder` 0.2.10，MIT）是 P0 结合版的执行层来源：借鉴自愈 CLI 结构、SessionController 常驻会话、凭据隔离补丁、队列去重、SKILL.md 注入方式、隔离验收脚本，保留出处和本文件。以下三处不照搬，按 Muse 规则来：待评审 `pending_review` 不算完成；默认重试 12 次太高；图像题只传文本实测失败，必须传图附件。

DeepSeek Harness 运行时由部署环境提供。
