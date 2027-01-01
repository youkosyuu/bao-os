# 内置 CLI 接入核对

查阅日期为 2026-12-29。各接入文件记录了命令参考、安装和登录说明的网址。2026-12-29 已用真实工具试问 Claude Code、Codex CLI 和 Antigravity，记录见 [本机试问记录](local-cli-smoke.md)；其余五款未实测。自动测试使用本地演示程序。

| 接入 | 命令核对 | 当前执行条件 |
| --- | --- | --- |
| Claude Code | `-p`、`--output-format`、`auth status` | 用 `auth status` 探测登录。提问只开放读文件和上网查资料的工具，不带用户自己的设置和 MCP。编辑使用 `acceptEdits` 和限定的文件工具。[命令参考](https://code.claude.com/docs/en/cli-reference) |
| Codex CLI | `exec --sandbox read-only --skip-git-repo-check -`、`login status` | 用 `login status` 探测登录，无法据此确认 `hasCredits == false`。编辑使用 `workspace-write`。[执行命令](https://learn.chatgpt.com/docs/developer-commands) [登录状态](https://learn.chatgpt.com/docs/cli/reference) |
| Antigravity | `--print`、`--sandbox`、`login --status` | 用 `login --status` 探测登录。根据官方命令参考，命令使用会话设置 `--settings` 关闭额外积分（`useG1Credits:false`）。提问时用 `permissions.deny` 禁止 `write_file(*)` 和 `command(*)`：非交互运行默认可能是自动模式，不写明就会直接改当前文件夹里的文件（2026-12-29 实测，加上后两种写法都被拒绝）。编辑使用 `--sandbox --mode accept-edits`，同样禁止 `command(*)`：不写明的话，它想跑终端命令时整次运行会中断，什么都不交（2026-12-29 实测）。[命令参考](https://antigravity.google/docs/cli/reference/) [额度设置](https://antigravity.google/docs/plans/) |
| Gemini CLI | `--admin-policy`、`--approval-mode default --prompt` 与 `--output-format json` | 可扫描安装。个人免费版及 Google AI Pro、Ultra 自 2026-06-18 起停止服务，请改用 Antigravity。随附策略禁用工具调用，系统级策略优先。[策略引擎](https://geminicli.com/docs/reference/policy-engine/) [Google 公告](https://developers.googleblog.com/an-important-update-transitioning-gemini-cli-to-antigravity-cli/)[自动化](https://geminicli.com/docs/cli/tutorials/automation/) [认证](https://geminicli.com/docs/get-started/authentication/) |
| OpenCode | `run --agent plan` | 可扫描安装。费用取决于 OpenCode 当前的提供商和模型。启动时用 `OPENCODE_CONFIG_CONTENT` 传入工具禁用策略，版本兼容性待实测。[策略说明](https://opencode.ai/docs/policies/) [配置源码](https://github.com/anomalyco/opencode/blob/dev/packages/core/src/config.ts)[命令参考](https://opencode.ai/docs/cli/) [模型选项](https://opencode.ai/docs/models/) |
| Qwen Code | `--prompt` 与 `--max-tool-calls 0` | 可扫描安装。认证方式由原版工具管理。[无界面模式](https://qwenlm.github.io/qwen-code-docs/en/users/features/headless/) [认证](https://qwenlm.github.io/qwen-code-docs/en/users/configuration/auth/) |
| Kimi CLI | `--prompt` | 可扫描安装。对应当前 Node.js 版，通过 `--agent-file` 加载禁用全部工具和子代理的随附配置。[Agent 文件格式](https://www.kimi.com/code/docs/en/kimi-code-cli/customization/agents)[命令参考](https://www.kimi.com/code/docs/en/kimi-code-cli/reference/kimi-command.html) |
| Ollama | `show gemma3:1b`、`run gemma3:1b` | 使用本机默认端口，要求用户先在原版 Ollama 中准备本地模型。Ollama 服务的纯本地配置由用户管理。[命令参考](https://docs.ollama.com/cli) [本地模式](https://docs.ollama.com/faq) |

接入页面可在打开时先请求 `GET /api/agents` 取得缓存，再调用 `POST /api/agents/scan` 刷新。云工具的登录检查只保留执行状态。接入返回 `cost_note`，由界面在试问和启用前展示。登录状态无法检测时，已安装的工具显示需要在原版工具里完成或核对登录。

导入使用 `POST /api/agents`，返回包含完整 argv 的、尚未启用的接入。打开试问或启用操作时展示该 argv，由用户确认后提交。启用时还要展示并提交 `edit_command`，没有编辑命令时为 null。任一命令变更后需要重新确认。对于导入及自定义接入，预览中的首项是解析后的绝对路径，`@python` 会展开为 Python 路径及启动参数，找不到可执行文件时 `command` 为 null（编辑命令对应 `edit_command`）。解析结果变更后需要重新试问并确认。自定义录入先提交 `POST /api/agents/try-draft`，首次请求只需带 `id` 和 `adapter`，后端返回 HTTP 409 和解析后的 `command`。展示该命令并取得用户确认后，带上原字段和 `command` 重试。试问成功时返回真实答案与 `trial`。用户确认答案后，把原 `id`、`adapter`、`trial` 和 `confirmed: true` 提交至 `POST /api/agents`。草稿确认绑定当前应用会话、完整配置及已试问的命令，保存后仍需单独启用。自定义程序由用户负责确认来源和计费方式。

编辑权限参考（2026-12-29 查阅）见 [Claude Code 权限](https://code.claude.com/docs/en/permissions) 和 [Antigravity 执行模式](https://antigravity.google/docs/cli/modes/)。真实 CLI 的编辑边界仍待复核。

Windows（2026-12-30 查阅，还没在 Windows 上用真工具试过）：Codex 官方安装脚本把程序放在 `%LOCALAPPDATA%\Programs\OpenAI\Codex\bin`，Antigravity 放在 `%LOCALAPPDATA%\agy\bin`，两处都已写进 `locations`。Codex 在 Windows 上靠自己的沙箱限制读写，第一次使用可能要按[官方说明](https://learn.chatgpt.com/docs/windows/windows-sandbox)在原版里设好。

命令参数中的 `{app_root}` 由运行器替换为 Bao OS 安装目录。

## 模型与思考强度

2026-12-31 在 Windows 核对以下 CLI 的版本和帮助。调用验收使用离线替身。实际可用模型还取决于账户和提供方。

| CLI 版本 | 操作与参数 | 接入页可选组合 |
| --- | --- | --- |
| Claude Code 2.1.323 | 非交互提问和编辑支持 `--model`、`--effort`。[CLI 参考](https://code.claude.com/docs/en/cli-reference) | `sonnet` 配低、中、高或 CLI 默认强度 |
| Codex CLI 0.180.0 | 提问和编辑使用 `exec --model` 与 `exec --effort`。版本和参数由本机 `exec --help` 核对。[GPT-5.5 强度](https://developers.openai.com/api/docs/guides/latest-model?model=gpt-5.5) | `gpt-5.5` 配低、中、高或 CLI 默认强度 |
| OpenCode 2.6.6 | `run --help` 显示 `--model provider/model#variant`。[模型和变体](https://opencode.ai/docs/models/) | 由提供方和本地配置决定，当前保留 CLI 默认 |

首次选择和恢复默认都需要确认命令、试问并启用。版本漂移会暂停所选配置并作废旧确认。恢复默认使用当前内置命令，模型和强度参数由原 CLI 决定。选项只写入 Bao OS 数据目录。
