"use strict";
// Work plans: a draft is changed and started by the user, then the cards show who does what and how far it is.
const planStates = {
  planning: tr("准备分工", "Planning"), draft: tr("待开工", "Ready to start"), running: tr("进行中", "Running"),
  stopped: tr("已叫停", "Stopped"), done: tr("已完成", "Done"), error: tr("分工未生成", "No plan made"),
};
const cardStates = {
  waiting: tr("排队中", "Queued"), running: tr("执行中", "Working"), reviewing: tr("互审中", "In review"),
  done: tr("已完成", "Done"), failed: tr("没通过，等你决定", "Not accepted, your call"),
};
const needLabels = { edit_files: tr("改文件", "Files"), web: tr("上网查", "Web"), draw: tr("画图", "Pictures"), chat: tr("写作", "Writing") };
const planTone = { planning: "busy", running: "busy", draft: "owner", stopped: "owner", done: "done", error: "" };
const planButton = (action, caption, position = "", classes = "") =>
  `<button type="button" class="btn sm ${classes}" data-plan-action="${action}" data-position="${position}">${caption}</button>`;

function planRow(plan) {
  return `<div class="record-row rt-topic-row"><div class="rt-topic-main">
    <button type="button" class="rt-topic-open" data-go="#plans/${plan.id}">
      <span class="rt-topic-line"><strong>${esc(plan.title || plan.request)}</strong>
        <span class="rt-topic-status" data-tone="${planTone[plan.status]}">${planStates[plan.status]}</span>
        <time>${timeLabel(plan.created_at)}</time></span>
      ${plan.note ? `<span class="rt-topic-note">${esc(said(plan.note))}</span>` : ""}</button></div></div>`;
}

const doneText = value => typeof value === "string" ? value : value?.answer || said(value?.error);
const fileLinks = (plan, card) => (card.files || []).map(name => `<a class="btn sm" download
  href="/api/plans/${plan.id}/cards/${card.position}/files/${name.split("/").map(encodeURIComponent).join("/")}">${esc(name)}</a>`).join("");

function cardRow(card, plan) {
  const names = card.depends.map(position => plan.cards.find(row => row.position === position)?.title).filter(Boolean);
  const draft = plan.status === "draft";
  const able = firstChoice(99).map(id => state.agents.find(agent => agent.id === id)).filter(agent => card.needs.every(need => agent.capabilities[need]));
  return `<li data-position="${card.position}">
    <div class="plan-line"><strong>${esc(card.title)}</strong>
      <span class="plan-meta">${esc(card.needs.map(need => needLabels[need] || need).join("、"))}${draft ? "" : ` · ${cardStates[card.status]}`}</span></div>
    <p>${esc(card.criteria)}</p>
    ${names.length ? `<p class="muted">${tr("等候", "After")} ${esc(names.join("、"))}</p>` : ""}
    ${draft ? `<div class="plan-controls"><select class="select compact" data-card-agent aria-label="${tr("谁来做", "Who does it")}">
        ${[["", tr("自动安排", "Automatic")], ...able.map(agent => [agent.id, agentName(agent.id)])].map(([id, name]) =>
          `<option value="${esc(id)}" ${id === (card.agent_id || "") ? "selected" : ""}>${esc(name)}</option>`).join("")}</select></div>
      <details class="rt-extra"><summary>${tr("改内容", "Change")}</summary><form class="settings-fields" data-card-form>
        <label>${tr("做什么", "Title")}<input class="input" name="title" required value="${esc(card.title)}"></label>
        <label>${tr("具体说明", "Instructions")}<textarea class="textarea" name="instructions" rows="4" required>${esc(card.instructions)}</textarea></label>
        <label>${tr("怎样算完成", "Done when")}<textarea class="textarea" name="criteria" rows="2" required>${esc(card.criteria)}</textarea></label>
        <div class="record-actions"><button class="btn sm primary">${tr("保存", "Save")}</button></div></form></details>`
      : `${card.agent_id ? `<p class="muted">${esc(agentName(card.agent_id))}${card.reviewer_id
          ? ` · ${tr("由", "checked by")} ${esc(agentName(card.reviewer_id))}${tr(" 检查", "")}` : ""}${card.attempt > 1 ? ` · ${tr(`第 ${card.attempt} 次`, `attempt ${card.attempt}`)}` : ""}</p>` : ""}
        ${doneText(card.result) ? `<details class="rt-extra"><summary>${tr("看结果", "Result")}</summary>${renderMd(doneText(card.result))}</details>` : ""}
        ${doneText(card.review) ? `<details class="rt-extra"><summary>${tr("检查意见", "Review")}</summary>${renderMd(card.review.reason || doneText(card.review))}</details>` : ""}
        ${invocationDetails(card.invocations)}
        ${card.files?.length ? `<div class="plan-controls">${fileLinks(plan, card)}</div>` : ""}
        ${card.status === "failed" ? `<div class="plan-controls">${planButton("retry", tr("再做一次", "Try again"), card.position, "primary")}</div>` : ""}`}
  </li>`;
}

