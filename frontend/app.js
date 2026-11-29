import { api, query, stream, ApiError } from "./api.js";
import { renderMarkdown, codeBlock } from "./markdown.js";

const $ = (id) => document.getElementById(id);

function h(tag, props = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") n.className = v;
    else if (k === "text") n.textContent = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    n.append(kid instanceof Node ? kid : String(kid));
  }
  return n;
}

function toast(message, kind = "info") {
  const t = $("toast");
  t.textContent = message;
  t.className = `toast ${kind}`;
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (t.hidden = true), kind === "error" ? 7000 : 3000);
}

function fail(err) {
  console.error(err);
  toast(err instanceof ApiError ? err.message : `Unexpected error: ${err.message || err}`, "error");
}

const fmtDate = (iso) => (iso ? new Date(iso).toLocaleString() : "");
const SUFFICIENCY = {
  sufficient: ["Answered from your sources", "ok"],
  partial: ["Partly answered from your sources", "warn"],
  insufficient: ["Not found in your sources", "bad"],
};

const state = {
  view: "chat", conversation: null, conversations: [], documents: [], tags: [], extractorVersion: null,
  streaming: null, learnTab: "saved", libraryTimer: null, scopeDocs: [], scopeTags: [],
};

const THEME_KEY = "eventwise-theme";
const NAV_KEY = "eventwise-sidebar";

function applyTheme(theme) {
  const dark = theme === "dark";
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  localStorage.setItem(THEME_KEY, dark ? "dark" : "light");
  const button = $("theme-toggle");
  button.textContent = dark ? "Light" : "Dark";
  button.setAttribute("aria-pressed", dark ? "true" : "false");
  button.setAttribute("aria-label", dark ? "Use light theme" : "Use dark theme");
}

function initTheme() {
  const saved = localStorage.getItem(THEME_KEY);
  const theme = saved || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  applyTheme(theme);
}

function setSidebar(open) {
  document.body.classList.toggle("nav-collapsed", !open);
  const button = $("sidebar-toggle");
  button.setAttribute("aria-expanded", open ? "true" : "false");
  button.setAttribute("aria-label", open ? "Hide conversations" : "Show conversations");
  localStorage.setItem(NAV_KEY, open ? "open" : "closed");
}

function initSidebar() {
  const saved = localStorage.getItem(NAV_KEY);
  const narrow = matchMedia("(max-width: 800px)").matches;
  setSidebar(saved ? saved === "open" : !narrow);
}

function autosize(el) {
  if (!el) return;
  el.style.height = "auto";
  const max = el.id === "code" ? 288 : 192;
  el.style.height = `${Math.min(el.scrollHeight, max)}px`;
}

function fmtBytes(n) {
  const size = Number(n);
  if (!Number.isFinite(size) || size < 0) return null;
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${Math.round(size / 1024)} KB`;
  return `${(size / (1024 * 1024)).toFixed(1)} MB`;
}

function askConfirm(message, okLabel = "Delete") {
  const dialog = $("confirm");
  $("confirm-text").textContent = message;
  $("confirm-ok").textContent = okLabel;
  dialog.showModal();
  return new Promise((resolve) => {
    const done = () => {
      dialog.removeEventListener("close", done);
      resolve(dialog.returnValue === "ok");
    };
    dialog.addEventListener("close", done);
  });
}

// ================================================================ routing
function route() {
  const [, view = "chat", id] = (location.hash || "#/chat").split("/");
  state.view = ["chat", "library", "learning", "settings"].includes(view) ? view : "chat";
  document.querySelectorAll(".view").forEach((v) => (v.hidden = v.id !== `view-${state.view}`));
  document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("active", a.dataset.view === state.view));
  if (state.view === "chat") {
    loadConversations();
    loadScope();
    if (id && Number(id) !== state.conversation?.id) openConversation(Number(id));
    else if (!id && !state.conversation) renderConversation();
  } else if (state.view === "library") loadLibrary();
  else if (state.view === "learning") loadLearning();
  else if (state.view === "settings") loadSettings();
}
window.addEventListener("hashchange", route);

// ================================================================ health
async function refreshHealth() {
  const el = $("health");
  try {
    const hl = await api("/api/health");
    let text = "Ready";
    let cls = "ok";
    if (hl.llm.key_set === false) { text = "API key missing"; cls = "bad"; }
    else if (!hl.llm.reachable) { text = "OpenAI unreachable"; cls = "bad"; }
    else if (!hl.llm.model_available) { text = "Model unavailable"; cls = "bad"; }
    else if (hl.embedder.error) { text = "Embeddings failed"; cls = "bad"; }
    if (hl.database.processing) text = `Processing ${hl.database.processing}`;
    el.textContent = text;
    el.className = `health ${cls}`;
    el.title = `${hl.llm.query_model || "query"} / ${hl.llm.model} · ${hl.database.documents ?? "?"} documents, ${hl.database.chunks ?? "?"} chunks`;
    return hl;
  } catch (err) {
    el.textContent = "Server unreachable";
    el.className = "health bad";
    return null;
  }
}

// ================================================================ chat
async function loadConversations() {
  try {
    const { conversations } = await api(`/api/conversations${query({ q: $("chat-search").value.trim() })}`);
    state.conversations = conversations;
    const list = $("chat-list");
    list.replaceChildren(...conversations.map((c) => h("li", {},
      h("a", { href: `#/chat/${c.id}`, class: c.id === state.conversation?.id ? "active" : "" },
        h("span", { class: "title", text: c.title }),
        h("span", { class: "muted small", text: `${c.questions} question${c.questions === 1 ? "" : "s"} · ${fmtDate(c.updated_at)}` })))));
    if (!conversations.length) list.append(h("li", { class: "muted small empty", text: "No conversations yet." }));
  } catch (err) { fail(err); }
}

async function loadScope() {
  try {
    const [{ documents }, { tags }] = await Promise.all([api("/api/documents?status=ready"), api("/api/tags")]);
    state.scopeDocs = documents;
    state.scopeTags = tags;
    rebuildScope();
  } catch (err) { fail(err); }
}

