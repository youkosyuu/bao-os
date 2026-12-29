/* In-page questions, used instead of the browser's confirm() and prompt(), so they match the look
 * and language of the page. */
(function () {
  const { esc } = window.POS_MD;

  /* Resolves to null when cancelled. Otherwise to the typed or chosen value, or true for a plain question. */
  function ask({ title, text = "", ok = tr("确定", "OK"), danger = false, value = "", input = false, options = null }) {
    const box = document.createElement("dialog");
    box.className = "modal-card ask-dialog";
    box.setAttribute("aria-label", title);
    const field = options
      ? `<select class="select" data-ask-field aria-label="${esc(title)}">${options.map(([id, label]) =>
        `<option value="${esc(id)}" ${id === value ? "selected" : ""}>${esc(label)}</option>`).join("")}</select>`
      : input ? `<input class="input" data-ask-field aria-label="${esc(title)}" autocomplete="off" value="${esc(value)}">` : "";
    box.innerHTML = `<form method="dialog"><h3>${esc(title)}</h3>
      ${text ? `<p class="sec-text">${esc(text)}</p>` : ""}${field}
      <div class="record-actions"><button class="btn" type="button" data-ask-cancel>${tr("取消", "Cancel")}</button>
      <button class="btn ${danger ? "danger" : "primary"}" value="ok">${esc(ok)}</button></div></form>`;
    const entry = box.querySelector("[data-ask-field]");
    const cancel = box.querySelector("[data-ask-cancel]");
    return new Promise(resolve => {
      cancel.onclick = () => box.close("");
      // Shortcuts and Esc belong to this question, not to the page or window behind it.
      box.addEventListener("keydown", event => event.stopPropagation());
      box.addEventListener("close", () => {
        const answer = box.returnValue !== "ok" ? null : entry ? entry.value.trim() : true;
        box.remove();
        resolve(answer);
      });
      document.body.append(box);
      box.showModal();
      (entry || (danger ? cancel : box.querySelector("[value=ok]"))).focus();
      if (input) entry.select();
    });
  }

  window.POS_ASK = ask;
})();
