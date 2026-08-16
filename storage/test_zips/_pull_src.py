from pathlib import Path
raw = Path("storage/test_zips/_cmd_raw.txt").read_text(encoding="utf-8")
# Find src = r''' ... '''
start = raw.find("src = r'''")
print("start", start)
if start < 0:
    start = raw.find('src = r"""')
    print("alt start", start)
# after marker
marker = "src = r'''"
start = raw.find(marker)
body_start = start + len(marker)
# find closing ''' that is followed by newline and something like path write
# use last ''' before 'pathlib.Path' write or base64 encode of src
idx = body_start
closes = []
while True:
    j = raw.find("'''", idx)
    if j < 0:
        break
    closes.append(j)
    idx = j + 3
print("closes count", len(closes), "first few", closes[:10], "last", closes[-5:])
# Heuristic: the generator source ends before: \npath =  or \nopen( or b64= or pathlib.Path(...).write
candidates = []
for j in closes:
    after = raw[j+3:j+80]
    candidates.append((j, repr(after[:60])))
for c in candidates[:20]:
    print("CLOSE", c[0], c[1])
