"use strict";
// Connect AI: what is on this computer, whether it is signed in, the exact command, and one switch to use it.
const agentStates = {
  unchecked: [tr("还没检查", "Not checked"), ""], missing: [tr("没装", "Not installed"), ""],
  login: [tr("要登录", "Sign in first"), "owner"], ready: [tr("可以用", "Ready"), "done"],
  unverified: [tr("待验证", "Verify first"), "owner"],
  error: [tr("检测失败", "Check failed"), "danger"],
};
const unknownState = () => [tr("状态未知", "Unknown state"), ""];
const stateInfo = agent => agentStates[agent.state] || unknownState();
const errorHints = {
  CLI_NOT_FOUND: tr("没找到这个程序，可以安装或检查路径。", "Program not found. Install it or check the path."),
  CLI_PERMISSION_DENIED: tr("没有权限启动这个程序，请检查权限。", "No permission to start this program. Check its permissions."),
  CLI_LAUNCH_FAILED: tr("程序启动失败，请检查安装是否完整。", "The program could not start. Check that it is installed correctly."),
  DETECT_TIMEOUT: tr("检测超时，可以再扫描一次，或检查程序是否卡住。", "The check timed out. Scan again, or see whether the program is stuck."),
  DETECT_FAILED: tr("检测没有成功，可以再扫描一次或检查程序。", "The check did not succeed. Scan again or inspect the program."),
  AUTH_CHECK_FAILED: tr("登录状态检查失败，可以重试；这不代表需要重新登录。", "Could not check whether you are signed in. Retry; this does not mean you need to sign in again."),
  AUTH_REQUIRED: tr("目前未登录或登录已失效，请按登录说明处理后再试问。", "You are not signed in, or the sign-in has expired. Follow the sign-in guide, then try again."),
  REQUEST_TIMEOUT: tr("请求超时，请稍后重试。", "The request timed out. Try again."),
  NETWORK_ERROR: tr("网络连接异常，请稍后重试。", "Network problem. Try again later."),
  EMPTY_RESPONSE: tr("工具没有返回有效回答，请重试。", "The tool returned no usable answer. Try again."),
  INVALID_OUTPUT: tr("工具返回的格式不符合要求，请检查接入配置后重试。", "The tool returned an unexpected format. Check the connection and try again."),
  UNKNOWN_ERROR: tr("这次请求没有成功，请稍后重试。", "This request did not succeed. Try again later."),
  RATE_LIMITED: tr("暂时被限流，请稍后重试。", "Temporarily rate limited. Try again later."),
  QUOTA_EXHAUSTED: tr("额度已耗尽，请稍后再试或更换接入。", "Quota is used up. Try again later or use another connection."),
  CANCELLED: tr("已取消。", "Cancelled."),
  MODEL_OPTIONS_UNAVAILABLE: tr("所选模型或思考强度不可用", "The selected model or reasoning effort is unavailable"),
};
const errorHint = code => errorHints[code] || (code ? tr("检测遇到未知问题，可以再扫描一次。", "The check hit an unknown problem. Scan again.") : "");
const failureHint = code => errorHints[code] || (code ? tr("这次请求没有成功，请稍后重试。", "This request did not succeed. Try again later.") : tr("没有收到有效答复", "No usable answer arrived"));
const retryNote = seconds => Number.isFinite(seconds) ? tr(`（约 ${seconds} 秒后可重试）`, ` (try again in about ${seconds}s)`) : "";
const stateOrder = { ready: 1, login: 2, unverified: 3, unchecked: 4, error: 5, missing: 6 };
const abilities = { chat: tr("聊天", "Chat"), edit_files: tr("改文件", "Files"), web: tr("上网", "Web"), draw: tr("画图", "Pictures") };
const commandLine = argv => !argv ? tr("没找到这个程序", "Program not found") : argv.map(part => /^[\w@%+=:,./-]+$/.test(part) ? part : `'${part.replaceAll("'", `'\\''`)}'`).join(" ");
const official = (label, url) => url ? `<a class="btn sm" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${label}</a>` : "";
const tried = {};

const effortLabels = { low: tr("低", "Low"), medium: tr("中", "Medium"), high: tr("高", "High") };
const modelOption = (value, label, selected) =>
  `<option value="${esc(value)}"${selected ? " selected" : ""}>${esc(label)}</option>`;
const effortOptions = (options, model, selected) =>
  modelOption("", tr("CLI 默认", "CLI default"), !selected) +
  (options.choices[model] || []).map(effort => modelOption(effort, effortLabels[effort], effort === selected)).join("");

function modelOptionsForm(agent) {
  const options = agent.model_options;
  if (!options || !["claude-code", "codex", "opencode"].includes(agent.id)) return "";
  const available = Object.keys(options.choices);
  const reason = {
    scan_version: tr("扫描本机 CLI 后可查看已核实的组合。", "Scan the local CLI to see verified combinations."),
    unverified_combinations: tr("当前 CLI 版本或提供方没有已核实的组合。", "No combinations have been verified for this CLI version or provider."),
    selection_unavailable: errorHints.MODEL_OPTIONS_UNAVAILABLE,
  }[options.reason];
  const defaultChoice = tr("CLI 默认", "CLI default");
  return `<details class="rt-extra"><summary>${tr("模型与思考强度", "Model and reasoning effort")}</summary>
    ${options.version ? `<p class="muted">CLI ${esc(options.version)}</p>` : ""}
    ${reason ? `<p class="muted" role="status">${esc(reason)}</p>` : ""}
    ${available.length || options.model ? `<form class="settings-fields" data-model-options>
      ${available.length ? `<label>${tr("模型", "Model")}<select class="select" name="model">
        ${modelOption("", defaultChoice, !options.model)}${available.map(model => modelOption(model, model, model === options.model)).join("")}
      </select></label><label>${tr("思考强度", "Reasoning effort")}<select class="select" name="effort">
        ${effortOptions(options, options.model, options.effort)}</select></label>` : ""}
      <p class="muted">${tr("更换模型或提高思考强度可能增加用量。保存后请试问并重新启用。",
        "Changing models or increasing effort can increase usage. Try the new command after saving, then enable it again.")}</p>
      <div class="record-actions">${available.length ? `<button class="btn sm" value="preview">${tr("预览命令", "Preview command")}</button>` : ""}
        ${options.model ? `<button class="btn sm" value="default">${tr("恢复 CLI 默认", "Restore CLI defaults")}</button>` : ""}</div></form>` : ""}
  </details>`;
}

function agentRow(agent) {
  // "In use" only when it can really be picked; an enabled tool that is not ready still shows what it lacks.
  const [label, tone] = inUse(agent) ? [tr("已启用", "In use"), "done"] : stateInfo(agent);
  const issue = errorHint(agent.error_code);
  const metric = quotaMetric(agent);
  const note = [Object.entries(agent.capabilities).filter(([, on]) => on).map(([key]) => abilities[key]).join("、"),
    metric.value === null ? "" : `${tr("剩", "left")} ${metric.text}`,
    isDemo(agent.id) ? tr("演示用，不联网", "Demo, stays offline") : "",
    agent.state === "unverified" ? tr("点击“试一下”验证当前命令。", "Choose Try to verify the current command.") : ""
  ].filter(Boolean).join(" · ");
  const usable = agent.state === "ready" || agent.state === "login" || agent.state === "unverified"
    || agent.state === "error";
  return `<div class="record-row rt-topic-row agent-row" data-agent="${esc(agent.id)}">${avatar(agent.id)}<div class="rt-topic-main">
    <span class="rt-topic-line"><strong>${esc(demoNames[agent.id] || agent.name)}</strong><span class="rt-topic-status" data-tone="${tone}">${label}</span></span>
    <span class="rt-topic-note">${esc(note)}</span>
    ${issue ? `<p class="agent-tried" role="status">${esc(issue)}</p>` : ""}
    ${tried[agent.id] ? `<p class="agent-tried" role="status">${esc(tried[agent.id].message)}</p>
      ${invocationDetails([tried[agent.id]])}` : ""}
    ${modelOptionsForm(agent)}
    <details><summary>${tr("命令和说明", "Command and links")}</summary>${commandBlock(agent)}
      ${agent.tested?.date ? `<p class="muted">${tr("接入文件实测记录", "Adapter test record")} · ${esc(agent.tested.date)}</p>` : ""}
      <div class="plan-controls">${official(tr("安装说明", "How to install"), agent.install_url)}${official(tr("登录说明", "How to sign in"), agent.login_url)}
        <a class="btn sm" download href="/api/agents/${esc(agent.id)}/export">${tr("导出", "Export")}</a>
        ${agent.builtin ? "" : `<button type="button" class="btn sm" data-agent-action="remove">${tr("删除", "Remove")}</button>`}</div></details></div>
    <div class="agent-actions">
      ${agent.state === "missing" ? official(tr("去安装", "Install"), agent.install_url) : ""}
      ${agent.state === "login" ? official(tr("去登录", "Sign in"), agent.login_url) : ""}
      ${usable ? `<button type="button" class="btn sm" data-agent-action="try">${tr("试一下", "Try")}</button>` : ""}
      ${agent.enabled ? `<button type="button" class="btn sm" data-agent-action="off">${tr("停用", "Turn off")}</button>`
        : usable ? `<button type="button" class="btn sm primary" data-agent-action="on">${tr("启用", "Use it")}</button>` : ""}</div></div>`;
}

function commandBlock(agent) {
  return `<p class="muted">${tr("回答问题时运行", "To answer, it runs")}</p><pre class="agent-command">${esc(commandLine(agent.command))}</pre>
    ${agent.edit_command ? `<p class="muted">${tr("分工卡要改文件时运行，只在那张卡的文件夹里写", "For cards that change files, inside that card's folder only")}</p>
      <pre class="agent-command">${esc(commandLine(agent.edit_command))}</pre>` : ""}
    ${agent.cost_note ? `<p class="plan-risk">${esc(said(agent.cost_note))}</p>` : ""}`;
}

// Resolves to true only when the user has seen the commands and said yes.
function confirmCommands(title, agent, ok) {
  return new Promise(resolve => {
    const box = document.createElement("dialog");
    box.className = "modal-card ask-dialog";
    box.setAttribute("aria-label", title);
    box.innerHTML = `<form method="dialog"><h3>${esc(title)}</h3>${commandBlock(agent)}
      <div class="record-actions"><button class="btn" value="">${tr("取消", "Cancel")}</button>
      <button class="btn primary" value="ok">${ok}</button></div></form>`;
    box.addEventListener("close", () => { resolve(box.returnValue === "ok"); box.remove(); });
    document.body.append(box);
    box.showModal();
    box.querySelector("[value=ok]").focus();
  });
}

// Asks the greeting after the commands were confirmed. A good answer is what makes a tool "ready".
async function askGreeting(agent) {
  showToast(tr("正在等它回答…", "Waiting for its answer…"), 60000);
  const result = await api(`agents/${agent.id}/try`, { command: agent.command });
  const ok = result.status === "ok" && Boolean(result.answer && result.answer.trim());
  const message = ok ? `${tr("它回答了：", "It said: ")}${said(result.answer)}`
    : `${tr("没答上来：", "No answer: ")}${failureHint(result.error_code)}${retryNote(result.retry_after)}`;
  tried[agent.id] = { message, status: result.status, invocation: result.invocation };
  showToast(ok ? tr("试成功了", "It works") : tr("没答上来", "No answer"));
  return ok;
}

const agentActions = {
  async try(agent) {
    if (!isDemo(agent.id) && !await confirmCommands(tr(`让 ${agentName(agent.id)} 回答一句问候`, `Ask ${agentName(agent.id)} to say hello`), agent, tr("试一下", "Try"))) return;
    await askGreeting(agent);
  },
  // A tool that is not ready yet answers a greeting first; only a good answer turns it on.
  async on(agent) {
    const ready = agent.state === "ready";
    if (!await confirmCommands(ready ? tr(`启用 ${agentName(agent.id)}`, `Use ${agentName(agent.id)}`)
      : tr(`先让 ${agentName(agent.id)} 回答一句问候，答上来就启用`, `${agentName(agent.id)} answers a greeting first, then it is turned on`),
      agent, tr("启用", "Use it"))) return;
    if (!ready && !await askGreeting(agent)) return;
    await api(`agents/${agent.id}/enable`, { enabled: true, command: agent.command, edit_command: agent.edit_command });
    showToast(tr("已启用", "In use"));
  },
  async off(agent) { await api(`agents/${agent.id}/enable`, { enabled: false, command: agent.command }); },
  async remove(agent) {
    if (await window.POS_ASK({ title: tr(`删除 ${agent.name}？`, `Remove ${agent.name}?`), ok: tr("删除", "Remove"), danger: true })) await api(`agents/${agent.id}/delete`, {});
  },
};

async function importAgent(text) {
  let data;
  try { data = JSON.parse(text); } catch { throw new Error(tr("这不是有效的接入文件。", "This is not a valid connection file.")); }
  if (!Array.isArray(data?.adapter?.run)) throw new Error(tr("接入文件里缺少运行命令。", "The connection file has no command to run."));
  const { adapter } = data;
  if (!await confirmCommands(tr(`添加 ${adapter.name || data.id}`, `Add ${adapter.name || data.id}`),
    { command: adapter.run, edit_command: adapter.run_edit, cost_note: adapter.cost_note }, tr("添加", "Add"))) return;
  await api("agents", { id: data.id, adapter });
  showToast(tr("已添加。先试一下，再启用。", "Added. Try it, then turn it on."), 5000);
  await scan();
}

// The short form: a name and a command are enough for most tools.
function customAgent(form) {
  const { id, name, run, output } = Object.fromEntries(new FormData(form));
  const argv = (run.match(/'[^']*'|"[^"]*"|\S+/g) || []).map(part => part.replace(/^(['"])(.*)\1$/, "$2"));
  return JSON.stringify({ id, adapter: {
    name, detect: [argv[0], "--version"], login_check: [argv[0], "--version"], run: argv,
    input: argv.includes("{prompt}") ? "argument" : "stdin", output: { mode: output },
    capabilities: { chat: true, edit_files: false, web: false, draw: false }, install_url: null, login_url: null,
  } });
}

async function scan() {
  await api("agents/scan", {});
  await loadAll();
}

async function agentsPage() {
  const order = agent => inUse(agent) ? 0 : (stateOrder[agent.state] ?? 7);
  const rows = [...state.agents].sort((a, b) => isDemo(a.id) - isDemo(b.id) || order(a) - order(b));
  const top = root.querySelector(".scroll-view")?.scrollTop || 0;
  root.innerHTML = `<div class="scroll-view"><div class="container-narrow rt-page">
    <section class="card rt-past" aria-label="${tr("这台电脑上的 AI", "AIs on this computer")}"><h3 class="card-title">${tr("这台电脑上的 AI", "AIs on this computer")}</h3>
      ${rows.map(agentRow).join("")}</section>
    <section class="card rt-form"><h3 class="card-title">${tr("接入别的 AI", "Connect another AI")}</h3>
      <p class="muted rt-hint">${tr("任何能在终端里问一句答一句的工具都行。命令以你的身份在这台电脑上运行，只加你信得过的。",
        "Any tool that answers a question in the terminal will do. The command runs as you on this computer, so add only what you trust.")}</p>
      <form class="settings-fields" id="customForm"><div class="grid-2">
        <label>${tr("名字", "Name")}<input class="input" name="name" required maxlength="60"></label>
        <label>${tr("代号（小写英文）", "ID (lower case)")}<input class="input" name="id" required pattern="[a-z][a-z0-9_\\-]{0,47}"></label></div>
        <label>${tr("命令。问题写成 {prompt}，不写就从标准输入给它", "Command. Put {prompt} where the question goes, or leave it out to send it on standard input")}
          <input class="input" name="run" required placeholder="my-ai ask {prompt}"></label>
        <input type="hidden" name="output" value="text">
        <div class="record-actions"><button type="button" class="btn sm" id="btnImport">${tr("导入接入文件", "Import a file")}</button>
          <button class="btn sm primary">${tr("添加", "Add")}</button></div></form>
      <input type="file" id="importFile" accept=".json,application/json" hidden></section></div></div>`;
  root.querySelector(".scroll-view").scrollTop = top;
  $("topbarControls").innerHTML = `<button type="button" class="btn sm primary" id="btnScan">${tr("重新扫描", "Scan again")}</button>`;
  $("btnScan").onclick = event => once(event.currentTarget, async () => { event.target.textContent = tr("正在扫描…", "Scanning…"); await scan(); await refresh(); });
  root.querySelectorAll("[data-agent-action]").forEach(button => button.onclick = () => once(button, async () => {
    const id = button.closest("[data-agent]").dataset.agent;
    await agentActions[button.dataset.agentAction](state.agents.find(agent => agent.id === id));
    await loadAll();
    await refresh();
  }));
  root.querySelectorAll("[data-model-options]").forEach(form => {
    const agent = state.agents.find(item => item.id === form.closest("[data-agent]").dataset.agent);
    const model = form.elements.namedItem("model"), effort = form.elements.namedItem("effort");
    if (model) {
      const refreshEffort = () => {
        effort.innerHTML = effortOptions(agent.model_options, model.value, model.value === agent.model_options.model
          ? agent.model_options.effort : null);
        effort.disabled = !model.value;
      };
      model.onchange = refreshEffort;
      refreshEffort();
    }
    form.onsubmit = event => {
      event.preventDefault();
      const button = event.submitter;
      once(button, async () => {
        const useDefault = button.value === "default";
        const selection = { model: useDefault ? null : model.value || null, effort: useDefault ? null : effort.value || null };
        const endpoint = `agents/${agent.id}/model-options`;
        const preview = await api(endpoint + "/preview", selection);
        const title = useDefault ? tr("恢复 CLI 默认", "Restore CLI defaults") : tr("确认模型和思考强度", "Confirm model and reasoning effort");
        if (!await confirmCommands(title, { ...preview, cost_note: agent.cost_note }, tr("保存", "Save"))) return;
        await api(endpoint, { ...selection, ...preview });
        delete tried[agent.id];
        await loadAll();
        await refresh();
      });
    };
  });
  $("customForm").onsubmit = event => {
    event.preventDefault();
    once(event.submitter, async () => { await importAgent(customAgent(event.target)); await refresh(); });
  };
  $("btnImport").onclick = () => $("importFile").click();
  $("importFile").onchange = event => {
    const [file] = event.target.files;
    event.target.value = "";  // choosing the same file again must still be noticed
    if (file) once($("btnImport"), async () => { await importAgent(await file.text()); await refresh(); });
  };
  if (state.agents.some(agent => agent.state === "unchecked") && !agentsPage.scanned) {
    agentsPage.scanned = true;
    $("btnScan").click();
  }
  return 0;
}