function rebuildScope() {
  const sel = $("scope");
  const current = sel.value;
  const q = $("scope-filter").value.trim().toLowerCase();
  const tags = state.scopeTags.filter((t) => !q || t.name.toLowerCase().includes(q));
  const documents = state.scopeDocs.filter((d) => !q || d.title.toLowerCase().includes(q));
  const groups = [h("option", { value: "", text: `Entire library (${state.scopeDocs.length})` })];
  if (tags.length) groups.push(h("optgroup", { label: "Tag" },
    tags.map((t) => h("option", { value: `tag:${t.id}`, text: `${t.name} (${t.kind}, ${t.documents})` }))));
  if (documents.length) groups.push(h("optgroup", { label: "Document" },
    documents.map((d) => h("option", { value: `doc:${d.id}`, text: d.title }))));
  sel.replaceChildren(...groups);
  sel.value = [...sel.options].some((o) => o.value === current) ? current : "";
}

function currentFilters() {
  const scope = $("scope").value;
  const kind = $("kind").value;
  return {
    document_ids: scope.startsWith("doc:") ? [Number(scope.slice(4))] : [],
    tag_ids: scope.startsWith("tag:") ? [Number(scope.slice(4))] : [],
    kinds: kind ? [kind] : [],
  };
}

async function openConversation(id) {
  try {
    state.conversation = await api(`/api/conversations/${id}`);
    if (matchMedia("(max-width: 800px)").matches) setSidebar(false);
    renderConversation();
    loadConversations();
  } catch (err) {
    fail(err);
    if (err.status === 404) location.hash = "#/chat";
  }
}

function newConversation() {
  if (state.streaming) return;
  state.conversation = null;
  location.hash = "#/chat";
  renderConversation();
  loadConversations();
  $("question").focus();
}

function renderConversation() {
  const conv = state.conversation;
  $("chat-title").textContent = conv ? conv.title : "New conversation";
  $("rename-chat").hidden = $("delete-chat").hidden = !conv;
  const box = $("messages");
  box.replaceChildren();
  if (!conv || !conv.messages.length) {
    box.append(h("div", { class: "empty-chat" },
      h("h2", { text: "Ask your library" }),
      h("p", { text: "Answers cite the books on this computer. Anything the library does not cover is marked as general knowledge. Enter sends a question. Shift+Enter starts a new line." })));
    return;
  }
  const lastAnswer = [...conv.messages].reverse().find((m) => m.role === "assistant");
  const byId = Object.fromEntries(conv.messages.map((m) => [m.id, m]));
  for (const m of conv.messages) {
    if (m.role === "user") box.append(userNode(m));
    else box.append(answerNode(m, { last: m.id === lastAnswer?.id, question: byId[m.reply_to_id] }));
  }
  box.scrollTop = box.scrollHeight;
  if (conv && !state.streaming) showUsage(conv.id);
}

function userNode(m) {
  const bubble = h("div", { class: "bubble" }, h("div", { text: m.content }));
  if (m.code) {
    bubble.append(h("pre", { class: "user-code" }, m.code));
    if (m.code_language) bubble.append(h("span", { class: "muted small", text: m.code_language }));
  }
  return h("div", { class: "msg user" }, h("div", { class: "who", text: "You" }), bubble);
}

function citationButton(marker, lookup) {
  const c = lookup(marker);
  return h("button", {
    type: "button", class: "cite", title: c ? `${c.document_title}, ${c.locator}` : marker, text: marker,
    onclick: () => c && openSource(c),
  });
}

function sourceCard(c) {
  const where = [c.chapter && c.chapter !== c.section ? c.chapter : null, c.section,
    c.locator || (c.page ? `p. ${c.page}` : null), c.edition || c.version_label].filter(Boolean).join(" · ");
  return h("li", { class: "source" },
    h("button", { type: "button", class: "cite", text: c.marker, onclick: () => openSource(c) }),
    h("div", {},
      h("button", { type: "button", class: "link source-title", text: c.document_title, onclick: () => openSource(c) }),
      h("span", { class: "muted small", text: where }),
      h("details", {}, h("summary", { text: "Supporting passage" }),
        c.kind === "code" ? codeBlock(c.passage, c.language || "") : h("p", { class: "passage", text: c.passage }))));
}

function answerNode(m, { last = false, question = null } = {}) {
  const node = h("div", { class: `msg assistant ${m.status === "error" ? "error" : ""}`, "data-id": m.id },
    h("div", { class: "who", text: "EventWise" }));
  const cites = Object.fromEntries((m.citations || []).map((c) => [c.marker, c]));
  if (m.status === "error") {
    node.append(h("div", { class: "bubble" }, h("p", { text: m.content })));
  } else {
    node.append(h("div", { class: "bubble" }, renderMarkdown(m.content, { citation: (mk) => citationButton(mk, (x) => cites[x]) })));
  }
  const footer = h("div", { class: "answer-foot" });
  if (m.status !== "error" && m.sufficiency) {
    const [label, cls] = SUFFICIENCY[m.sufficiency] || [m.sufficiency, ""];
    footer.append(h("span", { class: `badge ${cls}`, text: label }));
  }
  if (m.model) footer.append(h("span", { class: "muted small", text: m.model }));
  const cost = m.metadata && m.metadata.estimated_cost_usd;
  if (cost != null) {
    const meta = m.metadata || {};
    const detail = [
      meta.prompt_tokens != null ? `${meta.prompt_tokens} in / ${meta.completion_tokens || 0} out` : null,
      meta.timings_ms && meta.timings_ms.total != null ? `${Math.round(meta.timings_ms.total)} ms` : null,
      "Estimated from configured token prices, not the OpenAI balance.",
    ].filter(Boolean).join(" · ");
    footer.append(h("span", { class: "muted small", title: detail, text: `est. $${Number(cost).toFixed(4)}` }));
  }
  const warnings = (m.metadata && m.metadata.warnings) || [];
  if (m.citations?.length) {
    node.append(h("ol", { class: "sources" }, m.citations.map(sourceCard)));
  }
  if (warnings.length) node.append(h("ul", { class: "warnings" }, warnings.map((w) => h("li", { text: w }))));
  const actions = h("div", { class: "actions" });
  if (m.status !== "error") {
    actions.append(h("button", { type: "button", class: "ghost", text: "Copy", onclick: async (e) => {
      try { await navigator.clipboard.writeText(m.content); e.target.textContent = "Copied"; } catch { toast("Copy failed", "error"); }
    } }));
    actions.append(h("button", { type: "button", class: "ghost", text: m.saved ? "Saved" : "Save answer", disabled: m.saved, onclick: async (e) => {
      try { await api("/api/saved", { method: "POST", body: { message_id: m.id } }); e.target.textContent = "Saved"; e.target.disabled = true; m.saved = true; }
      catch (err) { fail(err); }
    } }));
    actions.append(h("button", { type: "button", class: "ghost", text: "Add note", onclick: () => noteEditor(node, { message_id: m.id, title: question ? question.content.slice(0, 80) : "Note" }) }));
  }
  if (last) actions.append(h("button", { type: "button", class: "ghost", text: m.status === "error" ? "Try again" : "Regenerate", onclick: () => regenerate(m.id, node) }));
  footer.append(actions);
  node.append(footer);
  return node;
}

