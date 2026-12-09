const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function harness() {
  class Node {
    constructor(tag = "div") {
      this.tagName = tag.toUpperCase();
      this.value = "";
      this.textContent = "";
      for (const name of ["disabled", "hidden", "readOnly"]) {
        let value = false;
        Object.defineProperty(this, name, { get: () => value, set: (next) => { value = Boolean(next); } });
      }
      this.disabled = false;
      this.hidden = false;
      this.style = {};
      this.options = [];
      this.children = [];
      this.scrollHeight = 36;
      this.selectionStart = 0;
      this.selectionEnd = 0;
      this.dataset = {};
      this.listeners = {};
      this.classList = { add() {}, remove() {}, toggle() {}, contains() { return false; } };
    }
    addEventListener(name, callback) { this.listeners[name] = callback; }
    append(...items) { for (const item of items) this.insertBefore(item, null); }
    insertBefore(item, before) {
      item.remove?.();
      const index = before ? this.children.indexOf(before) : this.children.length;
      this.children.splice(index, 0, item);
      item.parentElement = this;
    }
    remove() {
      if (this.parentElement) this.parentElement.children.splice(this.parentElement.children.indexOf(this), 1);
      this.parentElement = null;
    }
    replaceChildren(...items) { for (const child of this.children) child.parentElement = null; this.children = []; this.append(...items); }
    setAttribute(name, value) { this[name] = value; }
    getAttribute(name) { return this[name] ?? null; }
    removeAttribute(name) { delete this[name]; }
    scrollIntoView() {}
    focus() { this.focused = true; }
    setSelectionRange(start, end) { this.selectionStart = start; this.selectionEnd = end; }
  }
  const nodes = new Map();
  const get = (selector) => {
    if (!nodes.has(selector)) nodes.set(selector, new Node());
    return nodes.get(selector);
  };
  get("#mode").value = "chat";
  for (const selector of ["#media-width", "#media-height"]) {
    get(selector).options = [320, 512, 768, 1024].map((value) => ({ value: String(value) }));
    get(selector).value = "512";
  }
  const handlers = {};
  const tabs = [], panels = [];
  for (const name of ["models", "chat", "agent", "media", "voice", "downloads", "system"]) {
    const tab = get("#tab-" + name);
    tab.dataset.settingsTab = name;
    tabs.push(tab);
    const panel = get(name === "media" ? "#media-settings" : name === "downloads" ? "#jobs-section" : "#panel-" + name);
    panel.dataset.settingsPanel = name;
    panels.push(panel);
  }
  const window = {
    matchMedia: () => ({ matches: false, addEventListener() {} }),
    addEventListener: (event, callback) => { handlers[event] = callback; },
  };
  const context = vm.createContext({
    console, window, Option: class { constructor(text, value) { this.textContent = text; this.value = value; } },
    document: {
      querySelector: get, querySelectorAll: (selector) => selector === "[data-settings-tab]" ? tabs
        : selector === "[data-settings-panel]" ? panels : [], addEventListener() {},
      createElement: (tag) => new Node(tag), createElementNS: (_, tag) => new Node(tag),
      createDocumentFragment: () => new Node("fragment"),
      createTextNode: (text) => Object.assign(new Node("text"), { textContent: text }),
      body: new Node("body"),
    },
    navigator: {}, setTimeout, clearTimeout, setInterval: () => 1,
    fetch: async () => ({ ok: true, json: async () => [] }),
  });
  const root = path.resolve(__dirname, "..", "web");
  vm.runInContext(fs.readFileSync(path.join(root, "features.js"), "utf8") + "\nglobalThis.features = features;", context);
  vm.runInContext(fs.readFileSync(path.join(root, "projects.js"), "utf8") + "\nglobalThis.projects = projects;", context);
  const source = fs.readFileSync(path.join(root, "app.js"), "utf8").replace(/\ninit\(\);\s*$/, "");
  vm.runInContext(source + "\nglobalThis.state = state; globalThis.promptInput = promptInput; globalThis.updateControls = updateControls;", context);
  return { context, get, handlers, window };
}

async function ready() {
  const data = harness();
  await data.context.features.init({ agent_stages: ["Plan", "Work", "Review"], recommended_models: [] });
  return data;
}

test("Run appears beside Copy only for completed supported code blocks", async () => {
  const { context } = await ready();
  context.state.chat = { id: "code-chat" };
  const message = { id: "response", role: "assistant", state: "complete" };
  const render = (text, value = message) => context.markdown(text, value);
  for (const language of ["python", "python3", "py", "bash", "sh", "shell", "BASH"]) {
    const block = render("```" + language + "\nprint(1)\n```").children[0];
    const actions = block.children[0].children[1];
    assert.deepEqual(actions.children.map(node => node.textContent), ["Copy code", "Run"]);
  }
  for (const [text, value] of [
    ["```javascript\nalert(1)\n```", message], ["```\nprint(1)\n```", message],
    ["```python\nprint(1)", message], ["```python\n \n```", message],
    ["```python\nprint(1)\n```", { ...message, role: "user" }],
    ["```python\nprint(1)\n```", { ...message, state: "stopped" }],
  ]) {
    assert.equal(render(text, value).children[0].children[0].children[1].children.length, 1);
  }
});

