#!/usr/bin/env bash
# Fetch pinned, static Linux amd64 tool binaries used by the live adapters.
# Usage: experiments/fetch_tools.sh [TOOL_DIR]
set -euo pipefail

TOOL_DIR="${1:-${WHITEOUT_TOOLS_DIR:-.runtime/tools}}"
mkdir -p "$TOOL_DIR"

UMOCI_VERSION="0.6.0"
CRANE_VERSION="0.22.1"
SYFT_VERSION="1.58.0"

UMOCI_URL="https://github.com/opencontainers/umoci/releases/download/v${UMOCI_VERSION}/umoci.linux.amd64"
UMOCI_SHA256="b51c267ec394499e42c6fde47f240b7b7dba57ea49df0b5acd304378b82a3b71"
CRANE_URL="https://github.com/google/go-containerregistry/releases/download/v${CRANE_VERSION}/go-containerregistry_Linux_x86_64.tar.gz"
CRANE_SHA256="8e75c326adb43b053cfd78b9b987663f8f4fe4557f4d3915905643f25c730992"
SYFT_URL="https://github.com/anchore/syft/releases/download/v${SYFT_VERSION}/syft_${SYFT_VERSION}_linux_amd64.tar.gz"
SYFT_SHA256="13015b73402eaea5fb8eb3d681b8f7e687a1eb430d9a29e98cdb53c5d47affbc"

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

verify() {
  local expected="$1" file="$2"
  echo "${expected}  ${file}" | sha256sum -c - >/dev/null
}

if [ ! -x "$TOOL_DIR/umoci" ] || ! verify "$UMOCI_SHA256" "$TOOL_DIR/umoci" 2>/dev/null; then
  echo "fetching umoci ${UMOCI_VERSION}"
  curl -fsSL -o "$TMP_DIR/umoci" "$UMOCI_URL"
  verify "$UMOCI_SHA256" "$TMP_DIR/umoci"
  install -m 0755 "$TMP_DIR/umoci" "$TOOL_DIR/umoci"
fi

if [ ! -x "$TOOL_DIR/crane" ] || ! verify "$CRANE_SHA256" "$TOOL_DIR/crane" 2>/dev/null; then
  echo "fetching crane ${CRANE_VERSION}"
  curl -fsSL -o "$TMP_DIR/crane.tgz" "$CRANE_URL"
  tar -xzf "$TMP_DIR/crane.tgz" -C "$TMP_DIR" crane
  verify "$CRANE_SHA256" "$TMP_DIR/crane"
  install -m 0755 "$TMP_DIR/crane" "$TOOL_DIR/crane"
fi

if [ ! -x "$TOOL_DIR/syft" ] || ! verify "$SYFT_SHA256" "$TOOL_DIR/syft" 2>/dev/null; then
  echo "fetching syft ${SYFT_VERSION}"
  curl -fsSL -o "$TMP_DIR/syft.tgz" "$SYFT_URL"
  tar -xzf "$TMP_DIR/syft.tgz" -C "$TMP_DIR" syft
  verify "$SYFT_SHA256" "$TMP_DIR/syft"
  install -m 0755 "$TMP_DIR/syft" "$TOOL_DIR/syft"
fi

echo "tools ready in $TOOL_DIR:"
"$TOOL_DIR/umoci" --version | head -1
echo "crane $("$TOOL_DIR/crane" version)"
"$TOOL_DIR/syft" version | head -2
