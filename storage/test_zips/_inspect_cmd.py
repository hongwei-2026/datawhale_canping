from pathlib import Path
raw = Path("storage/test_zips/_cmd_raw.txt").read_text(encoding="utf-8")
print("len", len(raw))
for m in ["base64", "build_empty_template_tree", "NAME_FPGA", "zip3", "src = r", "out.write"]:
    print(m, raw.find(m))
i = raw.find("build_empty_template_tree")
print(repr(raw[max(0, i - 80) : i + 120]))