function planCard(plan) {
  const done = plan.cards.filter(card => card.status === "done").length;
  return `<article class="plan-card" data-plan="${plan.id}">
    <div class="plan-line"><h3>${tr("分工卡", "Work plan")}</h3><span class="plan-meta">${planStates[plan.status]}</span></div>
    <p class="plan-title">${esc(plan.title || plan.request)}</p>
    ${plan.note || plan.status === "planning" ? `<p role="status">${esc(said(plan.note) || tr("正在拆成分工卡，拆好显示在这里。", "Making the plan. It will appear here."))}</p>` : ""}
    ${invocationDetails(plan.invocations?.map(invocation => ({ invocation })), tr("拆分详情", "Planning details"))}
    ${plan.cards.length && plan.status !== "draft" ? `<p class="muted">${tr(`${done} / ${plan.cards.length} 项完成`, `${done} of ${plan.cards.length} done`)}</p>` : ""}
    ${plan.cards.length ? `<ol class="plan-items">${plan.cards.map(card => cardRow(card, plan)).join("")}</ol>` : ""}
    <div class="plan-controls">
      ${plan.status === "draft" ? planButton("start", tr("开工", "Start"), "", "primary") : ""}
      ${plan.status === "stopped" ? planButton("start", tr("接着做", "Go on"), "", "primary") : ""}
      ${plan.status === "running" ? planButton("stop", tr("叫停", "Stop")) : ""}
      ${plan.discussion_id ? `<button type="button" class="btn sm" data-go="#talk/${plan.discussion_id}">${tr("看那场圆桌", "See the roundtable")}</button>` : ""}</div>
  </article>`;
}

