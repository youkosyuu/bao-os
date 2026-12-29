"use strict";
// Home, memory, settings, and the frame that shows one page at a time.
const folded = new Set(JSON.parse(localStorage.getItem("bao.folded") || "[]"));

function section(key, label, body, action = "") {
  const open = !folded.has(key);
  return `<section class="home-tray" data-section="${key}"><header class="tray-heading"><h2>${label}</h2>${action}
    <button type="button" class="icon-btn" data-fold="${key}" aria-controls="tray-${key}" aria-expanded="${open}" aria-label="${label}">⌄</button>
    </header><div id="tray-${key}" ${open ? "" : "hidden"}>${body}</div></section>`;
}
const homeLink = (label, hash) => `<button class="home-link" type="button" data-go="${hash}">${label}</button>`;

function waitingRows() {
  const row = (title, why, hash, label) => `<div class="home-waiting-row"><div><strong>${esc(title)}</strong><small>${esc(why)}</small></div>
    <div class="home-waiting-actions"><button type="button" class="btn sm primary" data-go="${hash}">${label}</button></div></div>`;
  return [
    ...state.plans.filter(plan => plan.status === "draft").map(plan => row(plan.title || plan.request, tr("分工卡拆好了，等你点开工", "The plan is ready for you to start"), "#plans/" + plan.id, tr("去看看", "Open"))),
    ...state.plans.filter(plan => plan.status === "error").map(plan => row(plan.title || plan.request, said(plan.note), "#plans/" + plan.id, tr("去看看", "Open"))),
    ...state.discussions.filter(talk => ["waiting", "stopped"].includes(talk.status)).map(talk => row(talk.title, said(talk.note), "#talk/" + talk.id, tr("去看看", "Open"))),
  ];
}

