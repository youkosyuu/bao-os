# 接入文件编写说明

**简体中文** · [English](connect-guide.en.md)

接入文件告诉 Bao OS 怎样调用一款 AI 命令行工具：怎么找到它、怎么看它是否登录、问题怎么交给它、答案从哪里读。本页内容以 `bao_os/adapters.py` 的校验规则为准，示例文件在 [examples/](examples/)，并由 `tests/test_docs.py` 自动校验。

## 最简单的办法

在「接入」页底部填三项就够了：

- **名字**：显示用。
- **代号**：小写英文开头，只能用小写字母、数字、`-` 和 `_`，最长 48 个字符。
- **命令**：问题的位置写 `{prompt}`，例如 `my-ai ask {prompt}`。不写 `{prompt}` 就把问题从标准输入传给它。

界面会据此生成一份接入文件：检测和登录检查都用「命令名 `--version`」，答案按纯文本读取，只开「聊天」能力。需要改文件、读 JSON 输出等更多设置时，自己写接入文件再导入。

## 文件放在哪里、长什么样

| 用途 | 位置和格式 |
| --- | --- |
| 自己用 | 用「导入接入文件」导入一个 `{"id": "代号", "adapter": {…}}` 文件。导入后保存为 `<数据目录>/agents/<代号>.json`，内容只有 `adapter` 那一层。「导出」得到的也是 `{"id", "adapter"}` 格式 |
| 随软件提供（贡献者） | 放 `agents/<代号>.json`，内容只有 `adapter` 那一层，代号就是文件名 |

自己添加的代号不能和自带的重复。如果手动改坏了 `<数据目录>/agents/` 里的文件，程序启动时会报错退出：格式不对时报错里写出文件名；和自带代号重名时报 `duplicate built-in adapter ID`。改好或移走那个文件即可。

最小的导入文件（[examples/my-ai.json](examples/my-ai.json)）：

```json
{
  "id": "my-ai",
  "adapter": {
    "name": "My AI",
    "detect": ["my-ai", "--version"],
    "login_check": ["my-ai", "auth", "status"],
    "run": ["my-ai", "ask", "--no-tools", "{prompt}"],
    "input": "argument",
    "output": {"mode": "text"},
    "capabilities": {"chat": true, "edit_files": false, "web": false, "draw": false},
    "install_url": "https://example.com/my-ai/install",
    "login_url": "https://example.com/my-ai/login"
  }
}
```

`my-ai` 和 `example.com` 都是虚构的，请换成真实工具的命令和官方网址。

## 必填字段

| 字段 | 写法 |
| --- | --- |
| `name` | 非空的显示名 |
| `detect` | 检测是否安装的命令（argv 数组），退出码 0 表示装了 |
| `login_check` | 检查是否登录的命令，退出码 0 表示已登录 |
| `run` | 回答问题的命令。应当只读，不改文件 |
| `input` | `argument`：把 `run` 里的 `{prompt}` 换成整个问题；`stdin`：把问题用 UTF-8 写进标准输入后关闭 |
| `output` | `{"mode": "text"}` 读整个标准输出；`{"mode": "json", "field": "response"}` 把标准输出当一个 JSON 对象读某个字段；`{"mode": "jsonl", "field": "a.b"}` 逐行解析，把每行该字段的文字按顺序拼起来 |
| `capabilities` | 四个布尔值都要写：`chat`（回答）、`edit_files`（改文件）、`web`（上网查）、`draw`（画图）。派分工卡时按这里挑人 |
| `install_url`、`login_url` | 官方安装、登录说明的 `https://` 网址。两个都写，或者两个都是 `null` |

## 可选字段

| 字段 | 写法 |
| --- | --- |
| `run_edit` | 改文件用的命令，格式同 `run`，应当只能写当前文件夹。有它时 `capabilities.edit_files` 必须为 `true`，没有它时必须为 `false` |
| `locations` | 可执行文件的常见绝对路径列表，可用 `~/` 开头，Windows 上也可以写 `C:\\…`（JSON 里反斜杠要写两个）。装在桌面应用包里、不在 PATH 上的工具靠它找到 |
| `cost_note` | 一句话：什么情况会另外收费、在哪里关掉。界面在试问和启用前显示 |
| `documentation` | `{"date": "查阅日期", "command_url": "命令参考网址"}`，两项都要有，都是非空文字 |
| `tested` | `{"date": "日期", "note": "结果"}`。只写真机试过的，没试过就不写 |
| `quota`、`quota_output` | 额度命令和读取方式：`quota_output` 为 `{"remaining": "字段路径", "resets_at": "字段路径"}`，`remaining` 是 0～100 的剩余百分比。目前只对自带接入执行 |

