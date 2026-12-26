#!/usr/bin/env bash
# Install pinned uv into a caller-owned directory without changing PATH.
# The release archive is checked against a sha256 committed here, so nothing
# fetched at job time — an installer script, a re-uploaded asset — decides what
# runs.
# Inputs (env): UV_INSTALL_DIR.
set -euo pipefail

UV_VERSION=0.14.0
case "$(uname -m)" in
  x86_64)
    target=x86_64-unknown-linux-gnu
    sha256=5ef099434875a9c9178db4c6d058b829f9b0619aaf9258ee38dec848acc216b9
    ;;
  aarch64)
    target=aarch64-unknown-linux-gnu
    sha256=8c02faed8eca1fba99194a9ee56c4795ff78d894bb28559cc2898257d7a88fef
    ;;
  *)
    echo "::error::no pinned uv archive for $(uname -m)" >&2
    exit 1
    ;;
esac

mkdir -p "$UV_INSTALL_DIR"
archive="${UV_INSTALL_DIR}/uv-${target}.tar.gz"
# --retry rides out the transient 5xx and timeouts a release download hits.
# setup-runtime runs this before the harness action, so an unretried blip here
# fails the job before the agent starts.
curl -fsSL --retry 5 -o "$archive" \
  "https://github.com/astral-sh/uv/releases/download/${UV_VERSION}/uv-${target}.tar.gz"
echo "${sha256}  ${archive}" | sha256sum --check --quiet
tar -xzf "$archive" -C "$UV_INSTALL_DIR" --strip-components=1 --no-same-owner
rm "$archive"

"${UV_INSTALL_DIR}/uv" --version
"${UV_INSTALL_DIR}/uvx" --version
