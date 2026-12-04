#!/usr/bin/env bash
# sv.sh <target> <name> [lines] : save sanitised pane capture into the worktree captures dir
T="$1"; N="$2"; L="${3:-45}"
DST=
tmux -L agt-tuires-cc capture-pane -p -J -t "$T" | sed -e 's/[[:space:]]*$//' | cat -s | tail -n "$L" \
 | grep -v -E 'root@|ANTHROPIC_|▐▛|▝▜|▝▝|^tmux-256color' \
 | sed -e 's##<sandbox>#g' -e 's###g' \
 | sed -E 's/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/' \
 | sed -e 's/← [0-9]* agents\?/← N agents/' | cat -s > "$DST/$N.txt"
wc -l "$DST/$N.txt"
