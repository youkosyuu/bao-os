# Bao OS 设计与模块接口

## 运行与信任边界

入口为 `python3 -B -m bao_os`。HTTP 仅绑定 IPv4 回环地址，默认由系统分配端口。所有请求检查 Host，携带的 Origin 必须是当前本机地址。POST 额外检查启动时随机生成的 `X-Bao-Token`，浏览器从同源 GET 接口取得令牌。此协议面向单用户本机应用。同一系统账号下的程序可以访问该服务及用户文件。接入文件由用户在磁盘管理，其中的命令以当前用户权限执行，能力字段仅作为界面和调度元数据。后续调度模块应在派单前检查能力。

## 接入文件

`agents/<id>.json` 每个文件一个对象，ID 来自文件名，须匹配 `[a-z][a-z0-9_-]{0,47}`。

| 字段 | 格式 |
| --- | --- |
| name | 非空显示名称 |
| detect | 检测命令 argv |
| login_check | 登录检查 argv |
| run | 运行命令 argv |
| input | stdin 写入 UTF-8 问题并关闭输入，argument 把唯一独立参数 `{prompt}` 替换为整个问题 |
| output | 对象 mode 为 text、json 或 jsonl。后两种还需 field，按点分隔逐层取对象字段 |
| capabilities | 包含 chat、edit_files、web、draw 四个布尔值 |
| quota | 可选额度查询命令 argv |
| install_url、login_url | 接入提供方的官方 HTTPS 说明链接。内置演示均用 null |

argv 是非空字符串数组，首项为可执行文件，特殊值 `@python` 表示当前 Python。命令直接执行。检查命令和额度命令用退出码表示成功或失败，stdout 和 stderr 保留给调用方。JSON 字段须为字符串。JSONL 每个非空行独立解析，按顺序拼接匹配字符串，忽略缺少该字段的事件，遇无效 JSON 或字段类型错误返回解析失败。

## SQLite

默认路径为用户主目录下的 `.bao-os/runs.sqlite3`。初始版本 `PRAGMA user_version = 1`。

| 表 | 字段 |
| --- | --- |
| runs | id INTEGER 自增主键，agent_id TEXT，prompt TEXT，status TEXT，result TEXT 可空，created_at TEXT，finished_at TEXT 可空 |

时间采用 SQLite 的 UTC `YYYY-MM-DD HH:MM:SS`。创建时 status 为 running，result 和 finished_at 为 NULL。终结时同一事务写入状态、结果 JSON 和结束时间。正常退出等待活跃运行清理子进程。强制终止后，旧 running 记录仍存在且没有活跃任务。各模块的表写在自己的 `SCHEMA` 里，见「模块约定」。

## HTTP

所有 API 响应为 UTF-8 JSON，错误通常为 `{"error":"说明"}`。令牌只通过请求头传递。

| 方法与路径 | 输入 | 输出 |
| --- | --- | --- |
| GET / | 无 | HTML |
| GET /<名字>.js、.css、.svg、.png | 无 | 页面用的静态文件 |
| GET /api/session | 无 | 200，token |
| GET /api/agents | 无 | 200，agents 数组，每项 id、name、capabilities、install_url、login_url |
| POST /api/runs | JSON 对象 agent_id、prompt。请求体最多 262144 字节 | 202，id 和 status。无效输入 400，四个运行槽占满时 503 |
| GET /api/runs/{id} | 数字 ID | 200，runs 表同行，result 解码为对象或 null。未知 ID 404 |
| POST /api/runs/{id}/cancel | 数字 ID | 202，accepted 为 true，表示已请求取消。无活跃运行返回 404，accepted 为 false |

Host、Origin 或写令牌校验失败为 403。取消与自然结束可能同时发生，最终状态以 GET 记录为准。

## Python 函数

