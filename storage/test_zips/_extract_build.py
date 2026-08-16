
import json
from pathlib import Path

p = Path(r'C:\Users\yuhon\.cursor\projects\d-datawhale\agent-transcripts\649f5263-6d27-4a4f-960b-b837301c93b1\subagents\36ef3803-705d-4ee9-9c1d-34686893950b.jsonl')
out_cmd = Path(r'd:\datawhale\accreditation-agent\storage\test_zips\_cmd_raw.txt')

def walk(o):
    if isinstance(o, dict):
        if o.get('name') == 'Shell' and isinstance(o.get('input'), dict):
            c = o['input'].get('command', '')
            if 'def zip_tree' in c and 'NAME_FPGA' in c and 'zip3' in c:
                return c
        for v in o.values():
            r = walk(v)
            if r:
                return r
    elif isinstance(o, list):
        for v in o:
            r = walk(v)
            if r:
                return r
    return None

found = None
with p.open(encoding='utf-8', errors='ignore') as f:
    for li, line in enumerate(f, 1):
        if 'NAME_FPGA' not in line or 'zip_tree' not in line:
            continue
        obj = json.loads(line)
        found = walk(obj)
        if found:
            print('FOUND line', li, 'len', len(found))
            break

if not found:
    print('NOT FOUND')
else:
    out_cmd.write_text(found, encoding='utf-8')
    print('wrote', out_cmd, 'first200=', repr(found[:200]))
