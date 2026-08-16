from pathlib import Path
raw = Path(r"d:\datawhale\accreditation-agent\storage\test_zips\_cmd_raw.txt").read_text(encoding="utf-8")
start = raw.find("src = r'''") + len("src = r'''")
end = raw.find("'''\npathlib.Path", start)
src = raw[start:end]
print("src len", len(src))
print("head", repr(src[:100]))
print("tail", repr(src[-100:]))
out = Path(r"d:\datawhale\accreditation-agent\_gen_demo_zips.py")
out.write_text(src, encoding="utf-8")
print("wrote", out.stat().st_size)
