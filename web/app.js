"use strict";

const $ = (selector) => document.querySelector(selector);
const state = {
  token: "", settings: {}, status: {}, chats: [], chat: null, attachments: [],
  busy: false, uploading: false, stopping: false, creating: null, drafts: new Map(), mode: "chat",
  editing: null, submitting: false,
};
const promptInput = $("#prompt");
let toastTimer;
let promptHistory = null;
let followLatest = true;
let lastScrollTop = 0;

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
}

function iconButton(name, label, action) {
  const button = element("button", "icon-button");
  button.type = "button";
  button.title = label;
  button.setAttribute("aria-label", label);
  button.append(icon(name));
  button.addEventListener("click", () => safely(action));
  return button;
}

function toast(message) {
  clearTimeout(toastTimer);
  if ($("#settings-dialog").open) $("#settings-feedback").textContent = message;
  if ($("#project-dialog").open) $("#project-feedback").textContent = message;
  if ($("#file-preview").open) $("#file-preview-info").textContent = message;
  $("#toast").textContent = message;
  $("#toast").hidden = false;
  toastTimer = setTimeout(() => { $("#toast").hidden = true; }, 6500);
}

async function safely(action) {
  try { await action(); } catch (error) { toast(error.message || "Something went wrong."); }
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options, cache: "no-store",
    headers: { "Content-Type": "application/json", "X-Local-Token": state.token, ...options.headers },
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  if (!response.ok) {
    const problem = await response.json().catch(() => ({}));
    const error = new Error(problem.error || `Local server returned ${response.status}.`);
    error.status = response.status;
    throw error;
  }
  return response;
}

async function json(path, options) { return (await api(path, options)).json(); }

function updateControls() {
  $("#send").disabled = state.stopping || state.uploading || state.submitting
    || (!promptInput.value.trim() && !state.attachments.length);
  $("#send").setAttribute("aria-label", "Send message");
  $("#send").title = state.busy ? "Send after the current response" : "Send message";
  $("#stop").hidden = !state.busy;
  $("#stop").disabled = state.stopping;
  $("#composer-hint").textContent = state.uploading ? "Reading files..." : state.stopping ? "Stopping..." : state.busy ? "Generating response" : "";
  $("#attach").disabled = state.busy || state.uploading;
  $("#new-chat").disabled = state.busy || state.uploading;
  $("#rail-new-chat").disabled = $("#new-chat").disabled;
  promptInput.disabled = false;
  promptInput.placeholder = features.placeholder || "Message...";
  document.querySelectorAll("[data-requires-idle]").forEach((node) => {
    node.disabled = state.busy || state.uploading || features.recording || features.transcribing || features.voiceStarting;
  });
  document.querySelectorAll(".chat-open, .delete-chat").forEach((node) => {
    node.disabled = state.busy || state.uploading;
  });
  features.controls();
  if (typeof projects !== "undefined") projects.controls();
}

function resizePrompt() {
  promptInput.style.height = "auto";
  promptInput.style.height = `${Math.min(promptInput.scrollHeight, 190)}px`;
  updateControls();
}

function saveDraft() {
  const chatId = state.chat?.id || "new";
  const browsing = promptHistory?.chatId === chatId && promptInput.value === promptHistory.current;
  if (promptHistory && !browsing) promptHistory = null;
  state.drafts.set(chatId, { text: browsing ? promptHistory.draft : promptInput.value,
    attachments: [...state.attachments] });
}

function restoreDraft() {
  promptHistory = null;
  const draft = state.drafts.get(state.chat?.id || "new") || { text: "", attachments: [] };
  promptInput.value = draft.text;
  state.attachments = [...draft.attachments];
  renderAttachments();
  resizePrompt();
}

function navigatePromptHistory(event) {
  if (!["ArrowUp", "ArrowDown"].includes(event.key) || event.isComposing
      || event.shiftKey || event.altKey || event.ctrlKey || event.metaKey
      || !state.chat?.id || state.attachments.length) return;
  const start = promptInput.selectionStart, end = promptInput.selectionEnd;
  if (!Number.isInteger(start) || start !== end) return;
  if (promptHistory?.chatId !== state.chat.id || promptInput.value !== promptHistory.current) promptHistory = null;
  if (!promptHistory) {
    if (event.key !== "ArrowUp" || (promptInput.value.includes("\n")
        && start > promptInput.value.indexOf("\n"))) return;
    const entries = state.chat.messages.filter((message) => message.role === "user"
      && message.state === "complete" && typeof message.content === "string"
      && message.content.trim()).map((message) => message.content).reverse();
    if (!entries.length) return;
    saveDraft();
    promptHistory = { chatId: state.chat.id, entries, index: -1, draft: promptInput.value,
      current: promptInput.value, cursor: start };
  } else if (start !== promptHistory.cursor) {
    return;
  }
  const next = promptHistory.index + (event.key === "ArrowUp" ? 1 : -1);
  if (next >= promptHistory.entries.length) {
    event.preventDefault();
    return;
  }
  event.preventDefault();
  if (next < 0) {
    promptInput.value = promptHistory.draft;
    promptHistory = null;
  } else {
    promptHistory.index = next;
    promptInput.value = promptHistory.current = promptHistory.entries[next];
  }
  const cursor = event.key === "ArrowUp" ? 0 : promptInput.value.length;
  promptInput.setSelectionRange(cursor, cursor);
  if (promptHistory) promptHistory.cursor = cursor;
  resizePrompt();
}

