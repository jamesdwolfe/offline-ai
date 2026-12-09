"use strict";

function formatBytes(value) {
  if (!Number.isFinite(value) || value < 0) return "";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let index = 0;
  while (value >= 1000 && index < units.length - 1) { value /= 1000; index++; }
  return `${value.toFixed(index && value < 10 ? 1 : 0)} ${units[index]}`;
}

function formatDuration(value) {
  const seconds = Math.ceil(Math.max(0, value));
  if (seconds < 60) return `${seconds}s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m${seconds % 60 ? ` ${seconds % 60}s` : ""}`;
  return `${Math.floor(seconds / 3600)}h ${Math.floor(seconds % 3600 / 60)}m`;
}

const features = {
  job: null, timer: null, recording: false, voice: null, voicePrefix: "",
  finished: new Set(), ready: false,
  settingsPanel: "models", downloadJobs: [], downloadRows: new Map(), cancelling: new Set(),

  async init(bootstrap) {
    this.ready = true;
    this.platform = bootstrap.platform || "";
    const tabs = [...document.querySelectorAll("[data-settings-tab]")];
    for (const [index, tab] of tabs.entries()) {
      tab.addEventListener("click", () => this.selectSettings(tab.dataset.settingsTab));
      tab.addEventListener("keydown", (event) => {
        const next = event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1
          : event.key === "ArrowRight" ? (index + 1) % tabs.length
          : event.key === "ArrowLeft" ? (index + tabs.length - 1) % tabs.length : null;
        if (next === null) return;
        event.preventDefault();
        this.selectSettings(tabs[next].dataset.settingsTab);
        tabs[next].focus();
      });
    }
    $("#downloads-overview").addEventListener("click", () => this.selectSettings("downloads"));
    $("#recommended-models").append(new Option("Choose a model", ""));
    for (const model of bootstrap.recommended_models) {
      $("#recommended-models").append(new Option(model.name, model.repository));
    }
    $("#recommended-models").addEventListener("change", (event) => { $("#model-repository").value = event.target.value; });
    $("#mode").addEventListener("change", () => this.modeChanged());
    $("#refresh-models").addEventListener("click", () => safely(() => this.models()));
    $("#browse-models").addEventListener("click", () => safely(() => this.browse()));
    $("#download-selected").addEventListener("click", () => safely(async () => {
      if (!confirm("Download selected files? Check the model license first.")) return;
      const job = await json("/api/models/download", { method: "POST", body: {
        repository: $("#model-repository").value, filename: $("#download-model").value,
        projector: $("#download-projector").value,
      } });
      this.showDownload(job);
      await this.tick();
    }));
    $("#import-model").addEventListener("click", () => safely(async () => {
      let path = $("#import-model-path").value.trim();
      if (!path && this.bridge()) path = await this.bridge().postMessage({ action: "choose_file" });
      if (!path) { $("#import-model-path").focus(); return; }
      await json("/api/models/import", { method: "POST", body: { path } });
      $("#import-model-path").value = "";
      await this.models();
    }));
    $("#choose-workspace").addEventListener("click", () => safely(async () => {
      if (!this.bridge()) { $("#settings-form").elements.namedItem("agent_workspace").focus(); return; }
      const path = await this.bridge().postMessage({ action: "choose_folder" });
      if (path) $("#settings-form").elements.namedItem("agent_workspace").value = path;
    }));
    for (const [id, kind] of [["install-media", "comfy"], ["install-image-model", "image"],
      ["install-video-model", "video"], ["install-voice", "voice"]]) {
      $(`#${id}`).addEventListener("click", () => safely(async () => {
        const notices = { comfy: "Install ComfyUI and Python packages? May use Homebrew on Mac.",
          image: "Download SDXL (~7 GB)? License: Open RAIL++-M.",
          video: "Download Wan (~14.5 GB)? License: Apache-2.0.",
          voice: "Set up local Whisper (~150 MB model)? May install whisper.cpp on Mac." };
        if (!confirm(notices[kind])) return;
        if (!(await saveSettings())) return;
        const job = await json("/api/engines/install", { method: "POST", body: { kind } });
        this.showDownload(job);
        await this.tick();
      }));
    }
    for (const action of ["start", "stop"]) {
      $(`#${action}-media`).addEventListener("click", () => safely(async () => {
        if (action === "start" && this.mediaStarting) return;
        if (action === "start" && !(await saveSettings())) return;
        await json(`/api/media/${action}`, { method: "POST", body: {} });
        this.mediaStarting = action === "start" ? Date.now() : 0;
        $("#media-feedback").textContent = action === "start" ? "Starting ComfyUI..." : "Stopped.";
      }));
    }
    $("#refresh-media").addEventListener("click", () => safely(async () => {
      if (await saveSettings()) await this.mediaCatalog();
    }));
    $("#microphone").addEventListener("click", () => safely(() => this.toggleVoice()));
    window.addEventListener("offline-ai-voice", (event) => {
      const detail = event.detail;
      if (!detail || typeof detail !== "object") return;
      if (typeof detail.text === "string" && (this.recording || this.voiceStarting)) {
        promptInput.value = this.voicePrefix + detail.text;
        resizePrompt();
      }
      if (detail.error) toast(detail.error);
      if (detail.done || detail.error) { this.recording = false; updateControls(); }
    });
    window.addEventListener("pagehide", () => this.releaseRecorder());
    this.modeChanged();
    await this.models();
    await this.tick();
    this.timer = setInterval(() => this.tick().catch(() => {}), 1800);
  },

  bridge() { return window.webkit?.messageHandlers?.offlineAI || window.offlineAIDesktop; },

  selectSettings(name) {
    if (!["models", "chat", "agent", "media", "voice", "downloads", "system"].includes(name)) return;
    this.settingsPanel = name;
    for (const tab of document.querySelectorAll("[data-settings-tab]")) {
      const selected = tab.dataset.settingsTab === name;
      tab.setAttribute("aria-selected", String(selected));
      tab.tabIndex = selected ? 0 : -1;
      if (selected) tab.scrollIntoView({ block: "nearest", inline: "nearest" });
    }
    for (const panel of document.querySelectorAll("[data-settings-panel]")) {
      panel.hidden = panel.dataset.settingsPanel !== name;
    }
    $("#settings-dialog .dialog-body").scrollTop = 0;
    this.downloadOverview();
  },

  revealSetting(input) {
    const panel = input.closest("[data-settings-panel]");
    if (panel) this.selectSettings(panel.dataset.settingsPanel);
    for (let parent = input.parentElement; parent; parent = parent.parentElement) {
      if (parent.tagName === "DETAILS") parent.open = true;
    }
  },

  showDownload(job) {
    this.renderDownloads([job, ...this.downloadJobs.filter((item) => item.id !== job.id)]);
    this.selectSettings("downloads");
  },

  downloadInfo(job, now = Date.now() / 1000) {
    const terminal = ["complete", "error", "cancelled", "interrupted"].includes(job.state);
    const phase = job.download_phase || (/^Verifying/.test(job.stage || "") ? "verifying"
      : /^Downloading/.test(job.stage || "") ? "downloading"
      : /Installing|dependencies/.test(job.stage || "") ? "installing" : "preparing");
    const known = Number.isFinite(job.total) && job.total > 0 && Number.isFinite(job.received);
    const stale = phase === "downloading" && known && Number.isFinite(job.updated) && now - job.updated > 10;
    const statuses = { complete: "Complete", error: "Failed", cancelled: "Cancelled", interrupted: "Interrupted" };
    const status = statuses[job.state] || (stale ? "Waiting for data" : {
      preparing: "Preparing", connecting: "Connecting", downloading: "Downloading",
      verifying: "Verifying", installing: "Installing", ready: "Finishing",
    }[phase] || "Working");
    let fraction = job.state === "complete" ? 1 : Number.isFinite(job.progress) ? job.progress
      : known && phase === "downloading" ? job.received / job.total : null;
    if (!terminal && ["preparing", "connecting", "verifying", "installing"].includes(phase)) fraction = null;
    if (terminal && fraction === null) fraction = 0;
    if (fraction !== null) fraction = Math.max(0, Math.min(1, fraction));
    const percent = fraction !== null && (!terminal || job.state === "complete") ? `${Math.floor(fraction * 100)}%` : "";
    const parts = [];
    if (known) parts.push(`${formatBytes(job.received)} / ${formatBytes(job.total)}`);
    if (!terminal && !stale && phase === "downloading" && Number.isFinite(job.speed) && job.speed > 0) {
      parts.push(`${formatBytes(job.speed)}/s`);
      if (Number.isFinite(job.eta) && job.eta > 0) parts.push(`${formatDuration(job.eta)} left`);
    }
    return { terminal, status, fraction, percent, meta: parts.join("  |  "),
      file: `${job.file_count > 1 && job.file_index > 0 ? `File ${job.file_index} of ${job.file_count} - ` : ""}${job.file_name || ""}` };
  },

  downloadOverview() {
    const active = this.downloadJobs.filter((job) => !this.downloadInfo(job).terminal);
    $("#download-count").hidden = !active.length;
    $("#download-count").textContent = active.length ? String(active.length) : "";
    $("#downloads-overview").hidden = !active.length || this.settingsPanel === "downloads";
    if (!active.length) return;
    const job = active[0], info = this.downloadInfo(job);
    const position = job.file_count > 1 && job.file_index > 0 ? ` (${job.file_index}/${job.file_count})` : "";
    $("#download-overview-label").textContent = `${modelLabel(job.label)}${position}${active.length > 1 ? ` +${active.length - 1}` : ""}`;
    $("#download-overview-value").textContent = info.percent || info.status;
    const progress = $("#download-overview-progress");
    if (info.fraction === null) progress.removeAttribute("value");
    else progress.value = info.fraction;
    progress.setAttribute("aria-valuetext", `${info.status} ${info.percent}`.trim());
  },

  renderDownloads(jobs) {
    this.downloadJobs = jobs;
    const active = jobs.filter((job) => !this.downloadInfo(job).terminal);
    const shown = [...active, ...jobs.filter((job) => this.downloadInfo(job).terminal).slice(0, 8)];
    const ids = new Set(shown.map((job) => job.id)), list = $("#job-list");
    for (const [id, row] of this.downloadRows) {
      if (!ids.has(id)) { row.card.remove(); this.downloadRows.delete(id); this.cancelling.delete(id); }
    }
    $("#downloads-empty").hidden = !!shown.length;
    shown.forEach((job, index) => {
      let row = this.downloadRows.get(job.id);
      if (!row) {
        const card = element("article", "download-card");
        card.dataset.jobId = job.id;
        const heading = element("div", "download-heading");
        const title = element("strong", "download-title"), value = element("strong", "download-value");
        heading.append(title, value);
        const status = element("div", "download-status");
        const file = element("div", "download-file");
        const progress = element("progress", "download-progress"); progress.max = 1;
        const bottom = element("div", "download-bottom"), meta = element("span", "download-meta");
        const cancel = element("button", "text-button", "Cancel"); cancel.type = "button";
        cancel.addEventListener("click", () => safely(async () => {
          this.cancelling.add(job.id);
          cancel.disabled = true;
          cancel.textContent = "Cancelling";
          try { await json(`/api/jobs/${job.id}/cancel`, { method: "POST", body: {} }); }
          catch (error) { this.cancelling.delete(job.id); cancel.disabled = false; cancel.textContent = "Cancel"; throw error; }
          await this.tick();
        }));
        bottom.append(meta, cancel);
        const error = element("p", "download-error");
        const details = element("details", "download-details"), log = element("pre");
        details.append(element("summary", "", "Details"), log);
        card.append(heading, status, file, progress, bottom, error, details);
        row = { card, title, value, status, file, progress, meta, cancel, error, details, log };
        this.downloadRows.set(job.id, row);
      }
      const info = this.downloadInfo(job);
      if (info.terminal) this.cancelling.delete(job.id);
      row.card.dataset.state = job.state;
      row.title.textContent = modelLabel(job.label);
      row.title.title = job.label;
      row.value.textContent = info.percent;
      row.status.textContent = this.cancelling.has(job.id) ? "Cancelling" : info.status;
      row.file.textContent = info.file; row.file.hidden = !info.file;
      row.progress.setAttribute("aria-label", `${job.file_name || job.label} progress`);
      row.progress.setAttribute("aria-valuetext", `${info.status} ${info.percent}`.trim());
      if (info.fraction === null) row.progress.removeAttribute("value");
      else row.progress.value = info.fraction;
      row.meta.textContent = info.meta;
      row.cancel.hidden = info.terminal;
      row.cancel.disabled = this.cancelling.has(job.id);
      row.cancel.textContent = this.cancelling.has(job.id) ? "Cancelling" : "Cancel";
      row.error.textContent = (job.error || job.warning || "").split("\n")[0];
      row.error.hidden = !row.error.textContent;
      const detail = [job.error, job.warning, job.log].filter(Boolean).join("\n\n");
      row.details.hidden = !detail;
      if (row.log.textContent !== detail) row.log.textContent = detail;
      // Keep focused Cancel buttons and expanded details intact between polls.
      if (list.children[index] !== row.card) list.insertBefore(row.card, list.children[index] || null);
    });
    this.downloadOverview();
  },

  controls() {
    if (!this.ready) return;
    $("#mode").disabled = state.busy || state.uploading || this.recording || this.transcribing || this.voiceStarting;
    $("#microphone").disabled = state.busy || state.uploading || this.transcribing || this.voiceStarting;
    promptInput.readOnly = this.recording || this.voiceStarting;
    $("#microphone").classList.toggle("recording", this.recording);
    $("#microphone").setAttribute("aria-label", this.recording ? "Stop dictation" : "Start dictation");
    $("#microphone").title = this.recording ? "Stop dictation" : "Dictate on this device";
    if (["image", "video"].includes(state.mode)) $("#attach").disabled = true;
    if (this.recording || this.voiceStarting) {
      $("#send").disabled = true;
      $("#new-chat").disabled = true;
      document.querySelectorAll(".chat-open, .delete-chat").forEach((node) => { node.disabled = true; });
    }
    if (this.transcribing) $("#send").disabled = true;
  },

  modeChanged() {
    state.mode = $("#mode").value;
    $("#media-options").hidden = !["image", "video"].includes(state.mode);
    $("#video-frames-label").hidden = state.mode !== "video";
    this.placeholder = { chat: "Message...", agent: "Task...", image: "Prompt...", video: "Prompt..." }[state.mode];
    if (state.mode === "video") $("#media-height").value = "320";
    for (const selector of ["#media-width", "#media-height"]) {
      const input = $(selector);
      for (const option of input.options) option.disabled = state.mode === "video" && Number(option.value) > 832;
      if (state.mode === "video" && Number(input.value) > 832) input.value = "512";
    }
    updateControls();
    updateRuntimeControls();
  },

  async models() {
    const models = await json("/api/models");
    const list = $("#local-models");
    list.replaceChildren();
    for (const model of models) {
      const row = element("div", "library-row");
      const label = element("div");
      label.append(element("strong", "", modelLabel(model.name)),
        element("small", "", `${formatBytes(model.size)}${model.projector ? " / Vision" : ""}${!model.available ? " / Missing" : ""}`));
      const select = element("button", "secondary-button", model.selected ? "Selected" : "Use");
      select.type = "button";
      select.disabled = !model.available || state.busy;
      select.addEventListener("click", () => safely(async () => {
        select.disabled = true;
        try {
          this.applySettings(await json("/api/models/select", { method: "POST", body: { id: model.id } }));
          for (const name of ["model_path", "projector_path"]) {
            $("#settings-form").elements.namedItem(name).value = state.settings[name];
          }
          await refreshStatus();
          await this.models();
        } finally { select.disabled = false; }
      }));
      row.append(label, select);
      list.append(row);
    }
    if (!models.length) list.append(element("p", "setting-note", "No models"));
  },

  async browse() {
    $("#browse-models").disabled = true;
    $("#settings-feedback").textContent = "";
    $("#repository-note").textContent = "Loading...";
    $("#repository-files").hidden = true;
    try {
      const data = await json("/api/models/browse", { method: "POST", body: { repository: $("#model-repository").value } });
      $("#model-repository").value = data.repository;
      $("#download-model").replaceChildren();
      $("#download-projector").replaceChildren(new Option("Text only", ""));
      for (const file of data.files) {
        const label = `${file.filename} (${formatBytes(file.size)})`;
        $(file.projector ? "#download-projector" : "#download-model").append(new Option(label, file.filename));
      }
      $("#repository-note").textContent = `${data.files.length} files | ${data.license}`;
      $("#repository-files").hidden = !$("#download-model").options.length;
    } catch (error) {
      $("#repository-note").textContent = "Unavailable";
      throw error;
    } finally { $("#browse-models").disabled = false; }
  },

  settingsOpened() {
    for (const name of ["image_checkpoint", "video_model", "video_clip", "video_vae"]) {
      const input = $("#settings-form").elements.namedItem(name);
      const value = state.settings[name] || "";
      if (value && ![...input.options].some((option) => option.value === value)) input.append(new Option(value, value));
      input.value = value;
    }
    this.models().catch((error) => toast(error.message));
  },

  applySettings(next) {
    const previous = state.settings;
    state.settings = next;
    for (const [name, value] of Object.entries(next)) {
      const input = $("#settings-form").elements.namedItem(name);
      if (!input) continue;
      const unchanged = input.type === "checkbox" ? input.checked === previous[name] : input.value === String(previous[name] ?? "");
      if (!unchanged) continue;
      if (input.tagName === "SELECT" && value && ![...input.options].some((option) => option.value === value)) input.append(new Option(value, value));
      if (input.type === "checkbox") input.checked = value;
      else input.value = value;
    }
  },

  async mediaCatalog(startToken = 0) {
    $("#settings-feedback").textContent = "";
    $("#media-feedback").textContent = startToken ? "Starting ComfyUI..." : "Loading...";
    try {
      const catalog = await json("/api/media/catalog");
      if (startToken && this.mediaStarting !== startToken) return;
      for (const [name, key] of [["image_checkpoint", "checkpoints"], ["video_model", "video_models"],
        ["video_clip", "text_encoders"], ["video_vae", "vaes"]]) {
        const input = $("#settings-form").elements.namedItem(name);
        const current = input.value || state.settings[name];
        input.replaceChildren(new Option("Select a model", ""),
          ...catalog[key].map((value) => new Option(value, value)));
        if (catalog[key].includes(current)) input.value = current;
        else if (name === "image_checkpoint" && !current && catalog[key].length === 1) input.value = catalog[key][0];
      }
      $("#media-feedback").textContent = "Connected";
    } catch (error) {
      if (!startToken) $("#media-feedback").textContent = error.message;
      throw error;
    }
  },

  async pollMediaStartup() {
    const token = this.mediaStarting;
    if (!token) return;
    try {
      await this.mediaCatalog(token);
      if (this.mediaStarting === token) this.mediaStarting = 0;
    } catch (error) {
      if (this.mediaStarting === token && (error.status !== 503 || Date.now() - token >= 120000)) {
        this.mediaStarting = 0;
        $("#media-feedback").textContent = error.message;
      }
    }
  },

  async send() {
    const content = promptInput.value.trim();
    if (!content || state.busy || this.recording) return;
    const kind = state.mode;
    state.submitting = true;
    state.busy = true;
    updateControls();
    try {
      const chat = await ensureChat();
      const options = { kind, content, attachment_ids: state.attachments.map((item) => item.id),
        width: Number($("#media-width").value),
        height: Number($("#media-height").value), steps: Number($("#media-steps").value),
        frames: Number($("#video-frames").value), negative: $("#media-negative").value };
      if ($("#media-seed").value !== "") options.seed = Number($("#media-seed").value);
      this.job = await json(`/api/chats/${chat.id}/jobs`, { method: "POST", body: options });
      state.submitting = false;
      if (state.stopping) await json(`/api/jobs/${this.job.id}/cancel`, { method: "POST", body: {} });
      if (promptInput.value.trim() === content) promptInput.value = "";
      state.attachments = [];
      state.drafts.delete(chat.id);
      renderAttachments();
      resizePrompt();
      await this.renderJob(this.job);
    } catch (error) {
      state.submitting = false;
      state.busy = false;
      updateControls();
      toast(error.message);
    }
  },

  async renderJob(job) {
    const terminal = ["complete", "error", "cancelled", "interrupted"].includes(job.state);
    if (!terminal) state.busy = true;
    $("#job-status").hidden = terminal;
    const status = job.kind === "agent" ? `${job.phase || "Starting"}${job.turn
      ? ` / ${job.turn}${job.turn_limit ? ` of ${job.turn_limit}` : ""} turns` : ""}` : job.stage;
    if ($("#job-status").textContent !== status) $("#job-status").textContent = status;
    if (job.chat_id && state.chat?.id === job.chat_id) {
      const follow = nearBottom();
      state.chat = await json(`/api/chats/${job.chat_id}`);
      renderConversation();
      if (follow) scrollToBottom();
    }
    state.busy = !terminal;
    if (terminal) state.stopping = false;
    updateControls();
    if (terminal) {
      this.job = null;
      if (job.error) toast(job.error);
      await refreshChats();
      await refreshStatus();
      if (document.activeElement === document.body) promptInput.focus();
    }
  },

  async tick() {
    if (this.ticking) return;
    this.ticking = true;
    try {
      const jobs = await json("/api/jobs");
      if (!this.job) {
        this.job = jobs.find((job) => job.chat_id && !["complete", "error", "cancelled", "interrupted"].includes(job.state)) || null;
        if (this.job && state.chat?.id !== this.job.chat_id) {
          state.chat = await json(`/api/chats/${this.job.chat_id}`);
          renderConversation();
        }
      }
      if (this.job) {
        try {
          this.job = await json(`/api/jobs/${this.job.id}`);
          await this.renderJob(this.job);
        } catch (error) {
          if (error.status !== 404) throw error;
          this.job = null;
          state.busy = false;
          state.stopping = false;
          $("#job-status").hidden = true;
          await refreshChats();
          if (state.chat && !state.chats.some((chat) => chat.id === state.chat.id)) newChat();
          updateControls();
        }
      }
      // A short queued reply can finish entirely between polls.
      if (!this.job && !state.busy && state.chat) {
        const latest = jobs.find((job) => job.chat_id === state.chat.id
          && ["complete", "error", "cancelled", "interrupted"].includes(job.state));
        if (latest && !state.chat.messages.some((message) => message.job_id === latest.id && message.state !== "streaming")) {
          const chatId = state.chat.id, follow = nearBottom();
          const saved = await json(`/api/chats/${chatId}`);
          if (state.chat?.id === chatId && !state.busy) {
            state.chat = saved;
            renderConversation();
            if (follow) scrollToBottom();
          }
        }
      }
      const setupJobs = jobs.filter((job) => !job.chat_id);
      const downloads = setupJobs.filter((job) => job.kind !== "voice");
      this.renderDownloads(downloads);
      const completed = downloads.filter((job) => job.state === "complete" && !this.finished.has(job.id));
      if (completed.length) {
        const bootstrap = await json("/api/bootstrap");
        this.applySettings(bootstrap.settings);
        await this.models();
        for (const job of completed) this.finished.add(job.id);
      }
      const transcripts = setupJobs.filter((job) => job.kind === "voice" && (job.content || job.error)).slice(0, 5);
      $("#voice-history").hidden = !transcripts.length;
      $("#voice-jobs").replaceChildren();
      for (const job of transcripts) {
        const row = element("div", "transcript-row");
        row.append(element("p", "", job.content || job.error));
        if (job.content) row.append(iconButton("copy", "Copy transcript", () => copyText(job.content)));
        $("#voice-jobs").append(row);
      }
      if (typeof projects !== "undefined") await projects.tick();
      await this.pollMediaStartup();
    } finally { this.ticking = false; }
  },

  decorate(article, message) {
    this.updateAgent(article, message);
    if (message.assets?.length) {
      const gallery = element("div", "generated-media");
      for (const asset of message.assets) {
        const figure = element("figure");
        const media = element(asset.mime.startsWith("video/") ? "video" : "img");
        media.src = asset.url;
        if (media.tagName === "VIDEO") { media.controls = true; media.preload = "metadata"; }
        else { media.alt = asset.name; media.loading = "lazy"; }
        const link = element("a", "text-button", "Download");
        link.href = asset.url + "?download=1";
        link.download = asset.name;
        figure.append(media, link);
        gallery.append(figure);
      }
      article.append(gallery);
    }
  },

  commandResults(message) {
    if (Array.isArray(message.commands)) return message.commands;
    const records = [];
    let pending = null;
    for (const [index, step] of (message.steps || []).entries()) {
      try {
        if (step.title === "Run a command") {
          const argv = JSON.parse(step.detail);
          if (!Array.isArray(argv) || !argv.every((value) => typeof value === "string")) continue;
          pending = { id: `legacy-${index}`, argv, cwd: message.workspace || "",
            state: "unknown", output: "", output_recorded: false, legacy: true };
          records.push(pending);
        } else if (pending && ["run_command completed", "run_command unavailable"].includes(step.title)) {
          const result = JSON.parse(step.detail);
          pending.output_recorded = typeof result.output === "string";
          pending.output = typeof result.output === "string" ? result.output : "";
          pending.error = typeof result.error === "string" ? result.error : "";
          pending.state = step.title === "run_command completed" ? pending.output_recorded ? "recorded" : "unknown" : "error";
          pending = null;
        }
      } catch { /* Keep incomplete legacy records unknown; never infer output from assistant text. */ }
    }
    return records;
  },

  updateCommands(panel, message) {
    const container = panel.querySelector(".agent-commands"), records = this.commandResults(message);
    container.hidden = !records.length;
    const keys = new Set();
    for (const [index, command] of records.entries()) {
      const key = command.id || `command-${index}`;
      keys.add(key);
      let row = panel.commandRows.get(key);
      if (!row) {
        const card = element("section", "command-card");
        card.setAttribute("aria-label", "Command output");
        const heading = element("div", "command-heading");
        const argv = element("code", "command-argv"), status = element("span", "command-status");
        heading.append(argv, status);
        const output = element("pre", "command-output"), error = element("p", "command-error");
        const details = element("details", "command-details");
        details.dataset.detailKey = key;
        const location = element("p", "command-location"), evidence = element("p", "command-evidence");
        details.append(element("summary", "", "Details"), location, evidence);
        card.append(heading, output, error, details);
        container.append(card);
        row = { card, argv, status, output, error, details, location, evidence };
        panel.commandRows.set(key, row);
      }
      const active = ["starting", "running"].includes(command.state);
      const unknown = active && message.state !== "streaming";
      const exit = Number.isInteger(command.exit_code) ? `Exit ${command.exit_code}` : "";
      row.argv.textContent = (command.argv || []).map((arg) =>
        /^[\w./\\:@+=,-]+$/.test(arg) ? arg : JSON.stringify(arg)).join(" ");
      row.status.textContent = unknown ? "Outcome unknown" : command.legacy
        ? ({ recorded: "Recorded completion", error: "Failed", unknown: "Outcome unknown" }[command.state] || "Recorded command")
        : command.state === "cancelled" ? "Cancelled"
        : command.state === "starting" ? "Starting"
        : command.state === "running" ? "Running"
        : command.state === "error" ? command.pid ? `Failed${exit ? ` (${exit})` : ""}` : "Not started"
        : exit || (command.pid ? "Outcome unknown" : "Not started");
      const text = command.output || (active && !unknown ? "Waiting for output..."
        : unknown || command.legacy && !command.output_recorded ? "Output was not recorded." : "No output");
      if (row.output.textContent !== text) row.output.textContent = text;
      row.error.textContent = command.error || "";
      row.error.hidden = !command.error;
      row.location.textContent = command.cwd ? `Folder: ${command.cwd}` : "Folder was not recorded.";
      row.evidence.textContent = command.legacy ? "Earlier run: exit code and process ID were not saved."
        : [exit || "No exit code recorded", command.pid ? `PID ${command.pid}` : "No process ID recorded",
          Number.isFinite(command.seconds) ? `${command.seconds}s` : ""].filter(Boolean).join(" / ");
    }
    for (const [key, row] of panel.commandRows) {
      if (!keys.has(key)) { row.card.remove(); panel.commandRows.delete(key); }
    }
  },

  updateAgent(article, message) {
    if (message.job_kind === "chat" || !message.steps?.length && message.job_kind !== "agent") return;
    let panel = article.querySelector(".agent-panel");
    if (!panel) {
      panel = element("section", "agent-panel");
      panel.setAttribute("aria-label", "Agent activity");
      const stages = element("div", "agent-stages");
      for (const name of ["Plan", "Work", "Review"]) {
        const stage = element("span", "", name);
        stage.dataset.phase = name;
        stages.append(stage);
      }
      const status = element("div", "agent-meta");
      const commands = element("div", "agent-commands");
      const checks = element("div", "agent-checks");
      const tasks = element("details", "agent-tasks");
      tasks.append(element("summary"), element("ul"));
      const trace = element("details", "agent-trace");
      trace.append(element("summary", "", "Activity"));
      panel.append(stages, status, commands, checks, tasks, trace);
      article.append(panel);
      panel.rows = new Map();
      panel.commandRows = new Map();
    }
    this.updateCommands(panel, message);
    const checks = panel.querySelector(".agent-checks");
    const signature = JSON.stringify(message.checks || []);
    if (checks.signature !== signature) {
      checks.signature = signature;
      checks.replaceChildren();
      for (const check of message.checks || []) {
        const row = element("p", "check-result", `${check.name}: ${check.state.replace("_", " ")}`);
        row.title = check.error || `Exit ${check.exit_code} / input ${check.input_sha256 || "unknown"}`;
        checks.append(row);
      }
    }
    checks.hidden = !message.checks?.length;
    const phases = ["Plan", "Work", "Review"], current = phases.indexOf(message.phase);
    const complete = message.state === "complete";
    panel.querySelector(".agent-stages").hidden = Boolean(message.job_kind && message.job_kind !== "agent");
    panel.querySelectorAll("[data-phase]").forEach((node, index) => {
      node.dataset.state = complete || index < current ? "complete" : index === current ? "current" : "pending";
      if (index === current && !complete) node.setAttribute("aria-current", "step");
      else node.removeAttribute("aria-current");
    });
    const statuses = { complete: "Complete", error: "Failed", stopped: "Stopped", interrupted: "Interrupted" };
    panel.querySelector(".agent-meta").textContent = [
      statuses[message.state] || "Running", message.turn
        ? `${message.turn}${message.turn_limit ? `/${message.turn_limit}` : ""} turns` : "",
      message.tool_count ? `${message.tool_count} ${message.tool_count === 1 ? "call" : "calls"}` : "",
      Number.isFinite(message.metrics?.seconds) ? formatDuration(message.metrics.seconds) : "",
    ].filter(Boolean).join(" / ");
    const tasks = message.tasks || [], details = panel.querySelector(".agent-tasks");
    details.hidden = !tasks.length;
    details.querySelector("summary").textContent = `${tasks.filter((task) => task.status === "complete").length}/${tasks.length} tasks`;
    const taskSignature = JSON.stringify(tasks);
    if (details.dataset.signature !== taskSignature) {
      details.dataset.signature = taskSignature;
      details.querySelector("ul").replaceChildren(...tasks.map((task) => {
        const item = element("li");
        item.dataset.state = task.status;
        item.append(element("span", "", task.text), element("small", "", {
          complete: "Done", in_progress: "In progress", pending: "Pending",
        }[task.status]));
        return item;
      }));
    }
    const trace = panel.querySelector(".agent-trace"), steps = message.steps || [], keys = new Set();
    steps.forEach((step, index) => {
      const key = `${step.time ?? index}:${step.title}`;
      keys.add(key);
      let item = panel.rows.get(key);
      if (!item) {
        item = element("details", "tool-event");
        item.dataset.detailKey = key;
        item.append(element("summary", "", step.title), element("pre", "", step.detail));
        panel.rows.set(key, item);
        trace.append(item);
      }
      item.dataset.state = step.state || "";
    });
    for (const [key, item] of panel.rows) if (!keys.has(key)) { item.remove(); panel.rows.delete(key); }
    trace.hidden = !steps.length;
    trace.querySelector("summary").textContent = `Activity (${steps.length})`;
  },

  async toggleVoice() {
    if (this.voiceStarting || this.transcribing || state.busy) return;
    if (this.bridge() && this.bridge().nativeVoice !== false) {
      this.voiceStarting = true;
      updateControls();
      try {
        if (this.recording) {
          await this.bridge().postMessage({ action: "voice_stop" });
          this.recording = false;
        } else {
          this.voicePrefix = promptInput.value + (promptInput.value && !/\s$/.test(promptInput.value) ? " " : "");
          await this.bridge().postMessage({ action: "voice_start" });
          this.recording = true;
        }
      } finally {
        this.voiceStarting = false;
        updateControls();
      }
      return;
    }
    if (this.recording) return this.finishRecorder();
    if (!navigator.mediaDevices?.getUserMedia) throw new Error("Microphone capture is unavailable. Open the local app in a supported browser or desktop window.");
    this.voicePrefix = promptInput.value + (promptInput.value ? " " : "");
    this.voiceStarting = true;
    const session = this.voiceSequence = (this.voiceSequence || 0) + 1;
    let stream, audio;
    updateControls();
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true } });
      if (session !== this.voiceSequence) { stream.getTracks().forEach((track) => track.stop()); return; }
      audio = new AudioContext();
      await audio.resume();
      if (session !== this.voiceSequence) {
        stream.getTracks().forEach((track) => track.stop());
        await audio.close();
        return;
      }
      const source = audio.createMediaStreamSource(stream);
      const processor = audio.createScriptProcessor(4096, 1, 1);
      const mute = audio.createGain();
      mute.gain.value = 0;
      this.voice = { stream, audio, source, processor, mute, chunks: [], samples: 0 };
      processor.onaudioprocess = (event) => {
        if (!this.voice || !this.recording) return;
        const chunk = new Float32Array(event.inputBuffer.getChannelData(0));
        this.voice.chunks.push(chunk);
        this.voice.samples += chunk.length;
        if (this.voice.samples / audio.sampleRate >= 120) safely(() => this.finishRecorder());
      };
      source.connect(processor);
      processor.connect(mute);
      mute.connect(audio.destination);
      this.recording = true;
      updateControls();
    } catch (error) {
      stream?.getTracks().forEach((track) => track.stop());
      if (audio) await audio.close().catch(() => {});
      this.voice = null;
      throw error;
    } finally {
      this.voiceStarting = false;
      updateControls();
    }
  },

  releaseRecorder() {
    this.voiceSequence = (this.voiceSequence || 0) + 1;
    const voice = this.voice;
    this.voice = null;
    this.recording = false;
    if (voice) {
      voice.processor.disconnect();
      voice.source.disconnect();
      voice.mute.disconnect();
      voice.stream.getTracks().forEach((track) => track.stop());
      voice.audio.close().catch(() => {});
    }
    return voice;
  },

  async finishRecorder() {
    const voice = this.releaseRecorder();
    updateControls();
    if (!voice) return;
    const joined = new Float32Array(voice.samples);
    let offset = 0;
    for (const chunk of voice.chunks) { joined.set(chunk, offset); offset += chunk.length; }
    const ratio = voice.audio.sampleRate / 16000;
    const length = Math.min(16000 * 120, Math.floor(joined.length / ratio));
    const buffer = new ArrayBuffer(44 + length * 2);
    const view = new DataView(buffer);
    const text = (at, value) => { for (let index = 0; index < value.length; index++) view.setUint8(at + index, value.charCodeAt(index)); };
    text(0, "RIFF"); view.setUint32(4, 36 + length * 2, true); text(8, "WAVEfmt ");
    view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
    view.setUint32(24, 16000, true); view.setUint32(28, 32000, true); view.setUint16(32, 2, true);
    view.setUint16(34, 16, true); text(36, "data"); view.setUint32(40, length * 2, true);
    for (let index = 0; index < length; index++) {
      const start = Math.floor(index * ratio), end = Math.min(joined.length, Math.floor((index + 1) * ratio));
      let sum = 0;
      for (let sample = start; sample < end; sample++) sum += joined[sample];
      const value = Math.max(-1, Math.min(1, sum / Math.max(1, end - start)));
      view.setInt16(44 + index * 2, value * (value < 0 ? 32768 : 32767), true);
    }
    const chatId = state.chat?.id;
    this.transcribing = true;
    updateControls();
    try {
      const data = (await readDataURL(new Blob([buffer], { type: "audio/wav" }))).split(",")[1];
      const job = await json("/api/voice/transcribe", { method: "POST", body: { data } });
      toast("Transcribing on this device...");
      while (true) {
        const result = await json(`/api/jobs/${job.id}`);
        if (result.state === "complete") {
          if (state.chat?.id !== chatId) throw new Error("Chat changed. Transcript saved in Settings > Voice.");
          promptInput.value += (promptInput.value && !/\s$/.test(promptInput.value) ? " " : "") + result.content;
          resizePrompt();
          promptInput.focus();
          break;
        }
        if (["error", "cancelled", "interrupted"].includes(result.state)) throw new Error(result.error || "Dictation stopped.");
        await new Promise((resolve) => setTimeout(resolve, 600));
      }
    } finally {
      this.transcribing = false;
      updateControls();
    }
  },
};