function noteEditor(container, link) {
  if (container.querySelector(".inline-note")) return;
  const title = h("input", { maxlength: "200", value: link.title || "" });
  const body = h("textarea", { rows: "3", maxlength: "50000", placeholder: "Your note" });
  const form = h("form", { class: "inline-note" }, title, body,
    h("div", { class: "row" }, h("button", { type: "submit", text: "Save note" }),
      h("button", { type: "button", class: "ghost", text: "Cancel", onclick: () => form.remove() })));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/notes", { method: "POST", body: { ...link, title: title.value.trim(), body: body.value } });
      form.remove();
      toast("Note saved.");
    } catch (err) { fail(err); }
  });
  container.append(form);
  body.focus();
}

function streamingNode() {
  const node = h("div", { class: "msg assistant streaming" }, h("div", { class: "who", text: "EventWise" }));
  const steps = h("div", { class: "steps", role: "status", "aria-live": "polite" });
  const bubble = h("div", { class: "bubble" });
  const sources = h("div", { class: "found muted small" });
  node.append(steps, sources, bubble);
  const seen = [];
  const labels = {
    "analysing code": "Reading the code",
    "understanding follow-up": "Understanding the follow-up",
    retrieving: "Searching the library",
    generating: "Writing the answer",
  };
  const setStage = (stage) => {
    const label = labels[stage] || stage;
    if (!seen.includes(label)) seen.push(label);
    steps.replaceChildren(...seen.map((name, i) => h("span", {
      class: `step ${i === seen.length - 1 ? "active" : "done"}`, text: name,
    })));
  };
  setStage("retrieving");
  return { node, setStage, bubble, sources };
}

async function runStream(path, body, placeholder) {
  const ui = streamingNode();
  placeholder.replaceWith(ui.node);
  const box = $("messages");
  box.scrollTop = box.scrollHeight;
  let text = "";
  let previews = {};
  let pending = false;
  let final = null;
  const paint = () => {
    pending = false;
    ui.bubble.replaceChildren(renderMarkdown(text, {
      streaming: true, citation: (mk) => citationButton(mk, (x) => previews[x]),
    }));
    const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 140;
    $("jump-latest").hidden = nearBottom;
    if (nearBottom) box.scrollTop = box.scrollHeight;
  };
  state.streaming = new AbortController();
  setBusy(true);
  try {
    await stream(path, body, (ev) => {
      if (ev.type === "stage") ui.setStage(ev.stage);
      else if (ev.type === "sources") {
        previews = Object.fromEntries(ev.sources.map((s) => [s.marker, s]));
        const titles = [...new Set(ev.sources.map((s) => s.document_title))];
        ui.sources.textContent = ev.sources.length
          ? `Using ${ev.sources.length} passage${ev.sources.length === 1 ? "" : "s"} from ${titles.slice(0, 3).join(", ")}${titles.length > 3 ? "…" : ""}`
          : "No matching passages in your library.";
      } else if (ev.type === "token") {
        text += ev.text;
        if (!pending) { pending = true; requestAnimationFrame(paint); }
      } else if (ev.type === "done" || ev.type === "error") final = ev;
    }, state.streaming.signal);
  } catch (err) {
    if (err.name !== "AbortError") fail(err);
  } finally {
    state.streaming = null;
    setBusy(false);
  }
  if (final?.type === "error" && !final.answer) toast(final.message, "error");
  if (state.conversation) await openConversation(state.conversation.id);
}

function setBusy(busy) {
  $("send").disabled = busy;
  $("send").textContent = busy ? "Answering…" : "Ask";
  $("chat-status").textContent = busy ? "Working on the question. The answer is saved if you switch views." : "";
}

async function send(e) {
  e.preventDefault();
  const input = $("question");
  const question = input.value.trim();
  const codeEl = $("code");
  const code = codeEl.value;
  const language = $("code-language").value;
  if (!question || state.streaming) return;
  try {
    if (!state.conversation) {
      state.conversation = await api("/api/conversations", { method: "POST", body: {} });
      history.replaceState(null, "", `#/chat/${state.conversation.id}`);
      renderConversation();
    }
    const box = $("messages");
    box.querySelector(".empty-chat")?.remove();
    const body = { question, filters: currentFilters() };
    if (code.trim()) {
      body.code = code;
      if (language) body.language = language;
    }
    box.append(userNode({ content: question, code: body.code || null, code_language: body.language || null }));
    const placeholder = h("div");
    box.append(placeholder);
    input.value = "";
    codeEl.value = "";
    autosize(input);
    autosize(codeEl);
    await runStream(`/api/conversations/${state.conversation.id}/messages`, body, placeholder);
  } catch (err) { fail(err); }
}

async function regenerate(messageId, node) {
  if (state.streaming) return;
  const placeholder = h("div");
  node.replaceWith(placeholder);
  await runStream(`/api/messages/${messageId}/regenerate`, { filters: currentFilters() }, placeholder);
}

