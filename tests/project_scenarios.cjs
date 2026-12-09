// Real Chromium, isolated server; PDF rendering and checks are real, model replies are fixtures.
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const os = require("node:os");
const path = require("node:path");
const net = require("node:net");
const { spawn, execFileSync } = require("node:child_process");
const { chromium } = require(process.env.OFFLINE_AI_PLAYWRIGHT ||
  path.join(os.homedir(), "Library/Caches/Offline AI Browser Tests/node_modules/playwright"));
const root = path.resolve(__dirname, "..");
const python = process.env.OFFLINE_AI_TEST_PYTHON || "python3";
const evidence = process.env.OFFLINE_AI_PROJECT_EVIDENCE || path.join(os.tmpdir(), "offline-ai-project-browser");
const report = { status: "fail", checks: {}, console_errors: [],
  scope: "Isolated browser fixtures; check commands execute real Python. Model responses are explicit fixtures." };

async function waitForData(check, label) {
  const deadline = Date.now() + 30000;
  while (!await check()) {
    assert.ok(Date.now() < deadline, `Timed out waiting for ${label}`);
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
}

async function main() {
  const data = await fs.mkdtemp(path.join(os.tmpdir(), "offline-ai-project-ui-"));
  const socket = net.createServer();
  await new Promise((resolve) => socket.listen(0, "127.0.0.1", resolve));
  const port = socket.address().port;
  await new Promise((resolve) => socket.close(resolve));
  const base = `http://127.0.0.1:${port}`;
  const server = spawn(python, ["-B", "tests/chat_fixture.py", "--data-dir", data, "--port", String(port)], { cwd: root });
  let browser, page, errors = "";
  server.stderr.on("data", (chunk) => { errors += chunk; });
  const exited = new Promise((resolve) => server.on("exit", resolve));
  try {
    await new Promise((resolve, reject) => {
      const timeout = setTimeout(() => reject(new Error(errors || "Fixture startup timed out")), 15000);
      server.stdout.once("data", () => { clearTimeout(timeout); resolve(); });
      server.once("error", reject);
    });
    const token = (await (await fetch(base + "/api/bootstrap")).json()).token;
    const api = async (route, body) => {
      const response = await fetch(base + route, { method: body === undefined ? "GET" : "POST",
        headers: { "Content-Type": "application/json", "X-Local-Token": token },
        ...(body === undefined ? {} : { body: JSON.stringify(body) }) });
      const value = await response.json();
      assert.equal(response.ok, true, JSON.stringify(value));
      return value;
    };
    await fs.mkdir(evidence, { recursive: true });
    browser = await chromium.launch({ executablePath: "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", headless: true });
    page = await browser.newPage({ viewport: { width: 1180, height: 850 } });
    page.on("pageerror", (error) => report.console_errors.push(error.message));
    await page.goto(base);
    await page.waitForFunction(() => projects.ready);
    await page.getByRole("button", { name: "Project", exact: true }).click();
    await page.getByRole("dialog", { name: "Project", exact: true }).waitFor();
    const chat = await page.evaluate(() => state.chat.id);
    await page.locator("#project-dialog summary").filter({ hasText: "Add files" }).click();
    await page.locator("#project-new-path").fill("src/hello.py");
    await page.locator("#project-new-content").fill("print('PROJECT-CHECK')\n");
    await page.locator("#project-create-file").click();
    await page.locator("#project-files").getByRole("button", { name: "src", exact: true }).click();
    await page.locator("#project-files").getByRole("button", { name: "hello.py", exact: true }).waitFor();
    assert.equal(await fs.readFile(path.join(data, "workspaces", chat, "src/hello.py"), "utf8"), "print('PROJECT-CHECK')\n");
    report.checks.project_tree_creates_actual_file = "pass";
    await page.locator("#project-files").getByRole("button", { name: "hello.py", exact: true }).click();
    await page.locator("#file-preview").waitFor({ state: "visible" });
    assert.match(await page.locator("#file-preview-content").textContent(), /PROJECT-CHECK/);
    await page.locator("#insert-file-reference").click();
    assert.equal(await page.locator("#prompt").inputValue(), "@src/hello.py:1-1 ");
    await page.locator("#prompt").fill("Explain @src/he");
    await page.locator("#file-suggestions").getByRole("button", { name: "src/hello.py", exact: true }).click();
    assert.equal(await page.locator("#prompt").inputValue(), "Explain @src/hello.py ");
    report.checks.file_preview_and_at_file_suggestions = "pass";
    await page.getByRole("button", { name: "Send message", exact: true }).click();
    await page.getByRole("button", { name: "Stop response", exact: true }).waitFor();
    await page.locator("#prompt").fill("Follow up after this response.");
    const sendBox = await page.locator("#send").boundingBox();
    const stopBox = await page.locator("#stop").boundingBox();
    assert.ok(sendBox.x > stopBox.x && Math.abs(sendBox.y - stopBox.y) < 2);
    assert.equal(await page.locator("#queue-followup").count(), 0);
    await page.locator("#send").click();
    report.checks.send_arrow_beside_stop = "pass";
    await page.waitForFunction(() => document.querySelector("#prompt").value === "");
    await waitForData(async () => {
      const p = await api(`/api/chats/${chat}/project`);
      return p.queue.length === 1 && p.queue[0].state === "complete";
    }, "queued follow-up completion");
    await page.waitForFunction(() => !state.busy && state.chat.messages.at(-1).content === "Queued fixture answer.");
    const saved = await api(`/api/chats/${chat}`);
    assert.equal(saved.messages[0].references[0].path, "src/hello.py");
    assert.match(saved.messages[0].references[0].content, /PROJECT-CHECK/);
    report.checks.queued_followup_runs_after_active_chat_and_persists = "pass";
    report.checks.sent_file_reference_is_saved_in_history = "pass";
    await page.locator("#chat-search").fill("Follow up after");
    await page.waitForFunction(() => state.chats.length === 1);
    assert.match(await page.locator(".chat-search-snippet").textContent(), /Follow up after/);
    await page.locator("#chat-search").fill("not-present-search-token");
    await page.waitForFunction(() => state.chats.length === 0);
    await page.locator("#chat-search").fill("");
    await page.waitForFunction(() => state.chats.length >= 2);
    report.checks.chat_search_matches_message_content_and_handles_empty_results = "pass";

    await page.locator("#prompt").fill("Hold this fixture while I manage the queue.");
    await page.getByRole("button", { name: "Send message", exact: true }).click();
    await page.getByRole("button", { name: "Stop response", exact: true }).waitFor();
    await page.locator("#prompt").fill("Pause this follow-up.");
    await page.waitForFunction(() => !document.querySelector("#send").disabled);
    await page.setViewportSize({ width: 320, height: 760 });
    const narrowSend = await page.locator("#send").boundingBox();
    const narrowStop = await page.locator("#stop").boundingBox();
    assert.ok(narrowSend.x + narrowSend.width <= 320 && narrowStop.x >= 0);
    assert.ok(narrowSend.x > narrowStop.x && Math.abs(narrowSend.y - narrowStop.y) < 2);
    await page.setViewportSize({ width: 1180, height: 850 });
    report.checks.narrow_send_and_stop_fit = "pass";
    await page.locator("#prompt").press("Enter");
    await page.waitForFunction(() => document.querySelector("#prompt").value === "");
    await page.getByRole("button", { name: "Project", exact: true }).click();
    await page.getByRole("tab", { name: "Queue", exact: true }).click();
    await page.locator("#project-queue").getByRole("button", { name: "Pause", exact: true }).click();
    await page.locator("#project-queue").getByRole("button", { name: "Resume", exact: true }).waitFor();
    page.once("dialog", (dialog) => dialog.accept("Edited queued follow-up."));
    await page.locator("#project-queue").getByRole("button", { name: "Edit", exact: true }).click();
    await page.locator("#project-queue").getByText("Edited queued follow-up.", { exact: true }).waitFor();
    await page.locator("#project-queue").getByRole("button", { name: "Remove", exact: true }).click();
    await waitForData(async () => (await api(`/api/chats/${chat}/project`)).queue.at(-1).state === "cancelled", "queue cancellation");
    await page.locator("#close-project").click();
    await page.getByRole("button", { name: "Stop response", exact: true }).click();
    await page.waitForFunction(() => !state.busy);
    report.checks.queue_pause_edit_and_remove_are_persistent = "pass";

    await api("/api/settings", { agent_commands: true });
    await page.getByRole("button", { name: "Project", exact: true }).click();
    await page.getByRole("tab", { name: "Checks", exact: true }).click();
    await page.locator("#project-check-config").fill(JSON.stringify([{ name: "Python", argv: [python, "src/hello.py"] }]));
    await page.locator("#project-save-checks").click();
    await page.locator("#project-feedback").filter({ hasText: "Saved" }).waitFor();
    await page.locator("#project-run-checks").click();
    await page.waitForFunction(() => !state.busy && state.chat.messages.at(-1).checks?.[0]?.state === "passed");
    assert.equal(await page.locator(".command-output").last().textContent(), "PROJECT-CHECK\n");
    assert.match(await page.locator(".check-result").last().textContent(), /Python: passed/);
    report.checks.run_checks_executes_python_and_displays_actual_result = "pass";

    await page.locator("#open-project").click();
    await page.locator("#project-files").getByRole("button", { name: "src", exact: true }).click();
    await page.locator("#project-files").getByRole("button", { name: "hello.py", exact: true }).click();
    await page.locator("#run-project-python").waitFor({ state: "visible" });
    await page.locator("#run-project-python").click();
    await page.waitForFunction(() => !state.busy && state.chat.messages.at(-1).content?.includes("finished with exit code 0"));
    assert.equal(await page.locator(".command-output").last().textContent(), "PROJECT-CHECK\n");
    report.checks.file_preview_runs_real_python_without_model_roundtrip = "pass";

    await page.getByRole("button", { name: "Project", exact: true }).click();
    await page.getByRole("tab", { name: "Checkpoints", exact: true }).click();
    await page.locator("#project-checkpoints").getByRole("button", { name: "Continue from checkpoint" }).first().waitFor();
    report.checks.checkpoint_visible_after_real_checks = "pass";
    await page.getByRole("tab", { name: "Files", exact: true }).click();
    await page.locator("#project-dialog details").filter({ has: page.locator("#project-workspace") }).locator(":scope > summary").click();
    await page.locator("#project-instructions").fill("Keep changes local.");
    await page.locator("#project-save").click();
    await page.locator("#project-feedback").filter({ hasText: "Saved" }).waitFor();
    await page.locator(".project-memory summary").click();
    await page.locator("#project-memory").fill("PROJECT-MEMORY-742");
    await page.locator("#project-save-memory").click();
    await page.locator("#project-feedback").filter({ hasText: "Memory saved" }).waitFor();
    await page.getByRole("tab", { name: "Checks", exact: true }).click();
    await page.locator("[data-project-panel=checks] summary").filter({ hasText: "Expected outputs" }).click();
    await page.locator("#project-artifacts").fill(JSON.stringify([{ path: "src/hello.py", kind: "python", contains: ["PROJECT-CHECK"] }]));
    await page.locator("#project-save-checks").click();
    await page.locator("#project-feedback").filter({ hasText: "Saved" }).waitFor();
    await page.locator("#close-project").click();
    await page.reload();
    await page.waitForFunction(() => projects.ready && state.chat?.id);
    await page.getByRole("button", { name: "Project", exact: true }).click();
    await page.locator("#project-dialog").waitFor({ state: "visible" });
    assert.equal(await page.locator("#project-instructions").inputValue(), "Keep changes local.");
    assert.match(await page.locator("#project-check-config").inputValue(), /Python/);
    assert.equal(await page.locator("#project-memory").inputValue(), "PROJECT-MEMORY-742");
    assert.match(await page.locator("#project-artifacts").inputValue(), /PROJECT-CHECK/);
    assert.equal(await page.locator(".project-memory").getAttribute("open"), null);
    report.checks.memory_and_output_requirements_persist_in_collapsed_controls = "pass";
    report.checks.project_configuration_survives_reload = "pass";
    await page.screenshot({ path: path.join(evidence, "project-desktop.png") });
    await page.locator("#close-project").click();

    await api(`/api/chats/${chat}/project-file`, { path: "src/other.py", content: "OTHER-REFERENCE\n" });
    await page.locator(`[data-message-id="${saved.messages[0].id}"]`).getByRole("button", { name: "Edit message", exact: true }).click();
    await page.locator("#message-edit-text").fill("Explain @src/other.py");
    await page.locator("#save-message-edit").click();
    await page.waitForFunction((id) => !state.busy && state.chat.id !== id && state.chat.messages.length === 2, chat);
    const branch = await api(`/api/chats/${await page.evaluate(() => state.chat.id)}`);
    assert.equal(branch.messages[0].references[0].path, "src/other.py");
    assert.equal(branch.messages[0].references[0].content, "OTHER-REFERENCE");
    assert.equal((await api(`/api/chats/${chat}`)).messages[0].references[0].path, "src/hello.py");
    report.checks.edited_message_refreshes_references_in_new_branch = "pass";

    await page.locator("#new-chat").click();
    await page.getByRole("button", { name: "Project", exact: true }).click();
    await page.locator("#project-dialog").waitFor({ state: "visible" });
    const other = await page.evaluate(() => state.chat.id);
    assert.notEqual(other, chat);
    assert.equal((await api(`/api/chats/${other}/files`, {})).files.length, 0);
    report.checks.new_chat_has_separate_empty_project = "pass";
    await page.locator("#close-project").click();
    await page.locator("#prompt").fill("Create documents/chat-result.txt. CHAT-FILE-CREATE");
    await page.getByRole("button", { name: "Send message", exact: true }).click();
    await page.waitForFunction(() => !state.busy && state.chat.messages.at(-1).changes?.[0]?.verified);
    const filePath = path.join(data, "workspaces", other, "documents/chat-result.txt");
    assert.equal(await fs.readFile(filePath, "utf8"), "CHAT-FILE-CREATED\n");
    assert.equal(await page.locator("#project-context, .project-results").count(), 0);
    assert.equal(await page.locator(".message.assistant").last().locator(".agent-panel").count(), 0);
    await page.locator("#open-project").click();
    await page.locator("#project-files").getByRole("button", { name: "documents", exact: true }).click();
    await page.locator("#project-files").getByRole("button", { name: "chat-result.txt", exact: true }).click();
    await page.locator("#file-preview").waitFor({ state: "visible" });
    assert.equal(await page.locator("#file-preview-content").textContent(), "CHAT-FILE-CREATED");
    await page.locator("#close-file-preview").click();
    await page.locator("#close-project").click();
    report.checks.chat_creates_real_file_without_project_metadata_in_chat = "pass";

    await page.locator("#prompt").fill("Read documents/chat-result.txt, then use edit_file to update it. CHAT-FILE-EDIT");
    await page.getByRole("button", { name: "Send message", exact: true }).click();
    await page.waitForFunction(() => !state.busy && state.chat.messages.at(-1).changes?.[0]?.action === "modified");
    assert.equal(await fs.readFile(filePath, "utf8"), "CHAT-FILE-EDITED\n");
    await page.reload();
    await page.waitForFunction(() => projects.ready && state.chat?.messages.at(-1).changes?.[0]?.verified);
    assert.equal(await page.locator("#project-context, .project-results, .message .agent-panel").count(), 0);
    await page.locator("#open-project").click();
    await page.locator("#project-files").getByRole("button", { name: "documents", exact: true }).click();
    await page.locator("#project-files").getByRole("button", { name: "chat-result.txt", exact: true }).click();
    await page.locator("#file-preview").waitFor({ state: "visible" });
    assert.equal(await page.locator("#file-preview-content").textContent(), "CHAT-FILE-EDITED");
    await page.locator("#close-file-preview").click();
    await page.locator("#close-project").click();
    report.checks.chat_edits_persist_and_remain_available_in_project = "pass";
    await page.locator("#open-project").click();
    await page.locator("#project-dialog").waitFor({ state: "visible" });
    assert.equal(await page.locator("#project-summary, #project-tree, #project-layout").count(), 0);
    assert.equal(await page.locator("#project-workspace").isVisible(), false);
    const compactBox = await page.locator("#project-dialog").boundingBox();
    assert.ok(compactBox.width <= 640 && compactBox.height < 600, JSON.stringify(compactBox));
    assert.equal(await page.locator("#project-reveal").textContent(), "Show in Finder");
    await page.locator("#project-files").getByRole("button", { name: "documents", exact: true }).click();
    const opened = [];
    await page.route("**/api/chats/*/open-folder", async (route) => {
      opened.push({ url: route.request().url(), body: route.request().postDataJSON() });
      await route.fulfill({ status: 200, contentType: "application/json", body: '{"ok":true}' });
    });
    await page.locator("#project-reveal").click();
    await page.waitForFunction(() => !projects.revealing);
    assert.equal(opened.length, 1);
    assert.ok(opened[0].url.endsWith(`/api/chats/${other}/open-folder`));
    assert.deepEqual(opened[0].body, { path: "documents" });
    await page.unroute("**/api/chats/*/open-folder");
    await page.route("**/api/chats/*/open-folder", (route) => route.fulfill({
      status: 503, contentType: "application/json", body: '{"error":"File browser unavailable"}',
    }));
    await page.locator("#project-reveal").click();
    await page.locator("#project-feedback").filter({ hasText: "File browser unavailable" }).waitFor();
    assert.equal(await page.locator("#project-reveal").isEnabled(), true);
    await page.unroute("**/api/chats/*/open-folder");
    report.checks.folder_button_targets_only_the_visible_project_and_handles_errors = "pass";
    await page.locator("#project-refresh").click();
    await page.locator("#project-up").click();
    await page.locator("#project-files").getByRole("button", { name: "src", exact: true }).waitFor();
    await page.locator("#close-project").click();
    await page.locator("#open-project").click();
    await page.locator("#project-dialog").waitFor({ state: "visible" });
    await page.screenshot({ path: path.join(evidence, "chat-project-files.png") });
    await page.locator("#close-project").click();
    report.checks.project_panel_has_one_compact_browser_and_collapsed_settings = "pass";

    await page.locator("#open-project").click();
    await page.locator("#project-dialog summary").filter({ hasText: /^Changes$/ }).click();
    const latestChange = page.locator("#project-changes .project-record").first();
    await latestChange.getByRole("button", { name: "Diff", exact: true }).click();
    await latestChange.locator("pre").waitFor({ state: "visible" });
    assert.match(await latestChange.locator("pre").textContent(), /-CHAT-FILE-CREATED/);
    await fs.writeFile(filePath, "EXTERNAL-EDIT\n");
    await latestChange.getByRole("button", { name: "Undo", exact: true }).click();
    await page.locator("#project-feedback").filter({ hasText: "file changed" }).waitFor();
    assert.equal(await fs.readFile(filePath, "utf8"), "EXTERNAL-EDIT\n");
    await fs.writeFile(filePath, "CHAT-FILE-EDITED\n");
    await latestChange.getByRole("button", { name: "Undo", exact: true }).click();
    await page.locator("#project-feedback").filter({ hasText: "File change undone" }).waitFor();
    assert.equal(await fs.readFile(filePath, "utf8"), "CHAT-FILE-CREATED\n");
    assert.match(await page.locator("#project-changes .project-record").first().textContent(), /Undone/);
    await page.screenshot({ path: path.join(evidence, "project-changes.png") });
    await page.locator("#close-project").click();
    report.checks.diff_and_undo_preserve_conflicting_user_edits = "pass";

    const queuedFile = await api(`/api/chats/${other}/queue`, { kind: "chat", content: "Create outputs/queued-result.txt. CHAT-FILE-QUEUE" });
    await waitForData(async () => {
      const project = await api(`/api/chats/${other}/project`);
      return project.queue.some((item) => item.id === queuedFile.id && item.state === "complete");
    }, "queued file completion");
    const queuedReply = (await api(`/api/chats/${other}`)).messages.at(-1);
    assert.equal(queuedReply.changes?.[0]?.path, "outputs/queued-result.txt", JSON.stringify(queuedReply));
    assert.equal(await fs.readFile(path.join(data, "workspaces", other, "outputs/queued-result.txt"), "utf8"), "CHAT-FILE-CREATED\n");
    await page.waitForFunction(() => state.chat.messages.at(-1).changes?.[0]?.path === "outputs/queued-result.txt");
    report.checks.queued_chat_creates_actual_project_file = "pass";

    await page.locator("#prompt").fill("Create ghost.txt. CHAT-FILE-NO-WRITE");
    await page.getByRole("button", { name: "Send message", exact: true }).click();
    await page.waitForFunction(() => !state.busy && state.chat.messages.at(-1).state === "error");
    assert.match(await page.locator(".message.assistant").last().locator(".message-error").textContent(), /did not execute the requested file change/);
    assert.equal(await page.locator(".message.assistant").last().locator(".message-body").textContent(), "");
    await assert.rejects(fs.access(path.join(data, "workspaces", other, "ghost.txt")));
    report.checks.text_only_save_claim_is_rejected_visibly_without_a_fake_file = "pass";

    const pdf = execFileSync(python, ["-B", "-c",
      "import sys; sys.path.insert(0, 'tests'); from test_projects import pdf_fixture; sys.stdout.buffer.write(pdf_fixture(scanned=True, scan_text='SCAN742'))"], { cwd: root });
    await page.locator("#file-input").setInputFiles({ name: "scan.pdf", mimeType: "application/pdf", buffer: pdf });
    await page.waitForFunction(() => !state.uploading && state.attachments.length === 1);
    assert.match(await page.locator("#attachments").textContent(), /PDF \/ pages 1-1 \/ Vision/);
    report.checks.scanned_pdf_upload_uses_local_renderer_and_page_metadata = "pass";
    await page.getByRole("button", { name: "Project", exact: true }).click();
    const importLocation = await page.evaluate(() => ({ chat: projects.chatId, folder: projects.directory }));
    const largeProjectText = Buffer.alloc(450000, 65);
    await page.locator("#project-import-input").setInputFiles({
      name: "large-project.txt", mimeType: "text/plain", buffer: largeProjectText,
    });
    await page.locator("#project-files").getByRole("button", { name: "large-project.txt", exact: true }).waitFor();
    const imported = path.join(data, "workspaces", importLocation.chat,
      importLocation.folder === "." ? "" : importLocation.folder, "large-project.txt");
    assert.deepEqual(await fs.readFile(imported), largeProjectText);
    report.checks.browser_project_import_over_old_400kb_limit = "pass";

    for (const width of [430, 320]) {
      await page.setViewportSize({ width, height: 760 });
      for (const name of ["Files", "Checks", "Queue", "Checkpoints"]) {
        await page.getByRole("tab", { name, exact: true }).click();
        const box = await page.locator("#project-dialog").boundingBox();
        assert.ok(box.x >= 0 && box.x + box.width <= width + 1);
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      }
      await page.screenshot({ path: path.join(evidence, `project-${width}.png`) });
      report.checks[`project_tabs_fit_${width}`] = "pass";
    }
    assert.deepEqual(report.console_errors, []);
    report.status = "pass";
  } catch (error) {
    report.error = error.stack;
    if (page) await page.screenshot({ path: path.join(evidence, "failure.png") });
    throw error;
  } finally {
    await fs.mkdir(evidence, { recursive: true });
    await fs.writeFile(path.join(evidence, "browser-projects.json"), JSON.stringify(report, null, 2));
    await browser?.close();
    server.kill("SIGTERM");
    await exited;
    await fs.rm(data, { recursive: true, force: true });
    console.log(JSON.stringify(report, null, 2));
  }
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
