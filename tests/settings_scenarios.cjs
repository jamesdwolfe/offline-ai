// Real layout checks without loading a model or using the normal chat database.
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const { setTimeout: delay } = require("node:timers/promises");
const { chromium } = require(process.env.OFFLINE_AI_PLAYWRIGHT || "playwright");

const root = path.resolve(__dirname, "..");
const evidence = process.env.OFFLINE_AI_SETTINGS_EVIDENCE || path.join(root, "release-validation", "settings-redesign");
fs.mkdirSync(evidence, { recursive: true });
const data = fs.mkdtempSync(path.join(os.tmpdir(), "offline-ai-settings-check-"));
const report = { status: "running", checks: {}, console_errors: [],
  transfers: "Injected transfer-state fixtures; no models downloaded by this browser test." };
let backend, browser, output = "";

async function until(check, timeout = 30000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    if (await check()) return;
    await delay(100);
  }
  throw new Error("Condition timed out");
}

async function main() {
  backend = spawn("python3", ["-B", path.join(root, "app.py"), "--port", "0", "--data-dir", data],
    { cwd: root, env: { ...process.env, PYTHONDONTWRITEBYTECODE: "1" }, stdio: ["ignore", "pipe", "pipe"] });
  backend.stdout.on("data", (chunk) => { output = (output + chunk).slice(-10000); });
  backend.stderr.on("data", (chunk) => { output = (output + chunk).slice(-10000); });
  let base;
  await until(() => {
    assert.equal(backend.exitCode, null, output);
    base = output.match(/Offline AI: (http:\/\/127\.0\.0\.1:\d+)/)?.[1];
    return base;
  });
  const bootstrap = await (await fetch(base + "/api/bootstrap")).json();
  for (let index = 0; index < 30; index++) {
    const response = await fetch(base + "/api/chats", { method: "POST",
      headers: { "Content-Type": "application/json", "X-Local-Token": bootstrap.token }, body: "{}" });
    assert.equal(response.ok, true);
  }
  browser = await chromium.launch({
    executablePath: process.env.OFFLINE_AI_CHROME || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    headless: true,
  });
  const page = await browser.newPage({ viewport: { width: 1180, height: 850 } });
  let fixtureJobs = null, submitted = null, cancelled = null;
  await page.route("**/api/jobs", (route) => fixtureJobs === null ? route.continue()
    : route.fulfill({ status: 200, json: fixtureJobs }));
  await page.route("**/api/models/browse", (route) => route.fulfill({ status: 200, json: {
    repository: "fixture/model", license: "MIT", files: [
      { filename: "fixture-model.gguf", size: 4000000000, projector: false },
      { filename: "mmproj.gguf", size: 100000000, projector: true },
    ],
  } }));
  await page.route("**/api/models/download", (route) => {
    submitted = route.request().postDataJSON();
    fixtureJobs = [
      { id: "fixture-transfer", kind: "download", label: "fixture-model.gguf", state: "running",
        stage: "Downloading fixture-model.gguf", download_phase: "downloading", file_name: "fixture-model.gguf",
        file_index: 1, file_count: 2, received: 2000000000, total: 4000000000,
        speed: 40000000, eta: 50, progress: 0.5, updated: Date.now() / 1000, log: "Fixture transfer details" },
      { id: "fixture-install", kind: "setup", label: "Media engine", state: "running",
        stage: "Installing local media dependencies", progress: null },
    ];
    return route.fulfill({ status: 202, json: fixtureJobs[0] });
  });
  await page.route("**/api/jobs/*/cancel", (route) => {
    cancelled = route.request().url().split("/").at(-2);
    const job = fixtureJobs?.find((item) => item.id === cancelled);
    if (!job) return route.continue();
    job.state = "cancelled";
    return route.fulfill({ status: 200, json: { ok: true } });
  });
  page.on("pageerror", (error) => report.console_errors.push(error.message));
  report.expected_media_connection_errors = [];
  page.on("console", (message) => {
    if (message.type() !== "error") return;
    if (message.location().url.endsWith("/api/media/catalog") && message.text().includes("503")) {
      report.expected_media_connection_errors.push(message.text());
    } else report.console_errors.push(message.text());
  });
  await page.goto(base);
  await page.waitForFunction(() => features.ready && state.token && document.querySelector("#chat-list").children.length === 30);
  const settings = page.getByRole("button", { name: "Settings", exact: true });
  const toggle = page.locator("#toggle-sidebar");
  const railCreate = page.locator("#rail-new-chat");
  const rail = page.locator("#sidebar-rail");
  const label = page.locator(".sidebar-settings-label");
  const dialog = page.getByRole("dialog", { name: "Settings", exact: true });
  await until(async () => await page.locator("#setup-banner").isVisible());
  for (const mode of ["image", "video"]) {
    await page.locator("#mode").selectOption(mode);
    assert.equal(await page.locator("#setup-banner").isVisible(), false,
      `${mode} mode should not request a chat model`);
  }
  for (const mode of ["agent", "chat"]) {
    await page.locator("#mode").selectOption(mode);
    assert.equal(await page.locator("#setup-banner").isVisible(), true,
      `${mode} mode still needs a chat model`);
  }
  report.checks.media_modes_hide_chat_model_banner = "pass";

  async function check(name, expanded) {
    await page.locator("body").ariaSnapshot();
    assert.equal(await settings.isVisible(), true);
    assert.equal(await label.isVisible(), expanded);
    assert.equal(await page.locator("#toggle-sidebar").getAttribute("aria-expanded"), String(expanded));
    const box = await settings.boundingBox();
    const viewport = page.viewportSize();
    assert.ok(box.x >= 0 && box.x < 20, JSON.stringify(box));
    assert.ok(viewport.height - box.y - box.height >= 0 && viewport.height - box.y - box.height <= 24);
    assert.ok(expanded ? box.width > 100 : box.width <= 44);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
    assert.equal(await page.evaluate(() => {
      const messages = document.querySelector("#messages").getBoundingClientRect();
      const composer = document.querySelector("#composer").getBoundingClientRect();
      const banner = document.querySelector("#setup-banner").getBoundingClientRect();
      const header = document.querySelector(".topbar").getBoundingClientRect();
      const inset = parseFloat(getComputedStyle(document.querySelector(".topbar")).paddingLeft);
      return Math.abs(messages.left - composer.left) < 1
        && Math.abs(messages.right - composer.right) < 1
        && (document.querySelector("#setup-banner").hidden
          || Math.abs(banner.left - header.left - inset) < 1);
    }), true, "Chat messages, composer and header banner must share their horizontal gutters");
    if (expanded) {
      assert.equal(await railCreate.isVisible(), false);
      const history = await page.locator("#chat-list").boundingBox();
      assert.ok(history.y + history.height <= box.y);
      if (viewport.width > 760) assert.equal(await rail.isVisible(), false);
      else {
        const close = await toggle.boundingBox(), create = await page.locator("#new-chat").boundingBox();
        const sidebar = await page.locator("#sidebar").boundingBox();
        assert.ok(close.x >= create.x + create.width, "Drawer toggle must not overlap New chat");
        assert.ok(close.x + close.width <= sidebar.x + sidebar.width, "Drawer toggle must stay inside the sidebar");
      }
    } else {
      const composer = await page.locator("#composer").boundingBox();
      assert.ok(box.x + box.width <= composer.x, "Settings must not overlap the composer");
      const background = await rail.boundingBox(), top = await toggle.boundingBox();
      assert.equal(await railCreate.isVisible(), true);
      const create = await railCreate.boundingBox();
      assert.ok(background, "Collapsed rail must remain visible");
      assert.equal(background.x, 0);
      assert.equal(background.y, 0);
      assert.equal(background.width, 56);
      assert.equal(background.height, viewport.height);
      assert.equal(await rail.evaluate((node) => getComputedStyle(node).backgroundColor), "rgb(247, 247, 247)");
      const center = background.x + background.width / 2;
      for (const button of [top, create, box]) {
        assert.ok(Math.abs(button.x + button.width / 2 - center) <= 0.5, "Both buttons must be centered in the rail");
        assert.equal(button.width, 40);
        assert.equal(button.height, 40);
      }
      assert.ok(create.y >= top.y + top.height + 8, "New chat must sit below the expand control");
      assert.ok(create.y + create.height < box.y, "New chat must stay above Settings");
      for (const control of [toggle, railCreate, settings]) {
        const glyph = await control.locator("svg").boundingBox();
        assert.ok(Math.abs(glyph.x + glyph.width / 2 - center) <= 0.5, "Icons must share the rail centerline");
      }
      assert.ok((await page.locator("#model-picker").boundingBox()).x >= background.width,
        "Model picker must not overlap the rail");
    }
    assert.equal(await toggle.evaluate((button) => {
      const rect = button.getBoundingClientRect();
      return button.contains(document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2));
    }), true, "Sidebar toggle must be clickable");
    assert.equal(await settings.evaluate((button) => {
      const rect = button.getBoundingClientRect();
      return button.contains(document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2));
    }), true);
    if (!expanded) assert.equal(await railCreate.evaluate((button) => {
      const rect = button.getBoundingClientRect();
      return button.contains(document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2));
    }), true, "Collapsed New chat must be clickable");
    await page.screenshot({ path: path.join(evidence, name + ".png") });
    await settings.click();
    await dialog.waitFor({ state: "visible" });
    assert.equal(await dialog.evaluate((node) => {
      const content = node.querySelector(".settings-panel:not([hidden])").getBoundingClientRect();
      const header = node.querySelector(".dialog-header h2").getBoundingClientRect();
      const tab = node.querySelector(".settings-tabs button").getBoundingClientRect();
      return Math.abs(content.left - header.left) < 1 && Math.abs(content.left - tab.left) < 1;
    }), true, "Settings heading, tab and panel must share the same left gutter");
    await page.getByRole("button", { name: "Close settings", exact: true }).click();
    await dialog.waitFor({ state: "hidden" });
    report.checks[name] = "pass";
  }

  await check("desktop-expanded", true);
  await page.locator("#chat-list").evaluate((list) => { list.scrollTop = list.scrollHeight; });
  await check("desktop-history-scrolled", true);
  await page.locator("#chat-list .chat-open").last().click();
  await until(async () => await page.evaluate(() => !!state.chat));
  await page.locator("#toggle-sidebar").click();
  await check("desktop-collapsed", false);
  await railCreate.click();
  assert.equal(await page.evaluate(() => state.chat), null);
  assert.equal(await toggle.getAttribute("aria-expanded"), "false");
  await page.evaluate(() => { state.busy = true; updateControls(); });
  assert.equal(await railCreate.isDisabled(), true);
  await page.evaluate(() => { state.busy = false; updateControls(); });
  report.checks.collapsed_new_chat_uses_existing_action_and_respects_busy_state = "pass";
  await page.setViewportSize({ width: 2048, height: 1250 });
  await check("wide-collapsed", false);
  await page.setViewportSize({ width: 1180, height: 850 });
  await settings.focus();
  await page.keyboard.press("Enter");
  await dialog.waitFor({ state: "visible" });
  await page.keyboard.press("Escape");
  await dialog.waitFor({ state: "hidden" });
  assert.equal(await page.evaluate(() => document.activeElement.id), "settings-button");
  report.checks.keyboard_open_close_and_focus_return = "pass";

  for (const width of [430, 320]) {
    await page.setViewportSize({ width, height: 760 });
    await until(async () => await page.locator("#toggle-sidebar").getAttribute("aria-expanded") === "false");
    await check("narrow-" + width + "-collapsed", false);
    await page.locator("#toggle-sidebar").click();
    await check("narrow-" + width + "-expanded", true);
    await toggle.click();
    await check("narrow-" + width + "-toggle-closed", false);
    await toggle.click();
    await page.locator("#sidebar-backdrop").click({ position: { x: width - 5, y: 100 } });
    await page.locator("#mode").selectOption("image");
    await page.locator("#media-options > summary").click();
    const options = await page.locator(".media-options-body").boundingBox();
    assert.ok(options.x >= 0 && options.x + options.width <= width);
    await page.locator("#media-options > summary").click();
    report.checks["narrow-" + width + "-media-options-fit"] = "pass";
  }
  await page.setViewportSize({ width: 1180, height: 850 });
  await page.locator("#toggle-sidebar").click();
  await check("desktop-restored", true);

  await settings.click();
  const tab = (name) => page.locator("#tab-" + name);
  assert.equal(await page.getByRole("tab").count(), 7);
  for (const name of ["models", "chat", "agent", "media", "voice", "downloads", "system"]) {
    await tab(name).click();
    assert.equal(await tab(name).getAttribute("aria-selected"), "true");
    assert.equal(await page.locator(".settings-panel:visible").count(), 1);
    if (name === "chat") assert.equal(await page.locator('[name="thinking"]').isChecked(), true);
    if (name === "agent") assert.equal(await page.locator('[name="agent_commands"]').isChecked(), true);
  }
  report.checks.thinking_and_commands_are_enabled_by_default = "pass";
  await tab("agent").click();
  assert.equal(await page.locator('[name="agent_steps"]').inputValue(), "256");
  for (const budget of ["10000", "0"]) {
    await page.locator('[name="agent_steps"]').fill(budget);
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await until(async () => await page.locator("#settings-feedback").textContent() === "Saved");
    assert.equal((await (await fetch(base + "/api/bootstrap")).json()).settings.agent_steps, Number(budget));
  }
  report.checks.large_and_unlimited_agent_budgets_persist = "pass";
  await tab("models").click();
  await page.locator("#panel-models details").first().locator("summary").click();
  assert.equal(await page.locator("#panel-models details").first().evaluate((node) => {
    const card = node.getBoundingClientRect();
    const button = node.querySelector("#browse-models").getBoundingClientRect();
    return card.bottom - button.bottom >= 12 && card.bottom - button.bottom <= 16;
  }), true, "The expanded model card must have balanced trailing padding");
  await page.locator("#panel-models details").first().locator("summary").click();
  await page.screenshot({ path: path.join(evidence, "settings-models.png") });
  report.checks.settings_sections = "pass";

  await tab("chat").click();
  await page.locator('[name="temperature"]').fill("0.3");
  await tab("agent").click();
  await tab("chat").click();
  assert.equal(await page.locator('[name="temperature"]').inputValue(), "0.3");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await until(async () => await page.locator("#settings-feedback").textContent() === "Saved");
  const saved = await (await fetch(base + "/api/bootstrap")).json();
  assert.equal(saved.settings.temperature, 0.3);
  report.checks.tab_switch_preserves_edits_and_save_works = "pass";

  await tab("media").click();
  let catalogCalls = 0;
  await page.route("**/api/media/start", route => route.fulfill({ json: { ok: true } }));
  await page.route("**/api/media/catalog", route => {
    catalogCalls++;
    return route.fulfill(catalogCalls === 1
      ? { status: 503, json: { error: "ComfyUI is starting" } }
      : { json: { ready: true, checkpoints: ["local.safetensors"], video_models: [], text_encoders: [], vaes: [] } });
  });
  await page.locator("#start-media").click();
  await until(async () => await page.locator("#media-feedback").textContent() === "Connected");
  assert.ok(catalogCalls >= 2);
  assert.equal(await page.locator('[name="image_checkpoint"]').inputValue(), "local.safetensors");
  assert.equal(report.expected_media_connection_errors.length, 1);
  report.checks.media_start_waits_then_connects_without_refresh = "pass";
  await page.unroute("**/api/media/start");
  await page.unroute("**/api/media/catalog");

  await tab("system").click();
  await page.locator("#panel-system summary").filter({ hasText: "Runtime files" }).click();
  await page.locator('[name="model_path"]').fill("");
  await tab("chat").click();
  await page.getByRole("button", { name: "Save", exact: true }).click();
  assert.equal(await tab("system").getAttribute("aria-selected"), "true");
  assert.equal(await page.locator('[name="model_path"]').isVisible(), true);
  assert.equal(await page.locator('[name="model_path"]').evaluate((input) => input === document.activeElement), true);
  await page.locator('[name="model_path"]').fill(bootstrap.settings.model_path);
  report.checks.invalid_hidden_setting_is_revealed = "pass";

  await tab("chat").focus();
  await page.keyboard.press("ArrowRight");
  assert.equal(await tab("agent").getAttribute("aria-selected"), "true");
  await page.keyboard.press("Home");
  assert.equal(await tab("models").getAttribute("aria-selected"), "true");
  report.checks.settings_tab_keyboard_navigation = "pass";

  await page.locator("#panel-models summary").filter({ hasText: "Download a model" }).click();
  await page.locator("#model-repository").fill("fixture/model");
  await page.locator("#browse-models").click();
  await page.locator("#repository-files").waitFor({ state: "visible" });
  await page.locator("#download-projector").selectOption("mmproj.gguf");
  page.once("dialog", (dialog) => dialog.accept());
  await page.locator("#download-selected").click();
  await until(async () => await tab("downloads").getAttribute("aria-selected") === "true");
  assert.equal(submitted.projector, "mmproj.gguf");
  const transfer = page.locator('[data-job-id="fixture-transfer"]');
  const installation = page.locator('[data-job-id="fixture-install"]');
  await transfer.waitFor();
  await until(async () => await transfer.locator(".download-value").textContent() === "50%");
  assert.ok((await transfer.locator(".download-meta").textContent()).includes("2.0 GB / 4.0 GB"));
  assert.ok((await transfer.locator(".download-meta").textContent()).includes("40 MB/s"));
  assert.ok((await transfer.locator(".download-meta").textContent()).includes("50s left"));
  assert.ok((await transfer.locator(".download-file").textContent()).includes("File 1 of 2"));
  assert.equal(await installation.locator("progress").getAttribute("value"), null);
  await page.screenshot({ path: path.join(evidence, "settings-downloads.png") });
  report.checks.download_start_opens_clear_progress = "pass";

  await transfer.locator("summary").click();
  await transfer.getByRole("button", { name: "Cancel", exact: true }).focus();
  const cardHandle = await transfer.elementHandle();
  fixtureJobs[0] = { ...fixtureJobs[0], received: 2400000000, progress: 0.6, eta: 40, updated: Date.now() / 1000 };
  await page.waitForFunction(() => !features.ticking);
  await page.evaluate(() => features.tick());
  await until(async () => await transfer.locator(".download-value").textContent() === "60%");
  assert.equal(await transfer.evaluate((node, previous) => node === previous, cardHandle), true);
  assert.equal(await transfer.locator("details").evaluate((node) => node.open), true);
  assert.equal(await transfer.getByRole("button", { name: "Cancel", exact: true }).evaluate((node) => node === document.activeElement), true);
  report.checks.polling_keeps_details_and_keyboard_focus = "pass";

  await tab("chat").click();
  await page.locator('[name="temperature"]').fill("0.4");
  assert.equal(await page.locator("#downloads-overview").isVisible(), true);
  assert.equal(await page.locator("#download-count").textContent(), "2");
  await page.locator("#downloads-overview").click();
  assert.equal(await tab("downloads").getAttribute("aria-selected"), "true");
  report.checks.downloads_remain_visible_across_sections = "pass";

  fixtureJobs[0] = { ...fixtureJobs[0], received: 4000000000, progress: null, download_phase: "verifying", speed: null, eta: null };
  await page.waitForFunction(() => !features.ticking);
  await page.evaluate(() => features.tick());
  await until(async () => await transfer.locator(".download-status").textContent() === "Verifying");
  assert.equal(await transfer.locator("progress").getAttribute("value"), null);
  assert.equal(await transfer.locator(".download-value").textContent(), "");
  fixtureJobs[0] = { ...fixtureJobs[0], file_name: "mmproj.gguf", file_index: 2,
    received: 50000000, total: 100000000, progress: 0.5, download_phase: "downloading", updated: Date.now() / 1000 };
  await page.evaluate(() => features.tick());
  await until(async () => (await transfer.locator(".download-file").textContent()).includes("File 2 of 2"));
  assert.equal(await transfer.locator(".download-value").textContent(), "50%");
  fixtureJobs[0] = { ...fixtureJobs[0], received: 100000000, state: "complete", progress: 1, download_phase: "ready" };
  await page.evaluate(() => features.tick());
  await until(async () => await transfer.locator(".download-status").textContent() === "Complete");
  assert.equal(await transfer.locator(".download-value").textContent(), "100%");
  await tab("chat").click();
  assert.equal(await page.locator('[name="temperature"]').inputValue(), "0.4");
  report.checks.verification_multifile_completion_and_edit_preservation = "pass";

  await tab("downloads").click();
  await installation.getByRole("button", { name: "Cancel", exact: true }).click();
  await until(async () => await installation.locator(".download-status").textContent() === "Cancelled");
  assert.equal(cancelled, "fixture-install");
  fixtureJobs.unshift({ id: "fixture-failed", kind: "download", label: "broken.gguf", state: "error",
    stage: "Failed", error: "Checksum mismatch. Start the download again.", progress: null });
  await page.evaluate(() => features.tick());
  const failed = page.locator('[data-job-id="fixture-failed"]');
  await failed.waitFor();
  assert.equal(await failed.locator(".download-status").textContent(), "Failed");
  assert.equal(await failed.locator(".download-value").textContent(), "");
  report.checks.cancel_and_failure_are_explicit = "pass";

  for (const width of [430, 320]) {
    await page.setViewportSize({ width, height: 760 });
    await tab("downloads").click();
    assert.equal(await dialog.evaluate((node) => node.scrollWidth <= node.clientWidth), true);
    assert.equal(await failed.evaluate((node) => node.scrollWidth <= node.clientWidth), true);
    await page.screenshot({ path: path.join(evidence, "settings-downloads-" + width + ".png") });
  }
  await page.getByRole("button", { name: "Close settings", exact: true }).click();
  await settings.click();
  assert.equal(await tab("downloads").getAttribute("aria-selected"), "true");
  assert.equal(await page.locator("#jobs-section").isVisible(), true);
  report.checks.narrow_settings_and_reopen = "pass";
  assert.deepEqual(report.console_errors, []);
  report.status = "pass";
}

main().catch((error) => {
  report.status = "fail";
  report.error = error.stack || String(error);
  process.exitCode = 1;
}).finally(async () => {
  if (browser) await browser.close();
  if (backend && backend.exitCode === null) {
    backend.kill("SIGTERM");
    await until(() => backend.exitCode !== null, 20000).catch(() => backend.kill("SIGKILL"));
  }
  fs.writeFileSync(path.join(evidence, "browser-settings.json"), JSON.stringify(report, null, 2) + "\n");
  console.log(JSON.stringify(report, null, 2));
  fs.rmSync(data, { recursive: true, force: true });
});