async function plansPage(id) {
  if (!id) {
    root.innerHTML = `<div class="scroll-view"><div class="container-narrow rt-page">
      ${pastList(tr("以前的分工卡", "Work plans"), n => tr(`更早的 ${n} 张`, `${n} earlier`), state.plans.map(planRow))}
      <form class="card rt-form" id="planForm"><div class="rt-voice"><div class="rt-voice-head">
        <label class="field-label" for="planRequest">${tr("直接交代一件事", "Hand over some work")}</label>${window.POS_VOICE.button()}</div>
        <textarea id="planRequest" class="textarea" rows="3" required placeholder="${tr("想让大家做什么？", "What should they do?")}">${esc(reading.notes.plan || "")}</textarea></div>
        <p class="muted rt-hint">${tr("先拆成几张卡，写明谁做、怎样算完成。你点「开工」才动手，做完由另一家检查。",
          "It becomes a few cards saying who does what and when it is done. Nothing starts until you press Start, and another AI checks the result.")}</p>
        <div class="rt-form-footer"><span></span><button class="btn primary" type="submit">${tr("拆成分工卡", "Make a plan")}</button></div></form></div></div>`;
    const input = $("planRequest");
    input.oninput = () => { reading.notes.plan = input.value; };
    window.POS_VOICE.attach(input, "plan:new");
    $("planForm").onsubmit = event => {
      event.preventDefault();
      once(event.target.querySelector("[type=submit]"), async () => {
        const plan = await api("plans", { request: input.value });
        reading.notes.plan = "";
        go("#plans/" + plan.id);
      });
    };
    return 0;
  }
  const plan = await api("plans/" + id);
  // While someone is changing a card the page is left alone.
  if (root.querySelector("[data-card-form]")?.contains(document.activeElement)) return 1500;
  const drawn = JSON.stringify(plan);
  if (root.querySelector(`[data-plan="${id}"]`) && plansPage.drawn === drawn) return ["planning", "running"].includes(plan.status) ? 1500 : 0;
  plansPage.drawn = drawn;
  $("topbarTitle").textContent = tr("分工卡：", "Work plan: ") + (plan.title || plan.request);
  const open = [...root.querySelectorAll("details")].map(node => node.open), top = root.querySelector(".scroll-view")?.scrollTop || 0;
  root.innerHTML = `<div class="scroll-view"><div class="container-narrow rt-page">${planCard(plan)}</div></div>`;
  const folds = root.querySelectorAll("details");
  if (folds.length === open.length) folds.forEach((node, i) => { node.open = open[i]; });
  root.querySelector(".scroll-view").scrollTop = top;
  root.querySelectorAll("[data-plan-action]").forEach(button => button.onclick = () => once(button, async () => {
    const position = button.dataset.position;
    await api(`plans/${id}/${position ? `cards/${position}/` : ""}${button.dataset.planAction}`, {});
    await refresh();
  }));
  root.querySelectorAll("[data-card-agent]").forEach(select => select.onchange = () => once(select, async () => {
    await api(`plans/${id}/cards/${select.closest("li").dataset.position}`, { agent_id: select.value || null });
    await refresh();
  }));
  root.querySelectorAll("[data-card-form]").forEach(form => form.onsubmit = event => {
    event.preventDefault();
    once(form.querySelector("button"), async () => {
      await api(`plans/${id}/cards/${form.closest("li").dataset.position}`, Object.fromEntries(new FormData(form)));
      document.activeElement?.blur();
      showToast(tr("已保存", "Saved"));
      await refresh();
    });
  });
  return ["planning", "running"].includes(plan.status) ? 1500 : 0;
}

async function productsPage() {
  const plans = await Promise.all(state.plans.filter(plan => !["planning", "draft", "error"].includes(plan.status)).map(plan => api("plans/" + plan.id)));
  const ready = plans.map(plan => [plan, plan.cards.filter(card => card.status === "done")]).filter(([, cards]) => cards.length);
  root.innerHTML = `<div class="scroll-view"><div class="container-narrow rt-page">${ready.map(([plan, cards]) => `<article class="plan-card">
    <div class="plan-line"><h3>${esc(plan.title || plan.request)}</h3><span class="plan-meta">${timeLabel(plan.created_at)}</span></div>
    <ul class="plan-items">${cards.map(card => `<li><div class="plan-line"><strong>${esc(card.title)}</strong>
        <span class="plan-meta">${esc(agentName(card.agent_id))}</span></div>
      ${doneText(card.result) ? `<details class="rt-extra"><summary>${tr("打开看", "Open")}</summary>${renderMd(doneText(card.result))}</details>` : ""}
      ${card.files?.length ? `<div class="plan-controls">${fileLinks(plan, card)}</div>` : ""}</li>`).join("")}</ul>
    <div class="plan-controls"><button type="button" class="btn sm" data-go="#plans/${plan.id}">${tr("看分工和检查意见", "Plan and reviews")}</button></div>
  </article>`).join("") || `<section class="card rt-past"><h3 class="card-title">${tr("成品", "Deliverables")}</h3>${empty(tr("分工卡做完后，成品会放在这里。", "Finished work appears here."))}</section>`}</div></div>`;
  return 0;
}
