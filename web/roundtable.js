"use strict";
// The roundtable: past ones and the form, a running one as a group chat, a finished one with its conclusion.
const reading = { tab: "conclusion", detail: "compact", open: {}, notes: {}, follow: true, past: false };
const phaseLabels = { answer: tr("各出方案", "Proposals"), critique: tr("互评", "Critique"), conclusion: tr("出结论", "Conclusion") };
const roleLabels = { answer: tr("提出方案", "Proposal"), critique: tr("找漏洞", "Critique"), conclusion: tr("总结", "Summary") };
const listMark = /^\s*(?:[-*+]|\d+[.)、])\s+/;

const topicStatus = {
  running: [tr("讨论中", "In discussion"), "busy"], waiting: [tr("等额度刷新", "Waiting for quota"), "owner"],
  stopped: [tr("已暂停", "Paused"), "owner"], done: [tr("有结论", "Concluded"), "done"], error: [tr("没谈成", "No conclusion"), ""],
};

function topicRow(topic) {
  const [label, tone] = topicStatus[topic.status];
  return `<div class="record-row rt-topic-row"><div class="rt-topic-main">
    <button type="button" class="rt-topic-open" data-go="#talk/${topic.id}">
      <span class="rt-topic-line"><strong>${esc(topic.title)}</strong><span class="rt-topic-status" data-tone="${tone}">${label}</span>
        <time>${timeLabel(topic.created_at)}</time></span>
      ${topic.note ? `<span class="rt-topic-note">${esc(said(topic.note))}</span>` : ""}</button></div></div>`;
}

// One list look for roundtables, work plans and deliverables: three newest, the rest folded.
function pastList(title, older, rows) {
  if (!rows.length) return "";
  return `<section class="card rt-past" aria-label="${title}"><h3 class="card-title">${title}</h3>${rows.slice(0, 3).join("")}
    ${rows.length > 3 ? `<details class="rt-older"${reading.past ? " open" : ""}><summary>${older(rows.length - 3)}</summary>
      ${rows.slice(3).join("")}</details>` : ""}</section>`;
}
document.addEventListener("toggle", event => {
  if (event.target.matches?.(".rt-older")) reading.past = event.target.open;
}, true);

function peoplePicker() {
  const chosen = firstChoice();
  const chips = enabledAgents().map(agent => `<label class="check-chip"><input type="checkbox" name="agent" value="${esc(agent.id)}"
    ${chosen.includes(agent.id) ? "checked" : ""}><span>${esc(agentName(agent.id))}</span></label>`).join("");
  return `<fieldset class="rt-people"><legend>${tr("参加的 AI", "AIs taking part")}</legend><div class="rt-members">${chips
    || empty(tr("还没有能用的 AI。", "No AI is ready yet."))}<button type="button" class="btn sm" data-go="#agents">${tr("接入更多", "Connect more")}</button></div></fieldset>`;
}

function talkList() {
  root.innerHTML = `<div class="scroll-view"><div class="container-narrow rt-page">
    ${pastList(tr("以前的圆桌", "Past roundtables"), n => tr(`更早的 ${n} 件`, `${n} earlier`), state.discussions.map(topicRow))}
    <form class="card rt-form" id="roundtableForm">
      <div class="rt-voice"><div class="rt-voice-head"><label class="field-label" for="rtQuestion">${tr("议题", "Topic")}</label>${window.POS_VOICE.button()}</div>
      <textarea id="rtQuestion" class="textarea" rows="3" required placeholder="${tr("想请大家一起讨论什么？", "What should they discuss?")}">${esc(reading.notes.new || "")}</textarea></div>
      <p class="muted rt-hint">${tr("各自提方案，互相挑错，再由一位总结。", "Each makes a proposal, they check each other, and one of them concludes.")}</p>
      ${peoplePicker()}
      <div class="rt-form-footer"><span class="muted">${tr("议题会发给上面选中的 AI", "The topic goes to the AIs chosen above")}</span>
        <button class="btn primary" type="submit">${tr("开圆桌", "Start")}</button></div>
    </form></div></div>`;
  const form = $("roundtableForm"), input = $("rtQuestion");
  input.oninput = () => { reading.notes.new = input.value; };
  window.POS_VOICE.attach(input, "rt:new");
  form.onsubmit = event => {
    event.preventDefault();
    once(form.querySelector("[type=submit]"), () => startTalk(input.value,
      [...form.querySelectorAll("[name=agent]:checked")].map(box => box.value)));
  };
}

