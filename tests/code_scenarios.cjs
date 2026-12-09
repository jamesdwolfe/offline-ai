// Real Python/Bash processes; only the assistant's initial message is a fixture.
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const os = require("node:os");
const path = require("node:path");
const net = require("node:net");
const { spawn } = require("node:child_process");
const { chromium } = require(process.env.OFFLINE_AI_PLAYWRIGHT ||
  path.join(os.homedir(), "Library/Caches/Offline AI Browser Tests/node_modules/playwright"));
const root = path.resolve(__dirname, "..");
const evidence = process.env.OFFLINE_AI_CODE_EVIDENCE || path.join(os.tmpdir(), "offline-ai-code-browser");

(async () => {
  const data = await fs.mkdtemp(path.join(os.tmpdir(), "offline-ai-code-ui-"));
  await fs.mkdir(evidence, { recursive: true });
  const report = { status: "fail", checks: {}, console_errors: [],
    scope: "Explicit assistant-code fixtures; execution, files, output, errors and cancellation are real." };
  const socket = net.createServer();
  await new Promise(resolve => socket.listen(0, "127.0.0.1", resolve));
  const port = socket.address().port;
  await new Promise(resolve => socket.close(resolve));
  const base = `http://127.0.0.1:${port}`;
  const server = spawn(process.env.OFFLINE_AI_TEST_PYTHON || "python3",
    ["-B", "tests/chat_fixture.py", "--data-dir", data, "--port", String(port), "--code-snippets"], { cwd: root });
  let browser, page, stderr = "";
  server.stderr.on("data", chunk => { stderr += chunk; });
  const exited = new Promise(resolve => server.on("exit", resolve));
  try {
    const seeded = await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error(stderr || "Startup timed out")), 15000);
      server.stdout.once("data", chunk => { clearTimeout(timer); resolve(JSON.parse(chunk.toString())); });
      server.once("error", reject);
    });
    browser = await chromium.launch({ executablePath: "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", headless: true });
    page = await browser.newPage({ viewport: { width: 1180, height: 850 }, permissions: ["clipboard-read", "clipboard-write"] });
    page.on("pageerror", error => report.console_errors.push(error.message));
    await page.goto(base);
    await page.waitForFunction(() => projects.ready);
    await page.locator(".chat-open").first().click();
    const demo = () => page.locator('[data-message-id="code-demo"]');
    const blocks = () => demo().locator(".code-block");
    await demo().waitFor();
    assert.equal(await demo().locator(".run-code").count(), 4);
    assert.equal(await blocks().nth(4).getByRole("button", { name: "Copy code" }).count(), 1);
    for (const width of [1180, 320]) {
      await page.setViewportSize({ width, height: 850 });
      await blocks().first().scrollIntoViewIfNeeded();
      const copy = await blocks().first().getByRole("button", { name: "Copy code" }).boundingBox();
      const run = await blocks().first().getByRole("button", { name: "Run Python code" }).boundingBox();
      assert.ok(run.x > copy.x && run.x + run.width <= width && Math.abs(run.y - copy.y) < 2);
    }
    await page.setViewportSize({ width: 1180, height: 850 });
    report.checks.run_beside_copy_desktop_and_320px = "pass";
    await blocks().first().getByRole("button", { name: "Copy code" }).click();
    assert.match(await page.evaluate(() => navigator.clipboard.readText()), /PYTHON-BROWSER/);
    report.checks.copy_unchanged = "pass";
    const runBlock = async index => {
      const before = await page.evaluate(() => state.chat.messages.length);
      await blocks().nth(index).getByRole("button", { name: /^Run / }).click();
      await page.waitForFunction(n => !state.busy && state.chat.messages.length > n, before, { timeout: 20000 });
      return page.evaluate(() => state.chat.messages.at(-1));
    };
    await page.locator("#prompt").fill("Keep this unsent draft.");
    const python = await runBlock(0);
    assert.equal(python.state, "complete");
    assert.equal(python.commands[0].exit_code, 0);
    assert.match(python.commands[0].output, /PYTHON-BROWSER/);
    assert.equal(await fs.readFile(path.join(data, "workspaces", seeded.chat, "python-block.txt"), "utf8"), "created");
    assert.equal(await page.locator("#prompt").inputValue(), "Keep this unsent draft.");
    report.checks.python_runs_and_preserves_draft = "pass";
    const bash = await runBlock(1);
    assert.equal(bash.state, "complete");
    assert.match(bash.commands[0].output, /bash-browser/);
    assert.equal(await fs.readFile(path.join(data, "workspaces", seeded.chat, "bash-block.txt"), "utf8"), "created");
    report.checks.bash_pipes_and_project_files = "pass";
    const failure = await runBlock(2);
    assert.equal(failure.state, "error");
    assert.equal(failure.commands[0].exit_code, 7);
    assert.match(failure.commands[0].output, /failure output/);
    report.checks.failure_has_actual_output_and_exit_status = "pass";
    const previousId = await page.evaluate(() => state.chat.messages.at(-1).id);
    await blocks().nth(3).getByRole("button", { name: "Run Bash code" }).click();
    await page.waitForFunction(id => state.chat.messages.at(-1)?.id !== id
      && state.chat.messages.at(-1)?.commands?.[0]?.pid, previousId);
    assert.equal(await blocks().first().getByRole("button", { name: "Run Python code" }).isDisabled(), true);
    await page.locator("#stop").click();
    await page.waitForFunction(() => !state.busy);
    assert.equal(await page.evaluate(() => state.chat.messages.at(-1).state), "stopped");
    report.checks.stop_cancels_and_disables_duplicate_runs = "pass";
    await page.reload();
    await page.waitForFunction(() => state.chat?.messages.at(-1)?.state === "stopped");
    assert.match(await page.locator(".command-status").allTextContents().then(values => values.join(" ")), /Cancelled/);
    report.checks.command_evidence_survives_reload = "pass";
    await blocks().first().scrollIntoViewIfNeeded();
    await page.screenshot({ path: path.join(evidence, "run-code.png") });
    assert.deepEqual(report.console_errors, []);
    report.status = "pass";
  } catch (error) {
    report.error = String(error.stack || error);
    if (page) await page.screenshot({ path: path.join(evidence, "failure.png") }).catch(() => {});
    process.exitCode = 1;
  } finally {
    if (browser) await browser.close();
    server.kill("SIGTERM");
    await exited;
    await fs.writeFile(path.join(evidence, "browser-code.json"), JSON.stringify(report, null, 2) + "\n");
    console.log(JSON.stringify(report, null, 2));
  }
})();