test("composer arrows browse this chat's user messages and restore the draft", async () => {
  const { context } = await ready();
  context.state.chat = { id: "history-chat", messages: [
    { role: "user", state: "complete", content: "First question" },
    { role: "assistant", state: "complete", content: "Not a user prompt" },
    { role: "user", state: "complete", content: "Second\nquestion" },
    { role: "user", state: "stopped", content: "Ignore stopped" },
  ] };
  context.promptInput.value = "Unsent draft";
  context.promptInput.setSelectionRange(5, 5);
  let prevented = 0;
  const press = (key, extra = {}) => context.promptInput.listeners.keydown({
    key, preventDefault() { prevented++; }, ...extra,
  });
  press("ArrowUp");
  assert.equal(context.promptInput.value, "Second\nquestion");
  assert.equal(context.promptInput.selectionStart, 0);
  assert.equal(context.state.drafts.get("history-chat").text, "Unsent draft");
  press("ArrowUp");
  assert.equal(context.promptInput.value, "First question");
  press("ArrowUp");
  assert.equal(context.promptInput.value, "First question");
  press("ArrowDown");
  assert.equal(context.promptInput.value, "Second\nquestion");
  press("ArrowDown");
  assert.equal(context.promptInput.value, "Unsent draft");
  assert.equal(context.promptInput.selectionStart, "Unsent draft".length);
  press("ArrowDown");
  assert.equal(context.promptInput.value, "Unsent draft");
  assert.equal(prevented, 5);
});

test("composer arrows preserve caret editing and never overwrite another chat's draft", async () => {
  const { context } = await ready();
  context.state.chat = { id: "first-chat", messages: [
    { role: "user", state: "complete", content: "Old\nmultiline prompt" },
  ] };
  context.promptInput.value = "Draft\nsecond line";
  context.promptInput.setSelectionRange(context.promptInput.value.length, context.promptInput.value.length);
  let prevented = 0;
  const press = (key, extra = {}) => context.promptInput.listeners.keydown({
    key, preventDefault() { prevented++; }, ...extra,
  });
  press("ArrowUp");
  assert.equal(prevented, 0);
  context.promptInput.setSelectionRange(0, 0);
  for (const flags of [{ isComposing: true }, { shiftKey: true }, { altKey: true },
    { ctrlKey: true }, { metaKey: true }]) press("ArrowUp", flags);
  context.promptInput.setSelectionRange(0, 2);
  press("ArrowUp");
  assert.equal(prevented, 0);
  context.promptInput.setSelectionRange(0, 0);
  press("ArrowUp");
  assert.equal(context.promptInput.value, "Old\nmultiline prompt");
  context.saveDraft();
  assert.equal(context.state.drafts.get("first-chat").text, "Draft\nsecond line");
  context.state.chat = { id: "other-chat", messages: [{ role: "user", state: "complete", content: "Other" }] };
  context.restoreDraft();
  assert.equal(context.promptInput.value, "");
  context.promptInput.setSelectionRange(0, 0);
  press("ArrowUp");
  assert.equal(context.promptInput.value, "Other");
  context.state.chat = { id: "first-chat", messages: [{ role: "user", state: "complete", content: "Old\nmultiline prompt" }] };
  context.restoreDraft();
  assert.equal(context.promptInput.value, "Draft\nsecond line");
  context.promptInput.setSelectionRange(0, 0);
  press("ArrowUp");
  context.promptInput.value = "Edited recalled message";
  context.promptInput.listeners.input();
  assert.equal(context.state.drafts.get("first-chat").text, "Edited recalled message");
  context.promptInput.setSelectionRange(0, 0);
  press("ArrowDown");
  assert.equal(context.promptInput.value, "Edited recalled message");
});

test("composer history stays idle for a new chat or attached files", async () => {
  const { context } = await ready();
  context.promptInput.value = "New chat draft";
  let prevented = false;
  context.promptInput.listeners.keydown({ key: "ArrowUp", preventDefault() { prevented = true; } });
  assert.equal(prevented, false);
  context.state.chat = { id: "with-attachment", messages: [
    { role: "user", state: "complete", content: "Old request" },
  ] };
  context.state.attachments = [{ id: "file-1" }];
  context.promptInput.listeners.keydown({ key: "ArrowUp", preventDefault() { prevented = true; } });
  assert.equal(prevented, false);
  assert.equal(context.promptInput.value, "New chat draft");
});

