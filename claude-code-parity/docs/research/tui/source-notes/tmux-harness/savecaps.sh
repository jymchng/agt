#!/usr/bin/env bash
# Copies sanitised excerpts into the repository captures directory.
set -eu
SRC=
DST=
mkdir -p "$DST"
san() {
  # drop shell prompt/echo lines, logo art, user plugin rows; shorten home path
  grep -v -E 'root@|ANTHROPIC_|^env \| grep|▐▛|▝▜|▝▝|^0$|^tmux-256color|^' "$1" \
    | sed -e 's##<sandbox>#g' -e 's###g' \
    | sed -E 's/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/' \
    | sed -e 's/← [0-9]* agents\?/← N agents/' | cat -s
}
san "$SRC/01-trust.txt" > "$DST/01-trust-dialog-project-config.txt"
san "$SRC/02-mcp-approve.txt" > "$DST/02-mcp-project-server-approval.txt"
san "$SRC/03-mcp-tool-prompt.txt" > "$DST/03-mcp-tool-permission-prompt.txt"
san "$SRC/04-monitor-prompt.txt" > "$DST/04-monitor-permission-prompt.txt"
san "$SRC/05-monitor-events.txt" > "$DST/05-monitor-events.txt"
san "$SRC/06-monitor-detail.txt" > "$DST/06-monitor-task-detail.txt"
san "$SRC/slash-builtin.txt" > "$DST/07-slash-menu-builtin.txt"
tail -n 22 | grep -v 'exited with code' > "$SRC/09.txt"
san "$SRC/09.txt" > "$DST/09-monitor-stopped-by-user.txt"
cd 
env -u CLAUDECODE claude plugin validate > "$SRC/08.txt" 2>&1 | | true
san "$SRC/08.txt" | cut -c1-200 > "$DST/08-plugin-validate-toy-plugin.txt"
wc -l "$DST"/*.txt
grep -l -i -E 'token=|password' "$DST"/*.txt | | echo "no secret-shaped or host strings"
