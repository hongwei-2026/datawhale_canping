import sys

sys.stdout.reconfigure(encoding="utf-8")
from accreditation_agent.db import connect
from accreditation_agent.lab_import import DEFAULT_DB

conn = connect(DEFAULT_DB)
try:
    row = conn.execute("SELECT course_id FROM course WHERE name=?", ("单片机基础",)).fetchone()
    if not row:
        print("MCU course gone")
    else:
        cid = row["course_id"]
        arts = conn.execute(
            """SELECT a.file_name FROM artifact a
               JOIN artifact_link l ON a.artifact_id=l.artifact_id
               WHERE l.entity_type='course' AND l.entity_id=?
               ORDER BY a.file_name""",
            (cid,),
        ).fetchall()
        print("MCU files:", len(arts))
        for a in arts:
            print(" -", a["file_name"])
        print("exp", conn.execute("SELECT COUNT(1) n FROM experiment WHERE course_id=?", (cid,)).fetchone()["n"])
        print("res", conn.execute("SELECT COUNT(1) n FROM resource WHERE course_id=?", (cid,)).fetchone()["n"])
finally:
    conn.close()
