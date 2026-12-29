(() => {
  const BrowserRecognition = window.webkitSpeechRecognition;
  const languageKey = "pos-voice-language";
  const languages = { "zh-CN": "中文", "ja-JP": "日本語", "en-US": "English" };
  let current, serial = 0, inserting = false;
  const composing = new WeakSet();
  const shortcut = "⌃⇧V";
  const buttons = () => document.querySelectorAll("[data-voice]");

  function language() {
    const saved = localStorage.getItem(languageKey);
    return Object.hasOwn(languages, saved) ? saved : "zh-CN";
  }

  function button() {
    if (!BrowserRecognition) return "";
    return `<button type="button" class="home-chip voice-mic" data-voice aria-label="${tr("开始语音输入", "Start dictation")}"
      aria-keyshortcuts="Control+Shift+V" aria-pressed="false" title="${tr("语音输入", "Dictation")} (${shortcut})">
      <span class="icon-mic" aria-hidden="true"></span></button>`;
  }

  function updateButtons() {
    for (const mic of buttons()) {
      const active = current && mic === current.button;
      const label = active
        ? (current.stopping ? tr("保留已有文字，结束语音", "Keep the words, end dictation") : tr("停止语音输入", "Stop dictation"))
        : tr("开始语音输入", "Start dictation");
      mic.setAttribute("aria-pressed", String(Boolean(active)));
      mic.setAttribute("aria-label", label);
      mic.title = `${label} (${shortcut})`;
    }
  }

  // The small mark in the top right corner. Listening: moving bars. Finishing: three quiet dots.
  // Words only when there is something to tell. An empty state fades it out as it last looked.
  const corner = document.getElementById("voiceNotice");
  function mark(state, text = "") {
    corner.dataset.on = state ? "yes" : "";
    corner.tabIndex = state ? 0 : -1;
    if (!state) return;
    corner.dataset.state = state;
    corner.dataset.words = text ? "yes" : "";
    if (text) corner.querySelector("[data-voice-words]").textContent = text;
    const label = state === "listening" ? tr("正在听，点一下结束", "Listening, click to finish") : tr("收起", "Close");
    corner.setAttribute("aria-label", text ? `${text} ${label}` : label);
    corner.title = label;
  }

  const notify = text => mark(text && "said", text);

  corner.addEventListener("mousedown", event => event.preventDefault());  // keeps the cursor in the text
  corner.addEventListener("click", () => {
    // A message in between only closes; the listening goes on under it.
    if (current && corner.dataset.state === "said") return mark(current.stopping ? "finishing" : "listening");
    // Words still on their way are not lost: the cross ends the listening, then only puts the mark away.
    if (current && !current.stopping) finish();
    mark("");
  });

  function finish() {
    current.stopping = true;
    updateButtons();
    mark("finishing");
    try { current.recognition.stop(); }
    catch (_) { cancel(); }
  }

  function updateText(session, text) {
    const { input, start, end, value } = session;
    if (!input.isConnected || input.value !== value) return cancel(session);
    if (!text) return;
    if (input.maxLength >= 0) {
      text = text.slice(0, Math.max(0, input.maxLength - (value.length - (end - start))));
      if (/[\uD800-\uDBFF]$/.test(text)) text = text.slice(0, -1);
    }
    if (!text || (session.hasText && value.slice(start, end) === text)) return;
    const caretAtInsertion = input.selectionStart === start && input.selectionEnd === end
      || input.selectionStart === end && input.selectionEnd === end;
    input.setRangeText(text, start, end, caretAtInsertion ? "end" : "preserve");
    session.hasText = true;
    session.end = start + text.length;
    session.value = input.value;
    inserting = true;
    try { input.dispatchEvent(new Event("input", { bubbles: true })); }
    finally { inserting = false; }
  }

  function clear(session) {
    if (current !== session) return;
    current = null;
    updateButtons();
  }

  function cancel(session = current, clearNotice = true) {
    if (!session) return;
    clear(session);
    if (clearNotice) notify("");
    try { session.recognition?.abort(); } catch (_) { /* Already ended. */ }
  }

  function startBrowser(session) {
    const recognition = session.recognition = new BrowserRecognition();
    recognition.lang = language();
    recognition.interimResults = true;
    recognition.continuous = true;
    recognition.onresult = event => {
      if (current !== session) return;
      const text = Array.from(event.results, result => result[0].transcript).join("");
      updateText(session, text);
    };
    recognition.onstart = () => {
      if (current === session) mark("listening");
    };
    recognition.onerror = event => {
      if (current !== session) return;
      clear(session);
      notify(["not-allowed", "service-not-allowed"].includes(event.error)
        ? tr("浏览器没拿到麦克风权限。请在地址栏的网站设置里允许麦克风，再试一次。", "The browser may not use the microphone. Allow it in the site settings and try again.")
        : tr("浏览器没能识别这段语音，请再试一次。", "The browser could not recognise this. Please try again."));
    };
    recognition.onend = () => {
      if (current !== session) return;
      clear(session);
      notify("");
    };
    try { recognition.start(); }
    catch (_) {
      clear(session);
      notify(tr("浏览器暂时开不了麦克风，请再试一次。", "The microphone is not available right now. Please try again."));
    }
  }

  function toggle(input, mic, key) {
    if (composing.has(input)) return;
    if (current?.input === input) {
      if (current.stopping) return cancel();
      return finish();
    }
    cancel();
    input.focus({ preventScroll: true });
    const session = current = {
      id: String(++serial), key, input, button: mic, value: input.value,
      start: input.selectionStart, end: input.selectionEnd,
    };
    updateButtons();
    mark("opening");
    startBrowser(session);
  }

  function attach(input, key) {
    // A quote inside a composer has a remark and a microphone of its own.
    const remark = input?.closest(".quote-remark");
    const mic = remark ? remark.querySelector("[data-voice]")
      : input?.closest(".home-composer, .composer-box, .rt-voice")?.querySelector("[data-voice]:not(.quote-remark *)");
    if (!mic) return;
    if (current?.key === key && current.input !== input && !current.input.isConnected) {
      if (input.value === current.value) {
        current.input = input;
        current.button = mic;
        input.setSelectionRange(current.end, current.end);
      } else cancel();
    }
    updateButtons();
    // Keep the textarea's selection when a pointer takes focus from it.
    mic.addEventListener("mousedown", event => event.preventDefault());
    mic.addEventListener("click", () => toggle(input, mic, key));
    input.addEventListener("keydown", event => {
      if (event.code !== "KeyV" || !event.ctrlKey || !event.shiftKey || event.metaKey || event.altKey
          || event.repeat || event.isComposing || event.keyCode === 229 || composing.has(input)) return;
      event.preventDefault();
      toggle(input, mic, key);
    });
    input.addEventListener("compositionstart", () => {
      composing.add(input);
      if (current?.input === input) cancel();
    });
    input.addEventListener("compositionend", () => composing.delete(input));
    input.addEventListener("input", () => {
      if (!inserting && current?.input === input) cancel();
    });
  }

  if (BrowserRecognition) {
    new MutationObserver(() => {
      if (current && !current.input.isConnected) cancel();
    }).observe(document.getElementById("viewRoot"), { childList: true, subtree: true });
    window.addEventListener("pagehide", () => cancel());
  }

  function settings() {
    if (!BrowserRecognition) return "";
    return `<div><label for="voiceLanguage" class="field-label">${tr("语音输入的主要语言", "Main language for dictation")}</label>
      <select id="voiceLanguage" class="select">${Object.entries(languages).map(([value, label]) =>
        `<option value="${value}" ${value === language() ? "selected" : ""}>${label}</option>`).join("")}</select>
      </div>`;
  }

  function bindSettings() {
    const select = document.getElementById("voiceLanguage");
    if (select) select.onchange = () => localStorage.setItem(languageKey, select.value);
  }

  window.POS_VOICE = { button, attach, settings, bindSettings, cancelInput(input) {
    if (current?.input === input) cancel();
  } };
})();
