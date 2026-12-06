import datetime, json, os, sys
try:
    data = json.load(sys.stdin)
    record = {'captured_at': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'hook': sys.argv[1], 'event': data}
    with open(str(__import__('pathlib').Path(__file__).with_name('hooks.jsonl')), 'a', encoding='utf-8') as output:
        output.write(json.dumps(record, ensure_ascii=False) + '\n')
except Exception as exc:
    print(f'hook error: {exc}', file=sys.stderr)
    sys.exit(1)
