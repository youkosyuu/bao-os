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
};
const errorHint = code => errorHints[code] || (code ? tr("检测遇到未知问题，可以再扫描一次。", "The check hit an unknown problem. Scan again.") : "");
const failureHint = code => errorHints[code] || (code ? tr("这次请求没有成功，请稍后重试。", "This request did not succeed. Try again later.") : tr("没有收到有效答复", "No usable answer arrived"));
const retryNote = seconds => Number.isFinite(seconds) ? tr(`（约 ${seconds} 秒后可重试）`, ` (try again in about ${seconds}s)`) : "";
const settingsSourceLabel = mode => mode === "user"
  ? tr("配置来源：仅用户配置", "Settings source: user only")
  : tr("配置来源：隔离（默认）", "Settings source: isolated (default)");
const stateOrder = { ready: 1, login: 2, unverified: 3, unchecked: 4, error: 5, missing: 6 };
const abilities = { chat: tr("聊天", "Chat"), edit_files: tr("改文件", "Files"), web: tr("上网", "Web"), draw: tr("画图", "Pictures") };
const commandLine = argv => !argv ? tr("没找到这个程序", "Program not found") : argv.map(part => /^[\w@%+=:,./-]+$/.test(part) ? part : `'${part.replaceAll("'", `'\\''`)}'`).join(" ");
const official = (label, url) => url ? `<a class="btn sm" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${label}</a>` : "";
const tried = {};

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
    ${agent.settings_mode ? `<p class="rt-topic-note agent-settings-note"><span>${esc(settingsSourceLabel(agent.settings_mode))}</span>
      <button type="button" class="btn sm" data-agent-action="settings">${tr("更改配置来源", "Change settings source")}</button></p>` : ""}
    ${issue ? `<p class="agent-tried" role="status">${esc(issue)}</p>` : ""}
    ${tried[agent.id] ? `<p class="agent-tried" role="status">${esc(tried[agent.id])}</p>` : ""}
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

function chooseSettings(agent) {
  return new Promise(resolve => {
    const box = document.createElement("dialog");
    box.className = "modal-card ask-dialog";
    box.setAttribute("aria-label", tr("Claude 配置来源", "Claude settings source"));
    box.innerHTML = `<form method="dialog"><h3>${tr("Claude 配置来源", "Claude settings source")}</h3>
      <p class="muted">${tr("选择 Bao OS 调用 Claude 时加载哪些设置。", "Choose which settings Bao OS loads when it runs Claude.")}</p>
      <div class="settings-fields agent-setting-choices">
        <label><span><input type="radio" name="settingsMode" value="isolated" ${agent.settings_mode === "isolated" ? "checked" : ""}> <strong>${tr("隔离（默认）", "Isolated (default)")}</strong></span>
          <span class="muted">${tr("不加载用户、项目或本地设置。已有环境变量仍可能生效。", "Skips user, project and local settings. Existing environment variables may still apply.")}</span></label>
        <label><span><input type="radio" name="settingsMode" value="user" ${agent.settings_mode === "user" ? "checked" : ""}> <strong>${tr("仅用户配置", "User settings only")}</strong></span>
          <span class="muted">${tr("只加载你的用户级设置（~/.claude/settings.json）；不加载项目或本地 .claude 配置，也不会自动扩展。", "Loads only your user-level settings (~/.claude/settings.json); project and local .claude configuration stay off.")}</span></label>
      </div>
      <p class="plan-risk">${tr("提醒：用户配置可能包含 Hooks，它们会在 Claude 运行时执行命令。只选择你信任的配置。", "Warning: user settings may contain Hooks that run commands when Claude runs. Only use settings you trust.")}</p>
      <p class="muted">${tr("切换后旧命令确认和试问失效；需要重新扫描、确认新命令并试问成功后再启用。", "Switching invalidates previous command approval and trial; scan again, confirm the new command, and pass a new trial before enabling.")}</p>
      <div class="record-actions"><button class="btn" value="">${tr("取消", "Cancel")}</button>
      <button class="btn primary" value="ok">${tr("确认更改", "Apply change")}</button></div></form>`;
    box.addEventListener("close", () => {
      const chosen = box.returnValue === "ok" ? box.querySelector('input[name="settingsMode"]:checked')?.value : null;
      box.remove();
      resolve(chosen && chosen !== agent.settings_mode ? chosen : null);
    });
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
  tried[agent.id] = ok ? `${tr("它回答了：", "It said: ")}${said(result.answer)}`
    : `${tr("没答上来：", "No answer: ")}${failureHint(result.error_code)}${retryNote(result.retry_after)}`;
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
  async settings(agent) {
    const mode = await chooseSettings(agent);
    if (!mode) return;
    showToast(tr("正在切换配置来源并重新检测…", "Switching settings source and checking again…"), 60000);
    await api(`agents/${agent.id}/settings`, { settings_mode: mode });
    delete tried[agent.id];
    await scan();
    showToast(tr("已切换。请确认新命令并试问，再启用。", "Switched. Confirm the new command and try it before enabling."), 5000);
  },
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