test("Run sends the correct saved block identity and never posts substituted code", async () => {
  const { context } = await ready();
  context.state.chat = { id: "code-chat" };
  context.state.settings.agent_commands = true;
  const blocks = context.markdown("```text\nignore\n```\n```python\nprint(1)\n```",
    { id: "answer", role: "assistant", state: "complete" });
  const run = blocks.children[1].children[0].children[1].children[1];
  const calls = [];
  context.projects.startJob = async (...args) => calls.push(args);
  await run.listeners.click();
  assert.equal(calls.length, 1);
  assert.deepEqual(JSON.parse(JSON.stringify(calls[0])), [
    "run-code", { message_id: "answer", block_index: 1 }, "code-chat",
  ]);
  context.state.busy = true;
  await run.listeners.click();
  context.state.busy = false;
  context.state.chat = { id: "different-chat" };
  await run.listeners.click();
  assert.equal(calls.length, 1);
});

test("Run directs disabled command permission to Agent settings", async () => {
  const { context, get } = await ready();
  context.state.chat = { id: "code-chat" };
  let tab;
  context.openSettings = (value) => { tab = value; };
  context.projects.startJob = () => { throw new Error("Must not execute"); };
  const block = context.markdown("```bash\necho hello\n```", { id: "a", role: "assistant", state: "complete" });
  await block.children[0].children[0].children[1].children[1].listeners.click();
  assert.equal(tab, "agent");
  assert.match(get("#toast").textContent, /Enable Allow commands/);
});

test("media startup waits for connection and displays actual failures", async () => {
  const { context, get } = await ready();
  const token = Date.now();
  context.features.mediaStarting = token;
  context.features.mediaCatalog = async () => { const error = new Error("Connection refused"); error.status = 503; throw error; };
  await context.features.pollMediaStartup();
  assert.equal(context.features.mediaStarting, token);
  context.features.mediaCatalog = async () => { get("#media-feedback").textContent = "Connected"; };
  await context.features.pollMediaStartup();
  assert.equal(context.features.mediaStarting, 0);
  assert.equal(get("#media-feedback").textContent, "Connected");
  context.features.mediaStarting = token;
  context.features.mediaCatalog = async () => { const error = new Error("Missing torch dependency"); error.status = 400; throw error; };
  await context.features.pollMediaStartup();
  assert.equal(context.features.mediaStarting, 0);
  assert.match(get("#media-feedback").textContent, /Missing torch/);
});

test("stopped media startup cannot overwrite a later connection state", async () => {
  const { context, get } = await ready();
  context.features.mediaStarting = Date.now();
  let reject;
  context.features.mediaCatalog = () => new Promise((_, fail) => { reject = fail; });
  const pending = context.features.pollMediaStartup();
  context.features.mediaStarting = 0;
  get("#media-feedback").textContent = "Stopped.";
  reject(new Error("late error"));
  await pending;
  assert.equal(get("#media-feedback").textContent, "Stopped.");
});

test("a pending code run is single-flight and honors an early Stop", async () => {
  const { context, get } = await ready();
  context.state.chat = { id: "code-chat" };
  let accept, submissions = 0;
  context.projects.post = () => { submissions++; return new Promise(resolve => { accept = resolve; }); };
  get("#project-dialog").close = () => {};
  context.features.renderJob = async () => {};
  const requests = [];
  context.fetch = async url => { requests.push(url); return { ok: true, json: async () => ({}) }; };
  const pending = context.projects.startJob("run-code", {}, "code-chat");
  await context.projects.startJob("run-code", {}, "code-chat");
  assert.equal(submissions, 1);
  assert.equal(context.state.submitting, true);
  context.state.stopping = true;
  accept({ id: "code-job", chat_id: "code-chat" });
  await pending;
  assert.deepEqual(requests, ["/api/jobs/code-job/cancel"]);
  assert.equal(context.state.submitting, false);
});

test("native dictation completion reenables send and editing", async () => {
  const { context, get, handlers } = await ready();
  context.features.recording = true;
  context.promptInput.value = "speech";
  context.updateControls();
  assert.equal(get("#send").disabled, true);
  handlers["offline-ai-voice"]({ detail: { text: "recognized speech", done: true } });
  assert.equal(context.promptInput.value, "recognized speech");
  assert.equal(get("#send").disabled, false);
  assert.equal(context.promptInput.readOnly, false);
});

test("late native results do not overwrite an edited draft", async () => {
  const { context, handlers } = await ready();
  context.promptInput.value = "My edited draft";
  handlers["offline-ai-voice"]({ detail: { text: "old result", done: true } });
  assert.equal(context.promptInput.value, "My edited draft");
});

test("Windows bridge uses local browser dictation, not Apple voice", async () => {
  const { context, window } = await ready();
  let captures = 0, native = 0;
  window.offlineAIDesktop = { nativeVoice: false, postMessage() { native++; } };
  context.navigator.mediaDevices = { getUserMedia: async () => { captures++; throw new Error("permission denied"); } };
  await assert.rejects(context.features.toggleVoice(), /permission denied/);
  assert.equal(captures, 1);
  assert.equal(native, 0);
  assert.equal(context.features.voiceStarting, false);
});

