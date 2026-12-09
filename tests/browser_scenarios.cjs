// Real Chromium UI tests with an isolated database and a prerecorded microphone.
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const { setTimeout: delay } = require("node:timers/promises");
const { chromium } = require(process.env.OFFLINE_AI_PLAYWRIGHT || "playwright");

const root = path.resolve(__dirname, "..");
const reportDirectory = path.join(root, "release-validation", "agent-automatic");
fs.mkdirSync(reportDirectory, { recursive: true });
const reportPath = path.join(reportDirectory, "browser-scenarios.json");
const data = fs.mkdtempSync(path.join(os.tmpdir(), "offline-ai-browser-check-"));
const fixture = process.env.OFFLINE_AI_SPEECH_FIXTURE;
const voiceModel = process.env.OFFLINE_AI_WHISPER_MODEL;
const report = { status: "running", checks: {}, console_errors: [], microphone: "prerecorded fixture, not a physical microphone" };
let backend, browser, page, base, token, output = "";

async function until(check, milliseconds = 60000) {
  const end = Date.now() + milliseconds;
  while (Date.now() < end) {
    const result = await check();
    if (result) return result;
    await delay(100);
  }
  throw new Error("Condition timed out.");
}

async function api(route, body) {
  const response = await fetch(base + route, {
    method: body === undefined ? "GET" : "POST",
    headers: { "Content-Type": "application/json", "X-Local-Token": token || "" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const value = await response.json();
  assert.ok(response.ok, JSON.stringify(value));
  return value;
}

async function completedAgent(id) {
  return until(async () => {
    const job = await api(`/api/jobs/${id}`);
    assert.notEqual(job.state, "approval", "Agent unexpectedly waited for approval");
    assert.ok(!["error", "interrupted", "cancelled"].includes(job.state), JSON.stringify(job));
    if (job.state !== "complete") return false;
    assert.deepEqual(job.steps.filter((step) => ["Plan", "Work", "Review"].includes(step.title))
      .map((step) => step.title), ["Plan", "Work", "Review"]);
    return job;
  }, 90000);
}

async function main() {
  assert.ok(fixture && voiceModel, "Provide the prerecorded WAV fixture and local Whisper model.");
  backend = spawn("python3", ["-B", path.join(root, "app.py"), "--port", "0", "--data-dir", data, "--load-model"],
    { cwd: root, env: { ...process.env, PYTHONDONTWRITEBYTECODE: "1" }, stdio: ["ignore", "pipe", "pipe"] });
  backend.stdout.on("data", (chunk) => { output = (output + chunk).slice(-20000); });
  backend.stderr.on("data", (chunk) => { output = (output + chunk).slice(-20000); });
  base = await until(() => {
    assert.equal(backend.exitCode, null, output);
    return output.match(/Offline AI: (http:\/\/127\.0\.0\.1:\d+)/)?.[1];
  });
  const bootstrap = await api("/api/bootstrap");
  token = bootstrap.token;
  await until(async () => (await api("/api/status")).state === "ready", 120000);
  await api("/api/settings", { temperature: 0, max_tokens: 256, whisper_model_path: voiceModel });
  browser = await chromium.launch({
    executablePath: process.env.OFFLINE_AI_CHROME || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    headless: true,
    args: ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
      `--use-file-for-fake-audio-capture=${fixture}`],
  });
  const context = await browser.newContext({ viewport: { width: 1180, height: 850 } });
  page = await context.newPage();
  page.on("pageerror", (error) => report.console_errors.push(error.message));
  page.on("console", (message) => { if (message.type() === "error" && !message.text().includes("503")) report.console_errors.push(message.text()); });
  await page.goto(base);
  await page.locator("#prompt").waitFor();
  await page.locator("body").ariaSnapshot();
  await until(async () => await page.locator("#status-label").textContent() === "Ready");
  assert.equal(await page.evaluate(() => getComputedStyle(document.body).backgroundColor), "rgb(255, 255, 255)");
  assert.equal(await page.locator("#mode option").count(), 4);
  await page.screenshot({ path: path.join(reportDirectory, "desktop.png") });
  report.checks.minimal_desktop_layout = "pass";

  await page.setViewportSize({ width: 430, height: 760 });
  assert.equal(await page.locator("#sidebar").isVisible(), false);
  await page.locator("#toggle-sidebar").click();
  assert.equal(await page.locator("#sidebar").isVisible(), true);
  await page.locator("#sidebar-backdrop").click({ position: { x: 400, y: 400 } });
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
  await page.setViewportSize({ width: 1180, height: 850 });
  report.checks.narrow_layout_and_sidebar = "pass";

  await page.locator("#mode").selectOption("agent");
  assert.equal(await page.locator("#workflow").count(), 0);
  assert.equal(await page.locator("#approval-panel").count(), 0);
  assert.equal(await page.locator('[name="agent_workflow"]').count(), 0);
  await page.screenshot({ path: path.join(reportDirectory, "agent.png") });
  report.checks.agent_has_no_suboptions_or_approval_panel = "pass";
  await page.locator("#prompt").fill("Create result.txt containing exactly BROWSER-AUTOMATIC. Verify the file contents and report them.");
  await page.locator("#send").click();
  const started = await until(async () => (await api("/api/jobs")).find((job) => job.kind === "agent"));
  const created = await completedAgent(started.id);
  await until(async () => await page.locator("#new-chat").isEnabled());
  const resultPath = path.join(data, "workspaces", created.chat_id, "result.txt");
  assert.equal(fs.readFileSync(resultPath, "utf8").trim(), "BROWSER-AUTOMATIC");
  assert.ok(created.steps.some((step) => step.title === "write_file completed"));
  report.checks.automatic_plan_work_review_write = "pass";
  await page.reload();
  await page.locator(".message.assistant").waitFor();
  assert.ok((await page.locator("#messages").textContent()).includes("BROWSER-AUTOMATIC"));
  report.checks.automatic_write_reload_persistence = "pass";

  await page.locator("#mode").selectOption("agent");
  await page.locator("#prompt").fill("Replace result.txt with exactly BROWSER-UPDATED. Verify the new contents.");
  await page.locator("#send").click();
  const updated = await until(async () => (await api("/api/jobs")).find((job) => job.kind === "agent" && job.id !== created.id));
  await completedAgent(updated.id);
  await until(async () => await page.locator("#new-chat").isEnabled());
  assert.equal(fs.readFileSync(resultPath, "utf8").trim(), "BROWSER-UPDATED");
  const backups = path.join(data, "agent-backups");
  assert.ok(fs.readdirSync(backups).some((name) => fs.readFileSync(path.join(backups, name), "utf8").trim() === "BROWSER-AUTOMATIC"));
  report.checks.automatic_overwrite_preserves_backup = "pass";

  await page.locator("#new-chat").click();
  await page.locator("#mode").selectOption("agent");
  await api("/api/settings", { max_tokens: 4096 });
  await page.locator("#prompt").fill("First prepare a detailed 100-point plan for a local notes application. After planning, create stopped.txt with the plan.");
  await page.locator("#send").click();
  const stopped = await until(async () => (await api("/api/jobs")).find((job) =>
    job.kind === "agent" && !["complete", "error", "cancelled", "interrupted"].includes(job.state)));
  assert.ok(stopped, "Expected an active agent to cancel");
  await page.getByRole("button", { name: "Stop response", exact: true }).click();
  await until(async () => (await api(`/api/jobs/${stopped.id}`)).state === "cancelled");
  await until(async () => await page.locator("#new-chat").isEnabled());
  assert.equal(fs.existsSync(path.join(data, "workspaces", stopped.chat_id, "stopped.txt")), false);
  report.checks.cancel_automatic_agent = "pass";
  await api("/api/settings", { max_tokens: 256 });

  await page.locator("#new-chat").click();
  await page.locator("#mode").selectOption("chat");
  await page.locator("#microphone").click();
  await until(() => page.evaluate(() => features.voice && features.voice.samples >= features.voice.audio.sampleRate * 3), 10000);
  await page.getByRole("button", { name: "Stop dictation", exact: true }).click();
  await until(async () => (await page.locator("#prompt").inputValue()).toLowerCase().includes("speech test"), 60000);
  assert.equal(await page.locator("#send").isEnabled(), true);
  assert.equal(await page.locator(".message.user").count(), 0);
  report.checks.prerecorded_microphone_to_local_whisper_draft = "pass";
  await page.locator("#prompt").fill("Reply with only BROWSER-CHAT-OK.");
  await page.locator("#send").click();
  await until(async () => (await page.locator("#messages").textContent()).includes("BROWSER-CHAT-OK"));
  await until(async () => await page.locator("#new-chat").isEnabled());
  report.checks.chat_after_dictation_and_cancel = "pass";
  assert.deepEqual(report.console_errors, []);
  report.status = "pass";
}

main().catch(async (error) => {
  report.status = "fail";
  report.error = error.stack || String(error);
  if (base && token) {
    report.agent_jobs = await api("/api/jobs").then((jobs) => Promise.all(
      jobs.filter((job) => job.kind === "agent").map((job) => api(`/api/jobs/${job.id}`))
    )).catch((diagnosticError) => ({ error: diagnosticError.message }));
  }
  if (page && !page.isClosed()) {
    report.capture_diagnostics = await page.evaluate(() => ({
      recording: features.recording,
      starting: features.voiceStarting,
      transcribing: features.transcribing,
      busy: state.busy,
      hasVoice: !!features.voice,
      samples: features.voice?.samples,
      audioState: features.voice?.audio.state,
      sampleRate: features.voice?.audio.sampleRate,
      tracks: features.voice?.stream.getTracks().map((track) => ({
        readyState: track.readyState, enabled: track.enabled,
        muted: track.muted, settings: track.getSettings(),
      })),
      toast: document.querySelector("#toast")?.textContent,
      microphone: document.querySelector("#microphone")?.outerHTML,
    })).catch((diagnosticError) => ({ error: diagnosticError.message }));
  }
  process.exitCode = 1;
}).finally(async () => {
  if (browser) await browser.close();
  if (backend && backend.exitCode === null) {
    backend.kill("SIGTERM");
    await until(() => backend.exitCode !== null, 20000).catch(() => backend.kill("SIGKILL"));
  }
  fs.writeFileSync(reportPath, JSON.stringify(report, null, 2) + "\n");
  console.log(JSON.stringify(report, null, 2));
  fs.rmSync(data, { recursive: true, force: true });
});
