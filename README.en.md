# Bao OS

[简体中文](README.md) · **English**

Bao OS is a small program that runs on your own computer. It takes the AI command-line tools you have already installed and signed in to (such as Claude Code, Codex CLI and Antigravity) and seats them at a "roundtable" to answer the same question: each answers on its own, they point out each other's mistakes, and one writes a conclusion. If you like the conclusion, it becomes a few "work cards". Nothing starts until you press **Start**; then one AI does each card, a different one checks it, and the files appear on the **Results** page.

It never signs in to any AI for you and needs no API key. Every question goes to the unmodified original tool on your computer, using the sign-in and subscription you already have in that tool.

> Status: early release. The "How far it has been tested" section below says plainly what has been tried with real AIs and what is covered only by automated tests.

## Start in three steps

You need Python 3.9 or newer on macOS, Windows or Linux. Bao OS uses only the Python standard library; there is nothing else to install.

1. **Start it.**

   **Windows (new, not yet tried with real AIs):** click the green **Code** button on this page, then **Download ZIP**. Unpack it and double-click `start-windows.bat` in the folder. If Python is missing, it tells you where to get it. Windows may warn that the file came from the internet; it is plain text, so you can read it in Notepad first.

   **macOS, Linux:** in this folder, run:

   ```sh
   python3 -B -m bao_os
   ```

   The terminal prints an address like `http://127.0.0.1:PORT/` and tries to open your default browser. Press Ctrl+C to quit.

2. **Walk through the offline demo first.** Two demo AIs ("Echo demo" and "List demo") come turned on. They stay offline, cost nothing, and give fixed sample answers. Write a message in **Team chat** on the home page and send it. You land in the roundtable: two answers, a review of each, and a conclusion. Press **Do it** to turn the conclusion into work cards, press **Start**, and when the cards are done open **Results** to see the file.

3. **Connect your own AI.** Open **Connect** in the sidebar. Bao OS scans this computer for the supported tools and checks whether each is signed in. Press **Try** on the one you want: first you see the full command it will run, and after you confirm, the tool answers a one-line greeting. If it answers, press **Use it**. Once any real AI is in use, new roundtables invite the real AIs and leave the demos out.

Options:

| Option | What it does |
| --- | --- |
| `--data-dir PATH` | Use another data folder. Default: `.bao-os` in your home folder |
| `--port PORT` | Use a fixed port. Default: one chosen by the system |
| `--no-browser` | Do not open the browser |

Switch the interface language (简体中文 / English) and light or dark look in **Settings**.

## Connect your own AI

**Built-in connections** (in `agents/`; they show up on the **Connect** page):

| Tool | How Bao OS runs it | Tested |
| --- | --- | --- |
| Claude Code | Skips user, project and local settings by default. You can opt into user settings on the connections page. These may run hooks. Try again and enable after switching. MCP tools stay off. Chat allows reading and web search, with writes added for editing | Greeting answered on 2026-12-29 |
| Codex CLI | Read-only sandbox to answer; `workspace-write` to change files | Greeting answered on 2026-12-29 |
| Antigravity (`agy`) | The command always sets `useG1Credits:false`, so Google AI extra credits are not used. Sandbox to answer, with writing files and running commands denied; `accept-edits` mode to change files, also without running commands | Greeting answered on 2026-12-29 |
| Gemini CLI, Kimi CLI, OpenCode, Qwen Code, Ollama | Answer questions only; never change files | Not installed on the test machine, not tested |

Two more things on Windows. Antigravity's sandbox works only on recent versions of Windows 11; elsewhere only the deny rules in the command remain ([official page](https://antigravity.google/docs/sandbox)). Codex may need its [Windows sandbox](https://learn.chatgpt.com/docs/windows/windows-sandbox) set up in the original tool before it can write files.

The command options come from each tool's official documentation. The check list with links is in [docs/cli-connections.md](docs/cli-connections.md) (Chinese), and the real-machine test is in [docs/local-cli-smoke.md](docs/local-cli-smoke.md) (Chinese).

**Any other tool** that answers one question in the terminal can be connected, in one of two ways:

- At the bottom of the **Connect** page, fill in a name, an ID and the command. Write `{prompt}` where the question goes, or leave it out to send the question on standard input. Press **Add**.
- Write a connection file and bring it in with **Import a file**. Fields and examples: [Connection file guide](docs/connect-guide.en.md).

A new connection starts turned off. **Try** it first; once it answers, **Use it**.

## Privacy and sign-in boundaries

- **Local only.** The web server listens on `127.0.0.1` only, checks Host and Origin, and every write needs a random token created at start-up. Bao OS itself makes no internet connections and has no analytics or telemetry.
- **Your question goes to the AIs you choose.** Roundtable questions, work cards, and every item on the **Memory** page are sent as prompt text to each tool you turned on, and that tool sends them to its own provider. What leaves your computer from there, and how it is kept, is up to each provider's terms. The exception is Ollama: Bao OS points it at the local address and turns off its cloud features.
- **Sign-in happens in the original tools.** Bao OS never reads or stores passwords, tokens or API keys. To see whether you are signed in, it runs each tool's own status command (for example `claude auth status --text`, `codex login status`, `agy login --status`) and does not keep the output. These checks of the built-in connections (version and sign-in) run by themselves when you open the Connect page, without a dialog; connections you add yourself never run a command on their own. For tools whose sign-in cannot be checked, a successful greeting is what makes them ready.
- **Commands run as you.** Commands in connection files are programs run directly, with your own permissions. Before a tool is turned on, the full command is shown for you to confirm; if the command changes later, the tool is turned off automatically. Add only tools you trust.
- **Where files can change.** Questions run in an empty folder. A card that changes files runs in that card's own folder, with each tool's own sandbox or permission options. That boundary relies on the original tool honouring those options; the write limits of each real tool have not all been re-checked yet.
- **Cost.** Bao OS does not check your subscription. For tools that can charge extra, a one-line note appears before **Try** and **Use it** (for example Claude extra usage or Codex auto top-up). Turn those off in the tool itself.
- **Voice input** uses the browser's built-in speech recognition. Chrome and some other browsers may send your voice to the browser maker's service. If you do not want that, do not press the microphone.
- **Where your data is.** By default everything is in `~/.bao-os/`: `runs.sqlite3` (discussions, cards, memory, run records), `agents/` (connections you added), `chat/` (the empty folder used to answer questions), `work/` (card results). Delete that folder to erase it all.

