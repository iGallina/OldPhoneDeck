#!/bin/bash
# Remove the tvd LaunchAgent plist. Run `launchctl bootout gui/$(id -u)/me.insightlab.tvd` first.
# Leaves ~/.oldphonedeck (config, secrets, usage ledger, source copy) and its backups untouched.
set -euo pipefail

say() { printf '%s\n' "$*"; }

LABEL="me.insightlab.tvd"
PLIST="${HOME}/Library/LaunchAgents/${LABEL}.plist"

if launchctl print "gui/$(id -u)/${LABEL}" >/dev/null 2>&1; then
  say "error: ${LABEL} is still loaded. Run: launchctl bootout gui/$(id -u)/${LABEL}"
  exit 1
fi

if [ -f "${PLIST}" ]; then
  rm "${PLIST}"
  say "removed ${PLIST}"
else
  say "nothing to remove: ${PLIST} not found"
fi

say ""
say "Kept: ${HOME}/.oldphonedeck (and any .oldphonedeck.bak-*)."
say "Start by hand if needed:"
say "  cd ~/.oldphonedeck/tvd-src && nohup /usr/bin/python3 -m tvd run >/dev/null 2>&1 &"