// ================================================================ source viewer
function sourceUrl(versionId, page, fileType) {
  const base = `/api/versions/${versionId}/file`;
  return fileType === "pdf" && page ? `${base}#page=${page}` : base;
}

function elementNode(e, versionId, highlightKey) {
  let node;
  if (e.kind === "heading") node = h("h4", { text: e.text });
  else if (e.kind === "code") node = codeBlock(e.text, e.language || "");
  else if (e.kind === "table") node = h("pre", { class: "table-text", text: e.text });
  else if (e.kind === "figure") {
    const name = (e.image_path || "").split("/").pop();
    node = h("figure", {},
      name ? h("img", { src: `/api/versions/${versionId}/images/${encodeURIComponent(name)}`, alt: e.caption || e.label || "Figure", loading: "lazy" }) : null,
      h("figcaption", { text: [e.label, e.caption].filter(Boolean).join(" — ") || e.text.slice(0, 300) }));
  } else node = h("p", { text: e.text });
  const wrap = h("div", { class: `el ${e.element_key === highlightKey ? "hit" : ""}`, "data-key": e.element_key }, node);
  return wrap;
}

function setViewer(open) {
  $("viewer").hidden = !open;
  document.body.classList.toggle("viewer-open", open);
}

async function openSource(c) {
  setViewer(true);
  $("viewer-title").textContent = c.document_title || "Source";
  const where = [c.chapter && c.chapter !== c.section ? c.chapter : null, c.section,
    c.locator || (c.page ? `p. ${c.page}` : null), c.edition || c.version_label].filter(Boolean);
  $("viewer-meta").textContent = where.join(" · ");
  const actions = $("viewer-actions");
  const body = $("viewer-body");
  actions.replaceChildren();
  body.replaceChildren();
  if (c.passage) {
    body.append(h("h3", { text: "Cited passage" }),
      c.kind === "code" ? codeBlock(c.passage, c.language || "") : h("blockquote", { class: "passage", text: c.passage }));
  }
  if (!c.version_id) {
    body.append(h("p", { class: "muted", text: "This document is no longer in the library. The passage above was saved with the answer." }));
    return;
  }
  let data;
  try {
    const params = c.element_key ? { around: c.element_key, limit: 40 } : c.page ? { page: c.page } : { limit: 60 };
    data = await api(`/api/versions/${c.version_id}/elements${query(params)}`);
  } catch (err) {
    if (err.status === 404 && c.page) data = await api(`/api/versions/${c.version_id}/elements${query({ page: c.page })}`).catch(() => null);
    if (!data) { body.append(h("p", { class: "muted", text: `The surrounding text is not available (${err.message}).` })); }
  }
  const fileType = data?.version?.file_type || c.file_type;
  actions.append(h("a", {
    class: "button", href: sourceUrl(c.version_id, c.page, fileType), target: "_blank", rel: "noopener",
    text: fileType === "pdf" ? (c.page ? `Open PDF at page ${c.page}` : "Open PDF") : "Download original",
  }));
  if (c.document_id) {
    actions.append(h("button", { type: "button", class: "ghost", text: "Bookmark", onclick: async () => {
      try {
        await api("/api/bookmarks", { method: "POST", body: { document_id: c.document_id, version_id: c.version_id, page: c.page || null, element_key: c.element_key || null, title: `${c.document_title}${c.locator ? `, ${c.locator}` : ""}`.slice(0, 200) } });
        toast("Bookmarked.");
      } catch (err) { fail(err); }
    } }));
    actions.append(h("button", { type: "button", class: "ghost", text: "Add note", onclick: () => noteEditor(body, { document_id: c.document_id, version_id: c.version_id, page: c.page || null, element_key: c.element_key || null, title: `${c.document_title}${c.locator ? ` — ${c.locator}` : ""}`.slice(0, 200) }) }));
  }
  if (!data) return;
  if (data.sections?.length) {
    const toc = h("details", { class: "toc" }, h("summary", { text: `Contents (${data.sections.length})` }),
      h("ul", {}, data.sections.slice(0, 400).map((s) => h("li", { class: `lvl${Math.min(s.level, 4)}` },
        s.page_start ? h("button", { type: "button", class: "link", text: `${s.title} · p. ${s.page_start}`, onclick: () => openSource({ ...c, element_key: null, page: s.page_start, passage: null, locator: `p. ${s.page_start}`, section: s.title }) })
          : h("span", { text: s.title })))));
    body.append(toc);
  }
  body.append(h("h3", { text: "In the document" }));
  let page = null;
  const flow = h("div", { class: "flow" });
  for (const e of data.elements) {
    if (e.page && e.page !== page) {
      page = e.page;
      flow.append(h("div", { class: "page-mark muted small", text: `page ${e.page}${e.page_label && e.page_label !== String(e.page) ? ` (printed ${e.page_label})` : ""}` }));
    }
    flow.append(elementNode(e, c.version_id, c.element_key));
  }
  body.append(flow);
  const hit = flow.querySelector(".el.hit");
  if (hit) hit.scrollIntoView({ block: "center" });
}

$("viewer-close").addEventListener("click", () => setViewer(false));
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("viewer").hidden) setViewer(false); });

// ================================================================ library
async function loadLibrary() {
  clearTimeout(state.libraryTimer);
  try {
    const [{ documents, extractor_version }, { tags }] = await Promise.all([
      api(`/api/documents${query({ q: $("doc-search").value.trim(), tag: $("doc-tag").value, status: $("doc-status").value })}`),
      api("/api/tags"),
    ]);
    state.documents = documents;
    state.tags = tags;
    state.extractorVersion = extractor_version;
    const tagSel = $("doc-tag");
    const chosen = tagSel.value;
    tagSel.replaceChildren(h("option", { value: "", text: "All tags" }),
      ...tags.map((t) => h("option", { value: t.id, text: `${t.name} (${t.kind})` })));
    tagSel.value = chosen;
    renderDocuments();
    if (documents.some((d) => d.status === "queued" || d.status === "processing")) {
      state.libraryTimer = setTimeout(() => state.view === "library" && loadLibrary(), 2000);
    }
  } catch (err) { fail(err); }
}