其他字段一律拒绝。

## 命令的写法规则

- 命令是 JSON 字符串数组，第一项是程序，**直接执行，不经过 shell**。管道、`~`、`$变量`、引号都不会被展开。
- 程序名不带路径时，依次在 PATH、`~/.local/bin`、`/opt/homebrew/bin`、`/usr/local/bin`、`locations` 里找。Windows 上是 PATH、`~/.local/bin`、`~/AppData/Roaming/npm`、`locations`。
- Windows 上用 npm 装的工具是一个 `.cmd` 脚本。Bao OS 会读出它背后的程序直接启动，展示给你的也是那条命令。读不出来的 `.cmd`，只要参数里有引号、`&`、`%`、换行或中文等内容就拒绝运行，因为 Windows 会改坏它们；这种工具请用 `stdin` 传问题，或换成 `.exe` 版。
- Windows 一条命令最长约 32,000 个字符，超过时会直接说明。
- `@python` 表示运行 Bao OS 的那个 Python。
- `{app_root}` 会换成 Bao OS 的安装目录，适合引用随软件提供的配置文件，例如 `{app_root}/agents/gemini-chat.toml`。
- `input` 为 `argument` 时，`run` 和 `run_edit` 里各要有且只有一个**单独成项**的 `{prompt}`，不能是第一项，也不能写成 `--q={prompt}`。为 `stdin` 时不能出现 `{prompt}`。
- `detect`、`login_check`、`quota` 里不能出现 `{prompt}`。
- 命令失败（退出码非 0）或答案字段找不到，算这次没答上来。

`jsonl` 的例子（[examples/my-coder.json](examples/my-coder.json)）：`"field": "message.text"` 读到下面的输出时，答案是 `Hello`，没有该字段的行跳过，无效 JSON 算失败。

```text
{"message":{"text":"Hel"}}
{"type":"progress"}
{"message":{"text":"lo"}}
```

## 添加之后会发生什么

1. 导入或添加时，界面先展示 `run` 和 `run_edit` 两条命令和 `cost_note`，你确认后才保存。保存后**未启用**。
2. 对你自己添加的接入，「重新扫描」只检查 `run` 的程序能不能找到，不会运行 `detect`、`login_check` 和额度命令。命令里的程序名会解析成绝对路径，展示和确认的都是解析后的完整命令。
3. 「试一下」会在一个空文件夹（`<数据目录>/chat/`）里运行 `run`，问题是「请只回复一句问候，不调用工具，不访问文件。」，最多等 60 秒。答上来才算可以用。
4. 「启用」时再次确认命令。之后如果命令变了（例如你改了文件再重启），或程序解析到别的路径，这款接入会自动停用，要重新试问和启用。
5. 用起来以后：圆桌提问在 `<数据目录>/chat/` 里运行 `run`；分工卡需要改文件时在 `<数据目录>/work/<计划>/<卡>/` 里运行 `run_edit`。

## 安全提醒

- 命令以你的身份运行，权限和你本人一样。`capabilities` 只用来给界面看和派活，**不会**限制命令能做什么。真正限制读写的是工具自己的参数，比如只读沙箱、关掉工具调用。
- `run` 请选工具的只读或禁用工具模式。能写文件的模式只放进 `run_edit`。
- 只导入你信得过、能看懂的接入文件。导入前看清弹出的命令。
- 不要把 API 密钥、令牌写进接入文件。登录请在原版工具里完成。
- 你的问题、分工卡内容和全部记忆都会交给这款工具，由它发给它的服务商。

## 给随软件提供的接入（贡献者）

除上面的规则外：

- 命令参数要有官方文档依据，把查阅日期和网址写进 `documentation`，并在 [cli-connections.md](cli-connections.md) 加一行。
- 可能另外收费的写 `cost_note`。工具有「不用付费额度」的开关就直接写进命令（如 agy 的 `--settings {"useG1Credits":false}`）。
- 只有真机试问过才写 `tested`，并在 [local-cli-smoke.md](local-cli-smoke.md) 记一笔。
- 跑 `python3 -B run_tests.py` 确认全部通过。
