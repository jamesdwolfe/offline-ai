"use strict";

const projects = {
  ready: false, chatId: null, data: null, directory: ".", preview: null, queueing: false,
  searchVersion: 0, suggestionVersion: 0, queueSignature: "", checkpointSignature: "",
  filesVersion: 0, opening: false, revealing: false,
  changesSignature: "", outputSignature: "", memoryHash: "", undoing: false,

  init() {
    this.ready = true;
    $("#open-project").addEventListener("click", () => safely(() => this.open()));
    $("#project-reveal").addEventListener("click", () => safely(() => this.reveal()));
    $("#close-project").addEventListener("click", () => $("#project-dialog").close());
    $("#project-dialog").addEventListener("input", () => { $("#project-feedback").textContent = ""; });
    $("#close-file-preview").addEventListener("click", () => $("#file-preview").close());
    $("#run-project-python").addEventListener("click", () => safely(async () => {
      if (!this.preview || !canInteract() || !$("#project-dialog").open) return;
      const path = this.preview.path;
      $("#file-preview").close();
      await this.startJob("run-python", { path });
    }));
    $("#project-refresh").addEventListener("click", () => safely(() => this.files(this.directory)));
    $("#project-up").addEventListener("click", () => safely(() => this.files(this.directory.split("/").slice(0, -1).join("/") || ".")));
    const tabs = [...document.querySelectorAll("[data-project-tab]")];
    for (const [index, tab] of tabs.entries()) {
      tab.id = `project-tab-${tab.dataset.projectTab}`;
      tab.setAttribute("aria-controls", `project-panel-${tab.dataset.projectTab}`);
      tab.addEventListener("click", () => this.tab(tab.dataset.projectTab));
      tab.addEventListener("keydown", (event) => {
        const next = event.key === "ArrowRight" ? (index + 1) % tabs.length
          : event.key === "ArrowLeft" ? (index + tabs.length - 1) % tabs.length
          : event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1 : null;
        if (next !== null) { event.preventDefault(); this.tab(tabs[next].dataset.projectTab); tabs[next].focus(); }
      });
    }
    for (const panel of document.querySelectorAll("[data-project-panel]")) {
      panel.id = `project-panel-${panel.dataset.projectPanel}`;
      panel.setAttribute("role", "tabpanel");
      panel.setAttribute("aria-labelledby", `project-tab-${panel.dataset.projectPanel}`);
    }
    $("#project-save").addEventListener("click", () => safely(async () => {
      $("#project-feedback").textContent = "Saving...";
      this.data = { ...this.data, ...await this.post("project", {
        workspace: $("#project-workspace").value, instructions: $("#project-instructions").value }) };
      const current = await json(`/api/chats/${this.chatId}/project`);
      this.data = current;
      this.memoryHash = current.memory?.sha256 || "";
      $("#project-memory").value = current.memory?.content || "";
      $("#project-feedback").textContent = "Saved";
      await this.files(".");
    }));
    $("#project-save-memory").addEventListener("click", () => safely(async () => {
      const memory = await this.post("memory", { content: $("#project-memory").value, sha256: this.memoryHash });
      this.memoryHash = memory.sha256;
      $("#project-feedback").textContent = "Memory saved";
    }));
    $("#project-choose-folder").addEventListener("click", () => safely(async () => {
      if (!features.bridge()) { $("#project-workspace").focus(); return; }
      const path = await features.bridge().postMessage({ action: "choose_folder" });
      if (path) { $("#project-workspace").value = path; $("#project-feedback").textContent = ""; }
    }));
    $("#project-copy-folder").addEventListener("click", () => safely(() => copyText(this.data.workspace)));
    $("#project-detect-checks").addEventListener("click", () => safely(async () => {
      const checks = await this.post("check-suggestions", {});
      $("#project-check-config").value = JSON.stringify(checks, null, 2);
      $("#project-feedback").textContent = checks.length ? "Detected. Review and save." : "No known checks found. Enter a command.";
    }));
    $("#project-save-checks").addEventListener("click", () => safely(async () => {
      let checks, artifacts;
      try {
        checks = JSON.parse($("#project-check-config").value || "[]");
        artifacts = JSON.parse($("#project-artifacts").value || "[]");
      } catch { throw new Error("Checks and expected outputs must be JSON arrays."); }
      $("#project-feedback").textContent = "Saving...";
      this.data = { ...this.data, ...await this.post("project", { checks, artifacts, auto_checks: $("#project-auto-checks").checked }) };
      $("#project-feedback").textContent = "Saved";
    }));
    $("#project-run-checks").addEventListener("click", () => safely(() => this.startJob("checks", {})));
    $("#project-create-file").addEventListener("click", () => safely(async () => {
      await this.post("project-file", { path: $("#project-new-path").value, content: $("#project-new-content").value });
      $("#project-new-content").value = "";
      await this.files(this.directory);
    }));
    $("#project-create-folder").addEventListener("click", () => safely(async () => {
      await this.post("folder", { path: $("#project-new-path").value });
      await this.files(this.directory);
    }));
    $("#project-import").addEventListener("click", () => $("#project-import-input").click());
    $("#project-import-input").addEventListener("change", () => safely(async () => {
      const file = $("#project-import-input").files[0];
      if (!file) return;
      await this.post("project-file", { path: (this.directory === "." ? "" : this.directory + "/") + file.name,
        data: (await readDataURL(file)).split(",")[1], name: file.name });
      $("#project-import-input").value = "";
      await this.files(this.directory);
    }));
    $("#insert-file-reference").addEventListener("click", () => {
      const range = $("#file-reference-range").value.trim();
      if (range && !/^[1-9]\d*(?:-[1-9]\d*)?$/.test(range)) { toast("Use a range such as 1-100."); return; }
      this.insert(this.preview.path, range);
      $("#file-preview").close();
      $("#project-dialog").close();
      promptInput.focus();
    });
    $("#chat-search").addEventListener("input", () => {
      clearTimeout(this.searchTimer);
      this.searchTimer = setTimeout(() => safely(refreshChats), 180);
    });
    promptInput.addEventListener("input", () => {
      clearTimeout(this.suggestionTimer);
      this.suggestionTimer = setTimeout(() => this.suggest().catch(() => { $("#file-suggestions").hidden = true; }), 150);
    });
  },

  controls() {
    if (state.busy) $("#send").disabled = !this.canEnqueue();
    if (this.queueing) $("#send").disabled = true;
  },

  canEnqueue() {
    return state.busy && ["chat", "agent"].includes(state.mode) && !this.queueing
      && !state.submitting && !state.uploading && !state.stopping
      && !features.recording && !features.transcribing && !features.voiceStarting
      && !!promptInput.value.trim() && !state.attachments.length;
  },

  tab(name) {
    for (const tab of document.querySelectorAll("[data-project-tab]")) {
      tab.setAttribute("aria-selected", String(tab.dataset.projectTab === name));
      tab.tabIndex = tab.dataset.projectTab === name ? 0 : -1;
    }
    for (const panel of document.querySelectorAll("[data-project-panel]")) panel.hidden = panel.dataset.projectPanel !== name;
  },

  async post(action, body, chatId = null) {
    const id = chatId || ($("#project-dialog").open ? this.chatId : null) || (await ensureChat()).id;
    return json(`/api/chats/${id}/${action}`, { method: "POST", body });
  },

  async open() {
    if (this.opening) return;
    this.opening = true;
    try {
      const chat = await ensureChat();
      const data = await json(`/api/chats/${chat.id}/project`);
      if (state.chat?.id !== chat.id) return;
      this.chatId = chat.id;
      this.data = data;
      $("#project-workspace").value = data.workspace;
      $("#project-instructions").value = data.instructions;
      $("#project-check-config").value = JSON.stringify(data.checks, null, 2);
      $("#project-artifacts").value = JSON.stringify(data.artifacts || [], null, 2);
      $("#project-memory").value = data.memory?.content || "";
      this.memoryHash = data.memory?.sha256 || "";
      $("#project-auto-checks").checked = data.auto_checks;
      $("#project-reveal").textContent = features.platform === "darwin" ? "Show in Finder"
        : features.platform === "win32" ? "Open in Explorer" : "Open folder";
      $("#project-feedback").textContent = "";
      this.queueSignature = ""; this.checkpointSignature = ""; this.changesSignature = ""; this.outputSignature = "";
      this.renderRecords();
      for (const details of $("#project-dialog").querySelectorAll("details")) details.open = false;
      $("#project-files").replaceChildren(element("p", "project-empty", "Loading files..."));
      $("#project-path").textContent = "Files";
      $("#project-up").disabled = true;
      this.directory = ".";
      this.tab("files");
      if (!$("#project-dialog").open) $("#project-dialog").showModal();
      updateControls();
      try { await this.files("."); }
      catch (error) {
        $("#project-files").replaceChildren(element("p", "project-empty", "Folder unavailable"));
        $("#project-feedback").textContent = error.message;
      }
    } finally { this.opening = false; }
  },

  async reveal() {
    if (this.revealing || !this.chatId) return;
    this.revealing = true;
    $("#project-reveal").disabled = true;
    $("#project-feedback").textContent = "";
    try {
      await this.post("open-folder", { path: this.directory }, this.chatId);
    } finally {
      this.revealing = false;
      $("#project-reveal").disabled = false;
    }
  },

  async files(path) {
    const chatId = this.chatId, version = ++this.filesVersion;
    const result = await this.post("files", { path }, chatId);
    if (version !== this.filesVersion || this.chatId !== chatId) return;
    this.directory = result.path;
    $("#project-path").textContent = result.path === "." ? "Files" : result.path;
    $("#project-path").title = result.path;
    $("#project-up").disabled = result.path === ".";
    const list = $("#project-files");
    list.replaceChildren();
    for (const file of result.files) {
      const row = element("div", "project-file-row");
      const name = file.path.split("/").pop();
      const open = element("button", "project-file-open");
      open.type = "button";
      open.setAttribute("aria-label", name);
      open.append(icon(file.directory ? "folder" : "file"), element("span", "", name));
      open.addEventListener("click", () => safely(() => file.directory ? this.files(file.path) : this.showFile(file.path)));
      row.append(open);
      if (!file.directory) {
        row.append(element("small", "project-file-size", formatBytes(file.size)));
        const reference = element("button", "text-button", "@");
        reference.setAttribute("aria-label", `Reference ${file.path}`);
        reference.addEventListener("click", () => { this.insert(file.path); $("#project-dialog").close(); promptInput.focus(); });
        row.append(reference);
      }
      list.append(row);
    }
    if (!result.files.length) list.append(element("p", "project-empty", "Empty folder"));
    if (result.limited) list.append(element("p", "setting-note", "Showing the first 200 entries."));
  },

  async showFile(path) {
    const reference = await this.post("reference", { path, preview: true });
    this.showReference(reference);
  },

  showReference(reference) {
    this.preview = reference;
    $("#file-preview-title").textContent = reference.path;
    $("#file-preview-content").textContent = reference.content;
    $("#file-preview-info").textContent = `Lines ${reference.start_line}-${reference.end_line}`
      + (reference.truncated ? " / more lines available" : "");
    $("#file-preview-info").title = `SHA-256: ${reference.sha256}`;
    $("#file-reference-range").value = reference.start_line && reference.end_line ? `${reference.start_line}-${reference.end_line}` : "";
    $("#run-project-python").hidden = !/\.py$/i.test(reference.path)
      || !$("#project-dialog").open || reference.workspace !== this.data?.workspace;
    $("#file-preview").showModal();
  },

  insert(path, range = "") {
    ++this.suggestionVersion;
    const value = path + (range ? ":" + range : "");
    const token = "@" + (/\s/.test(value) ? `"${value}"` : value);
    const match = promptInput.value.match(/(?:^|\s)@([^\s"]*)$/);
    promptInput.value = match ? promptInput.value.slice(0, promptInput.value.length - match[1].length - 1) + token + " "
      : promptInput.value + (promptInput.value && !/\s$/.test(promptInput.value) ? " " : "") + token + " ";
    $("#file-suggestions").hidden = true;
    resizePrompt(); saveDraft();
  },

  async suggest() {
    const version = ++this.suggestionVersion;
    const text = promptInput.value;
    const match = promptInput.value.match(/(?:^|\s)@([^\s"]*)$/);
    if (!match || !state.chat || !["chat", "agent"].includes(state.mode)) { $("#file-suggestions").hidden = true; return; }
    const chatId = state.chat.id, query = match[1], index = query.lastIndexOf("/");
    const path = index < 0 ? "." : query.slice(0, index), prefix = query.slice(index + 1).toLowerCase();
    const result = await json(`/api/chats/${chatId}/files`, { method: "POST", body: { path } });
    if (version !== this.suggestionVersion || state.chat?.id !== chatId || promptInput.value !== text) return;
    const list = $("#file-suggestions");
    list.replaceChildren();
    for (const file of result.files.filter((f) => !f.directory && f.path.split("/").pop().toLowerCase().startsWith(prefix)).slice(0, 6)) {
      const button = element("button", "text-button", file.path);
      button.type = "button";
      button.addEventListener("click", () => { this.insert(file.path); promptInput.focus(); });
      list.append(button);
    }
    list.hidden = !list.children.length;
  },

  async enqueue() {
    if (!this.canEnqueue()) return;
    this.queueing = true; this.controls();
    const content = promptInput.value, kind = state.mode;
    const signature = JSON.stringify([state.chat?.id, content, kind]);
    if (this.queueRequest?.signature !== signature) {
      this.queueRequest = { signature, id: globalThis.crypto?.randomUUID?.() || `queue-${Date.now()}-${Math.random().toString(36).slice(2)}` };
    }
    try {
      await this.post("queue", { content, kind, request_id: this.queueRequest.id });
      this.queueRequest = null;
      if (promptInput.value === content) promptInput.value = "";
      resizePrompt(); saveDraft();
      toast("Message sent");
      await this.tick();
    } finally { this.queueing = false; updateControls(); }
  },

  async startJob(action, body, chatId = null) {
    if (!canInteract() || chatId && state.chat?.id !== chatId) return;
    state.busy = true; state.submitting = true; updateControls();
    try {
      features.job = await this.post(action, body, chatId);
      state.submitting = false;
      if (state.stopping) await json(`/api/jobs/${features.job.id}/cancel`, { method: "POST", body: {} });
      if (features.job.chat_id && state.chat?.id !== features.job.chat_id) {
        state.chat = await json(`/api/chats/${features.job.chat_id}`);
      }
      $("#project-dialog").close();
      await features.renderJob(features.job);
    } catch (error) {
      state.busy = false; state.submitting = false; state.stopping = false;
      updateControls(); throw error;
    }
  },

  async tick() {
    if (!this.ready || !this.chatId || !$("#project-dialog").open) return;
    const chatId = this.chatId;
    const data = await json(`/api/chats/${chatId}/project`);
    if (this.chatId !== chatId) return;
    this.data = data;
    this.renderRecords();
  },

  renderChanges() {
    const changes = this.data.changes || [], signature = JSON.stringify(changes);
    if (signature === this.changesSignature) return;
    this.changesSignature = signature;
    const list = $("#project-changes"), chatId = this.chatId;
    list.replaceChildren();
    for (const change of changes) {
      const row = element("div", "project-record");
      row.append(element("p", "", change.path), element("small", "",
        change.undo_state === "complete" ? "Undone" : `${change.action} / +${change.added} -${change.removed}`));
      if (change.undoable) {
        const body = { message_id: change.message_id, path: change.path };
        const review = element("button", "text-button", "Diff");
        review.type = "button";
        const diff = element("pre", "file-preview-content");
        diff.hidden = true;
        review.addEventListener("click", () => safely(async () => {
          if (!diff.hidden) { diff.hidden = true; return; }
          review.disabled = true;
          try {
            const result = await this.post("change-preview", body, chatId);
            diff.textContent = (result.conflict ? "Current file differs from this response.\n" : "")
              + (result.diff || "No content difference.") + (result.limited ? "\n[Diff truncated]" : "");
            diff.hidden = false;
          } finally { review.disabled = false; }
        }));
        row.append(review);
        if (change.undo_state !== "complete") {
          const undo = element("button", "text-button", "Undo");
          undo.type = "button";
          undo.setAttribute("data-requires-idle", "");
          undo.disabled = state.busy;
          undo.addEventListener("click", () => safely(async () => {
            if (!canInteract() || this.undoing) return;
            this.undoing = true; undo.disabled = true;
            try {
              await this.post("undo-file", body, chatId);
              if (this.chatId === chatId) {
                await this.tick();
                await this.files(this.directory);
                $("#project-feedback").textContent = "File change undone";
              }
            } finally { this.undoing = false; undo.disabled = state.busy; }
          }));
          row.append(undo);
        }
        row.append(diff);
      }
      list.append(row);
    }
    if (!changes.length) list.append(element("p", "project-empty", "No recorded file changes"));
  },

  renderRecords() {
    this.renderChanges();
    const outputs = this.data.output_checks || [], outputSignature = JSON.stringify(outputs);
    if (outputSignature !== this.outputSignature) {
      this.outputSignature = outputSignature;
      const list = $("#project-output-results");
      list.replaceChildren();
      for (const check of outputs) {
        const row = element("p", "setting-note", `${check.path}: ${check.state}`);
        row.title = check.error || `Content SHA-256: ${check.sha256}`;
        if (check.error) row.append(element("span", "", ` / ${check.error}`));
        list.append(row);
      }
    }
    const queues = this.data.queue || [], checkpoints = this.data.checkpoints || [];
    const queueSignature = JSON.stringify(queues);
    if (queueSignature !== this.queueSignature) {
      this.queueSignature = queueSignature;
      const list = $("#project-queue");
      list.replaceChildren();
      const active = queues.filter((item) => ["queued", "paused", "starting", "running"].includes(item.state));
      const recent = queues.filter((item) => !active.includes(item)).slice(-10);
      for (const item of [...active, ...recent]) {
        const row = element("div", "project-record");
        row.append(element("p", "", item.content), element("small", "", `${item.kind} / ${item.state}`));
        if (item.error) row.append(element("p", "setting-note", item.error));
        if (["queued", "paused"].includes(item.state)) {
          for (const [label, action] of [["Edit", "edit"], [item.state === "paused" ? "Resume" : "Pause", item.state === "paused" ? "resume" : "pause"], ["Remove", "cancel"]]) {
            const button = element("button", "text-button", label);
            button.addEventListener("click", () => safely(async () => {
              const content = action === "edit" ? window.prompt("Edit queued message", item.content) : undefined;
              if (content === null) return;
              await this.post(`queue/${item.id}`, { action, ...(content !== undefined ? { content } : {}) });
              await this.tick();
            }));
            row.append(button);
          }
        }
        list.append(row);
      }
      if (!queues.length) list.append(element("p", "setting-note", "No queued messages."));
    }
    const signature = JSON.stringify(checkpoints);
    if (signature !== this.checkpointSignature) {
      this.checkpointSignature = signature;
      const list = $("#project-checkpoints");
      list.replaceChildren();
      for (const checkpoint of checkpoints) {
        const row = element("div", "project-record");
        row.append(element("p", "", `${checkpoint.phase} / ${new Date(checkpoint.created * 1000).toLocaleString()}`));
        row.append(element("small", "", checkpoint.pending ? `${checkpoint.pending.tool}: outcome may be unknown` : "Recorded state"));
        const button = element("button", "text-button", "Continue from checkpoint");
        button.dataset.requiresIdle = ""; button.disabled = !canInteract();
        button.addEventListener("click", () => safely(() => this.startJob("jobs", {
          kind: "agent", checkpoint_id: checkpoint.id,
          content: "Continue from the selected checkpoint. Inspect current files and recorded outcomes first. Do not repeat completed actions or replay uncertain commands.",
        })));
        row.append(button); list.append(row);
      }
      if (!checkpoints.length) list.append(element("p", "setting-note", "No checkpoints yet."));
    }
  },
};
