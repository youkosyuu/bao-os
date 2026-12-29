# 本机原版 CLI 试问记录

日期 2026-12-29，macOS。在「接入」页点「试一下」，由本程序调用未修改的原版命令行工具，题目是「请只回复一句问候，不调用工具，不访问文件。」

| 工具 | 登录探测 | 结果 | 用时 |
| --- | --- | --- | --- |
| Claude Code | 已登录 | 回了一句问候 | 3 秒 |
| Codex CLI（ChatGPT 应用自带） | 已登录 | 回了一句问候 | 5 秒 |
| Antigravity（Gemini 应用自带 `agy`） | 已登录 | 回了一句问候 | 9 秒 |
| Gemini CLI、Kimi、Ollama、OpenCode、Qwen Code | 没安装 | 未实测 | |

Codex 会带上用户自己的全局说明，所以问候里可能出现用户平时让它用的称呼。Antigravity 用 `useG1Credits: false` 运行。另外测了它的写文件：提问用的命令写不进文件（`write_file(*)` 和 `command(*)` 都被拒绝；没写这两条时它在讨论中自己存过文件），编辑用的命令能在当前文件夹里写。

2026-12-30，同一台 macOS，用当天的代码：Codex CLI 试问 5 秒，Antigravity 9 秒，都正常。两家开了一场圆桌，回答、互评、结论齐全。随后做一张卡：Antigravity 写出三行的文本文件，Codex 打开文件检查后通过。