let homeSent = false;
async function homePage() {
  const talk = state.discussions[0] && await api("discussions/" + state.discussions[0].id);
  const running = state.plans.filter(plan => plan.status === "running");
  const work = await Promise.all(running.slice(0, 5).map(plan => api("plans/" + plan.id)));
  const waiting = waitingRows();
  const members = state.agents.filter(inUse);
  const chat = talk ? talk.turns.filter(turn => ["question", "conclusion"].includes(turn.phase) && turn.text).slice(-4).map(turn =>
    turn.phase === "question" ? bubble({ content: turn.text }) : bubble({ agent: turn.agent_id },
      { status: `<small class="muted">${tr("总结", "Summary")} · ${timeLabel(turn.created_at)}</small>`, body: speechExcerpt(turn.text, "compact") })).join("") : "";
  const typing = talk?.status === "running" ? `<div class="meeting-typing" role="status">${tr("大家正在讨论…", "They are discussing…")}</div>` : "";
  const parts = {
    chat: `${chat || empty(tr("还没有消息。在下面写一句，大家一起答。", "Nothing yet. Write below and they all answer."))}${typing}`,
    work: work.map(plan => {
      const done = plan.cards.filter(card => card.status === "done").length;
      return `<article class="home-work"><div class="plan-line"><h3>${esc(plan.title || plan.request)}</h3><span>${planStates[plan.status]}</span></div>
        <progress value="${done}" max="${plan.cards.length}"></progress><ol>${plan.cards.map(card => `<li><div class="plan-line"><strong>${esc(card.title)}</strong>
          <span>${cardStates[card.status]} · ${esc(agentName(card.agent_id))}</span></div></li>`).join("")}</ol>${homeLink(tr("看分工卡", "Open the plan"), "#plans/" + plan.id)}</article>`;
    }).join("") || empty(tr("现在没有进行中的活", "No work in progress")),
    waiting: waiting.length ? `<div class="home-waiting">${waiting.join("")}</div>` : empty(tr("暂时没有要处理的事", "Nothing needs you now")),
    quota: members.length ? `<div class="home-quota-cells home-quota">${members.map(agent => {
      const metric = quotaMetric(agent);
      return `<div class="home-quota-cell"><strong>${esc(agentName(agent.id))}</strong><span data-tone="${metric.tone}">${isDemo(agent.id) ? tr("演示，不限量", "Demo, unlimited")
        : metric.value === null ? tr("这个工具不报额度", "Does not tell its quota") : tr("剩 ", "Left ") + metric.text}${agent.quota?.resets_at ? `，${timeLabel(agent.quota.resets_at)} ${tr("重置", "reset")}` : ""}</span></div>`;
    }).join("")}</div>` : empty(tr("还没有启用的 AI", "No AI in use yet")),
  };
  // The composer is drawn once: news changes only the boxes around it.
  if (!root.querySelector("#homeComposer")) {
    root.innerHTML = `<div class="scroll-view home-scroll"><div class="home-content home-team-page home-enter">
      ${section("chat", tr("团队群聊", "Team chat"), `<div class="thread-window"><div id="homeMessages" class="chat-messages" role="log" aria-label="${tr("最近的讨论", "Latest discussion")}"></div></div>
        <form class="home-composer composer-box" id="homeComposer"><div class="chat-entry">
          <textarea id="homeInput" class="composer-textarea" rows="1" aria-label="${tr("群聊消息", "Message to the team")}" placeholder="${tr("发到群里，大家一起讨论…", "Ask the whole team…")}">${esc(reading.notes.home || "")}</textarea>
          ${window.POS_VOICE.button()}<button class="btn primary" type="submit">${tr("发送", "Send")}</button></div></form>`, '<span id="homeTalkLink"></span>')}
      ${section("work", tr("在干的活", "Work in progress"), '<div id="homeWork"></div>', homeLink(tr("全部分工卡", "All plans"), "#plans"))}
      ${section("waiting", tr("等你决定", "Waiting for you"), '<div id="homeWaiting"></div>')}
      ${section("quota", tr("额度一条", "Quota"), '<div id="homeQuotaLine"></div>', homeLink(tr("接入 AI", "Connect AI"), "#agents"))}</div></div>`;
    const input = $("homeInput");
    input.addEventListener("input", () => { reading.notes.home = input.value; });
    const send = () => once($("homeComposer").querySelector("[type=submit]"), async () => {
      if (!input.value.trim()) return input.focus();
      const text = input.value;
      window.POS_VOICE.cancelInput(input);
      await startTalk(text, firstChoice());
      reading.notes.home = "";
    });
    bindComposer(input, "home", send);
    $("homeComposer").onsubmit = event => { event.preventDefault(); send(); };
    homeSent = false;
  }
  const messages = $("homeMessages"), end = !homeSent || atEnd(messages);
  for (const [id, markup] of [["homeMessages", parts.chat], ["homeWork", parts.work], ["homeWaiting", parts.waiting], ["homeQuotaLine", parts.quota],
    ["homeTalkLink", talk ? homeLink(tr("进入圆桌", "Open"), "#talk/" + talk.id) : ""]]) {
    if ($(id).dataset.drawn !== markup) { $(id).innerHTML = markup; $(id).dataset.drawn = markup; }
  }
  if (end) messages.scrollTop = messages.scrollHeight;
  homeSent = true;
  return talk?.status === "running" || running.length || state.plans.some(plan => plan.status === "planning") ? 3000 : 0;
}

