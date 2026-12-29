/* Quote a passage: select text in a message or conclusion, press 引用, and write a remark on just that part. */
(function () {
  const esc = window.POS_MD.esc;
  const LIMIT = 400;
  const store = new Map();  // composer key -> [{ who, text, comment }]
  const READABLE = ".msg-asst-body, .msg-bubble-user, .rt-outcomes, .chat-messages .meeting-card";
  let target = null;  // the composer on screen
  let focused = null;  // the remark being written, kept when the page redraws around it
  let pressed = false;

  const pop = document.createElement("button");
  pop.type = "button";
  pop.className = "btn primary quote-pop";
  pop.textContent = tr("引用并批注", "Quote and remark");
  pop.hidden = true;
  document.body.append(pop);

  const elementOf = node => node?.nodeType === 1 ? node : node?.parentElement;
  const shorten = text => text.length > LIMIT ? text.slice(0, LIMIT - 110) + " …… " + text.slice(-100) : text;

  function picked() {
    const selection = window.getSelection();
    if (!selection?.rangeCount || selection.isCollapsed || !target?.input.isConnected) return null;
    const range = selection.getRangeAt(0);
    const from = elementOf(range.startContainer)?.closest(READABLE);
    const root = document.getElementById("viewRoot");
    if (!from || !root.contains(from) || !root.contains(range.endContainer)) return null;
    const text = selection.toString().trim().replace(/\n{2,}/g, "\n");
    if (!text) return null;
    // A triple click ends at the start of the next message without taking any of its words.
    const to = elementOf(range.endContainer).closest(READABLE);
    const who = part => part.closest("[data-who]")?.dataset.who || tr("结论", "Conclusion");
    const names = [who(from), to && range.endOffset ? who(to) : who(from)];
    return { range, text: shorten(text), who: [...new Set(names)].join("、") };
  }

  function offer() {
    const found = pressed ? null : picked();
    pop.hidden = !found;
    if (!found) return;
    const rects = found.range.getClientRects();
    const end = rects[rects.length - 1] || found.range.getBoundingClientRect();
    const clamp = (value, size, room) => Math.max(8, Math.min(value, room - size - 8));
    pop.style.left = clamp(end.right - pop.offsetWidth / 2, pop.offsetWidth, innerWidth) + "px";
    pop.style.top = clamp(end.bottom + 8, pop.offsetHeight, innerHeight) + "px";
  }

  let timer;
  document.addEventListener("selectionchange", () => { clearTimeout(timer); timer = setTimeout(offer, 120); });
  document.addEventListener("pointerdown", event => {
    if (event.target === pop) return;
    pressed = true;
    pop.hidden = true;
  }, true);
  document.addEventListener("pointerup", () => { pressed = false; clearTimeout(timer); timer = setTimeout(offer, 30); }, true);
  document.addEventListener("pointercancel", () => { pressed = false; }, true);
  document.addEventListener("scroll", () => { pop.hidden = true; }, true);
  pop.addEventListener("mousedown", event => event.preventDefault());  // keeps the selection
  pop.addEventListener("click", () => {
    const found = picked();
    pop.hidden = true;
    if (!found) return;
    const list = store.get(target.key) || [];
    store.set(target.key, [...list, { who: found.who, text: found.text, comment: "" }]);
    window.getSelection().removeAllRanges();
    focused = list.length;
    draw();
  });

  function draw() {
    const box = target.input.closest(".composer-box");
    box.querySelector(".quote-strip")?.remove();
    const list = store.get(target.key) || [];
    if (!list.length) return;
    const strip = document.createElement("div");
    strip.className = "quote-strip";
    strip.innerHTML = list.map((quote, i) => `<div class="quote-item">
      <blockquote title="${esc(quote.text)}"><strong>${esc(quote.who)}</strong> ${esc(quote.text)}</blockquote>
      <div class="quote-remark"><input type="text" data-quote="${i}" maxlength="500" value="${esc(quote.comment)}"
        placeholder="${tr("对这一段的批注（可以不写）", "Your remark on this passage (optional)")}" aria-label="${tr("批注", "Remark")} · ${esc(quote.who)}">
        ${window.POS_VOICE?.button() || ""}
        <button type="button" class="btn sm" data-unquote="${i}" >${tr("去掉", "Remove")}</button></div></div>`).join("");
    box.querySelector(".chat-entry").before(strip);
    strip.querySelectorAll("[data-quote]").forEach(field => {
      const index = Number(field.dataset.quote);
      window.POS_VOICE?.attach(field, `quote:${target.key}:${index}`);
      field.oninput = () => { list[index].comment = field.value; };
      field.onfocus = () => { focused = index; };
      field.onblur = () => { if (field.isConnected) focused = null; };
      field.onkeydown = event => {
        if (event.key !== "Enter" || event.isComposing || event.keyCode === 229) return;
        event.preventDefault();
        target.input.focus();
      };
    });
    strip.querySelectorAll("[data-unquote]").forEach(button => {
      button.onclick = () => {
        strip.querySelectorAll("[data-quote]").forEach(field => window.POS_VOICE?.cancelInput(field));
        list.splice(Number(button.dataset.unquote), 1);
        focused = null;
        draw();
        target.input.focus();
      };
    });
    const field = focused === null ? null : strip.querySelector(`[data-quote="${focused}"]`);
    if (field) {
      field.focus();
      field.setSelectionRange(field.value.length, field.value.length);
    }
  }

  function attach(input, key) {
    if (!input) return;
    if (target?.key !== key) focused = null;
    target = { input, key };
    draw();
  }

  // What is sent: every quote with its own remark under it, then the message itself.
  function compose(key, text) {
    return [...(store.get(key) || []).map(({ who, text: words, comment }) =>
      `> ${who}：${words.replace(/\n/g, "\n> ")}` + (comment.trim() ? "\n" + comment.trim() : "")), text].filter(Boolean).join("\n\n");
  }

  function clear(key) {
    store.delete(key);
    focused = null;
    if (target?.key === key && target.input.isConnected) draw();
  }

  window.POS_QUOTE = { attach, compose, clear };
})();