function renderDocuments() {
  const list = $("documents");
  const docs = state.documents;
  const ready = docs.filter((d) => d.status === "ready").length;
  $("doc-summary").textContent = docs.length ? `${docs.length} document${docs.length === 1 ? "" : "s"}, ${ready} ready.` : "";
  list.replaceChildren(...docs.map(documentNode));
  if (!docs.length) list.append(h("li", { class: "muted empty", text: "No documents match. Add PDF or DOCX files above." }));
}

function documentNode(d) {
  const stats = d.stats || {};
  const edition = d.edition ? (/(ed\.?|edition|version|v\d)/i.test(d.edition) ? d.edition : `${d.edition} edition`) : null;
  const meta = [d.authors, edition, d.publisher, d.published_year,
    d.file_type?.toUpperCase(), fmtBytes(d.size_bytes), d.page_count && `${d.page_count} pages`,
    stats.chunks && `${stats.chunks} chunks`,
    stats.kinds?.code ? `${stats.kinds.code} code blocks` : null, d.version_count > 1 ? `${d.version_count} versions` : null].filter(Boolean).join(" · ");
  const item = h("li", { class: `doc ${d.status}` });
  const statusEl = h("span", { class: `badge ${d.status === "ready" ? "ok" : d.status === "failed" ? "bad" : "warn"}`, text: d.status });
  item.append(h("div", { class: "doc-head" }, h("strong", { text: d.title }), statusEl));
  if (meta) item.append(h("p", { class: "muted small", text: meta }));
  if (d.tags?.length) item.append(h("p", { class: "chips" }, d.tags.map((t) => h("span", { class: `chip ${t.kind}`, text: t.name, title: t.kind }))));
  if (d.status === "processing" || d.status === "queued") {
    const bar = h("span", { class: "bar-fill" });
    bar.style.width = `${Math.round((d.progress || 0) * 100)}%`;
    item.append(h("div", { class: "progress" }, h("span", { class: "bar" }, bar), h("span", { class: "muted small", text: d.status === "queued" ? "Waiting…" : `${d.stage}…` })));
  }
  if (d.status === "failed") item.append(h("p", { class: "error-text", text: d.error || "Processing failed." }));
  if (d.status === "ready" && d.extractor_version && d.extractor_version !== state.extractorVersion) {
    item.append(h("p", { class: "muted small", text: d.extractor_version === "legacy"
      ? "Imported from the earlier index. Reprocess to add code blocks and chapter metadata."
      : "Processed by an older extractor. Reprocess to use the current one." }));
  }
  const actions = h("div", { class: "actions" });
  if (d.status === "ready") {
    actions.append(h("a", { class: "button ghost", href: `/api/versions/${d.latest_version_id}/file`, target: "_blank", rel: "noopener", text: d.file_type === "pdf" ? "Open PDF" : "Download" }));
    actions.append(h("button", { type: "button", class: "ghost", text: "Browse", onclick: () => openSource({ version_id: d.latest_version_id, document_id: d.id, document_title: d.title, edition: d.edition, file_type: d.file_type }) }));
  }
  actions.append(h("button", { type: "button", class: "ghost", text: "Edit details", onclick: () => editDocument(item, d) }));
  if (d.status === "ready" || d.status === "failed") {
    actions.append(h("button", { type: "button", class: "ghost", text: "Reprocess", onclick: async () => {
      try { await api(`/api/versions/${d.latest_version_id}/reprocess`, { method: "POST" }); loadLibrary(); } catch (err) { fail(err); }
    } }));
  }
  actions.append(h("button", { type: "button", class: "ghost danger", text: "Delete", onclick: async () => {
    const ok = await askConfirm(`Delete “${d.title}” from the library? The stored file, its passages and embeddings are removed. Saved answers keep their quoted passages.`);
    if (!ok) return;
    try { await api(`/api/documents/${d.id}`, { method: "DELETE" }); toast("Document deleted."); loadLibrary(); } catch (err) { fail(err); }
  } }));
  item.append(actions);
  return item;
}

function editDocument(item, d) {
  if (item.querySelector(".doc-edit")) return;
  const field = (name, label, value, type = "text") => h("label", {}, label, h("input", { name, type, value: value ?? "" }));
  const tags = (d.tags || []).map((t) => ({ kind: t.kind, name: t.name }));
  const chips = h("p", { class: "chips" });
  const drawChips = () => chips.replaceChildren(...tags.map((t, i) => h("span", { class: `chip ${t.kind}` }, `${t.name} `,
    h("button", { type: "button", class: "chip-x", "aria-label": `Remove ${t.name}`, text: "×", onclick: () => { tags.splice(i, 1); drawChips(); } }))));
  drawChips();
  const kind = h("select", {}, ["topic", "language", "technology", "category", "tag"].map((k) => h("option", { value: k, text: k })));
  const name = h("input", { placeholder: "e.g. Python, Microservices, Design patterns", maxlength: "80", list: "tag-names" });
  const datalist = h("datalist", { id: "tag-names" }, state.tags.map((t) => h("option", { value: t.name })));
  const addTag = () => { const n = name.value.trim(); if (n && !tags.some((t) => t.kind === kind.value && t.name.toLowerCase() === n.toLowerCase())) { tags.push({ kind: kind.value, name: n }); drawChips(); } name.value = ""; };
  name.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); addTag(); } });
  const form = h("form", { class: "doc-edit" },
    field("title", "Title", d.title), field("authors", "Authors", d.authors), field("edition", "Edition / version", d.edition),
    field("publisher", "Publisher", d.publisher), field("published_year", "Year", d.published_year, "number"),
    h("label", {}, "Description", h("textarea", { name: "description", rows: "2", maxlength: "4000" }, d.description || "")),
    h("div", { class: "tag-edit" }, h("span", { class: "small", text: "Topics, languages, technologies and categories" }), chips,
      h("div", { class: "row" }, kind, name, datalist, h("button", { type: "button", class: "ghost", text: "Add tag", onclick: addTag }))),
    h("div", { class: "row" }, h("button", { type: "submit", text: "Save" }), h("button", { type: "button", class: "ghost", text: "Cancel", onclick: () => form.remove() })));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(form);
    const body = { tags };
    for (const k of ["title", "authors", "edition", "publisher", "description"]) {
      const v = (f.get(k) || "").trim();
      if (k === "title" && !v) continue;
      body[k] = v;
    }
    const year = (f.get("published_year") || "").trim();
    if (year) body.published_year = Number(year);
    try { await api(`/api/documents/${d.id}`, { method: "PATCH", body }); toast("Saved."); loadLibrary(); } catch (err) { fail(err); }
  });
  item.append(form);
}