test("pending microphone access is single-flight and cleaned on page close", async () => {
  const { context } = await ready();
  let resolve, captures = 0, stopped = 0;
  context.navigator.mediaDevices = { getUserMedia() { captures++; return new Promise((done) => { resolve = done; }); } };
  const first = context.features.toggleVoice();
  await context.features.toggleVoice();
  assert.equal(captures, 1);
  context.features.releaseRecorder();
  resolve({ getTracks: () => [{ stop: () => { stopped++; } }] });
  await first;
  assert.equal(stopped, 1);
  assert.equal(context.features.recording, false);
  assert.equal(context.features.voiceStarting, false);
});

test("audio context failures stop the microphone stream", async () => {
  const { context } = await ready();
  let stopped = 0, closed = 0;
  context.navigator.mediaDevices = { getUserMedia: async () => ({ getTracks: () => [{ stop: () => { stopped++; } }] }) };
  context.AudioContext = class {
    async resume() { throw new Error("audio unavailable"); }
    async close() { closed++; }
  };
  await assert.rejects(context.features.toggleVoice(), /audio unavailable/);
  assert.equal(stopped, 1);
  assert.equal(closed, 1);
});

test("video mode cannot inherit unsupported image dimensions", async () => {
  const { context, get } = await ready();
  get("#media-width").value = "1024";
  get("#mode").value = "video";
  context.features.modeChanged();
  assert.equal(get("#media-width").value, "512");
  assert.equal(get("#media-height").value, "320");
  assert.equal(get("#media-width").options.find((item) => item.value === "1024").disabled, true);
});

test("image and video generation do not show chat-model setup warnings", async () => {
  const { context, get } = await ready();
  const banner = get("#setup-banner");
  context.state.settings.model_path = "/local/model.gguf";
  context.state.status = { state: "stopped", model_available: true, runtime_available: true };
  context.updateRuntimeControls();
  assert.equal(banner.hidden, false);
  assert.equal(get("#setup-message").textContent, "Load the model to start chatting.");
  for (const mode of ["image", "video"]) {
    get("#mode").value = mode;
    context.features.modeChanged();
    assert.equal(banner.hidden, true);
    context.state.busy = true;
    for (const status of ["stopped", "loading", "error"]) {
      context.state.status = { state: status, restart_required: true };
      context.updateRuntimeControls();
      assert.equal(banner.hidden, true, `${mode} should not show ${status} chat-model warnings`);
    }
  }
  context.state.status = { state: "offline" };
  context.updateRuntimeControls();
  assert.equal(banner.hidden, false);
  assert.match(get("#setup-message").textContent, /Disconnected/);
  context.state.status = { state: "stopped", model_available: true, runtime_available: true };
  get("#mode").value = "agent";
  context.features.modeChanged();
  assert.equal(get("#setup-message").textContent, "Load the model to start chatting.");
  assert.equal(banner.hidden, false);
});

test("a job deleted in another window cannot leave the composer locked", async () => {
  const { context, get } = await ready();
  context.features.job = { id: "gone" };
  context.state.busy = true;
  context.fetch = async (url) => url === "/api/jobs/gone"
    ? { ok: false, status: 404, json: async () => ({ error: "Not found" }) }
    : { ok: true, json: async () => [] };
  await context.features.tick();
  assert.equal(context.features.job, null);
  assert.equal(context.state.busy, false);
  assert.equal(get("#job-status").hidden, true);
});

test("downloads show measured bytes, speed, ETA, and file position", async () => {
  const { context } = await ready();
  const info = context.features.downloadInfo({ state: "running", download_phase: "downloading",
    progress: 0.25, received: 250000000, total: 1000000000, speed: 10000000, eta: 75,
    file_index: 2, file_count: 3, file_name: "weights.gguf", updated: 100 }, 102);
  assert.equal(info.percent, "25%");
  assert.equal(info.fraction, 0.25);
  assert.ok(info.meta.includes("250 MB / 1.0 GB"));
  assert.ok(info.meta.includes("10 MB/s"));
  assert.ok(info.meta.includes("1m 15s left"));
  assert.equal(info.file, "File 2 of 3 - weights.gguf");
});

test("verification and installation are not displayed as completed downloads", async () => {
  const { context } = await ready();
  const verifying = context.features.downloadInfo({ state: "running", download_phase: "verifying",
    received: 1000, total: 1000, progress: null });
  assert.equal(verifying.status, "Verifying");
  assert.equal(verifying.fraction, null);
  assert.equal(verifying.percent, "");
  const installing = context.features.downloadInfo({ state: "running", stage: "Installing local media dependencies", progress: null });
  assert.equal(installing.status, "Installing");
  assert.equal(installing.fraction, null);
  const unknown = context.features.downloadInfo({ state: "running", stage: "Downloading ComfyUI",
    updated: 10, progress: null }, 100);
  assert.equal(unknown.status, "Downloading");
  assert.equal(unknown.fraction, null);
  const done = context.features.downloadInfo({ state: "complete", progress: 1 });
  assert.equal(done.status, "Complete");
  assert.equal(done.percent, "100%");
});