async function refreshChats() {
  const query = $("#chat-search").value || "";
  const version = typeof projects !== "undefined" ? ++projects.searchVersion : 0;
  const chats = await json("/api/chats" + (query ? "?q=" + encodeURIComponent(query) : ""));
  if (typeof projects !== "undefined" && version !== projects.searchVersion) return;
  state.chats = chats;
  renderChatList();
}

function renderChatList() {
  const list = $("#chat-list");
  list.replaceChildren();
  for (const chat of state.chats) {
    const row = element("div", `chat-row${chat.id === state.chat?.id ? " active" : ""}`);
    const open = element("button", "chat-open");
    open.append(element("span", "chat-title", chat.title));
    if (chat.snippet) open.append(element("small", "chat-search-snippet", chat.snippet));
    open.title = chat.title;
    open.addEventListener("click", () => safely(() => openChat(chat.id)));
    const remove = iconButton("trash", `Delete ${chat.title}`, async () => {
      if (state.busy || state.uploading) return;
      if (!confirm(`Delete "${chat.title}" and its saved attachments? This cannot be undone.`)) return;
      await json(`/api/chats/${chat.id}`, { method: "DELETE" });
      state.drafts.delete(chat.id);
      if (state.chat?.id === chat.id) {
        state.chat = null;
        localStorage.removeItem("offline-ai-chat");
        restoreDraft();
        renderConversation();
      }
      await refreshChats();
    });
    remove.className = "delete-chat";
    row.append(open, remove);
    list.append(row);
  }
  updateControls();
}

async function openChat(id) {
  if (state.busy || state.uploading || features.recording || features.voiceStarting) return;
  saveDraft();
  state.chat = await json(`/api/chats/${id}`);
  localStorage.setItem("offline-ai-chat", id);
  restoreDraft();
  renderConversation();
  renderChatList();
  closeMobileSidebar();
  scrollToBottom();
  const match = state.chats.find((chat) => chat.id === id)?.match_id;
  if (match) {
    const node = [...$("#messages").children].find((item) => item.dataset.messageId === match);
    node?.scrollIntoView({ block: "center" });
  }
}

function newChat() {
  if (state.busy || state.uploading || features.recording || features.voiceStarting) return;
  saveDraft();
  state.chat = null;
  followLatest = true;
  lastScrollTop = 0;
  localStorage.removeItem("offline-ai-chat");
  restoreDraft();
  renderConversation();
  renderChatList();
  closeMobileSidebar();
  promptInput.focus();
}

async function ensureChat() {
  if (state.chat) return state.chat;
  if (!state.creating) {
    state.creating = (async () => {
      const chat = await json("/api/chats", { method: "POST", body: {} });
      state.chat = { ...chat, messages: [] };
      state.drafts.delete("new");
      localStorage.setItem("offline-ai-chat", chat.id);
      await refreshChats();
      return state.chat;
    })().finally(() => { state.creating = null; });
  }
  return state.creating;
}

async function copyText(text) {
  await navigator.clipboard.writeText(text);
  toast("Copied");
}

function canInteract() {
  return !state.busy && !state.uploading && !features.recording && !features.transcribing && !features.voiceStarting;
}

