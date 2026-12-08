const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const os = require("node:os");
const path = require("node:path");
const { test } = require("node:test");
const { execFileSync } = require("node:child_process");
const ClaudeProvider = require("./claude-provider.cjs");

test("one arm's provider gives each case its own plugin, guidance and inputs", async (t) => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), "tend-claude-provider-test-"));
  t.after(() => fs.rm(root, { recursive: true, force: true }));
  for (const name of ["first", "second"]) {
    await fs.mkdir(path.join(root, name, "workspace"), { recursive: true });
    await fs.writeFile(path.join(root, name, "workspace", "AGENTS.md"), `Guidance for ${name}`);
  }
  const loaded = [];
  // Replace only the SDK provider; the response passes through unchanged.
  class RecordingProvider extends ClaudeProvider {
    async loadProvider(config) {
      loaded.push(config);
      return { callApi: async (prompt) => ({ output: `Ran ${prompt}` }) };
    }
  }
  const provider = new RecordingProvider({ config: { prepared: root, model: "claude-opus-5-5", max_turns: 32 } });
  const results = await Promise.all(["first", "second"].map((name) =>
    provider.callApi(name, { test: { metadata: { case: name, kind: "focused" } } })));
  assert.deepEqual(results.map((result) => result.output), ["Ran first", "Ran second"]);
  for (const name of ["first", "second"]) {
    const workspace = path.join(root, name, "workspace");
    const config = loaded.find((settings) => settings.additional_directories[0] === workspace);
    assert.equal(config.prepared, undefined);
    assert.equal(config.model, "claude-opus-5-5");
    assert.equal(config.max_turns, 32);
    assert.equal(config.working_dir, undefined);
    assert.deepEqual(config.additional_directories, [workspace]);
    assert.deepEqual(config.plugins, [{ type: "local", path: path.join(workspace, "plugin") }]);
    assert.ok(config.append_system_prompt.startsWith(`Guidance for ${name}\n`));
    assert.ok(config.append_system_prompt.includes(`Read the starting files from ${workspace}.`));
  }
});

test("a trajectory attempt works in its own sandboxed copy and returns what it did", async (t) => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), "tend-claude-provider-test-"));
  t.after(() => fs.rm(root, { recursive: true, force: true }));
  const staged = path.join(root, "review", "workspace");
  const repository = path.join(staged, "repository");
  await fs.mkdir(repository, { recursive: true });
  await fs.writeFile(path.join(staged, "AGENTS.md"), `Guidance naming ${staged}/plugin`);
  const git = (...args) => execFileSync("git", ["-c", "user.name=t", "-c", "user.email=t@t", ...args], { cwd: repository });
  git("init", "-q");
  await fs.writeFile(path.join(repository, "code.txt"), "code\n");
  git("add", ".");
  git("commit", "-qm", "head");
  let seen;
  class RecordingProvider extends ClaudeProvider {
    async loadProvider(config) {
      seen = config;
      return {
        callApi: async () => {
          // The attempt reads the checkout and saves its artifact beside it.
          await fs.writeFile(path.join(config.working_dir, "..", "captured.md"), "EVENT: NONE\n");
          return {
            output: "Saved.",
            metadata: { toolCalls: [
              { name: "Bash", input: { command: "git diff base...HEAD" }, output: "diff", is_error: false },
              { name: "Read", input: { file_path: "code.txt" }, output: "code", is_error: false },
            ] },
          };
        },
      };
    }
  }
  const provider = new RecordingProvider({
    config: { prepared: root, tools: ["Read", "Grep", "Skill", "Write"], settings: { autoMemoryEnabled: false } },
  });
  const result = await provider.callApi("Review", {
    test: { metadata: { case: "review", kind: "trajectory", repository_instructions: true } },
  });
  const observed = JSON.parse(result.output);
  assert.equal(observed.artifact, "EVENT: NONE\n");
  assert.deepEqual(observed.items.map((item) => item.type), ["command_execution", "tool_call"]);
  assert.equal(observed.items[0].command, "git diff base...HEAD");
  assert.equal(observed.gitDiff, "");
  assert.equal(observed.gitStatus, "");
  assert.equal(observed.initialHead, observed.finalHead);
  // The attempt ran in a copy, started in the checkout with its own settings,
  // and could run Bash only inside a sandbox with no network.
  assert.notEqual(path.dirname(seen.working_dir), staged);
  assert.equal(path.basename(seen.working_dir), "repository");
  assert.deepEqual(seen.setting_sources, ["project"]);
  assert.ok(seen.tools.includes("Bash"));
  assert.equal(seen.settings.sandbox.enabled, true);
  assert.equal(seen.settings.sandbox.allowUnsandboxedCommands, false);
  assert.deepEqual(seen.settings.sandbox.network.allowedDomains, []);
  assert.ok(!seen.append_system_prompt.includes(staged));
  // The copy is gone once the attempt has been read.
  await assert.rejects(fs.access(path.dirname(seen.working_dir)));
});
