from pathlib import Path
p = Path(r"d:\datawhale\accreditation-agent\_gen_demo_zips.py")
t = p.read_text(encoding="utf-8")
inj = (
    "import sys\n"
    "from pathlib import Path as _P\n"
    "sys.path.insert(0, str(_P(r'd:/datawhale/accreditation-agent/src')))\n"
)
if "sys.path.insert" not in t:
    t = t.replace("from accreditation_agent", inj + "from accreditation_agent", 1)
    p.write_text(t, encoding="utf-8")
    print("patched")
else:
    print("already patched")