async function memoryPage() {
  const { items } = await api("memory");
  root.innerHTML = `<div class="scroll-view memory-page"><div class="container-narrow">
    <header class="memory-summary"><h1>${items.length ? tr(`记住了 ${items.length} 条`, `${items.length} things remembered`) : tr("还没有记住什么", "Nothing remembered yet")}</h1>
      <p class="muted">${tr("每次提问，所有 AI 都会先读这些。只存在这台电脑上。", "Every AI reads these before it answers. They stay on this computer.")}</p></header>
    <form class="composer-box" id="memoryForm"><div class="chat-entry"><textarea id="memoryInput" class="composer-textarea" rows="1" required aria-label="${tr("新的记忆", "New memory")}"
      placeholder="${tr("想让大家都知道的事，比如：回答用中文，尽量短", "Something they should all know")}"></textarea>${window.POS_VOICE.button()}<button class="btn primary">${tr("记住", "Remember")}</button></div></form>
    <section class="memory-tier">${items.map(item => `<div class="memory-unit" data-memory="${item.id}"><div><p>${esc(item.text)}</p>
      <small>${item.source === "user" ? tr("你写的", "Yours") : esc(agentName(item.source))} · ${timeLabel(item.updated_at)}</small></div>
      <div><button type="button" class="btn sm" data-memory-edit>${tr("修改", "Edit")}</button><button type="button" class="btn sm" data-memory-delete>${tr("删除", "Delete")}</button></div></div>`).join("")}</section></div></div>`;
  const input = $("memoryInput"), save = () => once($("memoryForm").querySelector(".btn.primary"), async () => {
    if (!input.value.trim()) return;
    await api("memory", { text: input.value.trim() });
    await refresh();
  });
  bindComposer(input, "memory", save);
  $("memoryForm").onsubmit = event => { event.preventDefault(); save(); };
  root.querySelectorAll("[data-memory]").forEach(node => {
    const item = items.find(row => row.id === Number(node.dataset.memory));
    node.querySelector("[data-memory-edit]").onclick = event => once(event.currentTarget, async () => {
      const text = await window.POS_ASK({ title: tr("修改这条记忆", "Edit this memory"), input: true, value: item.text, ok: tr("保存", "Save") });
      if (text) { await api("memory/" + item.id, { text }); await refresh(); }
    });
    node.querySelector("[data-memory-delete]").onclick = event => once(event.currentTarget, async () => {
      if (!await window.POS_ASK({ title: tr("删除这条记忆？", "Delete this memory?"), text: item.text.slice(0, 120), ok: tr("删除", "Delete"), danger: true })) return;
      await api(`memory/${item.id}/delete`, {});
      await refresh();
    });
  });
  return 0;
}

function openSettings() {
  const saved = localStorage.getItem("bao.theme") || "system";
  const options = (rows, current) => rows.map(([id, label]) => `<option value="${id}" ${id === current ? "selected" : ""}>${label}</option>`).join("");
  openModal(`<h3>${tr("设置", "Settings")}</h3><div class="settings-fields">
    <div><label for="setTheme" class="field-label">${tr("外观", "Appearance")}</label><select id="setTheme" class="select">${options([
      ["system", tr("跟随系统", "Same as the system")], ["light", tr("浅色模式", "Light")], ["dark", tr("深色模式", "Dark")]], saved)}</select></div>
    <div><label for="setLanguage" class="field-label">${tr("语言", "Language")}</label><select id="setLanguage" class="select">${options([["zh", "简体中文"], ["en", "English"]], LANGUAGE)}</select></div>
    ${window.POS_VOICE.settings()}
    <div><div class="field-label">${tr("资料放在哪里", "Where your data is")}</div><p class="muted">${esc(state.session.data_dir)}</p></div></div>
    <div class="modal-footer"><button type="button" class="btn sm primary" id="btnCloseSettings">${tr("完成", "Done")}</button></div>`);
  $("setTheme").onchange = event => { localStorage.setItem("bao.theme", event.target.value); document.documentElement.dataset.theme = event.target.value; };
  $("setLanguage").onchange = event => { localStorage.setItem("bao.language", event.target.value); location.reload(); };
  window.POS_VOICE.bindSettings();
  $("btnCloseSettings").onclick = closeModal;
}

const pages = {
  home: [tr("首页", "Home"), homePage], talk: [tr("圆桌", "Talk"), talkPage], plans: [tr("分工", "Plans"), plansPage],
  products: [tr("成品", "Results"), productsPage], memory: [tr("记忆", "Memory"), memoryPage], agents: [tr("接入", "Connect"), agentsPage],
};