- `adapters.validate_adapter(data)` 校验一个配置，非法时抛出 ValueError。`load_adapters(directory)` 返回按 ID 编索引的配置。
- `runner.run_agent(adapter, operation="run", *, prompt="", cwd=None, timeout=60, cancel=None)` 同步执行。operation 可取 run、detect、login_check、quota。timeout 单位为秒，cancel 接受 threading.Event。超时或取消向子进程组发终止信号。
- `runner.parse_answer(stdout, output)` 解析运行答案。运行结果字段为 status、answer、stdout、stderr、returncode、error，另有启动失败原因 launch_error（成功启动或未启动时为 null；进程启动抛 FileNotFoundError 为 not_found、PermissionError 为 permission、其余 OSError/ValueError 及 Windows 命令拒绝为 failed）。status 可取 ok、error、timeout、cancelled、unavailable。返回码和答复缺失时为 null。进程输出按 UTF-8 解码，替换无效字节，保留换行和标准错误。启动和解析错误通过 error 返回。
- `store.Store(path)` 初始化持久化。公开方法为 `create_run(agent_id, prompt)`、`finish_run(run_id, result)`、`get_run(run_id)`。
- `server.Application(root, db_path)` 持有接入、令牌和执行状态。公开生命周期方法为 `start_run(agent_id, prompt)`、`cancel_run(run_id)`、`close()`。`server.make_server(app, port=0)` 创建回环 HTTP 服务器。

# 模块约定

这一节是各模块之间的合同。要改接口先改这里，并让用到它的模块一起改。

| 模块 | 后端 | 测试 | 负责 |
| --- | --- | --- | --- |
| Windows 的差异 | bao_os/system.py、start-windows.bat | tests/test_system.py | 找程序、绕开 .cmd、整组停止、不跟随链接、读成品 |
| 接入 AI | bao_os/connect.py、adapters.py、runner.py、agents/ | tests/test_connect.py | 接入文件、扫描、试一下、启用、添加、导入导出、额度 |
| 讨论 | bao_os/discuss.py | tests/test_discuss.py | 回答、互评、结论、追问 |
| 干活 | bao_os/work.py | tests/test_work.py | 分工卡、派活、检查、成品 |
| 记忆 | bao_os/memory.py | tests/test_memory.py | 共用记忆 |
| 界面 | web/ | tests/test_web.py | 全部页面 |

`server.py`、`store.py` 是公共部分。每个后端模块提供：

- `SCHEMA`：建表语句，一律 `CREATE TABLE IF NOT EXISTS`。
- `ROUTES`：`(方法, 正则, handler)` 列表。`handler(app, match, body)` 返回 `(状态码, 对象)`，下载时返回 `(200, server.File(字节, 文件名))`。GET 的 body 为 None，POST 的 body 是已解析的 JSON 对象，没有内容也要传 `{}`。抛 `ValueError` 变成 400，抛 `KeyError` 或 `FileNotFoundError` 变成 404，错误体为 `{"error": "说明"}`。
- `resume(app)`：启动时调用一次，把上次没做完的事接着做。

公共部分给模块用的东西：`app.ask(agent_id, prompt, cwd=, timeout=, cancel=)` 向一个 AI 提一个问题（唯一通道，会阻塞）；`app.spawn(函数, *参数)` 开后台线程，长活要自己看 `app.stopping.is_set()`；`app.store.connect()` 取数据库连接，用完关闭；`app.adapters` 是全部接入；`app.data_dir` 是用户数据目录。时间一律 UTC，格式同 `runs`。

## 数据库约定

每次启动时 Store 建立 runs 表，再依次执行各模块的 SCHEMA（都是 `CREATE TABLE IF NOT EXISTS`），然后运行各模块的 resume。user_version 固定为 1，目前没有升级步骤。外键写在表里作说明，SQLite 默认不强制检查。

模块表省略类型时，id 为 INTEGER 自增主键，关联 ID 为 INTEGER，接入 ID、状态、时间和内容为 TEXT。轮次、卡片位置和尝试次数为从 1 开始的 INTEGER。布尔值用 INTEGER 0 或 1。JSON 存为 TEXT，读取时解码。除明确标注可空的字段或尚未生成的结果、错误、检查时间和确认命令外，列均为 NOT NULL。外键默认限制删除，对未被主键或唯一索引前缀覆盖的外键列建索引。接入 ID 指向磁盘配置，配置移除后历史仍可读。

## 接入 AI