function saveMarkdown(text, name = "response") {
  const url = URL.createObjectURL(new Blob([text], { type: "text/markdown;charset=utf-8" }));
  const link = element("a");
  link.href = url;
  link.download = `${name}.md`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function quoteMessage(message, article) {
  if (features.recording || features.voiceStarting || features.transcribing) return;
  const selection = window.getSelection();
  const selected = selection && article.querySelector(".message-body").contains(selection.anchorNode)
    && article.querySelector(".message-body").contains(selection.focusNode) ? selection.toString().trim() : "";
  const quote = (selected || message.content).split("\n").map((line) => "> " + line).join("\n");
  const next = promptInput.value + (promptInput.value ? "\n\n" : "") + quote + "\n\n";
  if (next.length > 100000) { toast("Select a shorter passage to quote."); return; }
  promptInput.value = next;
  resizePrompt();
  saveDraft();
  promptInput.focus();
}

async function branchMessage(message, { before = false, content, respond = false } = {}) {
  if (!canInteract()) return;
  if (respond && state.status.state !== "ready") { openSettings("models"); toast("Load the model first."); return; }
  saveDraft();
  const sourceId = state.chat.id;
  state.busy = true;
  updateControls();
  let chat;
  try {
    chat = await json(`/api/chats/${sourceId}/branch`, { method: "POST", body: {
      message_id: message.id, mode: before ? "before" : "through",
      ...(content !== undefined ? { content } : {}),
    } });
    state.chat = chat;
    localStorage.setItem("offline-ai-chat", chat.id);
    $("#mode").value = "chat";
    features.modeChanged();
    restoreDraft();
    renderConversation();
    await refreshChats();
    closeMobileSidebar();
    scrollToBottom();
    if (content !== undefined) { $("#message-editor").close(); state.editing = null; }
  } finally {
    state.busy = false;
    updateControls();
  }
  if (respond) await sendMessage(false, chat.messages.at(-1).id);
  else toast("New branch. Files on disk are unchanged.");
}

function editMessage(message) {
  if (!canInteract()) return;
  state.editing = message;
  $("#message-edit-text").value = message.content;
  $("#message-edit-error").textContent = "";
  $("#message-editor").showModal();
  $("#message-edit-text").focus();
}

function messageActions(article, message, last) {
  const actions = element("div", "message-actions");
  actions.append(iconButton("copy", message.role === "user" ? "Copy message" : "Copy response", () => copyText(message.content)));
  const idleAction = (button) => {
    button.dataset.requiresIdle = "";
    button.disabled = !canInteract();
    return button;
  };
  if (message.role === "user") actions.append(idleAction(iconButton("edit", "Edit message", () => editMessage(message))));
  const job = message.job_kind !== "chat" && Boolean(message.job_id || message.job_kind || message.steps?.length);
  if (message.role === "assistant" && !job) {
    actions.append(idleAction(iconButton("retry", "Regenerate response", () => branchMessage(message, { before: true, respond: true }))));
  }
  const menu = element("details", "message-menu");
  const summary = element("summary", "icon-button");
  summary.setAttribute("aria-label", "More message actions");
  summary.title = "More";
  summary.append(icon("more"));
  const items = element("div", "message-menu-items");
  const add = (label, action, idle = false) => {
    const button = element("button", "", label); button.type = "button";
    if (idle) idleAction(button);
    button.addEventListener("click", () => { menu.open = false; safely(action); });
    items.append(button);
  };
  add("Quote", () => quoteMessage(message, article));
  add("Branch from here", () => branchMessage(message), true);
  add("Save as Markdown", () => saveMarkdown(message.content));
  if (last && message.role === "assistant" && !job) {
    add("Continue", async () => {
      if (!canInteract()) return;
      if (promptInput.value.trim() || state.attachments.length) { toast("Send or clear your draft first."); return; }
      $("#mode").value = "chat"; features.modeChanged();
      promptInput.value = "Continue your previous answer from where you stopped, without repeating it.";
      resizePrompt();
      await sendMessage();
    }, true);
  }
  if (last && message.job_kind === "agent" && message.job_id) {
    add("Continue task", async () => {
      if (!canInteract()) return;
      if (promptInput.value.trim() || state.attachments.length) { toast("Send or clear your draft first."); return; }
      $("#mode").value = "agent"; features.modeChanged();
      promptInput.value = "Continue the previous task. Inspect the current files and recorded results first; do not repeat completed actions.";
      resizePrompt();
      await sendMessage();
    }, true);
  }
  menu.append(summary, items);
  menu.addEventListener("toggle", () => {
    if (menu.open) document.querySelectorAll(".message-menu[open]").forEach((other) => { if (other !== menu) other.open = false; });
  });
  actions.append(menu);
  const metrics = message.metrics || {};
  actions.title = [metrics.completion_tokens ? `${metrics.completion_tokens} tokens` : "",
    metrics.tokens_per_second ? `${Math.round(metrics.tokens_per_second)} tok/s` : metrics.seconds ? `${metrics.seconds}s` : ""].filter(Boolean).join(" / ");
  return actions;
}

// Deliberately render a small Markdown subset with DOM nodes, never model-provided HTML.
function inlineMarkdown(parent, text) {
  const pattern = /(`[^`\n]+`|\*\*[^*\n]+\*\*|\*[^*\n]+\*|\[[^\]\n]+\]\(https?:\/\/[^\s)]+\))/g;
  let cursor = 0;
  for (const match of text.matchAll(pattern)) {
    parent.append(document.createTextNode(text.slice(cursor, match.index)));
    const token = match[0];
    let child;
    if (token.startsWith("`")) child = element("code", "", token.slice(1, -1));
    else if (token.startsWith("**")) child = element("strong", "", token.slice(2, -2));
    else if (token.startsWith("*")) child = element("em", "", token.slice(1, -1));
    else {
      const link = token.match(/^\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)$/);
      child = element("a", "", link[1]);
      child.href = link[2];
      child.target = "_blank";
      child.rel = "noopener noreferrer";
      child.title = "Opens an external website only when clicked";
    }
    parent.append(child);
    cursor = match.index + token.length;
  }
  parent.append(document.createTextNode(text.slice(cursor)));
}

