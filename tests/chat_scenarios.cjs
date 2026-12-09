// Real Chromium with explicit local response fixtures; never opens normal app storage.
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const os = require("node:os");
const path = require("node:path");
const net = require("node:net");
const { spawn } = require("node:child_process");
const { chromium } = require(process.env.OFFLINE_AI_PLAYWRIGHT ||
  path.join(os.homedir(), "Library/Caches/Offline AI Browser Tests/node_modules/playwright"));

const root = path.resolve(__dirname, "..");
const evidence = process.env.OFFLINE_AI_CHAT_EVIDENCE || path.join(root, "release-validation/chat-agent");
const report = { status: "fail", checks: {}, console_errors: [],
  fixtures: "Local test server with explicit chat/agent responses; no model inference or real agent writes in this browser suite." };

async function main() {
  const data = await fs.mkdtemp(path.join(os.tmpdir(), "offline-ai-chat-ui-"));
  const socket = net.createServer();
  await new Promise((resolve) => socket.listen(0, "127.0.0.1", resolve));
  const port = socket.address().port;
  await new Promise((resolve) => socket.close(resolve));
  const url = `http://127.0.0.1:${port}`;
  const server = spawn("python3", ["-B", "tests/chat_fixture.py", "--data-dir", data, "--port", String(port)], { cwd: root });
  let errors = "", browser, page;
  server.stderr.on("data", (chunk) => { errors += chunk; });
  const exited = new Promise((resolve) => server.on("exit", resolve));
  try {
    const seeded = await new Promise((resolve, reject) => {
      const timeout = setTimeout(() => reject(new Error("Fixture startup timed out: " + errors)), 15000);
      server.stdout.once("data", (chunk) => { clearTimeout(timeout); resolve(JSON.parse(chunk.toString())); });
      server.once("error", (error) => { clearTimeout(timeout); reject(error); });
      server.once("exit", (code) => { clearTimeout(timeout); reject(new Error("Fixture exited: " + code + errors)); });
    });
    const token = (await (await fetch(url + "/api/bootstrap")).json()).token;
    const api = async (route) => (await fetch(url + route, { headers: { "X-Local-Token": token } })).json();
    browser = await chromium.launch({ executablePath: "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", headless: true });
    const context = await browser.newContext({ viewport: { width: 1180, height: 850 }, permissions: ["clipboard-read", "clipboard-write"] });
    page = await context.newPage();
    page.on("pageerror", (error) => report.console_errors.push(error.message));
    page.on("console", (message) => { if (message.type() === "error" && !message.text().includes("400 (Bad Request)")) report.console_errors.push(message.text()); });
    await fs.mkdir(evidence, { recursive: true });
    await page.goto(url);
    await page.locator(".chat-open").first().click();
    await page.locator("#messages .message").nth(31).waitFor();
    assert.equal(await page.locator(".message.user .message-actions").count(), 16);
    assert.equal(await page.locator(".message.assistant .message-actions").count(), 16);
    report.checks.compact_actions_on_both_roles = "pass";

    const composer = page.locator("#prompt");
    await composer.fill("Unsent history draft");
    await composer.press("ArrowUp");
    assert.equal(await composer.inputValue(), "Question 15: explain local workflows.");
    await composer.press("ArrowUp");
    assert.equal(await composer.inputValue(), "Question 14: explain local workflows.");
    await composer.press("ArrowDown");
    assert.equal(await composer.inputValue(), "Question 15: explain local workflows.");
    await composer.press("ArrowDown");
    assert.equal(await composer.inputValue(), "Unsent history draft");
    await composer.fill("First line\nSecond line");
    await composer.press("ArrowUp");
    assert.equal(await composer.inputValue(), "First line\nSecond line");
    await composer.evaluate((input) => input.setSelectionRange(0, 0));
    await composer.press("ArrowUp");
    assert.equal(await composer.inputValue(), "Question 15: explain local workflows.");
    await page.locator("#new-chat").click();
    await page.locator(`.chat-open[title="Question 0: explain local workflows."]`).click();
    await page.waitForFunction((id) => state.chat?.id === id, seeded.chat);
    assert.equal(await composer.inputValue(), "First line\nSecond line");
    await composer.fill("");
    report.checks.arrow_history_preserves_multiline_caret_and_per_chat_draft = "pass";

    const originalUser = () => page.locator('[data-message-id="user-0"]');
    await originalUser().getByRole("button", { name: "Copy message", exact: true }).click();
    assert.match(await page.evaluate(() => navigator.clipboard.readText()), /Question 0/);
    report.checks.copy_message = "pass";
    await page.locator("#prompt").fill("Explain:");
    await originalUser().getByLabel("More message actions").click();
    await originalUser().getByRole("button", { name: "Quote", exact: true }).click();
    assert.match(await page.locator("#prompt").inputValue(), /^Explain:\n\n> Question 0/);
    report.checks.quote_preserves_draft = "pass";

    await page.locator('[data-message-id="user-1"]').getByRole("button", { name: "Edit message", exact: true }).click();
    await page.locator("#message-edit-text").fill("");
    await page.locator("#save-message-edit").click();
    await page.locator("#message-edit-error").filter({ hasText: "Edit a user message" }).waitFor();
    assert.equal((await api("/api/chats")).length, 1);
    report.checks.invalid_edit_does_not_branch = "pass";
    await page.locator("#close-message-editor").click();
    await originalUser().getByRole("button", { name: "Edit message", exact: true }).click();
    await page.locator("#message-edit-text").fill("Edited request with attachment");
    await page.locator("#save-message-edit").click();
    await page.waitForFunction(() => !document.querySelector("#message-editor").open && !state.busy);
    const editedId = await page.evaluate(() => state.chat.id);
    assert.notEqual(editedId, seeded.chat);
    const edited = await api("/api/chats/" + editedId);
    assert.equal(edited.messages[0].content, "Edited request with attachment");
    assert.equal(edited.messages[0].attachments[0].name, "notes.custom");
    assert.equal(edited.messages.length, 2);
    assert.equal((await api("/api/chats/" + seeded.chat)).messages.length, 32);
    report.checks.edit_forks_and_keeps_original_and_attachment = "pass";

    await page.getByLabel("More message actions").last().click();
    const downloadReady = page.waitForEvent("download");
    await page.getByRole("button", { name: "Save as Markdown", exact: true }).last().click();
    const download = await downloadReady;
    assert.match(await fs.readFile(await download.path(), "utf8"), /Fixture answer/);
    report.checks.save_message_markdown = "pass";

    await page.locator(`.chat-open[title="Question 0: explain local workflows."]`).click();
    await page.waitForFunction((id) => state.chat?.id === id, seeded.chat);
    assert.match(await page.locator("#prompt").inputValue(), /^Explain:/);
    report.checks.branching_restores_original_draft = "pass";
    await page.locator('[data-message-id="assistant-3"]').getByRole("button", { name: "Regenerate response" }).click();
    await page.waitForFunction(() => !state.busy);
    const retriedId = await page.evaluate(() => state.chat.id);
    const retried = await api("/api/chats/" + retriedId);
    assert.equal(retried.messages.length, 8);
    assert.match(retried.messages.at(-1).content, /Fixture answer/);
    assert.match((await api("/api/chats/" + seeded.chat)).messages[7].content, /Answer 3/);
    report.checks.retry_older_answer_keeps_original_history = "pass";

    await page.getByLabel("More message actions").last().click();
    await page.getByRole("button", { name: "Branch from here", exact: true }).last().click();
    await page.waitForFunction((id) => !state.busy && state.chat.id !== id, retriedId);
    assert.equal((await api("/api/chats/" + await page.evaluate(() => state.chat.id))).messages.length, 8);
    report.checks.branch_from_answer_without_generation = "pass";

    await page.locator("#prompt").fill("Hold this fixture response while scrolling");
    await page.getByRole("button", { name: "Send message", exact: true }).click();
    await page.getByRole("button", { name: "Stop response", exact: true }).waitFor();
    await page.waitForFunction(() => state.chat.messages.at(-1)?.state === "streaming");
    await page.locator("#scroll-area").evaluate((node) => {
      node.scrollTop = node.scrollHeight;
      node.scrollTop -= 18;
    });
    await page.locator("#jump-latest").waitFor({ state: "visible" });
    const beforeMoreText = await page.evaluate(() => state.chat.messages.at(-1).content.length);
    const readingTop = await page.locator("#scroll-area").evaluate((node) => node.scrollTop);
    await page.waitForFunction((length) =>
      state.chat.messages.at(-1).content.length > length + 15, beforeMoreText, { timeout: 15000 });
    assert.ok(Math.abs((await page.locator("#scroll-area").evaluate((node) => node.scrollTop)) - readingTop) < 2);
    report.checks.small_upward_scroll_pauses_follow_during_stream = "pass";
    await page.locator("#prompt").fill("Keep my next draft");
    await page.locator("#prompt").press("Shift+Enter");
    assert.equal(await page.locator("#prompt").inputValue(), "Keep my next draft\n");
    await page.locator("#scroll-area").evaluate((node) => { node.scrollTop = 0; });
    await page.locator("#jump-latest").waitFor({ state: "visible" });
    await page.waitForFunction(() => document.querySelector(".message.assistant:last-child .message-body").textContent.length > 30);
    assert.ok(await page.locator("#scroll-area").evaluate((node) => node.scrollTop < 100));
    report.before_stop = await page.evaluate(() => ({
      busy: state.busy, active: document.activeElement.id, menus: document.querySelectorAll(".message-menu[open]").length,
    }));
    await page.locator("#prompt").press("Escape");
    await page.waitForFunction(() => !state.busy);
    assert.equal(await page.locator("#prompt").inputValue(), "Keep my next draft\n");
    report.scroll_after_stop = await page.locator("#scroll-area").evaluate((node) => ({
      top: node.scrollTop, height: node.scrollHeight, viewport: node.clientHeight,
    }));
    assert.equal(await page.evaluate(() => state.chat.messages.at(-1).state), "stopped");
    assert.ok(report.scroll_after_stop.top < 100, JSON.stringify(report));
    report.checks.draft_during_stream_enter_and_escape_stop = "pass";
    report.checks.reading_history_does_not_auto_scroll = "pass";
    await page.locator("#jump-latest").click();
    await page.waitForFunction(() => document.querySelector("#jump-latest").hidden);
    report.checks.jump_to_latest = "pass";

    await page.locator("#prompt").fill("");
    await page.getByLabel("More message actions").last().click();
    await page.getByRole("button", { name: "Continue", exact: true }).click();
    await page.waitForFunction(() => !state.busy && state.chat.messages.at(-1).state === "complete");
    assert.match((await api("/api/chats/" + await page.evaluate(() => state.chat.id))).messages.at(-2).content, /^Continue your previous answer/);
    report.checks.continue_stopped_answer = "pass";

    const refreshURL = url + "/api/chats/" + await page.evaluate(() => state.chat.id);
    let releaseRefresh;
    const heldRefresh = new Promise((resolve) => { releaseRefresh = resolve; });
    const holdHistory = async (route) => { await heldRefresh; await route.continue(); };
    await page.route(refreshURL, holdHistory);
    const refreshing = page.waitForRequest((request) => request.method() === "GET" && request.url() === refreshURL);
    try {
      await page.locator("#prompt").fill("Check final history refresh.");
      await page.getByRole("button", { name: "Send message", exact: true }).click();
      await refreshing;
      assert.equal(await page.evaluate(() => state.busy), true);
      assert.equal(await page.getByRole("button", { name: "Regenerate response" }).last().isDisabled(), true);
      await page.locator("#prompt").fill("Next draft during history refresh");
      await page.locator("#prompt").press("Shift+Enter");
      assert.equal(await page.locator("#prompt").inputValue(), "Next draft during history refresh\n");
    } finally {
      releaseRefresh();
    }
    await page.waitForFunction(() => !state.busy);
    await page.unroute(refreshURL, holdHistory);
    assert.equal(await page.locator("#prompt").inputValue(), "Next draft during history refresh\n");
    report.checks.reply_waits_for_saved_history_before_unlock = "pass";

    await page.locator("#mode").selectOption("agent");
    await page.locator("#prompt").fill("Show an agent fixture");
    await page.getByRole("button", { name: "Send message", exact: true }).click();
    await page.locator(".agent-panel").last().waitFor();
    await page.locator("#prompt").fill("Draft for after the agent");
    const panel = page.locator(".agent-panel").last();
    await panel.locator(".agent-trace > summary").click();
    await panel.locator(".tool-event > summary").first().click();
    await panel.evaluate((node) => { window.fixturePanel = node; });
    await panel.locator(".command-card").waitFor();
    assert.equal(await panel.locator(".command-output").isVisible(), true);
    assert.equal(await panel.locator(".command-output").textContent(), "Hello, World!\n");
    assert.equal(await panel.locator(".command-argv").textContent(), "python3 hello.py");
    await panel.locator(".command-details > summary").click();
    await panel.locator(".command-card").evaluate((node) => { window.fixtureCommand = node; });
    await page.waitForFunction(() => !state.busy);
    assert.equal(await panel.evaluate((node) => node === window.fixturePanel), true);
    assert.equal(await panel.locator(".command-card").evaluate((node) => node === window.fixtureCommand), true);
    assert.equal(await panel.locator(".command-details").getAttribute("open"), "");
    assert.equal(await panel.locator(".command-status").textContent(), "Exit 0");
    assert.match(await panel.locator(".command-evidence").textContent(), /PID 123/);
    report.checks.command_output_visible_without_expanding_activity = "pass";
    report.checks.command_cards_preserve_details_across_polling = "pass";
    assert.equal(await panel.locator(".agent-trace").getAttribute("open"), "");
    assert.equal(await panel.locator(".tool-event").first().getAttribute("open"), "");
    assert.equal(await page.locator("#prompt").inputValue(), "Draft for after the agent");
    assert.equal(await panel.locator('[data-phase][data-state="complete"]').count(), 3);
    assert.match(await panel.locator(".agent-tasks > summary").textContent(), /2\/2 tasks/);
    assert.equal(await panel.locator(".agent-changes, .agent-folder").count(), 0);
    assert.equal(await page.locator("#project-context, .project-results").count(), 0);
    assert.equal(await page.evaluate(() => state.chat.messages.at(-1).changes[0].verified), true);
    await page.locator("#open-project").click();
    await page.locator("#project-dialog").waitFor({ state: "visible" });
    await page.locator("#project-dialog details").filter({ has: page.locator("#project-workspace") }).locator(":scope > summary").click();
    await page.locator("#project-copy-folder").click();
    assert.match(await page.evaluate(() => navigator.clipboard.readText()), /workspaces/);
    await page.locator("#close-project").click();
    report.checks.agent_stages_tasks_and_background_file_records = "pass";
    report.checks.agent_polling_preserves_panel_details_and_draft = "pass";
    report.checks.copy_workspace_path_from_project_only = "pass";
    await page.screenshot({ path: path.join(evidence, "chat-agent-desktop.png") });

    await page.reload();
    await page.locator(".agent-panel").last().waitFor();
    assert.equal(await page.locator(".agent-changes, .agent-folder, .project-results").count(), 0);
    assert.equal(await page.evaluate(() => state.chat.messages.findLast((message) => message.job_kind === "agent").changes[0].verified), true);
    assert.equal(await page.locator(".command-output").last().textContent(), "Hello, World!\n");
    assert.equal(await page.locator(".command-status").last().textContent(), "Exit 0");
    report.checks.command_evidence_survives_reload = "pass";
    report.checks.agent_progress_survives_reload = "pass";
    await page.locator("#prompt").fill("");
    await page.getByLabel("More message actions").last().click();
    await page.getByRole("button", { name: "Continue task", exact: true }).click();
    await page.getByRole("button", { name: "Stop response", exact: true }).waitFor();
    await page.getByRole("button", { name: "Stop response", exact: true }).click();
    await page.waitForFunction(() => !state.busy);
    assert.equal(await page.evaluate(() => state.chat.messages.at(-1).state), "stopped");
    report.checks.explicit_agent_continue_and_cancel = "pass";

    for (const width of [430, 320]) {
      await page.setViewportSize({ width, height: 760 });
      await page.getByLabel("More message actions").last().click();
      const box = await page.locator(".message-menu[open] .message-menu-items").boundingBox();
      assert.ok(box.x >= 0 && box.x + box.width <= width, JSON.stringify(box));
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      await page.keyboard.press("Escape");
      assert.equal(await page.locator(".message-menu[open]").count(), 0);
      await page.screenshot({ path: path.join(evidence, `chat-agent-${width}.png`) });
      report.checks[`narrow_${width}_menus_and_layout`] = "pass";
    }
    await page.setViewportSize({ width: 1180, height: 850 });
    await page.locator("#new-chat").click();
    const largeBytes = Buffer.alloc(9 * 1024 * 1024, 65);
    await page.locator("#file-input").setInputFiles({
      name: "large-notes.txt", mimeType: "text/plain", buffer: largeBytes,
    });
    await page.waitForFunction(() => !state.uploading && state.attachments.length === 1);
    assert.equal(await page.evaluate(() => state.attachments[0].size), largeBytes.length);
    assert.match(await page.locator("#attachments").textContent(), /large-notes.txt/);
    report.checks.browser_upload_over_old_8_mib_limit = "pass";
    assert.deepEqual(report.console_errors, []);
    report.status = "pass";
  } catch (error) {
    report.error = error.stack;
    if (page) {
      report.failure_state = await page.evaluate(() => ({
        busy: state.busy, last: state.chat?.messages.at(-1)?.state,
      }));
      await page.screenshot({ path: path.join(os.homedir(), "Library/Caches/Offline AI Validation/chat-agent-browser-failure.png") });
    }
    throw error;
  } finally {
    await fs.mkdir(evidence, { recursive: true });
    await fs.writeFile(path.join(evidence, "browser-chat.json"), JSON.stringify(report, null, 2) + "\n");
    await browser?.close();
    server.kill("SIGTERM");
    await exited;
    await fs.rm(data, { recursive: true, force: true });
    console.log(JSON.stringify(report, null, 2));
  }
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