表 `agent_state`：agent_id TEXT 主键，enabled INTEGER，approved_command TEXT（用户确认过的 run 命令，JSON），state TEXT，checked_at TEXT，tried_ok INTEGER，error_code TEXT 可空（最近一次探测的错误码，成功验证后清空），blocking_code TEXT 可空（已确认的持续阻塞原因，取值 AUTH_REQUIRED 或 QUOTA_EXHAUSTED），settings_mode TEXT NOT NULL DEFAULT 'isolated'（仅 Claude Code 使用，取值 isolated 或 user）。旧库缺少 error_code、blocking_code 或 settings_mode 时在接入模块启动时用 `ALTER TABLE ... ADD COLUMN` 幂等补齐，保留原字段与历史记录；补 blocking_code 时把已有 `state='login'` 且 `error_code='AUTH_REQUIRED'` 的行视为已知认证失败，写入 blocking_code=AUTH_REQUIRED；补 settings_mode 时旧行默认 isolated。用户自己加的接入文件放 `<数据目录>/agents/<id>.json`，格式与自带的相同，ID 不得与自带的重复。

接入文件另加三个可选字段：`locations`（可执行文件的常见绝对路径，`~` 可用；先找 PATH，再找 `~/.local/bin`、`/opt/homebrew/bin`、`/usr/local/bin`，最后找这里；Windows 上中间两处换成 `~/AppData/Roaming/npm`，差异都在 `bao_os/system.py`。有的工具装在桌面软件的包里，PATH 里没有，也必须找得到）；`quota_output`（对象，remaining 和 resets_at 是额度命令 JSON 输出里的字段路径，remaining 为剩余百分比）；`tested`（对象，date 和 note，没实测就不写）。

一个 AI 的对象 `Agent`：id、name、builtin、capabilities、install_url、login_url、command（完整 run 命令 argv）、tested、state（`unchecked`、`missing`、`login`、`unverified`、`ready`、`error`）、error_code（可空字符串，取值见下）、enabled、approved、quota（`{"remaining": 数字或 null, "resets_at": 文字或 null}`）。Claude Code 额外带 `settings_mode`（`isolated` 或 `user`）。两个演示 AI 默认启用，其他默认不启用。

扫描分类（POST /api/agents/scan）：只按可核对证据归类，不凭普通非零退出码猜测登录或额度。程序定位不到（启动 FileNotFoundError）为 `missing` + `CLI_NOT_FOUND`；启动 PermissionError 为 `error` + `CLI_PERMISSION_DENIED`；其余启动失败为 `error` + `CLI_LAUNCH_FAILED`；检测超时为 `DETECT_TIMEOUT`，检测非零退出或其他检测错误为 `DETECT_FAILED`；认证检查自身超时、非零退出或无法完成时为 `AUTH_CHECK_FAILED`（无显式认证缺失证据时不归为 `login`）。`CLI_*`、不认识的错误等硬失败直接记为对应状态；`DETECT_TIMEOUT`、`DETECT_FAILED`、`AUTH_CHECK_FAILED` 遇到此前已有可靠结论（`ready` 或 `login`）时保留原状态，只把本次错误码写入 `error_code` 并更新 `checked_at`。后续扫描成功会清空 `error_code`。未知错误保守归类并在界面按错误码显示脱敏提示。

内置 OpenCode、Gemini、Kimi 和 Qwen 的登录状态无法直接检测：扫描发现程序后，须有匹配当前命令的成功试问才为 `ready`，否则为 `unverified`；启用也要求该试问。明确认证失败仍记为 `login`。

自定义接入（非内置）：扫描只解析 `run` 的可执行程序是否存在，不执行导入文件里的 `detect`、`login_check` 或 `run`。定位不到为 `missing` + `CLI_NOT_FOUND`；定位到但尚无匹配当前解析命令的成功试问为 `unverified` 且 `error_code` 空；已有匹配当前解析命令的成功试问（`tried_ok` 为真且 `tried_command` 等于当前解析命令 JSON）为 `ready`。试问失败或答案只有空白不写入成功凭据，因而不能授权启用。可执行路径解析结果或命令变化后，旧试问与旧授权失效，重新试问当前命令成功后可再次授权。