test("stalled transfers do not keep displaying stale speed or ETA", async () => {
  const { context } = await ready();
  const info = context.features.downloadInfo({ state: "running", download_phase: "downloading",
    received: 400, total: 1000, progress: 0.4, speed: 50, eta: 12, updated: 100 }, 115);
  assert.equal(info.status, "Waiting for data");
  assert.equal(info.percent, "40%");
  assert.ok(!info.meta.includes("/s"));
  assert.ok(!info.meta.includes("left"));
});

test("download polling preserves the card, cancel control, and expanded details", async () => {
  const { context, get } = await ready();
  const job = { id: "transfer", kind: "download", label: "model.gguf", state: "running",
    download_phase: "downloading", progress: 0.2, received: 200, total: 1000, log: "setup output" };
  context.features.renderDownloads([job]);
  const row = context.features.downloadRows.get(job.id);
  row.details.open = true;
  row.cancel.focus();
  context.features.renderDownloads([{ ...job, progress: 0.4, received: 400 }]);
  assert.equal(context.features.downloadRows.get(job.id), row);
  assert.equal(get("#job-list").children[0], row.card);
  assert.equal(row.details.open, true);
  assert.equal(row.cancel.focused, true);
  assert.equal(row.value.textContent, "40%");
  context.features.renderDownloads([{ ...job, state: "error", error: "Checksum mismatch\nDetails" }]);
  assert.equal(row.status.textContent, "Failed");
  assert.equal(row.cancel.hidden, true);
  assert.equal(row.value.textContent, "");
  assert.equal(row.error.textContent, "Checksum mismatch");
});

test("settings tabs have one active panel and support keyboard navigation", async () => {
  const { context, get } = await ready();
  context.features.selectSettings("agent");
  assert.equal(get("#tab-agent")["aria-selected"], "true");
  assert.equal(get("#panel-agent").hidden, false);
  assert.equal(get("#panel-chat").hidden, true);
  assert.equal(get("#tab-chat").tabIndex, -1);
  get("#tab-agent").listeners.keydown({ key: "ArrowRight", preventDefault() {} });
  assert.equal(context.features.settingsPanel, "media");
  assert.equal(get("#tab-media").focused, true);
  assert.equal(get("#media-settings").hidden, false);
});

test("completed setup updates untouched fields without overwriting edits", async () => {
  const { context, get } = await ready();
  get("#settings-form").elements = { namedItem: (name) => get('[name="' + name + '"]') };
  context.state.settings = { temperature: 0.7, whisper_model_path: "" };
  get('[name="temperature"]').value = "0.2";
  context.features.selectSettings("chat");
  context.features.applySettings({ temperature: 0.7, whisper_model_path: "/local/voice.bin" });
  assert.equal(get('[name="temperature"]').value, "0.2");
  assert.equal(get('[name="whisper_model_path"]').value, "/local/voice.bin");
  assert.equal(context.features.settingsPanel, "chat");
});

test("failed repository browsing stops the loading status and reenables Browse", async () => {
  const { context, get } = await ready();
  context.fetch = async () => ({ ok: false, status: 404, json: async () => ({ error: "Repository unavailable" }) });
  await assert.rejects(context.features.browse(), /Repository unavailable/);
  assert.equal(get("#repository-note").textContent, "Unavailable");
  assert.equal(get("#browse-models").disabled, false);
});

test("editing settings clears the previous Saved message", async () => {
  const { get } = await ready();
  get("#settings-feedback").textContent = "Saved";
  get("#settings-form").listeners.input();
  assert.equal(get("#settings-feedback").textContent, "");
});

test("Send stays beside Stop and Enter sends a follow-up while busy", async () => {
  const { context, get } = await ready();
  context.state.busy = true;
  context.promptInput.value = "Next request";
  context.updateControls();
  assert.equal(context.promptInput.disabled, false);
  assert.equal(get("#send")["aria-label"], "Send message");
  assert.equal(get("#send").disabled, false);
  assert.equal(get("#stop").hidden, false);
  let sent = 0;
  context.projects.enqueue = async () => { sent++; };
  let prevented = false;
  context.promptInput.listeners.keydown({ key: "Enter", preventDefault() { prevented = true; } });
  assert.equal(prevented, true);
  assert.equal(sent, 1);
  assert.equal(context.promptInput.value, "Next request");
  for (const flags of [{ shiftKey: true }, { isComposing: true }]) {
    context.promptInput.listeners.keydown({ key: "Enter", ...flags,
      preventDefault() { throw new Error("Newline or IME must not submit"); } });
  }
  assert.equal(sent, 1);
  context.state.busy = false;
  context.updateControls();
  assert.equal(get("#stop").hidden, true);
});

test("busy follow-up sending respects stopping, media, voice and in-flight states", async () => {
  const { context, get } = await ready();
  context.state.busy = true;
  context.promptInput.value = "Follow-up";
  for (const [object, key, value] of [
    [context.state, "stopping", true], [context.state, "submitting", true],
    [context.state, "uploading", true], [context.projects, "queueing", true],
    [context.features, "recording", true], [context.features, "voiceStarting", true],
    [context.features, "transcribing", true], [context.state, "mode", "image"],
    [context.state, "attachments", [{}]],
  ]) {
    const previous = object[key];
    object[key] = value;
    context.updateControls();
    assert.equal(get("#send").disabled, true, key);
    object[key] = previous;
  }
});

