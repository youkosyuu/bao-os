# 安全 · Security

[中文](#中文) · [English](#english)

## 中文

### 报告漏洞

请**不要**在公开的 issue 里写漏洞细节。请使用本仓库 GitHub 页面「Security」标签下的「Report a vulnerability」私下报告。写明版本或提交号、复现步骤和影响。我们会尽快回复，修好后再公开。

### 安全模型

Bao OS 是单用户、本机运行的程序。下面是它保护什么、不保护什么。

**它会做的：**

- 网页服务只监听 `127.0.0.1`。每个请求检查 Host；带 Origin 的请求必须来自本机地址；浏览器标明来自别的网站的请求一律拒绝；所有写操作要带启动时随机生成的令牌，防止别的网页借你的浏览器操作它。
- 页面使用严格的内容安全策略，禁止行内脚本；来自 AI、接入文件和用户的文字先转义再显示。
- 一款接入启用前，展示完整命令请用户确认；命令变了就自动停用。
- 回答问题在空文件夹里运行；分工卡的文件只能在该卡文件夹里下载。
- 不读取、不保存登录凭据或 API 密钥；数据目录以仅本人可读写的权限创建；Windows 上默认的数据目录靠你的用户文件夹保护，用 `--data-dir` 另选的文件夹沿用所在位置的权限。

**它不防的：**

- 同一系统账号下的其他程序。它们可以读你的数据目录，也可以访问这个本机服务。
- 接入文件里的命令。它们以你的身份直接运行，`capabilities` 只是界面标记，不是沙箱。导入恶意接入文件等于运行恶意程序。
- 原版 AI 工具本身的行为。改文件的范围依赖各工具自己的沙箱或权限参数；真实工具的写入边界还没有逐一复核。
- 提问内容出本机后的去向。问题、分工卡和记忆会交给你启用的工具及其服务商。

以下属于漏洞，欢迎报告：绕过 Host、Origin 或令牌检查；在页面里执行脚本；不经用户确认就运行新命令或改过的命令；在卡片文件夹或数据目录之外读写文件；把数据发到用户没有启用的地方。

## English

### Reporting a vulnerability

Please do **not** put vulnerability details in a public issue. Report it privately with **Report a vulnerability** under the **Security** tab of this repository on GitHub. Include the version or commit, steps to reproduce, and the impact. We will reply as soon as we can and publish details after a fix.

### Security model

Bao OS is a single-user program that runs on your own computer. This is what it protects and what it does not.

**What it does:**

- The web server listens on `127.0.0.1` only. Every request's Host is checked; a request with an Origin must come from the local address; a request the browser marks as coming from another site is refused; every write needs a random token created at start-up, so other web pages cannot drive it through your browser.
- Pages use a strict Content Security Policy with no inline scripts. Text from AIs, connection files and users is escaped before it is shown.
- Before a connection is turned on, the full command is shown for the user to confirm. If the command changes, it is turned off.
- Questions run in an empty folder. Card files can be downloaded only from inside that card's folder.
- It never reads or stores sign-in credentials or API keys. The data folder is created readable and writable by you only. On Windows the default folder is protected by your user profile, and a folder chosen with `--data-dir` keeps the access rules of the place it is in.

**What it does not protect against:**

- Other programs under the same system account. They can read your data folder and reach this local service.
- Commands in connection files. They run directly as you; `capabilities` is a label for the interface, not a sandbox. Importing a malicious connection file is the same as running a malicious program.
- What the original AI tools do. The limit on file changes depends on each tool's own sandbox or permission options, and the write limits of each real tool have not all been re-checked yet.
- Where prompts go after they leave your computer. Questions, work cards and memory are given to the tools you turned on and to their providers.

These count as vulnerabilities and are welcome reports: getting past the Host, Origin or token checks; running script in the page; running a new or changed command without the user's confirmation; reading or writing files outside a card folder or the data folder; sending data anywhere the user did not turn on.