async function startTalk(question, agents) {
  if (!agents.length) throw new Error(tr("至少选一位 AI。", "Choose at least one AI."));
  if (agents.length > 6) throw new Error(tr("最多选六位。", "Choose six at most."));
  const { id } = await api("discussions", { question, agents });
  reading.notes.new = "";
  go("#talk/" + id);
}

// A speech cut down to its first parts. A table stays a table, and a cut never leaves half a "**".
function speechExcerpt(text, detail) {
  if (detail === "full") return renderMd(text);
  const blocks = [];
  let table = null;
  const lines = text.split(/\r?\n/).map(raw => raw.trim());
  for (const [i, line] of lines.entries()) {
    if (line.startsWith("|") || line.includes("|") && (table || /^[\s:-]+\|[\s|:-]*$/.test(lines[i + 1] || ""))) {
      if (!table) blocks.push({ rows: table = [] });
      table.push(line);
      continue;
    }
    table = null;
    if (line && !line.startsWith("#") && !/^(```|[-*_]{3,}$)/.test(line)) blocks.push({ text: line.replace(listMark, "") });
  }
  if (detail === "one") {
    const said = blocks.filter(block => block.text).map(block => block.text);
    const explicit = said.find(line => /^\**一句话\**[：:]/.test(line));
    const useful = said.find(line => line.length >= 15) || said[0] || text;
    const plain = (explicit || useful).replace(/^\**一句话\**[：:]\s*/, "").replace(/[*`]/g, "").trim();
    const first = plain.match(/^.*?[。！？!?](?=\s|$|[\u3000-\u9fff])/)?.[0] || plain;
    return "<p>" + esc(first.length > 110 ? first.slice(0, 110) + "…" : first) + "</p>";
  }
  let room = 400;
  const parts = [];
  for (const { rows, text } of blocks.slice(0, 4)) {
    if (room <= 0) break;
    if (rows) {
      const kept = rows.filter((row, i) => i < 3 || (room -= row.length) >= 0);
      parts.push(kept.join("\n"));
      if (kept.length < rows.length) parts.push("…");
      room -= rows.slice(0, 3).join("").length;
    } else {
      const cut = text.length > room ? text.slice(0, room).replace(/\*+$/, "") : text;
      parts.push(cut === text ? text : cut + (cut.split("**").length % 2 ? "" : "**") + "…");
      room -= text.length;
    }
  }
  return renderMd(parts.join("\n\n") || text);
}

function detailChips() {
  return `<div class="rt-reading" aria-label="${tr("发言显示方式", "How to show speeches")}">
    ${[["one", tr("一句话", "One line")], ["compact", tr("精简", "Short")], ["full", tr("完整", "Full")]].map(([id, label]) =>
      `<button type="button" class="home-chip" data-rt-detail="${id}" aria-pressed="${reading.detail === id}">${label}</button>`).join("")}</div>`;
}

// One speech with its own fold. What was chosen for this one counts; until then the reading style decides.
function speechItem(turn) {
  if (turn.phase === "question") return bubble({ content: turn.text });
  const status = `<small class="muted">${esc([roleLabels[turn.phase], timeLabel(turn.created_at)].filter(Boolean).join(" · "))}</small>`;
  const details = invocationDetails(turn.invocations);
  if (!turn.text) return bubble({ agent: turn.agent_id }, { status, body: `<p class="muted">${turn.status === "skipped"
    ? tr("这一轮没参加", "Sat this round out") : tr("没答上来", "No answer")}${turn.error ? tr("：", ": ") + esc(said(turn.error)) : ""}</p>${details}` });
  const shown = reading.open[turn.id] ?? reading.detail === "full";
  const short = reading.detail === "full" ? "compact" : reading.detail;
  const long = speechExcerpt(turn.text, short) !== speechExcerpt(turn.text, "full");
  return bubble({ agent: turn.agent_id }, { status, body: speechExcerpt(turn.text, shown ? "full" : short) + details })
    + (long ? `<button type="button" class="btn sm rt-more" data-rt-open="${turn.id}" aria-expanded="${shown}">${
      shown ? tr("收起", "Fold") : tr("展开全文", "Show all")}</button>` : "");
}

const lastRound = talk => talk.turns.at(-1)?.round || 1;
const finished = turn => ["ok", "error", "skipped"].includes(turn.status);

function talkHead(talk, tools) {
  return `<header class="rt-chat-head"><details class="rt-asked"><summary>${esc(talk.turns[0]?.text || talk.title)}</summary></details>
    <div class="rt-chat-bar">${tools}</div></header>`;
}