test("mode placeholders return after generation finishes", async () => {
  const { context, get } = await ready();
  get("#mode").value = "agent";
  context.features.modeChanged();
  assert.equal(context.promptInput.placeholder, "Task...");
  context.state.busy = true;
  context.updateControls();
  context.state.busy = false;
  context.updateControls();
  assert.equal(context.promptInput.placeholder, "Task...");
});

test("polling does not clear a pending stop request", async () => {
  const { context } = await ready();
  context.state.busy = true;
  context.state.stopping = true;
  await context.features.renderJob({ state: "running", kind: "agent", phase: "Work", turn: 3, turn_limit: 12 });
  assert.equal(context.state.stopping, true);
  assert.equal(context.state.busy, true);
});

test("unlimited Agent progress never renders a zero denominator", async () => {
  const { context, get } = await ready();
  await context.features.renderJob({ state: "running", kind: "agent", phase: "Work", turn: 300, turn_limit: 0 });
  assert.equal(get("#job-status").textContent, "Work / 300 turns");
  await context.features.renderJob({ state: "running", kind: "agent", phase: "Work", turn: 300, turn_limit: 1000 });
  assert.equal(get("#job-status").textContent, "Work / 300 of 1000 turns");
});

test("quoting selected text preserves an existing next draft", async () => {
  const { context, window } = await ready();
  context.state.busy = true;
  context.promptInput.value = "Please explain:";
  window.getSelection = () => ({ anchorNode: {}, focusNode: {}, toString: () => "selected passage" });
  const article = { querySelector: () => ({ contains: () => true }) };
  context.quoteMessage({ content: "The whole long message" }, article);
  assert.equal(context.promptInput.value, "Please explain:\n\n> selected passage\n\n");
  assert.equal(context.state.drafts.get("new").text, context.promptInput.value);
});

test("accepted agent submission preserves text typed while waiting", async () => {
  const { context } = await ready();
  context.state.chat = { id: "draft-test", messages: [] };
  context.state.mode = "agent";
  context.promptInput.value = "First task";
  let finish;
  context.fetch = () => new Promise((resolve) => { finish = resolve; });
  context.features.renderJob = async () => {};
  const pending = context.features.send();
  await Promise.resolve();
  context.promptInput.value = "Next task";
  finish({ ok: true, json: async () => ({ id: "job", state: "running" }) });
  await pending;
  assert.equal(context.promptInput.value, "Next task");
});

test("a stop during job submission is applied as soon as the job is accepted", async () => {
  const { context } = await ready();
  context.state.chat = { id: "pending-job", messages: [] };
  context.state.mode = "agent";
  context.promptInput.value = "Task";
  let finish;
  const paths = [];
  context.fetch = (url) => {
    paths.push(url);
    if (url.endsWith("/cancel")) return Promise.resolve({ ok: true, json: async () => ({ ok: true }) });
    return new Promise((resolve) => { finish = resolve; });
  };
  context.features.renderJob = async () => {};
  const pending = context.features.send();
  await Promise.resolve();
  context.state.stopping = true;
  finish({ ok: true, json: async () => ({ id: "accepted-job", state: "running" }) });
  await pending;
  assert.deepEqual(paths, ["/api/chats/pending-job/jobs", "/api/jobs/accepted-job/cancel"]);
});

test("job completion unlocks the composer only after saved messages refresh", async () => {
  const { context } = await ready();
  context.state.chat = { id: "finishing", messages: [] };
  context.state.busy = true;
  let finish;
  context.fetch = (url) => url === "/api/chats/finishing" ? new Promise((resolve) => { finish = resolve; })
    : Promise.resolve({ ok: true, json: async () => url === "/api/chats" ? [] : {} });
  const pending = context.features.renderJob({ id: "job", chat_id: "finishing", state: "cancelled", kind: "agent" });
  assert.equal(context.state.busy, true);
  finish({ ok: true, json: async () => ({ id: "finishing", messages: [] }) });
  await pending;
  assert.equal(context.state.busy, false);
  assert.equal(context.features.job, null);
});

test("legacy command output uses recorded tool results, not assistant claims", async () => {
  const { context } = await ready();
  const message = { content: "I ran Python successfully.", workspace: "/workspace", steps: [
    { title: "run_command", detail: JSON.stringify({ argv: ["python3", "hello.py"] }) },
    { title: "Run a command", detail: JSON.stringify(["python3", "hello.py"]) },
    { title: "run_command completed", detail: JSON.stringify({ output: "Hello, World!\n" }) },
  ] };
  const [record] = context.features.commandResults(message);
  assert.equal(record.output, "Hello, World!\n");
  assert.equal(record.state, "recorded");
  assert.equal(record.exit_code, undefined);
  assert.equal(record.pid, undefined);
  assert.equal(record.cwd, "/workspace");
  assert.equal(context.features.commandResults({ content: message.content }).length, 0);
  assert.equal(context.features.commandResults({ ...message, commands: [] }).length, 0);
});