async function uploadFiles(files) {
  const list = $("upload-results");
  if (!files.length) return;
  const form = new FormData();
  for (const f of files) form.append("files", f, f.name);
  list.replaceChildren(h("li", { class: "muted", text: `Uploading ${files.length} file${files.length === 1 ? "" : "s"}…` }));
  try {
    const { results } = await api("/api/documents", { method: "POST", form });
    list.replaceChildren(...results.map((r) => h("li", { class: r.status }, h("strong", { text: r.filename }), ` — ${r.message}`)));
    loadLibrary();
  } catch (err) {
    list.replaceChildren(h("li", { class: "rejected", text: err.message }));
  }
}

async function searchPassages(e) {
  e.preventDefault();
  const q = $("passage-q").value.trim();
  const list = $("passages");
  if (!q) return;
  list.replaceChildren(h("li", { class: "muted", text: "Searching…" }));
  try {
    const { results, warnings } = await api(`/api/search${query({ q, limit: 15 })}`);
    list.replaceChildren(...results.map((r) => {
      const where = [r.page ? `p. ${r.page}` : null, (r.outline.length ? r.outline : r.section_path).slice(-1)[0], r.kind].filter(Boolean).join(" · ");
      const c = { version_id: r.version_id, document_id: r.document_id, element_key: r.element_key, page: r.page, document_title: r.document_title, passage: r.content, kind: r.kind, language: r.language, locator: r.page ? `p. ${r.page}` : where, file_type: r.file_type };
      return h("li", { class: "passage-hit" },
        h("button", { type: "button", class: "link source-title", text: r.document_title, onclick: () => openSource(c) }),
        h("span", { class: "muted small", text: ` ${where}` }),
        r.kind === "code" ? codeBlock(r.content, r.language || "") : h("p", { class: "passage", text: r.content.slice(0, 600) }));
    }));
    if (!results.length) list.append(h("li", { class: "muted", text: warnings[0] || "No matching passages." }));
  } catch (err) { fail(err); list.replaceChildren(); }
}

// ================================================================ learning
async function loadLearning() {
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === state.learnTab));
  $("note-form").hidden = state.learnTab !== "notes";
  const q = $("learn-search").value.trim();
  const list = $("learn-list");
  try {
    if (state.learnTab === "saved") {
      const { saved } = await api(`/api/saved${query({ q })}`);
      list.replaceChildren(...saved.map(savedNode));
      if (!saved.length) list.append(h("li", { class: "muted empty", text: "No saved answers yet. Use “Save answer” under an answer." }));
    } else if (state.learnTab === "bookmarks") {
      const { bookmarks } = await api("/api/bookmarks");
      const shown = bookmarks.filter((b) => !q || `${b.title} ${b.document_title} ${b.note || ""}`.toLowerCase().includes(q.toLowerCase()));
      list.replaceChildren(...shown.map(bookmarkNode));
      if (!shown.length) list.append(h("li", { class: "muted empty", text: "No bookmarks yet. Open a source and choose “Bookmark”." }));
    } else {
      const { notes } = await api(`/api/notes${query({ q })}`);
      list.replaceChildren(...notes.map(noteNode));
      if (!notes.length) list.append(h("li", { class: "muted empty", text: "No notes yet." }));
    }
  } catch (err) { fail(err); }
}

function savedNode(s) {
  const note = h("textarea", { rows: "2", maxlength: "10000", placeholder: "Your note on this answer" }, s.note || "");
  return h("li", { class: "card" },
    h("div", { class: "doc-head" }, h("strong", { text: s.title }), h("span", { class: "muted small", text: fmtDate(s.created_at) })),
    s.question && s.question !== s.title ? h("p", { class: "muted", text: s.question }) : null,
    h("details", {}, h("summary", { text: "Answer" }),
      renderMarkdown(s.answer, { citation: (mk) => citationButton(mk, (x) => s.citations.find((c) => c.marker === x)) })),
    s.citations.length ? h("ol", { class: "sources" }, s.citations.map(sourceCard)) : null,
    note,
    h("div", { class: "actions" },
      h("button", { type: "button", class: "ghost", text: "Save note", onclick: async () => {
        try { await api(`/api/saved/${s.id}`, { method: "PATCH", body: { note: note.value } }); toast("Saved."); } catch (err) { fail(err); }
      } }),
      s.conversation_id ? h("a", { class: "button ghost", href: `#/chat/${s.conversation_id}`, text: "Open conversation" }) : null,
      h("button", { type: "button", class: "ghost danger", text: "Remove", onclick: async () => {
        try { await api(`/api/saved/${s.id}`, { method: "DELETE" }); loadLearning(); } catch (err) { fail(err); }
      } })));
}

function bookmarkNode(b) {
  const c = { version_id: b.version_id, document_id: b.document_id, element_key: b.element_key, page: b.page, document_title: b.document_title, file_type: b.file_type, locator: b.page ? `p. ${b.page}` : null };
  return h("li", { class: "card" },
    h("div", { class: "doc-head" }, h("strong", { text: b.title }), h("span", { class: "muted small", text: fmtDate(b.created_at) })),
    h("p", { class: "muted small", text: [b.document_title, b.page && `page ${b.page}`].filter(Boolean).join(" · ") }),
    b.note ? h("p", { text: b.note }) : null,
    h("div", { class: "actions" },
      h("button", { type: "button", class: "ghost", text: "Open", onclick: () => openSource(c) }),
      h("button", { type: "button", class: "ghost danger", text: "Remove", onclick: async () => {
        try { await api(`/api/bookmarks/${b.id}`, { method: "DELETE" }); loadLearning(); } catch (err) { fail(err); }
      } })));
}