| 方法与路径 | 输入 | 输出 |
| --- | --- | --- |
| GET /api/agents | | `{"agents": [Agent]}`，用上次扫描的结果，不等待 |
| GET /api/agents/{id}/status | 路径中的接入 ID | 200，`{agent_id, checked_at, detect, login_check, quota}`。未知 ID 返回 404 |
| POST /api/agents/scan | `{}` | 同上，重新扫描，各家同时查，最多等 20 秒 |
| POST /api/agents/{id}/try | `{"command": argv}` | `{"status","answer","error","stdout","stderr","seconds"}`。command 与当前命令不同则 409 |
| POST /api/agents/{id}/enable | `{"enabled": 布尔, "command": argv}` | Agent。启用时 command 必须等于当前命令，不同则 409；命令以后有变化就自动停用 |
| POST /api/agents/{id}/settings | `{"settings_mode": "isolated"\|"user"}` | Agent。仅 Claude Code 支持，其他接入或不支持的取值返回 400；相同模式不改变任何记录 |
| POST /api/agents | `{"id", "adapter"}` | 201 和 Agent，未启用。添加和导入都走这里 |
| GET /api/agents/{id}/export | | File，内容 `{"id","adapter"}` |
| POST /api/agents/{id}/delete | `{}` | `{"ok": true}`，自带的不能删，400 |

花费：软件不判断用户的订阅，也不因此拦住试问或启用。可能另外收费的接入写可选字段 `cost_note`（一句话：什么情况会另外收费、在哪里关掉），Agent 对象带上它，界面在试一下和启用之前显示。原版工具有「不用付费额度」的开关时，直接写进命令，例如 agy 的 `--settings {"useG1Credits":false}`。

改文件：`run` 用于回答问题，只读。能改文件的接入另写可选字段 `run_edit`，格式同 `run`，只允许在当前文件夹里写，例如 codex 的 `exec --sandbox workspace-write`。没有 `run_edit` 时 `capabilities.edit_files` 必须为 false。Agent 对象另带 `edit_command`（没有则为 null），启用时请求体也要带 `edit_command` 并与当前相同，两条命令一起确认、一起存进 approved_command。`app.ask(..., edit=True)` 用 `run_edit`，干活模块派需要 `edit_files` 的卡时用它，cwd 是该卡的文件夹；其他提问一律不传。

Claude 配置来源：内置 `agents/claude-code.json` 保持默认隔离。`--setting-sources` 是全局参数，放在 `auth` 子命令之前；隔离模式传一个空参数 `""`，用户模式传 `user`。提问与编辑始终同时带 `--setting-sources`、`--strict-mcp-config` 和原有的工具限制，只把来源在空值与 `user` 之间切换，不自动加入 `project` 或 `local`。登录检查、试问、聊天和编辑都由同一份有效接入派生；`detect` 仍只检查版本。有效接入的 `login_check`、`run`、`run_edit` 中来源值随模式变化，命令预览、授权比较、试问记录和实际执行都使用有效接入；其他 CLI 的配置和命令不受影响。选择保存在当前数据目录的数据库，不修改全局设置、内置文件或 CC Switch 数据库，也不保存或复制认证信息。

Claude 扫描与验证：隔离模式下 `login_check` 按空来源执行，缺少隔离认证时按明确认证失败归为 `login` + `AUTH_REQUIRED`；其他明文或结构化认证证据沿用同一判定。认证检查通过时，Claude 仍需当前有效命令匹配的成功试问记录才记为 `ready`，否则为 `unverified`。启用 Claude 时除确认当前有效 run 与 edit 命令外，还要求存在匹配当前命令的成功试问，否则 409。用户模式或切回隔离都执行同一规则。

切换配置来源：`POST /api/agents/{id}/settings` 收到不同于当前值的模式时，在同一事务清空 `enabled`、`approved_command`、`tried_ok`、`tried_command`、`blocking_code`、`error_code`、`checked_at`，状态回到 `unchecked`，使旧模式的成功记录、命令授权和试问不能用于新模式；同时递增该接入的内存代次，旧模式迟到的扫描和试问结果按并发与时效规则丢弃。切换后用户重新扫描、确认新命令并试问成功后才能再次启用；重启后保留新模式。界面设置弹窗默认显示隔离模式，说明用户模式只加载用户级配置并提醒用户级配置可能包含 Hooks；取消不提交更改。