function talkComposer(id, buttons, hint = "") {
  return `<div class="composer-area"><div id="rtNow" class="rt-now" hidden></div>${hint ? `<div class="rt-after-hint"><small class="muted">${hint}</small></div>` : ""}
    <div class="composer-box"><div class="chat-entry">
      <textarea id="rtAfter" class="composer-textarea" rows="1" maxlength="20000" aria-label="${tr("接着聊", "Go on")}"
        placeholder="${tr("接着问，或者补充一句…", "Ask on, or add something…")}">${esc(reading.notes[id] || "")}</textarea>
      ${window.POS_VOICE.button()}${buttons}</div></div></div>`;
}

async function sendAfter(talk) {
  const input = $("rtAfter"), key = "rt:" + talk.id;
  const text = window.POS_QUOTE.compose(key, input.value.trim());
  if (!text) return input.focus();
  window.POS_VOICE.cancelInput(input);
  await api(`discussions/${talk.id}/follow-up`, { question: text });
  reading.notes[talk.id] = "";
  reading.follow = true;
  window.POS_QUOTE.clear(key);
  await refresh();
}

function bindTalk(talk) {
  const input = $("rtAfter"), key = "rt:" + talk.id;
  input.addEventListener("input", () => { reading.notes[talk.id] = input.value; });
  const send = () => once($("btnAsk"), () => sendAfter(talk));
  bindComposer(input, key, () => { if (!$("btnAsk").disabled) send(); });
  window.POS_QUOTE.attach(input, key);
  $("btnAsk").onclick = send;
}

// A finished roundtable: what is shown on top, the conclusion or the speeches, a way to go on at the bottom.
function drawRecord(talk) {
  const conclusion = talk.turns.findLast(turn => turn.phase === "conclusion" && turn.text);
  const speeches = talk.turns.filter(turn => turn.phase !== "question");
  const tabs = `<div class="rt-reading">${[["conclusion", tr("结论", "Conclusion")], ["speeches", `${tr("发言记录", "Speeches")} ${speeches.length}`]]
    .map(([id, label]) => `<button type="button" class="home-chip" data-rt-tab="${id}" aria-pressed="${reading.tab === id}">${label}</button>`).join("")}</div>`;
  let body;
  if (reading.tab === "speeches") {
    let phase;
    body = `<section class="card rt-transcript" aria-label="${tr("发言记录", "Speeches")}">${talk.turns.filter((turn, i) => i).map(turn => {
      const title = turn.phase === "question" || turn.phase === phase ? "" : `<h4>${phaseLabels[turn.phase]}</h4>`;
      phase = turn.phase;
      return title + `<div class="rt-item">${speechItem(turn)}</div>`;
    }).join("")}</section>`;
  } else body = `<article class="card rt-conclusion"><header class="card-header"><h3 class="card-title">${tr("结论", "Conclusion")}</h3></header>
    ${conclusion ? `<p class="muted">${tr("总结者", "Summed up by")} · ${esc(agentName(conclusion.agent_id))}</p>
      <div class="rt-outcomes">${renderMd(conclusion.text)}</div>${invocationDetails(conclusion.invocations)}`
      : `<h4>${topicStatus[talk.status][0]}</h4><p>${esc(said(talk.note))}</p>`}</article>`;
  const old = root.querySelector(`[data-talk="${talk.id}"] .scroll-view`)?.scrollTop || 0;
  root.innerHTML = `<div class="chat-layout rt-record" data-talk="${talk.id}" data-kind="record">
    ${talkHead(talk, tabs + (reading.tab === "speeches" ? detailChips() : ""))}
    <div class="scroll-view"><div class="container-narrow rt-page">${body}</div></div>
    ${talkComposer(talk.id, `${conclusion ? `<button type="button" class="btn" id="btnGo">${tr("就这么办", "Do it")}</button>` : ""}
      <button type="button" class="btn primary" id="btnAsk">${tr("发送", "Send")}</button>`,
      tr("发送：大家接着讨论，互相挑错后再给结论。就这么办：照结论拆成分工卡，你点「开工」才动手。",
        "Send: they discuss further and conclude again. Do it: the conclusion becomes a work plan, and nothing starts until you press Start."))}</div>`;
  root.querySelector(".scroll-view").scrollTop = old;
  root.querySelectorAll("[data-rt-tab]").forEach(button => button.onclick = () => {
    reading.tab = button.dataset.rtTab;
    drawRecord(talk);
    root.querySelector(".scroll-view").scrollTop = 0;
  });
  root.querySelectorAll("[data-rt-open]").forEach(button => button.onclick = () => {
    reading.open[button.dataset.rtOpen] = button.getAttribute("aria-expanded") !== "true";
    drawRecord(talk);
    const now = root.querySelector(`[data-rt-open="${button.dataset.rtOpen}"]`);
    if (now.getAttribute("aria-expanded") === "false") now.closest(".rt-item").scrollIntoView({ block: "nearest" });
  });
  bindDetail(() => drawRecord(talk));
  bindTalk(talk);
  if ($("btnGo")) $("btnGo").onclick = event => once(event.currentTarget, async () =>
    go("#plans/" + (await api("plans", { discussion_id: talk.id })).id));
}

