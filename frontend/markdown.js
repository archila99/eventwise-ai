// Safe Markdown renderer: builds DOM nodes directly (never innerHTML), so model
// output and document text cannot inject markup or scripts.

const INLINE = /(`+)([\s\S]*?[^`])\1(?!`)|\*\*([\s\S]+?)\*\*|__([\s\S]+?)__|\*(?!\s)([^*\n]+?)\*|(?<![\w])_(?!\s)([^_\n]+?)_(?![\w])|\[(S\d+)\]|\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g;

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

export function renderInline(text, ctx = {}) {
  const frag = document.createDocumentFragment();
  let last = 0;
  INLINE.lastIndex = 0;
  for (const m of text.matchAll(INLINE)) {
    if (m.index > last) frag.append(text.slice(last, m.index));
    if (m[1]) frag.append(el("code", null, m[2]));
    else if (m[3] || m[4]) { const b = el("strong"); b.append(renderInline(m[3] || m[4], ctx)); frag.append(b); }
    else if (m[5] || m[6]) { const i = el("em"); i.append(renderInline(m[5] || m[6], ctx)); frag.append(i); }
    else if (m[7]) frag.append(ctx.citation ? ctx.citation(m[7]) : `[${m[7]}]`);
    else if (m[8]) {
      const a = el("a", null, m[8]);
      a.href = m[9]; a.target = "_blank"; a.rel = "noopener noreferrer";
      frag.append(a);
    }
    last = m.index + m[0].length;
  }
  if (last < text.length) frag.append(text.slice(last));
  return frag;
}

export function codeBlock(code, lang, ctx = {}) {
  const wrap = el("div", "code-block");
  const head = el("div", "code-head");
  head.append(el("span", "code-lang", lang || "code"));
  const copy = el("button", "copy", "Copy");
  copy.type = "button";
  copy.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(code); copy.textContent = "Copied"; }
    catch { copy.textContent = "Copy failed"; }
    setTimeout(() => (copy.textContent = "Copy"), 1500);
  });
  head.append(copy);
  const pre = el("pre");
  const c = el("code", null, code);
  const known = lang && window.hljs && window.hljs.getLanguage(lang);
  if (known) c.className = `language-${lang}`;
  if (window.hljs && !ctx.streaming && code.length < 50000) {
    try { known ? window.hljs.highlightElement(c) : c.classList.add("hljs"); } catch { /* plain text */ }
  }
  pre.append(c);
  wrap.append(head, pre);
  return wrap;
}

function table(lines, ctx) {
  const split = (line) => line.trim().replace(/^\||\|$/g, "").split("|").map((s) => s.trim());
  const t = el("table");
  const thead = el("thead"); const hr = el("tr");
  split(lines[0]).forEach((h) => { const th = el("th"); th.append(renderInline(h, ctx)); hr.append(th); });
  thead.append(hr);
  const tbody = el("tbody");
  lines.slice(2).forEach((line) => {
    const tr = el("tr");
    split(line).forEach((d) => { const td = el("td"); td.append(renderInline(d, ctx)); tr.append(td); });
    tbody.append(tr);
  });
  t.append(thead, tbody);
  const wrap = el("div", "table-wrap"); wrap.append(t);
  return wrap;
}

export function renderMarkdown(src, ctx = {}) {
  const root = el("div", "md");
  const lines = String(src || "").replace(/\r\n?/g, "\n").split("\n");
  let i = 0;
  let para = [];
  const flush = () => {
    if (!para.length) return;
    const p = el("p");
    para.forEach((line, n) => { if (n) p.append(el("br")); p.append(renderInline(line, ctx)); });
    root.append(p);
    para = [];
  };
  while (i < lines.length) {
    const line = lines[i];
    const fence = line.match(/^\s*(```+|~~~+)\s*([\w#+.-]*)/);
    if (fence) {
      flush();
      const close = fence[1];
      const body = [];
      i++;
      while (i < lines.length && !lines[i].trim().startsWith(close)) body.push(lines[i++]);
      i++;
      root.append(codeBlock(body.join("\n"), fence[2].toLowerCase(), ctx));
      continue;
    }
    if (/^general knowledge \(not from your sources\)\.?$/i.test(line.trim())) {
      flush();
      const label = el("h3", null, line.trim());
      root.append(label);
      i++;
      continue;
    }
    const heading = line.match(/^(#{1,6})\s+(.*)$/);
    if (heading) {
      flush();
      const h = el(`h${Math.min(6, heading[1].length + 2)}`);
      h.append(renderInline(heading[2], ctx));
      root.append(h); i++; continue;
    }
    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) { flush(); root.append(el("hr")); i++; continue; }
    if (/^\s*\|.*\|\s*$/.test(line) && i + 1 < lines.length && /^\s*\|?[\s:|-]+\|?\s*$/.test(lines[i + 1])
        && lines[i + 1].includes("-")) {
      flush();
      const rows = [];
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) rows.push(lines[i++]);
      root.append(table(rows, ctx));
      continue;
    }
    if (/^\s*>/.test(line)) {
      flush();
      const quote = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) quote.push(lines[i++].replace(/^\s*>\s?/, ""));
      const bq = el("blockquote"); bq.append(renderMarkdown(quote.join("\n"), ctx));
      root.append(bq); continue;
    }
    const item = line.match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/);
    if (item) {
      flush();
      const ordered = /\d/.test(item[2]);
      const list = el(ordered ? "ol" : "ul");
      if (ordered) list.start = parseInt(item[2], 10) || 1;
      const base = item[1].length;
      while (i < lines.length) {
        const m = lines[i].match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/);
        if (m && m[1].length <= base + 1) {
          const li = el("li"); li.append(renderInline(m[3], ctx)); list.append(li); i++;
        } else if (m || (/^\s{2,}\S/.test(lines[i]) && list.lastChild)) {
          // nested or continuation lines: render inside the last item
          const sub = [];
          while (i < lines.length && (/^\s{2,}\S/.test(lines[i]) || lines[i].match(/^(\s*)([-*+]|\d+[.)])\s+/)?.[1].length > base + 1)) {
            sub.push(lines[i].slice(Math.min(base + 2, lines[i].search(/\S/))));
            i++;
          }
          list.lastChild.append(renderMarkdown(sub.join("\n"), ctx));
        } else break;
      }
      root.append(list); continue;
    }
    if (!line.trim()) { flush(); i++; continue; }
    para.push(line);
    i++;
  }
  flush();
  const startsSection = (node) => {
    const text = (node.textContent || "").replace(/\s+/g, " ").trim();
    return /^general knowledge \(not from your sources\)\.?$/i.test(text);
  };
  for (const head of [...root.children]) {
    if (!startsSection(head)) continue;
    const section = el("section", "general-knowledge");
    head.replaceWith(section);
    section.append(head);
    let next = section.nextSibling;
    while (next && !(next.nodeType === 1 && /^H[1-6]$/.test(next.tagName) && !startsSection(next))) {
      const following = next.nextSibling;
      section.append(next);
      next = following;
    }
  }
  return root;
}