async function loadAll() {
  state.session ||= await api("session");
  const [agents, talks, plans] = await Promise.all([api("agents"), api("discussions"), api("plans")]);
  Object.assign(state, { agents: agents.agents, discussions: talks.discussions, plans: plans.plans });
  drawQuotas();
  const count = waitingRows().length;
  $("navHomeCount").hidden = !count;
  $("navHomeCount").textContent = count;
}

let timer, drawing = 0;
async function refresh() {
  clearTimeout(timer);
  const turn = ++drawing;
  const [name, id] = location.hash.slice(1).split("/");
  const view = Object.hasOwn(pages, name) ? name : "home";
  let again = 0;
  try {
    await loadAll();
    if (turn !== drawing) return;
    again = await pages[view][1](/^\d+$/.test(id) ? Number(id) : null);
  } catch (error) {
    showToast(error.message, 5000);
    again = 5000;
  }
  if (turn === drawing && again) timer = setTimeout(refresh, again);
}

function open() {
  const [name, id] = location.hash.slice(1).split("/");
  const view = Object.hasOwn(pages, name) ? name : "home";
  document.querySelectorAll(".pos-rail [data-view]").forEach(button => {
    const active = button.dataset.view === view;
    button.classList.toggle("active", active);
    if (active) button.setAttribute("aria-current", "page"); else button.removeAttribute("aria-current");
  });
  $("appShell").classList.toggle("pos-home-view", view === "home");
  $("topbarTitle").textContent = view === "agents" ? tr("接入 AI", "Connect AI") : view === "plans" ? tr("分工卡", "Work plans") : view === "talk" ? tr("圆桌", "Roundtable") : pages[view][0];
  $("topbarControls").innerHTML = id ? `<button type="button" class="btn sm primary" data-go="#${view}">${view === "plans" ? tr("新分工", "New plan") : tr("新圆桌", "New roundtable")}</button>` : "";
  const back = $("topbarBack");
  back.hidden = !id;
  back.textContent = tr("‹ 返回", "‹ Back");
  back.onclick = () => go("#" + view);
  root.replaceChildren();
  plansPage.drawn = null;
  refresh();
}

const labels = { sidebar: tr("侧边栏", "Sidebar"), pages: tr("主导航", "Pages"), quota: tr("额度", "Quota") };
document.querySelectorAll("[data-tr-label]").forEach(node => node.setAttribute("aria-label", labels[node.dataset.trLabel]));
document.querySelectorAll("[data-tr]").forEach(node => { node.textContent = pages[node.dataset.tr]?.[0] || tr("设置", "Settings"); });
document.querySelectorAll(".pos-rail [data-view]").forEach(button => button.addEventListener("click", () => {
  if (button.dataset.view === "settings") openSettings();
  else if (location.hash === "#" + button.dataset.view) open();
  else go("#" + button.dataset.view);
}));
$("quotaToggle").onclick = () => go("#agents");
document.addEventListener("click", event => {
  const code = event.target.closest("[data-copy-b64]");
  if (code) {
    const text = decodeURIComponent(escape(atob(code.dataset.copyB64)));
    navigator.clipboard.writeText(text).then(() => showToast(tr("已复制", "Copied")),
      () => showToast(tr("没能复制，请手动选中", "Could not copy; select it by hand")));
    return;
  }
  const target = event.target.closest("[data-go]");
  if (target) go(target.dataset.go);
  const fold = event.target.closest("[data-fold]");
  if (!fold) return;
  const show = fold.getAttribute("aria-expanded") !== "true";
  fold.setAttribute("aria-expanded", show);
  $("tray-" + fold.dataset.fold).hidden = !show;
  folded[show ? "delete" : "add"](fold.dataset.fold);
  localStorage.setItem("bao.folded", JSON.stringify([...folded]));
});
window.addEventListener("hashchange", open);
open();