Also note that Codex reads your own global instructions, so its answers may use a name or style you set up for it elsewhere.

## How far it has been tested

Recorded on 2026-12-29 on one macOS computer unless noted.

| What | Status |
| --- | --- |
| Claude Code, Codex CLI and Antigravity answer **Try** on the Connect page | Tested: all three answered a greeting (3 to 9 seconds) |
| A roundtable in the browser with Claude and Antigravity: two answers, reviews, a conclusion, then draft work cards | Tested twice. In the first run Claude's review came back empty, saying "the previous one was interrupted"; the cause was not found. The second run was normal |
| A request written directly, split into one card; Claude wrote the file, Antigravity accepted it, and it showed on Results | Tested |
| One roundtable carried all the way through Start to Results | Tested: the conclusion became one card, Claude wrote the list, Antigravity accepted it, and it could be downloaded from Results. On the first Start Antigravity delivered nothing; after a fix, **Try again** worked |
| Antigravity writing files: the answer command cannot write (file writes and terminal commands are both denied), the edit command can write in the current folder | Tested |
| Asking on, pausing and resuming a roundtable | Tested |
| Waiting for quota and skipping | Automated tests only |
| Gemini CLI, Kimi CLI, OpenCode, Qwen Code, Ollama | Not tested (commands written from official docs) |
| A roundtable with GPT (Codex CLI) and Gemini (Antigravity), then one card | Tested on 2026-12-30: two answers, reviews and a conclusion; Gemini wrote the file, and GPT opened it and accepted it |
| Windows | On 2026-12-30 all automated tests passed on GitHub's Windows machines, including the start file, the offline demo from discussion to result, and stopping a working AI when the window is closed. Not yet tried with real AIs |
| Linux | The automated tests pass on GitHub's Linux machines; not yet tried with real AIs |

Automated tests:

```sh
python3 -B run_tests.py
```

## How it differs from AionUi and Consilium

Taken from each project's GitHub page on 2026-12-29. Only what those pages show is listed, and it may have changed since.

| | Bao OS | [AionUi](https://github.com/iOfficeAI/AionUi) | [Consilium](https://github.com/TemurTurayev/consilium) |
| --- | --- | --- | --- |
| What it is | A local web app: roundtable plus work cards | A desktop "Cowork" app where AI agents read files, write code, browse, make images and automate tasks on your computer | A mainly command-line multi-agent orchestrator, described as "beta software" |
| Licence | MIT | Apache-2.0 | MIT |
| Stack and install | Python standard library, no dependencies, opens in your browser | Electron desktop app; download from Releases or `brew install aionui` | Rust; install script or `cargo install`, plus a local web UI |
| Platforms | macOS, Windows, Linux | macOS, Windows, Linux | macOS, Linux x86_64; Windows through WSL |
| How models are used | Only through the original CLI tools you signed in to; no API keys | Built-in agent engine that takes an API key; can also detect and drive 20+ CLI agents, including Claude Code, Codex, Gemini CLI and Antigravity | Runs the official CLIs, does not proxy model APIs, no provider API keys; Claude Code, Codex, `agy`, Grok experimental |
| Several AIs together | Each answers, each reviews another's answer, one concludes; the conclusion becomes cards, you press Start, one AI does each card and another checks it | Team mode: a Leader agent splits subtasks among teammate agents with a shared workspace and task board | `council`: independent answers, anonymized peer review, a chairman's synthesis; also `review` (audits a Git diff) and `conduct`/`auto` (splits work, runs checks, another model reviews) |
| Other features | Memory shared by all AIs; Chinese and English interface. Quota display is wired up, but no built-in connection has a quota command yet | Remote web access, Telegram and other chat apps, scheduled tasks, central MCP management | MCP server, quota command |
| Data | Local SQLite | Page says all data is stored locally in SQLite | Page says prompts, diffs and results stay on your machine unless a provider CLI sends them as part of a run |
| Size | Early personal project | About 35k stars shown | 9 stars shown |

In short: AionUi does much more, supports many more tools and every major platform, and suits people who want a full desktop AI workspace. Consilium is aimed at programmers and goes deeper on the command line and code review. Bao OS is far smaller. What it offers is no dependencies to install, every command that lets an AI answer or change files shown to you before you turn it on, and your approval at each step from discussion to work. It suits non-programmers who want a few AIs to talk an idea through before anything is done.

Sources (all read on 2026-12-29):

- AionUi: <https://github.com/iOfficeAI/AionUi>
- Consilium: <https://github.com/TemurTurayev/consilium>

## Contributing and security

- To change code or add a connection: [CONTRIBUTING.md](CONTRIBUTING.md)
- To report a security problem: [SECURITY.md](SECURITY.md)
- Internal API and tables: [design document](docs/design.md) (Chinese)

## Licence

[MIT](LICENSE)