函数：`connect.enabled(app, capability="chat")` 返回能用且启用的 ID 列表；`connect.quota(app, agent_id)` 返回 quota 对象，结果缓存 5 分钟，查不到两项都是 None；`connect.exhausted(result)` 看一次运行结果是不是额度用完。

明确认证失败（AUTH_REQUIRED）的证据仅限：结构化结果明确给出 `loggedIn: false` / `authenticated: false` 或明确的认证错误类型，或失败命令的脱敏输出包含已核实的诊断（Claude Code 2.1.323 隔离配置实测：`auth status --json` 返回 `loggedIn=false, authMethod=none` 且退出 1；`auth status --text` 与 `-p` 失败输出 "Not logged in..."，查阅日期 2026-12-30）。普通非零退出码、单独 429、状态成功但回答正文里出现“未登录”等文字都不算证据。运行或试问出现 AUTH_REQUIRED 时写入 blocking_code=AUTH_REQUIRED、state=login、error_code=AUTH_REQUIRED，保留行里的 enabled/approved 选择；`connect.enabled` 及凡依赖它的圆桌、分工、审核候选都不再包含它，页面 `inUse` 同样要求 state=ready。后续版本/登录探测成功不覆盖 blocking_code；只有当前命令匹配的成功试问（或命令变化导致旧试问/授权失效时）清空 blocking_code，成功后 state=ready、error_code 为空，原 enabled 选择仍在则恢复资格，若用户期间主动停用则保持停用。探测阶段 login_check 自身出现明确认证证据时归 state=login、error_code=AUTH_REQUIRED（无 blocking_code，后续探测成功可更新）。

运行结果（`run_agent` / `connect.run_connection` / `GET /api/runs/{id}::result` / try 响应）增加可空 `error_code`，保留原 status、answer、stdout、stderr、returncode、error 语义。分类只针对失败或空白结果，不把成功回答正文里的字样当证据：主动取消为 CANCELLED；超时为 REQUEST_TIMEOUT；启动失败沿用 CLI_NOT_FOUND / CLI_PERMISSION_DENIED / CLI_LAUNCH_FAILED；解析失败或输出格式不符为 INVALID_OUTPUT；成功状态但回答去空白为空为 EMPTY_RESPONSE（按本次失败处理，不写成功记录）；失败输出含已核实的网络异常诊断（如 ECONNRESET/ECONNREFUSED/fetch failed）为 NETWORK_ERROR；明确额度耗尽证据（quota exceeded / usage limit / insufficient quota，或结构化额度错误码）为 QUOTA_EXHAUSTED；RESOURCE_EXHAUSTED 本身不证明额度耗尽，单独 429、rate limit/too many requests 等限流证据为 RATE_LIMITED（可有整数 retry_after）；其余非零退出或未分类异常为 UNKNOWN_ERROR。普通退出码 1 不猜认证或额度。`POST /api/agents/{id}/try` 响应带 error_code（以及可选的 retry_after）。

运行失败对连接状态的影响：AUTH_REQUIRED 写入 blocking_code=AUTH_REQUIRED、state=login、error_code=AUTH_REQUIRED，是更强阻塞；QUOTA_EXHAUSTED 写入 blocking_code=QUOTA_EXHAUSTED、state=error、error_code=QUOTA_EXHAUSTED，保留 enabled/approved 选择，但不得覆盖已有的 AUTH_REQUIRED 阻塞。二者都由当前命令匹配的成功试问清除（成功后 state=ready、error_code 与 blocking_code 为空，启用选择保留/停用保持停用）；QUOTA_EXHAUSTED 还可在扫描时由可靠的额度探测恢复（额度命令成功且剩余百分比大于 0）解除后按本次探测重新归类；否则扫描不得用版本/登录探测成功清除该阻塞。其余失败（REQUEST_TIMEOUT、NETWORK_ERROR、CANCELLED、RATE_LIMITED、EMPTY_RESPONSE、INVALID_OUTPUT、UNKNOWN_ERROR）只体现在本次运行/试问结果中，不创建成功试问记录、不清除已有凭据、不改变 Agent 的健康结论与启用选择，也不覆盖更强的阻塞。失败不会自动改派、重试或重复执行；界面只按错误码显示双语脱敏提示，不拼接原始 stdout/stderr/诊断或令牌。

