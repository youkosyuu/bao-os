"use strict";
// Shared by all pages: requests, names, avatars, speech bubbles and small helpers.
const { esc, render: renderMd } = window.POS_MD;
const $ = id => document.getElementById(id);
const root = $("viewRoot");
const state = { agents: [], discussions: [], plans: [], session: null };

async function api(path, body) {
  const response = await fetch("/api/" + path, body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Bao-Token": state.session.token },
    body: JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(said(data.error) || tr("操作没有成功", "This did not work"));
  return data;
}

function showToast(message, duration = 2800) {
  const toast = $("toast");
  toast.textContent = message;
  toast.hidden = false;
  clearTimeout(showToast.timer);
  showToast.timer = setTimeout(() => { toast.hidden = true; }, duration);
}

// A button that is busy cannot be pressed twice, and an error is told instead of lost.
async function once(control, work) {
  if (control.dataset.busy) return;
  control.dataset.busy = "yes";
  control.disabled = true;
  try { return await work(); }
  catch (error) { showToast(error.message, 5000); }
  finally {
    delete control.dataset.busy;
    control.disabled = false;
  }
}

function openModal(html) {
  $("appModalCard").innerHTML = html;
  $("appModal").hidden = false;
  $("appModalCard").querySelector("input, select, button")?.focus();
}
function closeModal() { $("appModal").hidden = true; }
$("appModal").addEventListener("mousedown", event => { if (event.target === $("appModal")) closeModal(); });
document.addEventListener("keydown", event => { if (event.key === "Escape") closeModal(); });

const demoNames = { echo: tr("回声演示", "Echo demo"), organize: tr("列表演示", "List demo") };
const isDemo = id => Object.hasOwn(demoNames, id);
const shortNames = { "claude-code": "Claude", codex: "Codex", agy: "Antigravity", gemini: "Gemini", qwen: "Qwen", kimi: "Kimi" };
function agentName(id) {
  if (!id) return tr("自动安排", "Automatic");
  return demoNames[id] || shortNames[id] || state.agents.find(agent => agent.id === id)?.name || id;
}

function invocationDetails(history, title = tr("执行详情", "Run details")) {
  if (!history?.length) return "";
  const unknown = tr("未知", "Unknown");
  const statuses = {
    ok: tr("成功", "Succeeded"), error: tr("失败", "Failed"), timeout: tr("超时", "Timed out"),
    cancelled: tr("已取消", "Cancelled"), running: tr("运行中", "Running"), unavailable: tr("不可用", "Unavailable"),
  };
  const sources = { default: tr("CLI 默认", "CLI default"), isolated: tr("隔离", "Isolated"), user: tr("用户配置", "User settings") };
  const tools = {
    Read: tr("读取", "Read"), Glob: tr("匹配文件", "Match files"), Grep: tr("搜索内容", "Search contents"),
    Edit: tr("编辑", "Edit"), Write: tr("写入", "Write"), WebSearch: tr("网络搜索", "Web search"),
    WebFetch: tr("网页读取", "Fetch webpage"), "read-only": tr("只读沙箱", "Read-only sandbox"),
    "workspace-write": tr("工作区写入沙箱", "Workspace-write sandbox"), "tools-denied": tr("工具已禁用", "Tools disabled"),
    command_execution: tr("命令执行", "Command execution"), file_change: tr("文件改动", "File change"),
    web_search: tr("网络搜索", "Web search"), mcp_tool_call: tr("MCP 工具调用", "MCP tool call"),
    file_read: tr("读取文件", "File read"), file_search: tr("搜索文件", "File search"), tool_use: tr("工具调用", "Tool call"),
  };
  const toolList = items => Array.isArray(items) ? items.map(item => tools[item] || unknown).join(", ") || tr("无", "None") : unknown;
  const groups = history.map(entry => {
    const run = entry.invocation;
    const operation = { run: tr("对话", "Chat"), run_edit: tr("改文件", "Edit files") }[run?.operation];
    const role = { execution: tr("执行", "Execution"), review: tr("复核", "Review") }[entry.role];
    const attempt = entry.attempt ? tr(`第 ${entry.attempt} 次`, `Attempt ${entry.attempt}`) : "";
    const label = [role, attempt].filter(Boolean).join(" · ");
    const fields = [
      [tr("接入", "Agent"), run?.agent_id ? agentName(run.agent_id) : unknown],
      [tr("操作", "Operation"), operation || unknown],
      [tr("状态", "Status"), statuses[run?.status || entry.status] || unknown],
      [tr("进程耗时", "Process duration"), Number.isInteger(run?.duration_ms) ? `${run.duration_ms} ms` : unknown],
      [tr("配置来源", "Settings source"), sources[run?.config_source] || unknown],
      [tr("请求模型", "Requested model"), run?.requested_model || unknown],
      [tr("CLI 报告模型", "CLI-reported model"), run?.reported_model || unknown],
      [tr("请求思考强度", "Requested reasoning effort"), run?.reasoning_effort || unknown],
      [tr("命令工具范围", "Command tool scope"), toolList(run?.tool_scope)],
      [tr("观察到的工具", "Observed tools"), toolList(run?.tool_events)],
    ];
    return `${label ? `<strong>${esc(label)}</strong>` : ""}<dl class="invocation-fields">${fields.map(([key, value]) =>
      `<dt>${esc(key)}</dt><dd>${esc(value)}</dd>`).join("")}</dl>`;
  });
  return `<details class="rt-extra invocation-details"><summary>${esc(title)}</summary>${groups.join("")}</details>`;
}

// Seat colours. Known AIs have a fixed one; every other AI gets one by its place in the list.
const seatColours = ["amber", "green", "blue"];
const ownSeat = { "claude-code": "amber", codex: "blue", agy: "green", gemini: "green" };
function avatar(id) {
  const place = Math.max(0, state.agents.findIndex(agent => agent.id === id));
  return `<span class="msg-avatar meeting-avatar" data-seat="${ownSeat[id] || seatColours[place % 3]}" aria-hidden="true">${
    esc(id ? Array.from(agentName(id))[0] : "B")}</span>`;
}

const dateOf = value => new Date(/[Z+]/.test(value) ? value : value.replace(" ", "T") + "Z");
function timeLabel(value) {
  if (!value) return "";
  const date = dateOf(value), clock = date.toTimeString().slice(0, 5);
  return date.toDateString() === new Date().toDateString() ? clock : `${date.getMonth() + 1}/${date.getDate()} ${clock}`;
}

// The owner's words as typed, with quoted passages set off.
function ownText(text) {
  return String(text ?? "").split(/((?:^> .*(?:\n|$))+)/m).map((part, i) => i % 2
    ? `<blockquote>${esc(part.replace(/^> /gm, "").trimEnd())}</blockquote>` : esc(part)).join("");
}

function bubble({ agent, content }, { body, status = "" } = {}) {
  const own = !agent;
  const name = own ? tr("我", "Me") : agentName(agent);
  return `<article class="msg-wrap ${own ? "user" : "assistant"}" data-who="${esc(name)}">
    ${own ? "" : `${avatar(agent)}<strong class="sender">${esc(name)}</strong>`}${status}
    <div class="${own ? "msg-bubble-user" : "msg-asst-body"}">${body ?? (own ? ownText(content) : renderMd(content))}</div></article>`;
}

// Turned on and answering: the same rule the server uses to hand out work.
const inUse = agent => agent.enabled && agent.state === "ready";
const enabledAgents = () => state.agents.filter(agent => inUse(agent) && agent.capabilities.chat);
// Demo AIs step aside as soon as a real one is connected.
function firstChoice(most = 6) {
  const all = enabledAgents(), real = all.filter(agent => !isDemo(agent.id));
  return (real.length ? real : all).slice(0, most).map(agent => agent.id);
}

// The composer grows with its text; Enter sends, Shift+Enter starts a new line.
function bindComposer(input, key, send) {
  const grow = () => {
    input.style.height = "auto";
    input.style.height = input.scrollHeight + "px";
  };
  input.addEventListener("input", grow);
  input.addEventListener("keydown", event => {
    if (event.key !== "Enter" || event.shiftKey || event.isComposing || event.keyCode === 229) return;
    event.preventDefault();
    send();
  });
  grow();
  window.POS_VOICE.attach(input, key);
}

const empty = text => `<p class="muted">${text}</p>`;
const go = hash => { location.hash = hash; };

function quotaMetric(agent) {
  const value = agent.quota?.remaining;
  if (!Number.isFinite(value)) return { tone: "missing", value: null, text: "—" };
  return { value, text: Math.floor(value) + "%", tone: value < 10 ? "danger" : value < 25 ? "warn" : "normal" };
}
const poolColour = { "claude-code": "claude", codex: "codex", agy: "gemini", gemini: "gemini" };

function drawQuotas() {
  const rows = state.agents.filter(agent => inUse(agent) && Number.isFinite(agent.quota?.remaining));
  $("quotaDock").hidden = !rows.length;
  $("quotaCells").innerHTML = rows.map(agent => {
    const metric = quotaMetric(agent);
    return `<span class="quota-ring" data-pool="${poolColour[agent.id] || "claude"}" data-tone="${metric.tone}">
      <svg viewBox="0 0 36 36" width="36" height="36" aria-hidden="true"><circle class="quota-ring-track" cx="18" cy="18" r="15" />
        ${metric.value > 0 ? `<circle class="quota-ring-meter" cx="18" cy="18" r="15" pathLength="100"
          stroke-dasharray="${metric.value >= 100 ? "100 0" : `${metric.value} 100`}" transform="rotate(-90 18 18)" />` : ""}
        <text x="18" y="18" dominant-baseline="central" text-anchor="middle">${metric.text}</text></svg>
      <span>${esc(agentName(agent.id))}</span></span>`;
  }).join("");
}
