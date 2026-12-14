#!/bin/bash
# Install tvd as a LaunchAgent (Option C). Copies the source, writes the plist. Does NOT stop the
# old process and does NOT call launchctl: those two steps stay with the operator (see the spec).
set -euo pipefail

say() { printf '%s\n' "$*"; }

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TVD_HOME="${HOME}/.oldphonedeck"
SRC_DIR="${TVD_HOME}/tvd-src"
LOG_DIR="${TVD_HOME}/logs"
AGENTS_DIR="${HOME}/Library/LaunchAgents"
PLIST_NAME="me.insightlab.tvd.plist"
TEMPLATE="${REPO}/scripts/tvd/${PLIST_NAME}"

[ -d "${REPO}/tvd" ] || { say "error: ${REPO}/tvd not found"; exit 1; }
[ -f "${TEMPLATE}" ] || { say "error: template ${TEMPLATE} not found"; exit 1; }
[ -d "${TVD_HOME}" ] || { say "error: ${TVD_HOME} not found (back it up and create it first)"; exit 1; }

say "source: ${REPO}/tvd"
say "target: ${SRC_DIR}/tvd"
mkdir -p "${SRC_DIR}"
rm -rf "${SRC_DIR}/tvd.new"
cp -Rp "${REPO}/tvd" "${SRC_DIR}/tvd.new"
find "${SRC_DIR}/tvd.new" -name __pycache__ -type d -prune -exec rm -rf {} +
rm -rf "${SRC_DIR}/tvd" && mv "${SRC_DIR}/tvd.new" "${SRC_DIR}/tvd"

SHA="$(git -C "${REPO}" rev-parse HEAD)"
if [ -n "$(git -C "${REPO}" status --porcelain -- tvd scripts/tvd)" ]; then
  SHA="${SHA}-dirty"
fi
printf '%s\n' "${SHA}" > "${SRC_DIR}/VERSION"
say "wrote ${SRC_DIR}/VERSION (${SHA})"

mkdir -p "${LOG_DIR}"
chmod 0700 "${LOG_DIR}"
say "log dir ${LOG_DIR} set to mode 0700"

mkdir -p "${AGENTS_DIR}"
TMP_PLIST="$(mktemp "${TVD_HOME}/${PLIST_NAME}.XXXXXX")"
trap 'rm -f "${TMP_PLIST}"' EXIT
sed "s|__HOME__|${HOME}|g" "${TEMPLATE}" > "${TMP_PLIST}"
plutil -lint "${TMP_PLIST}"
mv "${TMP_PLIST}" "${AGENTS_DIR}/${PLIST_NAME}"
say "wrote ${AGENTS_DIR}/${PLIST_NAME}"

say ""
say "Next, by hand (quiet hour, TV off):"
say "  kill <pid of the old tvd>   # port 8050 must be free"
say "  launchctl bootstrap gui/$(id -u) ${AGENTS_DIR}/${PLIST_NAME}"
