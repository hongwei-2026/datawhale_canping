import sys
from pathlib import Path
sys.path.insert(0, str(Path(r"d:\datawhale\accreditation-agent\src")))
# run verify script as module-like
cid = Path(r"d:\datawhale\accreditation-agent\storage\test_zips\_last_course_id.txt").read_text(encoding="utf-8").strip()
print("VERIFY_COURSE", cid)
sys.argv = ["verify_db_after_import.py", "--course-id", cid]
# execute script
script = Path(r"d:\datawhale\accreditation-agent\scripts\verify_db_after_import.py")
ns = {"__name__": "__main__", "__file__": str(script)}
code = compile(script.read_text(encoding="utf-8"), str(script), "exec")
exec(code, ns)
