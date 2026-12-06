#!/usr/bin/env python3
"""Append Claude Code hook inputs without recording the messaging token."""
import datetime
import json
import os
import pathlib
import sys

root = pathlib.Path(os.environ['CLAUDE_PROJECT_DIR'])
event = json.load(sys.stdin)
record = {
    'captured_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
    'event': event,
    'messaging_socket': os.environ.get('CLAUDE_CODE_MESSAGING_SOCKET'),
    'messaging_token_present': bool(os.environ.get('CLAUDE_CODE_MESSAGING_TOKEN')),
}
with (root / 'hooks.jsonl').open('a', encoding='utf-8') as output:
    output.write(json.dumps(record, ensure_ascii=False) + '\n')
