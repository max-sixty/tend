/** Observe a trajectory attempt's repository from outside its sandbox.
 * The attempt can write repository/.git, so the unsandboxed observer reads its
 * object and ref data through a Git directory of its own: the actor's config,
 * hooks, attributes and index never reach the observer's Git commands.
 */
const fs = require("node:fs/promises");
const path = require("node:path");
const { execFileSync } = require("node:child_process");

module.exports = async function gitObserver(repository, directory) {
  const git = (args) => execFileSync("git", args, {
    cwd: repository,
    encoding: "utf8",
    env: {
      PATH: process.env.PATH,
      HOME: directory,
      GIT_CONFIG_NOSYSTEM: "1",
      GIT_CONFIG_GLOBAL: "/dev/null",
      GIT_DIR: directory,
      GIT_WORK_TREE: repository,
      GIT_OPTIONAL_LOCKS: "0",
      GIT_NO_REPLACE_OBJECTS: "1",
    },
  });
  await fs.mkdir(directory);
  for (const name of ["objects", "refs"]) {
    await fs.symlink(path.join(repository, ".git", name), path.join(directory, name));
  }
  await copyHead(repository, directory);
  const initialHead = git(["rev-parse", "HEAD"]).trim();
  return {
    initialHead,
    /** The tracked diff and status since the attempt began, and both heads. */
    async observe() {
      await copyHead(repository, directory);
      const finalHead = git(["rev-parse", "HEAD"]).trim();
      git(["read-tree", finalHead]);
      return {
        gitDiff: git(["diff", initialHead]),
        gitStatus: git(["status", "--porcelain"]),
        initialHead,
        finalHead,
      };
    },
  };
};

async function copyHead(repository, directory) {
  await fs.copyFile(path.join(repository, ".git", "HEAD"), path.join(directory, "HEAD"));
  const packed = path.join(repository, ".git", "packed-refs");
  const target = path.join(directory, "packed-refs");
  try {
    await fs.copyFile(packed, target);
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
    await fs.rm(target, { force: true });
  }
}