function bindDetail(redraw) {
  root.querySelectorAll("[data-rt-detail]").forEach(button => button.onclick = () => {
    reading.detail = button.dataset.rtDetail;
    reading.open = {};
    redraw();
    root.querySelector(`[data-rt-detail="${reading.detail}"]`)?.focus({ preventScroll: true });
  });
}

const clock = since => {
  const seconds = Math.max(0, Math.floor((Date.now() - since) / 1000));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
};
const since = {};
setInterval(() => document.querySelectorAll("[data-rt-since]").forEach(node => {
  node.textContent = clock(Number(node.dataset.rtSince));
}), 1000);

const atEnd = box => box.scrollHeight - box.scrollTop - box.clientHeight <= 36;

// A running roundtable is a group chat: the topic and the composer stay put, and news is added to the
// conversation instead of drawing the page again, so reading and typing are never disturbed.
function drawLive(talk) {
  root.innerHTML = `<div class="chat-layout rt-live" data-talk="${talk.id}" data-kind="live">
    ${talkHead(talk, `<ol id="rtProgress" class="rt-progress" aria-label="${tr("讨论进度", "Progress")}"></ol>
      <div class="rt-chat-tools">${detailChips()}<button type="button" class="btn sm" id="btnPause"></button></div>`)}
    <div id="rtWait"></div>
    <div class="thread-window"><div id="rtFeed" class="chat-messages" role="log" aria-label="${tr("圆桌发言", "Roundtable")}">
      <div id="rtItems"></div><div id="rtThinking"></div></div>
      <button type="button" class="btn sm chat-jump" hidden>${tr("有新消息 ↓", "New messages ↓")}</button></div>
    ${talkComposer(talk.id, `<button type="button" class="btn primary" id="btnAsk">${tr("发送", "Send")}</button>`)}</div>`;
  const feed = $("rtFeed"), jump = root.querySelector(".chat-jump");
  jump.onclick = () => { reading.follow = true; jump.hidden = true; feed.scrollTo({ top: feed.scrollHeight, behavior: "smooth" }); };
  let top = 0;
  feed.onscroll = () => {
    if (atEnd(feed)) { reading.follow = true; jump.hidden = true; } else if (feed.scrollTop < top) reading.follow = false;
    top = feed.scrollTop;
  };
  feed.onclick = event => {
    const button = event.target.closest("[data-rt-open]");
    if (!button) return;
    reading.open[button.dataset.rtOpen] = button.getAttribute("aria-expanded") !== "true";
    const box = button.closest(".rt-item");
    box.innerHTML = speechItem(live.turns.find(turn => turn.id === Number(button.dataset.rtOpen)));
    if (button.getAttribute("aria-expanded") === "true") box.scrollIntoView({ block: "nearest" });
  };
  bindDetail(() => drawLive(live));
  bindTalk(talk);
  reading.follow = true;
  updateLive(talk, false);
  feed.scrollTop = feed.scrollHeight;
}