function markdown(text, message = null) {
  const result = document.createDocumentFragment();
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  let index = 0, blockIndex = 0;
  while (index < lines.length) {
    const line = lines[index];
    if (line.startsWith("```")) {
      const language = line.slice(3).trim() || "code";
      const code = [];
      index++;
      while (index < lines.length && !lines[index].startsWith("```")) code.push(lines[index++]);
      const closed = index < lines.length;
      const currentBlock = blockIndex++;
      index++;
      const block = element("div", "code-block");
      const heading = element("div", "code-heading");
      const copy = element("button", "", "Copy code");
      copy.addEventListener("click", () => safely(() => copyText(code.join("\n"))));
      const actions = element("div", "code-actions");
      actions.append(copy);
      if (closed && message?.role === "assistant" && message.state === "complete"
          && ["python", "python3", "py", "bash", "sh", "shell"].includes(language.toLowerCase())
          && code.join("\n").trim()) {
        const chatId = state.chat?.id;
        const name = ["python", "python3", "py"].includes(language.toLowerCase()) ? "Python" : "Bash";
        const run = element("button", "run-code", "Run");
        run.type = "button";
        run.dataset.requiresIdle = "";
        run.disabled = !canInteract();
        run.setAttribute("aria-label", `Run ${name} code`);
        run.title = `Run ${name} in this project's folder. Not sandboxed.`;
        run.addEventListener("click", () => safely(async () => {
          if (!canInteract() || state.chat?.id !== chatId) return;
          if (!state.settings.agent_commands) {
            openSettings("agent");
            toast("Enable Allow commands to run code.");
            return;
          }
          await projects.startJob("run-code", { message_id: message.id, block_index: currentBlock }, chatId);
        }));
        actions.append(run);
      }
      heading.append(element("span", "", language), actions);
      const pre = element("pre");
      pre.append(element("code", "", code.join("\n")));
      block.append(heading, pre);
      result.append(block);
      continue;
    }
    if (!line.trim()) { index++; continue; }
    const headingMatch = line.match(/^(#{1,6})\s+(.*)/);
    if (headingMatch) {
      const node = element(`h${Math.min(headingMatch[1].length + 1, 4)}`);
      inlineMarkdown(node, headingMatch[2]);
      result.append(node);
      index++;
      continue;
    }
    if (/^\s*([-*]|\d+\.)\s/.test(line)) {
      const ordered = /^\s*\d+\./.test(line);
      const list = element(ordered ? "ol" : "ul");
      const regex = ordered ? /^\s*\d+\.\s+(.*)/ : /^\s*[-*]\s+(.*)/;
      while (index < lines.length && regex.test(lines[index])) {
        const item = element("li");
        inlineMarkdown(item, lines[index++].match(regex)[1]);
        list.append(item);
      }
      result.append(list);
      continue;
    }
    if (line.startsWith("> ")) {
      const quote = element("blockquote");
      inlineMarkdown(quote, line.slice(2));
      result.append(quote);
      index++;
      continue;
    }
    const paragraph = [];
    do { paragraph.push(lines[index++]); }
    while (index < lines.length && lines[index].trim() && !/^(```|#{1,6}\s|>\s|\s*[-*]\s|\s*\d+\.\s)/.test(lines[index]));
    const node = element("p");
    inlineMarkdown(node, paragraph.join("\n"));
    result.append(node);
  }
  return result;
}

function attachmentCard(attachment, removable = false) {
  const card = element("div", "attachment");
  card.title = attachment.name;
  if (attachment.kind === "image") {
    const image = element("img");
    image.src = attachment.content;
    image.alt = attachment.name;
    card.append(image);
  } else card.append(icon("file"));
  const text = element("div", "attachment-text");
  text.append(element("strong", "", attachment.name), element("small", "",
    `${attachment.kind === "image" ? "IMAGE" : attachment.kind === "pdf" ? `PDF / pages ${attachment.selected_pages.join("-")}${attachment.needs_vision ? " / Vision" : ""}` : attachment.encoding.toUpperCase()} / ${Math.max(1, Math.round(attachment.size / 1024))} KB`));
  card.append(text);
  if (removable) card.append(iconButton("close", `Remove ${attachment.name}`, async () => {
    if (state.busy || state.uploading) return;
    await json(`/api/chats/${state.chat.id}/uploads/${attachment.id}`, { method: "DELETE" });
    state.attachments = state.attachments.filter((item) => item.id !== attachment.id);
    renderAttachments();
    updateControls();
  }));
  return card;
}

function renderAttachments() {
  $("#attachments").replaceChildren(...state.attachments.map((item) => attachmentCard(item, true)));
  $("#attachments").hidden = !state.attachments.length;
}

function messageView(message, last = false) {
  const article = element("article", `message ${message.role}`);
  article.dataset.messageId = message.id;
  article.dataset.last = String(last);
  article.setAttribute("aria-label", message.role === "user" ? "You" : "Assistant");
  const reasoning = element("details", "reasoning");
  reasoning.append(element("summary", "", "Reasoning"), element("p", "reasoning-text"));
  reasoning.hidden = !message.reasoning;
  if (message.role === "assistant") article.append(reasoning);
  const body = element("div", "message-body");
  article.append(body);
  const typing = element("div", "typing");
  typing.setAttribute("aria-label", "Generating response");
  typing.append(element("span"), element("span"), element("span"));
  typing.hidden = true;
  article.append(typing);
  const error = element("div", "message-error");
  const note = element("div", "message-note");
  article.append(error, note);
  if (message.attachments?.length) {
    const attachments = element("div", "attachments");
    attachments.append(...message.attachments.map((item) => attachmentCard(item)));
    article.append(attachments);
  }
  if (message.references?.length && typeof projects !== "undefined") {
    const references = element("div", "message-references");
    for (const reference of message.references) {
      const button = element("button", "text-button", `@${reference.path}:${reference.start_line}-${reference.end_line}`);
      button.addEventListener("click", () => projects.showReference(reference));
      references.append(button);
    }
    article.append(references);
  }
  features.decorate(article, message);
  if (message.state !== "streaming") article.append(messageActions(article, message, last));
  updateMessageView(article, message);
  return article;
}

function updateMessageView(article, message) {
  const body = article.querySelector(".message-body");
  const signature = JSON.stringify([message.content, message.state === "streaming", message.role]);
  if (article.contentSignature !== signature) {
    if (message.role === "user" || message.state === "streaming") body.textContent = message.content;
    else body.replaceChildren(markdown(message.content, message));
    article.contentSignature = signature;
  }
  if (message.state === "streaming") body.style.whiteSpace = "pre-wrap";
  else body.style.whiteSpace = "";
  const reasoning = article.querySelector(".reasoning");
  if (reasoning) {
    reasoning.hidden = !message.reasoning;
    reasoning.querySelector("p").textContent = message.reasoning || "";
    reasoning.querySelector("summary").textContent = message.state === "streaming" && !message.content ? "Thinking..." : "Reasoning";
  }
  article.querySelector(".typing").hidden = message.state !== "streaming" || Boolean(message.content || message.reasoning);
  const error = article.querySelector(".message-error");
  error.hidden = !message.error;
  error.textContent = message.error || "";
  const note = article.querySelector(".message-note");
  const noteText = ["stopped", "interrupted"].includes(message.state) ? (message.job_id ? "Stopped. Completed changes kept." : "Stopped")
    : message.finish_reason === "length" ? "Token limit reached. Use More > Continue."
    : message.role === "assistant" && message.state === "complete" && !message.content && !message.assets?.length ? "No answer returned. Try again." : "";
  note.hidden = !noteText;
  note.textContent = noteText;
}

function renderConversation() {
  const messages = state.chat?.messages || [];
  const container = $("#messages"), existing = new Map([...container.children].map((node) => [node.dataset.messageId, node]));
  messages.forEach((message, index) => {
    const fingerprint = JSON.stringify([message, index === messages.length - 1]);
    let node = existing.get(message.id);
    if (!node || node.dataset.fingerprint !== fingerprint) {
      if (node && message.job_id && ["agent", "code"].includes(message.job_kind)) {
        updateMessageView(node, message);
        features.updateAgent(node, message);
        if (message.state !== "streaming" && (!node.querySelector(".message-actions")
            || node.dataset.last !== String(index === messages.length - 1))) {
          node.querySelector(".message-actions")?.remove();
          node.append(messageActions(node, message, index === messages.length - 1));
        }
      } else {
        const opened = node ? [...node.querySelectorAll("details[open]")].map((item) => item.dataset.detailKey || item.className) : [];
        const next = messageView(message, index === messages.length - 1);
        next.querySelectorAll("details").forEach((item) => { item.open = opened.includes(item.dataset.detailKey || item.className); });
        node?.replaceWith(next);
        node = next;
      }
      node.dataset.fingerprint = fingerprint;
      node.dataset.last = String(index === messages.length - 1);
    }
    if (container.children[index] !== node) container.insertBefore(node, container.children[index] || null);
    existing.delete(message.id);
  });
  for (const node of existing.values()) node.remove();
  $("#export-chat").hidden = !messages.length;
  updateControls();
  updateScrollControl();
}

function nearBottom() {
  const area = $("#scroll-area");
  return followLatest && area.scrollHeight - area.scrollTop - area.clientHeight < 140;
}

function scrollToBottom() {
  const area = $("#scroll-area");
  followLatest = true;
  area.scrollTop = area.scrollHeight;
  lastScrollTop = area.scrollTop;
  updateScrollControl();
}

function updateScrollControl() {
  $("#jump-latest").hidden = !state.chat?.messages.length || nearBottom();
}

function onConversationScroll() {
  const area = $("#scroll-area");
  if (area.scrollTop < lastScrollTop - 1) followLatest = false;
  else if (area.scrollHeight - area.scrollTop - area.clientHeight < 24) followLatest = true;
  lastScrollTop = area.scrollTop;
  updateScrollControl();
}

async function sendMessage(retry = false, respondTo = null) {
  if (state.submitting || projects.queueing || state.uploading
      || features.recording || features.transcribing || features.voiceStarting) return;
  if (state.busy) {
    if (!retry && !respondTo) {
      promptHistory = null;
      return projects.enqueue();
    }
    return;
  }
  if (!retry && !respondTo && state.mode !== "chat") {
    promptHistory = null;
    return features.send();
  }
  if (state.status.state !== "ready") { openSettings("models"); toast("Load the model first."); return; }
  if (!retry && !respondTo && !promptInput.value.trim() && !state.attachments.length) return;
  promptHistory = null;
  const text = promptInput.value;
  const attachments = [...state.attachments];
  state.submitting = true;
  state.busy = true;
  updateControls();
  let accepted = false;
  let done = false;
  let reply;
  let view;
  try {
    const chat = await ensureChat();
    const response = await api(`/api/chats/${chat.id}/stream`, {
      method: "POST", body: respondTo ? { respond_to: respondTo } : retry ? { retry: true }
        : { content: text, attachment_ids: attachments.map((item) => item.id) },
    });
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const chunk = await reader.read();
      buffer += decoder.decode(chunk.value || new Uint8Array(), { stream: !chunk.done });
      let boundary;
      while ((boundary = buffer.indexOf("\n\n")) >= 0) {
        const frame = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        if (!frame.startsWith("data: ")) continue;
        const event = JSON.parse(frame.slice(6));
        if (event.type === "start") {
          const follow = nearBottom();
          accepted = true;
          state.submitting = false;
          if (retry) chat.messages.pop();
          else if (!respondTo) {
            chat.messages.push({ id: "pending-user", role: "user", content: text.trim() || "Describe the attached files.", attachments, state: "complete" });
            if (promptInput.value === text) promptInput.value = "";
            state.attachments = [];
            state.drafts.delete(chat.id);
            renderAttachments();
            resizePrompt();
          }
          reply = event.message;
          chat.messages.push(reply);
          renderConversation();
          view = $("#messages").lastElementChild;
          if (follow) scrollToBottom();
          if (state.stopping) await json("/api/cancel", { method: "POST", body: {} });
        } else if (event.type === "delta" && reply) {
          const follow = nearBottom();
          reply.content += event.content;
          reply.reasoning += event.reasoning;
          updateMessageView(view, reply);
          if (follow) scrollToBottom();
        } else if (event.type === "activity" && reply) {
          const follow = nearBottom();
          Object.assign(reply, event.message);
          updateMessageView(view, reply);
          features.updateAgent(view, reply);
          if (follow) scrollToBottom();
        } else if (event.type === "done") {
          done = true;
          reply = event.message;
          chat.messages[chat.messages.length - 1] = reply;
          const follow = nearBottom();
          view.replaceWith(messageView(reply, true));
          if (follow) scrollToBottom();
        }
      }
      if (chunk.done) break;
    }
    if (!done) throw new Error("The connection was interrupted. Your conversation is saved; reload it to check the last reply.");
  } catch (error) {
    toast(error.message);
    if (!accepted && !retry && !respondTo) {
      if (!promptInput.value) promptInput.value = text;
      state.attachments = attachments;
      renderAttachments();
    }
  } finally {
    if (state.chat && accepted) {
      try {
        state.chat = await json(`/api/chats/${state.chat.id}`);
        const follow = nearBottom();
        renderConversation();
        if (follow) scrollToBottom();
      } catch (error) { toast(error.message); }
    }
    await refreshChats().catch((error) => toast(error.message));
    state.busy = false;
    state.submitting = false;
    state.stopping = false;
    resizePrompt();
    if (document.activeElement === document.body) promptInput.focus();
  }
}

async function stopResponse() {
  if (!state.busy || state.stopping) return;
  state.stopping = true;
  updateControls();
  try { await json(features.job ? `/api/jobs/${features.job.id}/cancel` : "/api/cancel", { method: "POST", body: {} }); }
  catch (error) { state.stopping = false; updateControls(); throw error; }
}

function readDataURL(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error(`Could not read ${file.name}.`));
    reader.readAsDataURL(file);
  });
}

async function imageData(file) {
  const source = await readDataURL(file);
  const image = new Image();
  image.src = source;
  try { await image.decode(); }
  catch { throw new Error(`Cannot decode ${file.name}. Use PNG, JPEG, WebP, or GIF.`); }
  const scale = Math.min(1, 1568 / Math.max(image.width, image.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(image.width * scale));
  canvas.height = Math.max(1, Math.round(image.height * scale));
  const context = canvas.getContext("2d");
  context.fillStyle = "#ffffff";
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.drawImage(image, 0, 0, canvas.width, canvas.height);
  return canvas.toDataURL("image/jpeg", 0.9).split(",")[1];
}

async function addFiles(files) {
  if (["image", "video"].includes(state.mode)) { toast("Use a text prompt in this generation mode."); return; }
  if (state.busy || state.uploading) { toast("Wait for the current operation to finish."); return; }
  if (!files.length) return;
  if (state.attachments.length + files.length > 8) { toast("Attach up to 8 files per message."); return; }
  state.uploading = true;
  updateControls();
  try {
    const chat = await ensureChat();
    for (const file of files) {
      try {
        if (file.size === 0) throw new Error(`${file.name} is empty.`);
        const raster = /^image\/(png|jpe?g|webp|gif|bmp|avif)$/i.test(file.type) || /\.(png|jpe?g|webp|gif|bmp|avif)$/i.test(file.name);
        const data = raster ? await imageData(file) : (await readDataURL(file)).split(",")[1];
        const attachment = await json(`/api/chats/${chat.id}/uploads`, {
          method: "POST", body: { name: file.name, data },
        });
        state.attachments.push(attachment);
        renderAttachments();
      } catch (error) { toast(error.message); }
    }
  } finally {
    state.uploading = false;
    $("#file-input").value = "";
    updateControls();
    promptInput.focus();
  }
}

function openSettings(section) {
  const form = $("#settings-form");
  for (const [key, value] of Object.entries(state.settings)) {
    const input = form.elements.namedItem(key);
    if (!input) continue;
    if (input.type === "checkbox") input.checked = value;
    else input.value = value;
  }
  $("#settings-feedback").textContent = "";
  features.settingsOpened();
  updateRuntimeControls();
  if (!$("#settings-dialog").open) $("#settings-dialog").showModal();
  features.selectSettings(typeof section === "string" ? section : features.settingsPanel);
}

async function saveSettings() {
  const form = $("#settings-form");
  const invalid = form.querySelector(":invalid");
  if (invalid) features.revealSetting(invalid);
  if (!form.reportValidity()) return false;
  const body = {};
  for (const key of Object.keys(state.settings)) {
    const input = form.elements.namedItem(key);
    if (!input) continue;
    body[key] = input.type === "checkbox" ? input.checked
      : ["temperature", "max_tokens", "context_size", "agent_steps"].includes(key) ? Number(input.value) : input.value;
  }
  state.settings = await json("/api/settings", { method: "POST", body });
  updateControls();
  await refreshStatus();
  $("#settings-feedback").textContent = state.status.restart_required ? "Saved. Reload model to apply." : "Saved";
  return true;
}

function modelLabel(path) {
  const filename = (path || "").split(/[\\/]/).pop();
  if (!filename) return "Select model";
  if (/^DeepSeek-V4-Pro-Qwen3\.5-9B-/i.test(filename)) return "DeepSeek 9B";
  return filename.replace(/\.gguf$/i, "")
    .replace(/\.(?:I?Q\d[^.]*|B?F16)$/i, "").replace(/[_-]+/g, " ");
}

function updateRuntimeControls() {
  const status = state.status;
  const labels = { ready: "Ready", loading: "Loading model", stopped: "Model not loaded", error: "Model error", offline: "App disconnected" };
  const model = modelLabel(status.loaded_model || state.settings.model_path);
  $("#model-name").textContent = model;
  $("#runtime-model-name").textContent = model;
  $("#model-picker").title = `${model} - ${labels[status.state] || "Connecting"}. Open model settings`;
  $("#status-label").textContent = labels[status.state] || "Connecting";
  const running = ["loading", "ready"].includes(status.state);
  $("#load-model").textContent = running ? "Unload" : "Load";
  $("#load-model").disabled = state.busy || status.state === "offline";
  $("#runtime-detail").textContent = status.state === "ready"
    ? `Ready / ${status.vision ? "Vision" : "Text"} / ${status.loaded_context?.toLocaleString()} tokens`
    : status.state === "loading" ? "Loading..."
    : !status.runtime_available ? "Runtime missing"
    : !status.model_available ? "Model missing"
    : status.state === "error" ? "Load failed. See System > Diagnostics."
    : "Ready to load";
  let banner = "";
  if (!["image", "video"].includes(state.mode)) {
    if (status.state === "stopped") banner = status.model_available && status.runtime_available
      ? "Load the model to start chatting." : "Set up a local model to start chatting.";
    if (status.state === "loading") banner = "Loading model...";
    if (status.state === "error") banner = "Model error. Check diagnostics in settings.";
    if (status.restart_required) banner = "Reload the model to apply changes.";
  }
  if (status.state === "offline") banner = "Disconnected. Restart the app and refresh.";
  $("#setup-message").textContent = banner;
  $("#setup-banner").hidden = !banner;
}

async function refreshStatus() {
  try { state.status = await json("/api/status"); }
  catch { state.status = { state: "offline" }; }
  updateRuntimeControls();
}

async function pollStatus() {
  await refreshStatus();
  setTimeout(pollStatus, state.status.state === "loading" ? 1800 : 5000);
}

async function exportChat() {
  if (!state.chat?.messages.length) return;
  const chat = state.chat;
  const text = `# ${chat.title}\n\n` + chat.messages.map((message) => {
    const files = (message.attachments || []).map((file) => `Attached: ${file.name}`).join("\n");
    return `## ${message.role === "user" ? "You" : "Offline AI"}\n\n${message.content}\n${files ? `\n${files}\n` : ""}${message.error ? `\nError: ${message.error}\n` : ""}`;
  }).join("\n");
  const url = URL.createObjectURL(new Blob([text], { type: "text/markdown;charset=utf-8" }));
  const link = element("a");
  link.href = url;
  link.download = `${chat.title.replace(/[^a-z0-9 _-]/gi, "").slice(0, 60) || "conversation"}.md`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function updateSidebarState() {
  const visible = window.matchMedia("(max-width: 760px)").matches
    ? document.body.classList.contains("sidebar-visible")
    : !document.body.classList.contains("sidebar-hidden");
  $("#toggle-sidebar").setAttribute("aria-expanded", String(visible));
}

function closeMobileSidebar() {
  document.body.classList.remove("sidebar-visible");
  $("#sidebar-backdrop").hidden = true;
  updateSidebarState();
}

$("#toggle-sidebar").addEventListener("click", () => {
  if (window.matchMedia("(max-width: 760px)").matches) {
    document.body.classList.toggle("sidebar-visible");
    $("#sidebar-backdrop").hidden = !document.body.classList.contains("sidebar-visible");
  } else document.body.classList.toggle("sidebar-hidden");
  updateSidebarState();
});
window.matchMedia("(max-width: 760px)").addEventListener("change", closeMobileSidebar);
$("#sidebar-backdrop").addEventListener("click", closeMobileSidebar);
$("#new-chat").addEventListener("click", newChat);
$("#rail-new-chat").addEventListener("click", newChat);
$("#send").addEventListener("click", () => safely(() => sendMessage()));
$("#stop").addEventListener("click", () => safely(() => stopResponse()));
promptInput.addEventListener("input", () => { promptHistory = null; resizePrompt(); saveDraft(); });
promptInput.addEventListener("keydown", (event) => {
  if (event.key === "ArrowUp" || event.key === "ArrowDown") {
    navigatePromptHistory(event);
    return;
  }
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    safely(() => sendMessage());
  }
});
$("#attach").addEventListener("click", () => { $("#file-input").accept = ""; $("#file-input").click(); });
$("#file-input").addEventListener("change", (event) => safely(() => addFiles([...event.target.files])));
document.addEventListener("paste", (event) => {
  if ($("#settings-dialog").open || $("#message-editor").open || $("#project-dialog").open || $("#file-preview").open) return;
  const files = [...(event.clipboardData?.files || [])];
  if (files.length) { event.preventDefault(); safely(() => addFiles(files)); }
});
for (const id of ["model-picker", "setup-open", "settings-button"]) {
  $(`#${id}`).addEventListener("click", () => openSettings(id === "settings-button" ? undefined : "models"));
}
$("#close-settings").addEventListener("click", () => $("#settings-dialog").close());
$("#settings-form").addEventListener("input", () => { $("#settings-feedback").textContent = ""; });
$("#settings-form").addEventListener("submit", (event) => { event.preventDefault(); safely(saveSettings); });
$("#load-model").addEventListener("click", () => safely(async () => {
  if (state.busy) return;
  const running = ["ready", "loading"].includes(state.status.state);
  $("#load-model").disabled = true;
  try {
    if (!running && !(await saveSettings())) return;
    state.status = await json(`/api/model/${running ? "stop" : "start"}`, { method: "POST", body: {} });
    updateRuntimeControls();
  } finally { $("#load-model").disabled = false; }
}));
$(".log-details").addEventListener("toggle", () => {
  if ($(".log-details").open) safely(async () => {
    $("#runtime-log").textContent = (await json("/api/logs")).log || "No runtime log yet.";
  });
});
$("#export-chat").addEventListener("click", () => safely(exportChat));
$("#jump-latest").addEventListener("click", scrollToBottom);
$("#scroll-area").addEventListener("scroll", onConversationScroll);
$("#close-message-editor").addEventListener("click", () => $("#message-editor").close());
$("#message-editor").addEventListener("close", () => { state.editing = null; });
$("#message-edit-form").addEventListener("submit", (event) => {
  event.preventDefault();
  safely(async () => {
    if (!state.editing || !canInteract()) return;
    if (state.status.state !== "ready") { $("#message-edit-error").textContent = "Load the model first."; return; }
    $("#save-message-edit").disabled = true;
    try {
      await branchMessage(state.editing, { content: $("#message-edit-text").value, respond: true });
    } catch (error) {
      if ($("#message-editor").open) $("#message-edit-error").textContent = error.message;
      else toast(error.message);
    } finally { $("#save-message-edit").disabled = false; }
  });
});
let dragDepth = 0;
document.addEventListener("dragenter", (event) => {
  if (!event.dataTransfer.types.includes("Files")) return;
  event.preventDefault();
  dragDepth++;
  if (!state.busy && !$("#settings-dialog").open && !$("#project-dialog").open) $("#drop-overlay").hidden = false;
});
document.addEventListener("dragover", (event) => { if (event.dataTransfer.types.includes("Files")) event.preventDefault(); });
document.addEventListener("dragleave", () => { if (--dragDepth <= 0) { dragDepth = 0; $("#drop-overlay").hidden = true; } });
document.addEventListener("drop", (event) => {
  event.preventDefault();
  dragDepth = 0;
  $("#drop-overlay").hidden = true;
  if (!$("#settings-dialog").open && !$("#project-dialog").open) safely(() => addFiles([...event.dataTransfer.files]));
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    document.querySelectorAll(".message-menu[open]").forEach((menu) => { menu.open = false; menu.querySelector("summary").focus(); });
    if (state.busy && document.activeElement === promptInput && !$("#settings-dialog").open && !$("#message-editor").open) {
      event.preventDefault();
      safely(stopResponse);
    }
  }
  if ((event.metaKey || event.ctrlKey) && event.shiftKey && event.key.toLowerCase() === "o") {
    event.preventDefault();
    if (!$("#settings-dialog").open) newChat();
  }
});

async function init() {
  updateSidebarState();
  try {
    const bootstrap = await json("/api/bootstrap");
    state.token = bootstrap.token;
    state.settings = bootstrap.settings;
    $("#data-location").textContent = bootstrap.data_directory;
    if (bootstrap.packaged) {
      $("#setup-instructions").textContent = "Bundled runtime and model included.";
      $("#settings-form").elements.namedItem("runtime_path").placeholder = "Use bundled llama-server";
    }
    await refreshChats();
    const last = localStorage.getItem("offline-ai-chat");
    if (last && state.chats.some((chat) => chat.id === last)) await openChat(last);
    await features.init(bootstrap);
    if (typeof projects !== "undefined") projects.init();
    await pollStatus();
    resizePrompt();
    promptInput.focus();
  } catch (error) {
    toast(`Cannot connect to the local app: ${error.message}`);
    $("#status-label").textContent = "Disconnected";
  }
}

init();
