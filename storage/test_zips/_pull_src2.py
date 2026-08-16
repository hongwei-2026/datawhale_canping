from pathlib import Path
raw = Path("storage/test_zips/_cmd_raw.txt").read_text(encoding="utf-8")
print("TAIL:", repr(raw[-500:]))
print("pathlib", raw.find("pathlib.Path", 100))
print("write_text", raw.find("write_text", 100))
print("write_bytes", raw.find("write_bytes", 100))
print("codecs", raw.find("codecs", 100))