test("incomplete legacy command records remain unknown", async () => {
  const { context } = await ready();
  for (const detail of ['{"output": "truncated', "null", "{}"]) {
    const [record] = context.features.commandResults({ steps: [
      { title: "Run a command", detail: '["python3","hello.py"]' },
      { title: "run_command completed", detail },
    ] });
    assert.equal(record.state, "unknown");
    assert.equal(record.output_recorded, false);
    assert.equal(record.exit_code, undefined);
  }
});

test("command cards preserve output, open details and node identity during updates", async () => {
  const { context, get } = await ready();
  const container = get("#command-fixture");
  const panel = { commandRows: new Map(), querySelector: () => container };
  const command = { id: "one", argv: ["python3", "name with spaces.py"], state: "running", output: "<script>output</script>", pid: 321 };
  context.features.updateCommands(panel, { state: "streaming", commands: [command] });
  const row = panel.commandRows.get("one");
  assert.equal(row.argv.textContent, 'python3 "name with spaces.py"');
  assert.equal(row.output.textContent, "<script>output</script>");
  assert.equal(row.status.textContent, "Running");
  row.details.open = true;
  row.output.scrollTop = 45;
  context.features.updateCommands(panel, { state: "complete", commands: [{ ...command, state: "complete", exit_code: 0 }] });
  assert.equal(panel.commandRows.get("one"), row);
  assert.equal(row.details.open, true);
  assert.equal(row.output.scrollTop, 45);
  assert.equal(row.status.textContent, "Exit 0");
  assert.equal(row.output.hidden, false);
  context.features.updateCommands(panel, { state: "complete", commands: [] });
  assert.equal(container.hidden, true);
  assert.equal(panel.commandRows.size, 0);
});

test("command cards distinguish failures cancellation and unrecorded outcomes", async () => {
  const { context, get } = await ready();
  const panel = { commandRows: new Map(), querySelector: () => get("#command-status-fixture") };
  for (const [command, messageState, expected] of [
    [{ state: "error", exit_code: 7, pid: 123, error: "failure" }, "complete", "Failed (Exit 7)"],
    [{ state: "error", exit_code: 0, pid: 123, error: "output limit" }, "complete", "Failed (Exit 0)"],
    [{ state: "error", exit_code: null, pid: null }, "complete", "Not started"],
    [{ state: "cancelled", exit_code: -15, pid: 123 }, "stopped", "Cancelled"],
    [{ state: "running", exit_code: null, pid: 123 }, "interrupted", "Outcome unknown"],
    [{ state: "starting", exit_code: null, pid: null }, "streaming", "Starting"],
    [{ state: "recorded", output_recorded: true, legacy: true }, "complete", "Recorded completion"],
  ]) {
    context.features.updateCommands(panel, { state: messageState, commands: [{ id: "one", argv: ["python3"], ...command }] });
    const row = panel.commandRows.get("one");
    assert.equal(row.status.textContent, expected);
    if (command.legacy) assert.match(row.evidence.textContent, /exit code and process ID were not saved/);
  }
});

test("queue submission is single flight and preserves a newly typed draft", async () => {
  const { context } = await ready();
  context.state.chat = { id: "queue-test", messages: [] };
  context.state.busy = true;
  context.promptInput.value = "Queued task";
  let finish, requests = 0;
  context.fetch = () => { requests++; return new Promise((resolve) => { finish = resolve; }); };
  const pending = context.projects.enqueue();
  await Promise.resolve();
  await context.projects.enqueue();
  assert.equal(requests, 1);
  context.promptInput.value = "Next unsent draft";
  finish({ ok: true, json: async () => ({ id: "queued" }) });
  await pending;
  assert.equal(context.promptInput.value, "Next unsent draft");
  assert.equal(context.projects.queueing, false);
});

test("file insertion quotes spaces and preserves other composer text", async () => {
  const { context } = await ready();
  context.promptInput.value = "Explain @not";
  context.projects.insert("notes with spaces.txt", "2-5");
  assert.equal(context.promptInput.value, 'Explain @"notes with spaces.txt:2-5" ');
  context.projects.insert("src/main.py");
  assert.equal(context.promptInput.value, 'Explain @"notes with spaces.txt:2-5" @src/main.py ');
});

test("late search results do not overwrite the latest query", async () => {
  const { context, get } = await ready();
  const pending = [];
  context.renderChatList = () => {};
  context.fetch = () => new Promise((resolve) => pending.push(resolve));
  get("#chat-search").value = "old";
  const first = context.refreshChats();
  get("#chat-search").value = "new";
  const second = context.refreshChats();
  pending[1]({ ok: true, json: async () => [{ id: "new" }] });
  await second;
  pending[0]({ ok: true, json: async () => [{ id: "old" }] });
  await first;
  assert.equal(context.state.chats[0].id, "new");
});

