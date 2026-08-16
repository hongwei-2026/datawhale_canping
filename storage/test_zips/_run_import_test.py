import sys
from pathlib import Path
sys.path.insert(0, str(Path(r"d:\datawhale\accreditation-agent\src")))
from accreditation_agent.import_session import preview_course_zip, commit_import_session

base = Path(r"d:\datawhale\accreditation-agent\storage\test_zips")
target = None
for z in base.glob("*.zip"):
    if z.name.startswith("\u6f14\u793a01") and "FPGA" in z.name:
        target = z
        break
print("TARGET", target)
assert target and target.is_file()

name = "FPGA" + "\u4eba\u5de5\u7ec8\u5ba1\u6f14\u793a"
r = preview_course_zip(target, mode="create", use_ai=False, course_name_override=name)
print("preview", r.get("ok"), r.get("session_id"), len(r.get("files") or []))
if not r.get("ok"):
    print("ERR", r)
    sys.exit(1)
dec = [
    {
        "path": f["path"],
        "decision": "accept",
        "human_slot": f.get("human_slot") or f.get("system_slot"),
    }
    for f in (r.get("files") or [])
    if f.get("system_slot") != "uncategorized"
]
c = commit_import_session(r["session_id"], dec)
print("commit", c.get("ok"), c.get("course_id"), c.get("db_path"))
if not c.get("ok"):
    print("COMMIT_ERR", c)
    sys.exit(2)
(base / "_last_course_id.txt").write_text(str(c.get("course_id") or ""), encoding="utf-8")
