# 参与贡献 · Contributing

[中文](#中文) · [English](#english)

## 中文

谢谢你愿意帮忙。Bao OS 是一个小项目，希望保持「不用装依赖、命令先给用户看、每一步都由用户点头」这几条。

### 开始

```sh
python3 -B -m bao_os --no-browser --data-dir /tmp/bao-dev   # 用临时数据目录启动
python3 -B run_tests.py                                     # 全部测试
```

需要 Python 3.9 或更新版本，macOS、Windows 或 Linux。只有 Windows 不一样的地方都写在 `bao_os/system.py`。Windows 上把 `python3` 换成 `py`。不要引入第三方依赖：后端只用 Python 标准库，前端只用原生 JavaScript 和 CSS。

### 代码在哪里

模块划分和每个模块负责的文件见 [docs/design.md](docs/design.md) 的「模块约定」。简单说：

| 改什么 | 文件 | 测试 |
| --- | --- | --- |
| 接入 AI | `bao_os/connect.py`、`adapters.py`、`runner.py`、`agents/` | `tests/test_connect.py` |
| Windows 的差异 | `bao_os/system.py`、`start-windows.bat` | `tests/test_system.py` |
| 圆桌讨论 | `bao_os/discuss.py` | `tests/test_discuss.py` |
| 分工卡 | `bao_os/work.py` | `tests/test_work.py` |
| 记忆 | `bao_os/memory.py` | `tests/test_memory.py` |
| 界面 | `web/` | `tests/test_web.py` |

`server.py`、`store.py` 是公共部分。改模块之间的接口时，先改 `docs/design.md`，再一起改用到它的模块。

### 提交改动

- 一次只做一件事，附上测试。所有测试要通过。
- 界面上的文字中英文都要写（`tr("中文", "English")`）。来自 AI、接入文件和用户的文字一律先过 `esc()`。页面不允许行内脚本和行内样式。
- 新增或修改自带接入：照 [接入文件编写说明](docs/connect-guide.md) 最后一节，命令参数要有官方文档依据，写明查阅日期和网址。
- 说明里写清楚哪些是真机试过的，哪些只跑了自动测试。没试过的不要写成「已验证」。
- 不要提交任何密钥、令牌、个人资料或自己的数据目录。
- 不要加会让用户另外花钱的默认设置。可能收费的地方写 `cost_note`。

### 许可

提交即表示你同意你的贡献按 [MIT 许可证](LICENSE) 发布。

## English

Thank you for helping. Bao OS is a small project and wants to stay that way: nothing extra to install, every command shown to the user first, and the user's approval at each step.

### Getting started

```sh
python3 -B -m bao_os --no-browser --data-dir /tmp/bao-dev   # start with a throwaway data folder
python3 -B run_tests.py                                     # all tests
```

You need Python 3.9 or newer on macOS, Windows or Linux. Whatever only Windows does differently is in `bao_os/system.py`. On Windows, type `py` instead of `python3`. Do not add third-party dependencies: the back end uses only the Python standard library, the front end only plain JavaScript and CSS.

### Where the code is

The module layout and the files each module owns are in the "模块约定" (module contract) section of [docs/design.md](docs/design.md). In short:

| Area | Files | Tests |
| --- | --- | --- |
| Connecting AIs | `bao_os/connect.py`, `adapters.py`, `runner.py`, `agents/` | `tests/test_connect.py` |
| What Windows does differently | `bao_os/system.py`, `start-windows.bat` | `tests/test_system.py` |
| Roundtable | `bao_os/discuss.py` | `tests/test_discuss.py` |
| Work cards | `bao_os/work.py` | `tests/test_work.py` |
| Memory | `bao_os/memory.py` | `tests/test_memory.py` |
| Interface | `web/` | `tests/test_web.py` |

`server.py` and `store.py` are shared. To change an interface between modules, change `docs/design.md` first, then every module that uses it.

### Sending a change

- One thing per change, with tests. All tests must pass.
- Every interface string needs Chinese and English (`tr("中文", "English")`). Text from AIs, connection files and users always goes through `esc()`. Pages may not use inline scripts or inline styles.
- Adding or changing a built-in connection: follow the last section of the [connection file guide](docs/connect-guide.en.md). Base command options on official documentation, with the date read and the link.
- Say clearly what was tried on a real machine and what only ran the automated tests. Do not call something "verified" if it was not tried.
- Never commit keys, tokens, personal data or your own data folder.
- Do not add defaults that could cost users extra money. Write a `cost_note` where charges are possible.

### Licence

By contributing you agree that your contribution is released under the [MIT Licence](LICENSE).