test("a queued reply completed between polls is hydrated", async () => {
  const { context } = await ready();
  context.state.chat = { id: "queued-chat", messages: [] };
  context.renderConversation = () => {};
  context.scrollToBottom = () => {};
  context.fetch = async (url) => ({ ok: true, json: async () =>
    url === "/api/jobs" ? [{ id: "fast", kind: "chat", chat_id: "queued-chat", state: "complete" }]
      : url === "/api/chats/queued-chat" ? { id: "queued-chat", messages: [{ id: "reply", job_id: "fast", state: "complete", content: "Saved answer" }] }
      : [] });
  await context.features.tick();
  assert.equal(context.state.chat.messages[0].content, "Saved answer");
});

test("scrolling up slightly pauses follow during generation until returning to latest", async () => {
  const { context, get } = await ready();
  const area = get("#scroll-area");
  area.clientHeight = 400;
  area.scrollHeight = 1000;
  let scrollTop = 0;
  Object.defineProperty(area, "scrollTop", {
    get: () => scrollTop,
    set: (top) => { scrollTop = Math.max(0, Math.min(top, area.scrollHeight - area.clientHeight)); },
  });
  context.state.chat = { id: "reading-chat", messages: [{ id: "old", state: "complete" }] };
  context.scrollToBottom();
  area.scrollTop -= 20;
  area.listeners.scroll();
  assert.equal(context.nearBottom(), false);
  assert.equal(get("#jump-latest").hidden, false);

  context.renderConversation = () => { area.scrollHeight += 100; };
  context.fetch = async () => ({ ok: true, json: async () =>
    ({ id: "reading-chat", messages: [{ id: "old", state: "complete" }] }) });
  const readingTop = area.scrollTop;
  await context.features.renderJob({ id: "job", chat_id: "reading-chat", kind: "agent", state: "running" });
  assert.equal(area.scrollTop, readingTop);

  area.scrollTop = area.scrollHeight - area.clientHeight;
  area.listeners.scroll();
  assert.equal(context.nearBottom(), true);
  assert.equal(get("#jump-latest").hidden, true);
  area.scrollTop -= 15;
  area.listeners.scroll();
  get("#jump-latest").listeners.click();
  assert.equal(context.nearBottom(), true);
});

test("Chat file context stays in the background", async () => {
  const { context } = await ready();
  const article = { querySelector() { throw new Error("Chat must not create an activity panel"); } };
  context.features.updateAgent(article, { job_kind: "chat", workspace: "/private/project",
    steps: [{ title: "write_file" }], changes: [{ path: "result.txt" }] });
  assert.equal(context.projects.decorate, undefined);
});

test("folder opening is pinned to the panel chat and relative directory", async () => {
  const { context, get } = await ready();
  context.projects.chatId = "panel-chat";
  context.projects.directory = "documents";
  context.state.chat = { id: "other-chat", messages: [] };
  let request;
  context.fetch = async (url, options) => {
    request = { url, body: JSON.parse(options.body) };
    return { ok: true, json: async () => ({ ok: true }) };
  };
  await context.projects.reveal();
  assert.equal(request.url, "/api/chats/panel-chat/open-folder");
  assert.deepEqual(request.body, { path: "documents" });
  assert.equal(get("#project-reveal").disabled, false);
});

test("folder opening is single-flight and recovers from launcher errors", async () => {
  const { context, get } = await ready();
  context.projects.chatId = "folder";
  let finish, calls = 0;
  context.fetch = async () => { calls++; return new Promise((resolve) => { finish = resolve; }); };
  const pending = context.projects.reveal();
  await context.projects.reveal();
  assert.equal(calls, 1);
  assert.equal(get("#project-reveal").disabled, true);
  finish({ ok: true, json: async () => ({ ok: true }) });
  await pending;
  context.fetch = async () => ({ ok: false, status: 503, json: async () => ({ error: "File browser unavailable" }) });
  await assert.rejects(context.projects.reveal(), /File browser unavailable/);
  assert.equal(context.projects.revealing, false);
  assert.equal(get("#project-reveal").disabled, false);
});

test("late folder listings cannot replace the latest navigation", async () => {
  const { context, get } = await ready();
  context.projects.chatId = "files";
  const pending = [];
  context.fetch = () => new Promise((resolve) => pending.push(resolve));
  const first = context.projects.files("documents"), second = context.projects.files("outputs");
  pending[1]({ ok: true, json: async () => ({ path: "outputs", files: [] }) });
  await second;
  pending[0]({ ok: true, json: async () => ({ path: "documents", files: [] }) });
  await first;
  assert.equal(context.projects.directory, "outputs");
  assert.equal(get("#project-path").textContent, "outputs");
});

test("changing chats while Project loads does not open a stale panel", async () => {
  const { context } = await ready();
  context.state.chat = { id: "old", messages: [] };
  let finish;
  context.fetch = () => new Promise((resolve) => { finish = resolve; });
  const pending = context.projects.open();
  await Promise.resolve();
  context.state.chat = { id: "new", messages: [] };
  finish({ ok: true, json: async () => ({ workspace: "/old" }) });
  await pending;
  assert.equal(context.projects.chatId, null);
  assert.equal(context.projects.opening, false);
});