function noteNode(n) {
  const item = h("li", { class: "card" });
  const view = () => {
    item.replaceChildren(
      h("div", { class: "doc-head" }, h("strong", { text: n.title }), h("span", { class: "muted small", text: fmtDate(n.updated_at) })),
      n.body ? renderMarkdown(n.body) : null,
      n.document_title ? h("button", { type: "button", class: "link small", text: `${n.document_title}${n.page ? `, p. ${n.page}` : ""}`,
        onclick: () => openSource({ version_id: n.version_id, document_id: n.document_id, element_key: n.element_key, page: n.page, document_title: n.document_title, file_type: n.file_type }) }) : null,
      n.conversation_id ? h("a", { class: "small", href: `#/chat/${n.conversation_id}`, text: " Open conversation" }) : null,
      h("div", { class: "actions" },
        h("button", { type: "button", class: "ghost", text: "Edit", onclick: edit }),
        h("button", { type: "button", class: "ghost danger", text: "Delete", onclick: async () => {
          if (!(await askConfirm("Delete this note?"))) return;
          try { await api(`/api/notes/${n.id}`, { method: "DELETE" }); loadLearning(); } catch (err) { fail(err); }
        } })));
  };
  const edit = () => {
    const title = h("input", { value: n.title, maxlength: "200" });
    const body = h("textarea", { rows: "6", maxlength: "50000" }, n.body || "");
    const form = h("form", { class: "note-form" }, title, body, h("div", { class: "row" }, h("button", { type: "submit", text: "Save" }), h("button", { type: "button", class: "ghost", text: "Cancel", onclick: view })));
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      try { await api(`/api/notes/${n.id}`, { method: "PATCH", body: { title: title.value.trim() || null, body: body.value } }); n.title = title.value.trim() || n.title; n.body = body.value; view(); }
      catch (err) { fail(err); }
    });
    item.replaceChildren(form);
  };
  view();
  return item;
}

// ================================================================ settings
function money(value) {
  return value == null ? "—" : `$${Number(value).toFixed(4)}`;
}

function renderUsageBoard(usage) {
  const board = $("usage-board");
  if (!board) return;
  if (!usage) { board.replaceChildren(); return; }
  const limit = Number(usage.month_limit_usd) || 0;
  const pct = limit ? Math.min(100, (Number(usage.month_cost_usd) / limit) * 100) : 0;
  const bar = h("span", { class: "bar-fill" });
  bar.style.width = `${pct}%`;
  const rows = (usage.models || []).map((m) => h("tr", {},
    h("td", { text: m.model }), h("td", { text: m.operation }), h("td", { text: String(m.calls) }),
    h("td", { text: `${m.input_tokens} / ${m.output_tokens}` }),
    h("td", { text: money(m.cost_usd) }),
    h("td", { text: m.avg_duration_ms == null ? "—" : `${Math.round(m.avg_duration_ms)} ms` })));
  board.replaceChildren(
    h("div", { class: "spend" },
      h("strong", { text: money(usage.month_cost_usd) }),
      h("span", { class: "muted small", text: limit ? `of $${limit.toFixed(2)} this month` : "no monthly limit" })),
    h("div", { class: "progress", title: "Share of the configured monthly limit" }, h("span", { class: "bar" }, bar)),
    h("p", { class: "muted small", text: `${usage.month_input_tokens || 0} input tokens · ${usage.month_output_tokens || 0} output tokens · ${usage.month_reasoning_tokens || 0} reasoning · average ${usage.avg_duration_ms == null ? "—" : `${Math.round(usage.avg_duration_ms)} ms`}` }),
    rows.length ? h("table", {},
      h("thead", {}, h("tr", {}, ["Model", "Operation", "Calls", "Tokens in / out", "Cost", "Latency"].map((name) => h("th", { text: name })))),
      h("tbody", {}, rows)) : null);
}

async function showUsage(conversationId) {
  try {
    const u = await api(`/api/usage${conversationId ? `?conversation_id=${conversationId}` : ""}`);
    const line = `This conversation ${money(u.conversation_cost_usd)} · this month ${money(u.month_cost_usd)}${u.month_limit_usd ? ` of $${Number(u.month_limit_usd).toFixed(2)}` : ""} (estimate, not the OpenAI balance)`;
    if (!state.streaming && state.conversation && state.conversation.id === conversationId) $("chat-status").textContent = line;
    renderUsageBoard(u);
    return u;
  } catch (err) {
    return null;
  }
}

