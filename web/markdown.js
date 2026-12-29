/* Bao OS: safe Markdown renderer and lightweight syntax highlighter */
(function () {
  function esc(str) {
    return String(str == null ? "" : str).replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[c]));
  }

  function highlightCode(raw, lang) {
    const safe = esc(raw).replace(/\u0000/g, "");
    const l = (lang || "").toLowerCase();
    if (!l || l === "text" || l === "plain") return safe;
    // Tokenize safely using placeholder markers so tags never collide
    const tokens = [];
    const hold = (html) => {
      const idx = tokens.length;
      tokens.push(html);
      return `\u0000T${idx}\u0000`;
    };
    let s = safe
      .replace(/(\/\/[^\n]*|(?<!&)#[^\n]*)/g, (m) => hold(`<span class="tok-com">${m}</span>`))
      .replace(/(&quot;(?:\\.|[^&]|&(?!quot;))*?&quot;|&#39;(?:\\.|[^&]|&(?!#39;))*?&#39;)/g, (m) => hold(`<span class="tok-str">${m}</span>`))
      .replace(/\b(def|class|return|import|from|if|elif|else|for|while|try|except|with|as|async|await|const|let|var|function|export|struct|enum|func|protocol|guard|true|false|null|None|True|False|SELECT|FROM|WHERE|INSERT|UPDATE|CREATE|TABLE)\b/g,
        (m) => hold(`<span class="tok-kw">${m}</span>`))
      .replace(/(?<!&#)\b(\d+(?:\.\d+)?)\b/g, (m) => hold(`<span class="tok-num">${m}</span>`));
    while (/\u0000T\d+\u0000/.test(s)) s = s.replace(/\u0000T(\d+)\u0000/g, (_, i) => tokens[Number(i)]);
    return s;
  }

  function renderInline(str) {
    let s = esc(str);
    s = s.replace(/`([^`]+)`/g, "<code>$1</code>");
    s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/\*([^*]+)\*/g, "<em>$1</em>");
    s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
    // "<br>" is the only way to break a line inside a table cell. "1\." means a plain "1.": the backslash
    // is not part of the text. In code both stay as written.
    return s.replace(/(<code>.*?<\/code>)|&lt;br\s*\/?&gt;|\\([.\-#+!_*~|])/gi, (all, code, sign) => code || sign || "<br>");
  }

  const RULE = /^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/;  // a line across the page

  function renderMarkdown(text) {
    if (!text) return "";
    const lines = String(text).replace(/\r\n/g, "\n").split("\n");
    const out = [];
    let i = 0;

    while (i < lines.length) {
      const line = lines[i];

      // Fenced code block
      const fence = line.match(/^```\s*([A-Za-z0-9_+-]*)/);
      if (fence) {
        const lang = fence[1] || "text";
        const codeLines = [];
        i++;
        while (i < lines.length && !lines[i].startsWith("```")) {
          codeLines.push(lines[i]);
          i++;
        }
        i++; // skip closing ```
        const rawCode = codeLines.join("\n");
        const encoded = btoa(unescape(encodeURIComponent(rawCode)));
        out.push(
          `<div class="code-block"><div class="code-block-head"><span>${esc(lang)}</span>` +
          `<button type="button" class="btn sm" data-copy-b64="${encoded}">${tr("复制代码", "Copy")}</button></div>` +
          `<pre><code>${highlightCode(rawCode, lang)}</code></pre></div>`
        );
        continue;
      }

      // Headings
      const h = line.match(/^(#{1,4})\s+(.*)$/);
      if (h) {
        const lvl = h[1].length;
        out.push(`<h${lvl}>${renderInline(h[2])}</h${lvl}>`);
        i++;
        continue;
      }

      // Blockquote
      if (line.startsWith("> ")) {
        const bq = [];
        while (i < lines.length && lines[i].startsWith("> ")) {
          bq.push(renderInline(lines[i].slice(2)));
          i++;
        }
        out.push(`<blockquote>${bq.join("<br>")}</blockquote>`);
        continue;
      }

      // Markdown table
      if (line.includes("|") && i + 1 < lines.length && /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i + 1])) {
        const parseRow = (r) => r.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
        const headers = parseRow(line);
        i += 2;
        const bodyRows = [];
        while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
          bodyRows.push(parseRow(lines[i]));
          i++;
        }
        out.push(
          `<table><thead><tr>${headers.map((c) => `<th>${renderInline(c)}</th>`).join("")}</tr></thead>` +
          `<tbody>${bodyRows.map((r) => `<tr>${r.map((c) => `<td>${renderInline(c)}</td>`).join("")}</tr>`).join("")}</tbody></table>`
        );
        continue;
      }

      if (RULE.test(line)) {
        out.push("<hr>");
        i++;
        continue;
      }

      // Unordered list
      if (/^\s*[-*]\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
          items.push(`<li>${renderInline(lines[i].replace(/^\s*[-*]\s+/, ""))}</li>`);
          i++;
        }
        out.push(`<ul>${items.join("")}</ul>`);
        continue;
      }

      // Ordered list
      if (/^\s*\d+\.\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
          items.push(`<li>${renderInline(lines[i].replace(/^\s*\d+\.\s+/, ""))}</li>`);
          i++;
        }
        out.push(`<ol>${items.join("")}</ol>`);
        continue;
      }

      // Blank line
      if (!line.trim()) {
        i++;
        continue;
      }

      // Paragraph
      const para = [];
      while (
        i < lines.length &&
        lines[i].trim() &&
        !lines[i].startsWith("```") &&
        !/^(#{1,4})\s+/.test(lines[i]) &&
        !lines[i].startsWith("> ") &&
        !RULE.test(lines[i]) &&
        !/^\s*[-*]\s+/.test(lines[i]) &&
        !/^\s*\d+\.\s+/.test(lines[i])
      ) {
        para.push(renderInline(lines[i]));
        i++;
      }
      out.push(`<p>${para.join("<br>")}</p>`);
    }

    return `<div class="md-body">${out.join("")}</div>`;
  }

  window.POS_MD = { esc, render: renderMarkdown };
})();