并发与时效：接入模块为每个工具维护内存代次，并在变更状态（成功试问、阻塞记录、增删接入、配置失效清理）时递增；普通扫描串行执行，不递增代次，不使进行中的试问失效。扫描与试问在开始时同时捕获代次和适配器配置指纹。写回前若适配器已删除/替换、代次变化或配置指纹变化，则丢弃该旧结果；旧结果不得覆盖新成功或新失败，也不得为删除重加的同名工具或改变命令后的新配置写入试问/授权/状态记录。扫描开始时捕获的代次与指纹用于判定；失效的旧结果不更新状态与额度缓存。

`connect.get_status(app, agent_id, *, timeout=5)` 返回状态接口的快照。用 runner.run_agent 依次调用 detect、login_check、quota，每项单独计时。检测失败时跳过登录，登录失败时跳过额度。detect 为标准运行结果，跳过的 login_check、未配置或跳过的 quota 为 null，其余为标准运行结果。checked_at 为此次探测结束时间。GET 不保存状态，POST scan 负责更新 agent_state；Agent 的 error_code 带出 scan 保存的最近错误码。

## 讨论

表 `discussion`：id、title、status（`running`、`waiting`、`stopped`、`done`、`error`）、agents（JSON）、note（给用户看的一句现状）、created_at。表 `turn`：id、discussion_id、round（追问一次加一）、phase（`question`、`answer`、`critique`、`conclusion`）、agent_id（问题为 null）、status（`running`、`ok`、`error`、`skipped`、`waiting`）、text、error、created_at。turn.discussion_id 引用 discussion.id。每轮最多一个问题和一个结论，用 `(discussion_id, round, phase)` 的部分唯一索引约束这两个阶段。回答及互评按 `(discussion_id, round, phase, agent_id)` 唯一，agent_id 为复核人时所评回答按 agents 输入顺序取上一位，首位评最后一位。回答、互评和结论可通过可空的 turn.run_id 引用 runs.id，问题的 run_id 为空。

| 方法与路径 | 输入 | 输出 |
| --- | --- | --- |
| GET /api/discussions | | `{"discussions": [不含 turns]}`，新的在前 |
| POST /api/discussions | `{"question", "agents": [ID，1 到 6 个]}` | 202 `{"id"}` |
| GET /api/discussions/{id} | | 讨论各字段加 `turns` |
| POST /api/discussions/{id}/follow-up | `{"question"}` | 202 `{"id"}`，正在进行则 409 |
| POST /api/discussions/{id}/stop、/resume | `{}` | 讨论 |
| POST /api/discussions/{id}/skip | `{"agent_id"}` | 讨论，不等这位 |

函数：`discuss.conclusion(app, discussion_id)` 返回最近一轮结论文字，没有则抛 ValueError。提问时把 `memory.context(app)` 放在问题前。只有一个 AI 时跳过互评。

`discuss.start_discussion(app, question, agents)` 登记首轮并返回整数 ID。`discuss.get_discussion(app, discussion_id)` 返回详情，turns 按 id 升序。每轮先提交问题和待执行阶段，再启动后台调用。写入运行结果和推进阶段在同一事务完成。重启时将失去进程的运行记为 error，恢复仍待执行的阶段。

## 干活

表 `plan`：id、discussion_id 可空、request、title、status（`planning`、`draft`、`running`、`stopped`、`done`、`error`）、note、created_at。表 `card`：plan_id、position、title、instructions、criteria、needs（JSON，能力名）、depends（JSON，position 列表）、agent_id、reviewer_id、status（`waiting`、`running`、`reviewing`、`done`、`failed`）、attempt、result、review。plan.discussion_id 引用 discussion.id。card 以 `(plan_id, position)` 为主键，plan_id 引用 plan.id。未分配时 agent_id 和 reviewer_id 为 null，首次执行前 attempt 为 0，result 和 review 可空。表 `card_execution` 以 `(plan_id, position, attempt)` 为主键，引用对应卡片，run_id 引用 runs.id。表 `card_review` 使用相同主键并引用对应执行，run_id 引用 runs.id，verdict 可空，终结时为 accepted、rejected 或 error。卡片 result 和 review 分别保存最近一次执行和复核的结果 JSON。每张卡的文件夹是 `<数据目录>/work/<plan_id>/<position>/`。

