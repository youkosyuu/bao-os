# Connection file guide

[简体中文](connect-guide.md) · **English**

A connection file tells Bao OS how to use an AI command-line tool: how to find it, how to see whether it is signed in, how to hand it a question, and where to read the answer. This page follows the checks in `bao_os/adapters.py`. The example files are in [examples/](examples/) and are checked automatically by `tests/test_docs.py`.

## The easy way

Three boxes at the bottom of the **Connect** page are enough:

- **Name**: what is shown.
- **ID**: starts with a lower-case letter; only lower-case letters, digits, `-` and `_`; up to 48 characters.
- **Command**: write `{prompt}` where the question goes, for example `my-ai ask {prompt}`. Without `{prompt}`, the question is sent on standard input.

The page builds a connection file from these: install and sign-in checks both run `<program> --version`, the answer is read as plain text, and only the **Chat** ability is on. For file changes, JSON output and other settings, write a connection file yourself and import it.

## Where the file goes and what it looks like

| Use | Place and format |
| --- | --- |
| For yourself | Use **Import a file** with a `{"id": "ID", "adapter": {…}}` file. It is saved as `<data folder>/agents/<ID>.json`, holding only the `adapter` part. **Export** gives you the same `{"id", "adapter"}` format |
| Shipped with Bao OS (contributors) | Put it in `agents/<ID>.json`, holding only the `adapter` part; the file name is the ID |

Your own IDs must not repeat a built-in one. If you edit a file in `<data folder>/agents/` by hand and break it, Bao OS stops at start-up with an error: a format error names the file, and a clash with a built-in ID says `duplicate built-in adapter ID`. Fix or move that file.

The smallest import file ([examples/my-ai.json](examples/my-ai.json)):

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

`my-ai` and `example.com` are made up. Use the real tool's command and official links.

## Required fields

| Field | How to write it |
| --- | --- |
| `name` | A non-empty display name |
| `detect` | Command (argv array) that checks the tool is installed; exit code 0 means yes |
| `login_check` | Command that checks sign-in; exit code 0 means signed in |
| `run` | Command that answers a question. It should be read-only |
| `input` | `argument`: the single `{prompt}` in `run` is replaced by the whole question. `stdin`: the question is written to standard input in UTF-8, then input is closed |
| `output` | `{"mode": "text"}` reads all of standard output. `{"mode": "json", "field": "response"}` reads one field of a single JSON object. `{"mode": "jsonl", "field": "a.b"}` parses each line and joins that field's text in order |
| `capabilities` | All four booleans: `chat` (answer), `edit_files` (change files), `web` (search the web), `draw` (make pictures). Work cards are assigned by these |
| `install_url`, `login_url` | `https://` links to the official install and sign-in pages. Give both, or set both to `null` |

## Optional fields

| Field | How to write it |
| --- | --- |
| `run_edit` | Command for changing files, same format as `run`; it should write only in the current folder. With it, `capabilities.edit_files` must be `true`; without it, `false` |
| `locations` | Usual absolute paths of the program; may start with `~/`, or on Windows with `C:\\…` (write each backslash twice in JSON). Needed for tools inside a desktop app bundle that are not on PATH |
| `cost_note` | One sentence: when it may charge extra and where to turn that off. Shown before **Try** and **Use it** |
| `documentation` | `{"date": "date read", "command_url": "command reference link"}`, both non-empty text |
| `tested` | `{"date": "date", "note": "result"}`. Only for real trials; leave it out otherwise |
| `quota`, `quota_output` | Quota command and how to read it: `quota_output` is `{"remaining": "field path", "resets_at": "field path"}`, where `remaining` is the percentage left, 0 to 100. Currently run for built-in connections only |

Any other field is rejected.

## Rules for commands

- A command is a JSON array of strings, the first being the program. It is **run directly, not through a shell**: pipes, `~`, `$VARIABLES` and quotes are not expanded.
- A program name without a path is looked up in PATH, then `~/.local/bin`, `/opt/homebrew/bin`, `/usr/local/bin`, then `locations`. On Windows: PATH, `~/.local/bin`, `~/AppData/Roaming/npm`, then `locations`.
- On Windows, a tool installed with npm is a `.cmd` script. Bao OS reads which program is behind it, starts that directly and shows you that command. If it cannot tell, it refuses any argument with quotes, `&`, `%`, line breaks, Chinese and the like, because Windows would change them. Give such a tool its question through `stdin`, or use its `.exe` version.
- One Windows command can hold about 32,000 characters. A longer question gets a clear message.
- `@python` means the Python that runs Bao OS.
- `{app_root}` becomes the Bao OS folder, for config files shipped with it, such as `{app_root}/agents/gemini-chat.toml`.
- With `input` set to `argument`, `run` and `run_edit` must each contain exactly one `{prompt}` **as an item of its own**. It cannot be the first item and cannot be written as `--q={prompt}`. With `stdin`, `{prompt}` must not appear.
- `detect`, `login_check` and `quota` must not contain `{prompt}`.
- A failing command (non-zero exit code) or a missing answer field counts as no answer.

A `jsonl` example ([examples/my-coder.json](examples/my-coder.json)): with `"field": "message.text"`, the output below gives the answer `Hello`. Lines without the field are skipped; invalid JSON is a failure.

```text
{"message":{"text":"Hel"}}
{"type":"progress"}
{"message":{"text":"lo"}}
```

## What happens after you add it

1. On import or add, the page first shows the `run` and `run_edit` commands and the `cost_note`. It is saved only after you confirm, and it starts **turned off**.
2. For connections you add, **Scan again** only checks that the `run` program can be found. It does not run `detect`, `login_check` or the quota command. The program name is resolved to an absolute path, and the full resolved command is what you see and confirm.
3. **Try** runs `run` in an empty folder (`<data folder>/chat/`) with the question 「请只回复一句问候，不调用工具，不访问文件。」 ("Reply with one greeting only; do not call tools or open files.") and waits up to 60 seconds. Only an answer makes it ready.
4. **Use it** asks you to confirm the commands again. If a command changes later (for example you edit the file and restart), or the program resolves to another path, the connection is turned off and must be tried and turned on again.
5. In use, roundtable questions run `run` in `<data folder>/chat/`. Cards that change files run `run_edit` in `<data folder>/work/<plan>/<card>/`.

## Safety

- Commands run as you, with your permissions. `capabilities` is only for the page and for assigning work; it does **not** limit what a command can do. Real read and write limits come from the tool's own options, such as a read-only sandbox or tools turned off.
- Pick the tool's read-only or no-tools mode for `run`. Put modes that can write files only in `run_edit`.
- Import only connection files you trust and understand. Read the command shown before you confirm.
- Never put API keys or tokens in a connection file. Sign in inside the original tool.
- Your questions, work cards and all memory items are given to the tool, which sends them to its provider.

## Shipping a connection with Bao OS (contributors)

On top of the rules above:

- Base every command option on official documentation. Put the date and link in `documentation`, and add a row to [cli-connections.md](cli-connections.md).
- Add a `cost_note` if the tool may charge extra. If the tool has a switch to avoid paid credits, put it in the command (like agy's `--settings {"useG1Credits":false}`).
- Write `tested` only after a real trial, and note it in [local-cli-smoke.md](local-cli-smoke.md).
- Run `python3 -B run_tests.py` and make sure everything passes.