let live;
function updateLive(talk, arriving = true) {
  live = talk;
  const feed = $("rtFeed"), items = $("rtItems"), shown = new Set([...items.children].map(node => node.dataset.turn));
  const said = talk.turns.filter((turn, i) => i && finished(turn));
  let newest = null, phase = items.lastElementChild?.dataset.phase;
  for (const turn of said) {
    if (shown.has(String(turn.id))) continue;
    newest = document.createElement("div");
    newest.className = "rt-item" + (arriving ? " rt-arrive" : "");
    Object.assign(newest.dataset, { turn: turn.id, phase: turn.phase });
    const divider = turn.phase !== phase && turn.phase !== "question"
      ? `<div class="rt-divider"><span>${phaseLabels[turn.phase]}</span></div>` : "";
    if (divider) {
      const line = document.createElement("div");
      line.innerHTML = divider;
      items.append(...line.children);
    }
    phase = turn.phase;
    newest.innerHTML = speechItem(turn);
    items.append(newest);
  }
  const round = talk.turns.filter(turn => turn.round === lastRound(talk));
  const busy = talk.status === "running" ? round.filter(turn => turn.status === "running") : [];
  for (const turn of busy) since[turn.id] ||= Date.now();
  const thinking = $("rtThinking");
  for (const node of [...thinking.children]) if (!busy.some(turn => String(turn.id) === node.dataset.turn)) node.remove();
  for (const turn of busy) {
    if ([...thinking.children].some(node => node.dataset.turn === String(turn.id))) continue;
    const row = document.createElement("div");
    row.dataset.turn = turn.id;
    if (arriving) row.className = "rt-arrive";
    row.innerHTML = bubble({ agent: turn.agent_id }, { body: `<span class="rt-typing"><span class="meeting-dots" aria-hidden="true"><i></i><i></i><i></i></span>
      <span>${turn.phase === "conclusion" ? tr("正在整理结论", "Writing the conclusion") : tr("正在想", "Thinking")}</span>
      <time data-rt-since="${since[turn.id]}">${clock(since[turn.id])}</time></span>` });
    thinking.append(row);
  }
  const steps = talk.agents.length > 1 ? ["answer", "critique", "conclusion"] : ["answer", "conclusion"];
  const now = steps.indexOf(round.filter(turn => turn.phase !== "question").at(-1)?.phase || "answer");
  $("rtProgress").innerHTML = steps.map((step, i) =>
    `<li aria-current="${i === now ? "step" : "false"}" data-complete="${i < now}">${phaseLabels[step]}</li>`).join("");
  $("rtNow").hidden = false;
  $("rtNow").innerHTML = talk.agents.map(id => {
    const turn = busy.find(row => row.agent_id === id);
    const last = round.findLast(row => row.agent_id === id && row.phase === round.at(-1).phase);
    const word = turn ? `${turn.phase === "conclusion" ? tr("整理结论", "Concluding") : tr("正在想", "Thinking")}
        <time data-rt-since="${since[turn.id]}">${clock(since[turn.id])}</time>`
      : last?.status === "waiting" ? (last.error ? tr("等额度刷新", "Waiting for quota") : tr("准备中", "Getting ready"))
      : last?.status === "ok" ? tr("说完了", "Done") : last ? tr("没答上来", "No answer") : tr("等着", "Waiting");
    return `<span class="rt-seat-now" data-working="${Boolean(turn)}">${avatar(id)}
      <span><strong>${esc(agentName(id))}</strong><small>${word}</small></span></span>`;
  }).join("");
  const stuck = talk.status === "waiting" ? round.filter(turn => turn.status === "waiting" && turn.error) : [];
  $("rtWait").innerHTML = talk.status === "waiting" ? `<div class="rt-wait" role="status"><span>${esc(said(talk.note))}</span>
    ${stuck.map(turn => `<button type="button" class="btn sm" data-skip="${esc(turn.agent_id)}">${tr("不等了，先往下走", "Go on without")} · ${esc(agentName(turn.agent_id))}</button>`).join("")}</div>` : "";
  $("rtWait").querySelectorAll("[data-skip]").forEach(button => button.onclick = () => once(button, async () => {
    await api(`discussions/${talk.id}/skip`, { agent_id: button.dataset.skip });
    await refresh();
  }));
  const paused = talk.status !== "running";
  const pause = $("btnPause");
  pause.textContent = paused ? tr("继续讨论", "Resume") : tr("暂停讨论", "Pause");
  pause.onclick = () => once(pause, async () => {
    await api(`discussions/${talk.id}/${paused ? "resume" : "stop"}`, {});
    await refresh();
  });
  $("btnAsk").disabled = !paused;
  $("btnAsk").title = paused ? "" : tr("这一轮说完就能发", "You can send when this round is over");
  if (!arriving) return;
  if (newest && !reading.follow) root.querySelector(".chat-jump").hidden = false;
  if (reading.follow) feed.scrollTo({ top: feed.scrollHeight, behavior: "smooth" });
}

async function talkPage(id) {
  if (!id) return talkList();
  const talk = await api("discussions/" + id);
  $("topbarTitle").textContent = tr("圆桌：", "Roundtable: ") + talk.title;
  const going = ["running", "waiting", "stopped"].includes(talk.status);
  const box = root.querySelector(`[data-talk="${talk.id}"]`);
  if (going && box?.dataset.kind === "live") updateLive(talk);
  else if (going) drawLive(talk);
  else {
    if (box?.dataset.kind !== "record") Object.assign(reading, { tab: "conclusion", open: {} });
    drawRecord(talk);
  }
  return talk.status === "running" ? 1200 : talk.status === "waiting" ? 15000 : 0;
}
