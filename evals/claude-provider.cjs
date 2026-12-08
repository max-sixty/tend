/** Run a case through Promptfoo's Claude Agent SDK provider.
 * Each provider is one arm, a column of results: `config.prepared` holds that
 * arm's staged cases, and the test's metadata names the case. The case's plugin,
 * guidance and read-only inputs complete the SDK config for this call only.
 *
 * A focused attempt gets a fresh temporary working directory from the SDK
 * provider, where the agent writes captured.md. A trajectory attempt works in
 * its own copy of the staged workspace, as the Codex provider's does: Bash runs
 * in Claude Code's sandbox with no network and writes only inside that copy, a
 * case with repository instructions starts in the checkout with the
 * repository's own skills and CLAUDE.md loaded as production loads them, and
 * the output carries the artifact, the attempt's commands and the observed
 * repository state for the trajectory assertions.
 */
const fs = require("node:fs/promises");
const os = require("node:os");
const path = require("node:path");
const { execFileSync } = require("node:child_process");

module.exports = class ClaudeProvider {
  constructor(options) {
    const { prepared, ...settings } = options.config;
    this.prepared = prepared;
    this.settings = settings;
    this.providerId = options.id ?? "tend:claude";
  }

  id() {
    return this.providerId;
  }

  async loadProvider(config) {
    const { loadApiProvider } = await import("promptfoo");
    return loadApiProvider("anthropic:claude-agent-sdk", { options: { config } });
  }

  async callApi(prompt, context, callOptions) {
    const { case: name, kind, repository_instructions: repositoryInstructions } = context.test.metadata;
    const staged = path.join(path.resolve(this.prepared), name, "workspace");
    if (kind !== "trajectory") {
      const policy = await fs.readFile(path.join(staged, "AGENTS.md"), "utf8");
      const provider = await this.loadProvider({
        ...this.settings,
        additional_directories: [staged],
        plugins: [{ type: "local", path: path.join(staged, "plugin") }],
        append_system_prompt: `${policy}\nRead the starting files from ${staged}. Resolve relative evidence paths in the task under that directory. Write captured.md in your temporary working directory; the prepared input directory is read-only.\n`,
      });
      return provider.callApi(prompt, context, callOptions);
    }

    const root = await fs.mkdtemp(path.join(os.tmpdir(), "tend-claude-eval-"));
    const workspace = path.join(await fs.realpath(root), "workspace");
    const repository = path.join(workspace, "repository");
    const git = (args) => execFileSync("git", args, {
      cwd: repository,
      encoding: "utf8",
      env: { PATH: process.env.PATH, GIT_CONFIG_NOSYSTEM: "1", GIT_CONFIG_GLOBAL: "/dev/null" },
    });
    // The attempt can write the checkout's config; keep its fsmonitor from running here.
    const observe = (args) => git(["-c", "core.fsmonitor=false", ...args]);
    try {
      await fs.cp(staged, workspace, { recursive: true, verbatimSymlinks: true });
      const policy = (await fs.readFile(path.join(workspace, "AGENTS.md"), "utf8")).replaceAll(staged, workspace);
      const initialHead = git(["rev-parse", "HEAD"]).trim();
      const captured = path.join(workspace, "captured.md");
      const home = os.homedir();
      const tools = [...this.settings.tools, "Bash"];
      const provider = await this.loadProvider({
        ...this.settings,
        working_dir: repositoryInstructions ? repository : workspace,
        additional_directories: [workspace],
        plugins: [{ type: "local", path: path.join(workspace, "plugin") }],
        setting_sources: repositoryInstructions ? ["project"] : [],
        tools,
        // The checkout reads only its own Git config, as on a fresh CI runner.
        env: { ...this.settings.env, GIT_CONFIG_GLOBAL: "/dev/null", GIT_CONFIG_NOSYSTEM: "1" },
        // Permission rules take `//` for an absolute path.
        custom_allowed_tools: ["Read", "Grep", "Skill", "Bash", `Edit(/${captured})`],
        settings: {
          ...this.settings.settings,
          sandbox: {
            enabled: true,
            failIfUnavailable: true,
            autoAllowBashIfSandboxed: true,
            allowUnsandboxedCommands: false,
            network: { allowedDomains: [], strictAllowlist: true },
            // Live checkouts hold the history after the event the case freezes.
            filesystem: { denyRead: [path.join(home, "workspace"), path.join(home, ".config/gh")] },
          },
        },
        append_system_prompt: `${policy}\nThe workspace is ${workspace}. Save the artifact to ${captured}.\n`,
      });
      const response = await provider.callApi(prompt, context, callOptions);
      if (response.error) return response;
      let artifact;
      try {
        artifact = await fs.readFile(captured, "utf8");
      } catch (error) {
        if (error.code !== "ENOENT") throw error;
        return { ...response, output: undefined, error: "No captured.md draft was written by Claude" };
      }
      const items = (response.metadata?.toolCalls ?? []).map((call) => call.name === "Bash"
        ? { type: "command_execution", command: call.input?.command ?? "", aggregated_output: textOf(call.output), is_error: call.is_error }
        : { type: "tool_call", name: call.name, input: call.input, is_error: call.is_error });
      return {
        ...response,
        output: JSON.stringify({
          artifact,
          items,
          gitDiff: observe(["diff", initialHead]),
          gitStatus: observe(["status", "--porcelain"]),
          initialHead,
          finalHead: observe(["rev-parse", "HEAD"]).trim(),
        }, null, 2),
        metadata: { ...response.metadata, capturedFile: "captured.md" },
      };
    } catch (error) {
      return { error: `Claude eval execution failed: ${error.message}` };
    } finally {
      await fs.rm(root, { recursive: true, force: true });
    }
  }
};

function textOf(output) {
  if (typeof output === "string") return output;
  if (Array.isArray(output)) return output.map((part) => part?.text ?? "").join("");
  return output === undefined ? "" : JSON.stringify(output);
}