| 方法与路径 | 输入 | 输出 |
| --- | --- | --- |
| GET /api/plans | | `{"plans": [不含 cards]}` |
| POST /api/plans | `{"discussion_id"}` 或 `{"request"}` | 202 `{"id"}`，后台拆卡，拆好为 draft |
| GET /api/plans/{id} | | 计划各字段加 `cards`，每张卡含 `files`（相对路径列表） |
| POST /api/plans/{id}/cards/{position} | title、instructions、criteria、agent_id 任选 | 计划，只能在 draft 改 |
| POST /api/plans/{id}/start | `{}` | 计划。用户点「开工」，只有这里会开始干活 |
| POST /api/plans/{id}/stop | `{}` | 计划 |
| POST /api/plans/{id}/cards/{position}/retry | `{}` | 计划，只用于 failed |
| GET /api/plans/{id}/cards/{position}/files/{路径} | 路径做 URL 编码 | File，不得越出该卡文件夹 |

派活先看能力，再看额度：剩余多的先派，查不到额度的按「不清楚」轮流。检查的人不能是做的人；只有一个 AI 能用时由它检查并在 review 里写明「没有第二家检查」。不合格退回一次，再不合格为 failed。

`work.plan_cards(app, *, discussion_id=None, request=None)` 接受两种来源中的一种并返回整数计划 ID，讨论来源须已有结论。`work.get_plan(app, plan_id)` 返回详情，卡片按 position 升序。`work.start_plan(app, plan_id)` 和 `work.retry_card(app, plan_id, position)` 返回更新后的计划。登记执行时原子认领卡片并增加 attempt，复核同一次执行。写结果与推进状态在同一事务完成。重启时将已失去进程的执行或复核标记失败，按计划状态恢复尚未派出的卡片。

## 记忆

表 `memory`：id、text、source（`user` 或 AI 的 ID）、created_at、updated_at。

| 方法与路径 | 输入 | 输出 |
| --- | --- | --- |
| GET /api/memory | | `{"items": [...]}` |
| POST /api/memory | `{"text"}` | 201 和该条 |
| POST /api/memory/{id} | `{"text"}` | 该条 |
| POST /api/memory/{id}/delete | `{}` | `{"ok": true}` |

函数：`memory.context(app, limit=6000)` 返回放进提问里的一段文字，没有则为空串。`memory.add(app, text, source)` 返回写入的记忆行。列表按 id 降序，新增或编辑要求 text 为非空字符串，编辑保留原 source 并刷新 updated_at。

## 界面

样式分四份：`tokens.css` 颜色、字号和间距，`styles.css` 共用部件，`home.css` 首页，`chat.css` 圆桌，主题在 `themes/`。`markdown.js`、`dialog.js`、`quote.js`、`voice.js` 各管一件事：排版、弹窗、引用、语音输入。

- 页面：首页（提问框和最近的讨论、分工卡）、圆桌、分工卡、成品、记忆、接入 AI、设置。
- 圆桌像群聊：输入框固定在底部，内容随窗口铺满，每位 AI 有头像和名字，过程可以收起，可以引用一段再追问。
- 头像是一种底色加名字首字，不用各家公司的标志。

页面用 `web/` 下的静态文件，`GET /<名字>.js|css|svg` 直接可取，图标可以内联。语言、深浅色存在浏览器的 localStorage。`GET /api/session` 返回 token 和 data_dir。所有来自 AI、接入文件和用户的文字先过 `esc()` 再进页面，Markdown 由 `markdown.js` 转义后画出。页面策略禁止行内脚本和行内样式。

文件：`lang.js` 语言、深浅色和程序自己那些提示的英文，`core.js` 共用部分，`roundtable.js` 圆桌，`plans.js` 分工卡和成品，`connect.js` 接入 AI，`pages.js` 首页、记忆、设置和换页；接入页等后加的样式放在 `bao.css`。