async function loadSettings() {
  const [hl, settings, models, usage] = await Promise.all([
    refreshHealth(), api("/api/settings").catch(fail), api("/api/models").catch(() => ({ models: [], current: null })),
    api("/api/usage").catch(() => null),
  ]);
  const dl = (id, rows) => $(id).replaceChildren(...rows.filter(Boolean).flatMap(([k, v]) => [h("dt", { text: k }), h("dd", { text: v ?? "—" })]));
  if (hl) {
    dl("llm-status", [["Provider", hl.llm.provider || "openai"],
      ["API key", hl.llm.key_set === false ? "not set" : "set (not shown)"],
      ["Query model", hl.llm.query_model || "—"], ["Answer model", hl.llm.model],
      ["Status", hl.llm.reachable ? "configured" : (hl.llm.error || "not configured")],
      ["Response storage", hl.llm.storage || "disabled"]]);
    const d = hl.database;
    dl("db-status", [["Status", d.ok ? "ok" : `error: ${d.error}`], ["Server", d.url], ["Size", d.size_mb != null ? `${d.size_mb} MB` : null],
      ["Schema version", d.schema_version != null ? `${d.schema_version} of ${d.latest_schema}` : null],
      ["Documents", d.documents], ["Passages / embeddings", d.chunks != null ? `${d.chunks} / ${d.embeddings}` : null],
      ["Conversations", d.conversations], ["Failed documents", d.failed]]);
    dl("emb-status", [["Embedding model", hl.embedder.name], ["Dimensions", hl.embedder.dim], ["Loaded", hl.embedder.error ? `failed: ${hl.embedder.error}` : hl.embedder.loaded ? "yes" : "loading"],
      ["Search index", hl.index.loaded ? `${hl.index.units} passages from ${hl.index.documents} documents` : "not loaded yet"],
      ["Processing", hl.processing.current_version_id ? `version ${hl.processing.current_version_id}, ${hl.processing.queue} waiting` : `idle, ${hl.processing.queue} waiting`],
      ["Extractor", hl.extractor_version]]);
  }
  if (usage) {
    dl("usage-status", [["Successful calls", usage.month_calls], ["Note", usage.disclaimer]]);
    renderUsageBoard(usage);
  }
  if (!settings) return;
  const form = $("settings-form");
  const r = settings.runtime;
  const queryName = (models && models.query_model) || r.query_model;
  $("model-caps").textContent = `Code analysis and follow-up rewriting use ${queryName}. Answers use ${r.llm_model}. Figure images are not sent.`;
  for (const [k, v] of Object.entries(r)) {
    const input = form.elements[k];
    if (!input || k === "llm_model") continue;
    if (input.type === "checkbox") input.checked = !!v; else input.value = v;
    const lim = settings.limits[k];
    if (lim) { input.min = lim[0]; input.max = lim[1]; }
  }
}

async function saveSettings(e) {
  e.preventDefault();
  const form = e.target;
  const body = {};
  for (const input of form.elements) {
    if (!input.name) continue;
    if (input.type === "checkbox") body[input.name] = input.checked;
    else if (input.type === "number") body[input.name] = Number(input.value);
    else body[input.name] = input.value;
  }
  try {
    await api("/api/settings", { method: "PUT", body });
    $("settings-msg").textContent = "Saved. New questions use these settings.";
    refreshHealth();
  } catch (err) { $("settings-msg").textContent = err.message; }
}

// ================================================================ wiring
$("composer").addEventListener("submit", send);
function submitOnEnter(e) {
  const command = (e.metaKey || e.ctrlKey) && e.key === "Enter";
  const plain = e.key === "Enter" && !e.shiftKey && !e.isComposing && e.target.id !== "code";
  if (command || plain) { e.preventDefault(); $("composer").requestSubmit(); }
}
$("question").addEventListener("keydown", submitOnEnter);
$("code").addEventListener("keydown", submitOnEnter);
$("question").addEventListener("input", () => autosize($("question")));
$("code").addEventListener("input", () => autosize($("code")));
$("new-chat").addEventListener("click", newConversation);
let searchTimer;
$("chat-search").addEventListener("input", () => { clearTimeout(searchTimer); searchTimer = setTimeout(loadConversations, 250); });
$("rename-chat").addEventListener("click", () => {
  const title = $("chat-title");
  if (title.querySelector("input")) return;
  let closed = false;
  const input = h("input", { value: state.conversation.title, maxlength: "120", "aria-label": "Conversation title" });
  const finish = async (save) => {
    if (closed) return;
    closed = true;
    const next = input.value.trim();
    if (!save || !next || next === state.conversation.title) { renderConversation(); return; }
    try {
      state.conversation = { ...state.conversation, ...(await api(`/api/conversations/${state.conversation.id}`, { method: "PATCH", body: { title: next } })) };
      renderConversation();
      loadConversations();
    } catch (err) { fail(err); renderConversation(); }
  };
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); finish(true); }
    if (e.key === "Escape") { e.preventDefault(); finish(false); }
  });
  input.addEventListener("blur", () => finish(true));
  title.replaceChildren(input);
  input.focus();
  input.select();
});
$("delete-chat").addEventListener("click", async () => {
  if (!(await askConfirm(`Delete “${state.conversation.title}” and all its messages? Saved answers are kept.`))) return;
  try { await api(`/api/conversations/${state.conversation.id}`, { method: "DELETE" }); newConversation(); } catch (err) { fail(err); }
});
$("theme-toggle").addEventListener("click", () => applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark"));
$("sidebar-toggle").addEventListener("click", () => setSidebar(document.body.classList.contains("nav-collapsed")));
$("nav-backdrop").addEventListener("click", () => setSidebar(false));
$("scope-filter").addEventListener("input", rebuildScope);
$("jump-latest").addEventListener("click", () => {
  const box = $("messages");
  box.scrollTop = box.scrollHeight;
  $("jump-latest").hidden = true;
});
document.addEventListener("keydown", (e) => {
  if (e.key === "/" && !e.metaKey && !e.ctrlKey && document.activeElement && !/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) {
    if (state.view === "chat") { e.preventDefault(); $("chat-search").focus(); }
  }
});

$("pick-files").addEventListener("click", () => $("file-input").click());
$("file-input").addEventListener("change", (e) => { uploadFiles([...e.target.files]); e.target.value = ""; });
const drop = $("dropzone");
["dragenter", "dragover"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", (e) => uploadFiles([...e.dataTransfer.files]));
let docTimer;
$("doc-search").addEventListener("input", () => { clearTimeout(docTimer); docTimer = setTimeout(loadLibrary, 250); });
$("doc-tag").addEventListener("change", loadLibrary);
$("doc-status").addEventListener("change", loadLibrary);
$("passage-form").addEventListener("submit", searchPassages);

document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => { state.learnTab = t.dataset.tab; loadLearning(); }));
let learnTimer;
$("learn-search").addEventListener("input", () => { clearTimeout(learnTimer); learnTimer = setTimeout(loadLearning, 250); });
$("note-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/notes", { method: "POST", body: { title: $("note-title").value.trim(), body: $("note-body").value } });
    $("note-title").value = ""; $("note-body").value = "";
    loadLearning();
  } catch (err) { fail(err); }
});
$("settings-form").addEventListener("submit", saveSettings);

initTheme();
initSidebar();
refreshHealth();
setInterval(refreshHealth, 20000);
route();
