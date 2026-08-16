from pathlib import Path
raw = Path("storage/test_zips/_cmd_raw.txt").read_text(encoding="utf-8")
print("around write_text 565:")
print(repr(raw[500:700]))
print("--- around pathlib 13372 ---")
print(repr(raw[13200:13600]))
print("--- around 12700 ---")
print(repr(raw[12650:12950]))
