"""清理错误导入的充数/uncat 文件，并删除自动试导入的测试课，方便用户自己测。"""

from __future__ import annotations

import sys

sys.stdout.reconfigure(encoding="utf-8")

from accreditation_agent.db import connect
from accreditation_agent.lab_import import DEFAULT_DB
from accreditation_agent.zip_import import _delete_course_graph

BAD_NAME_SUBSTR = ("uncat_", "旅游", "空话", "七日游")
# 我方自动试导入的课，留给用户自己导入测
AUTO_TEST_NAMES = ("传感器与检测技术实验", "光电检测实验")


def main() -> None:
    conn = connect(DEFAULT_DB)
    try:
        # 1) 删坏文件
        arts = conn.execute("SELECT artifact_id, file_name, storage_path FROM artifact").fetchall()
        deleted = []
        for a in arts:
            name = a["file_name"] or ""
            if any(s in name for s in BAD_NAME_SUBSTR):
                conn.execute("DELETE FROM artifact WHERE artifact_id=?", (a["artifact_id"],))
                deleted.append(name)
        print(f"deleted artifacts: {len(deleted)}")
        for n in deleted:
            print(" -", n)

        # 2) 删自动试导入课程
        for name in AUTO_TEST_NAMES:
            row = conn.execute("SELECT course_id, name FROM course WHERE name=?", (name,)).fetchone()
            if row:
                _delete_course_graph(conn, row["course_id"])
                print("deleted course", row["course_id"], row["name"])

        conn.commit()
        print("remaining courses:")
        for r in conn.execute("SELECT course_id, name FROM course ORDER BY name"):
            print(" ", r["name"])
    finally:
        conn.close()


if __name__ == "__main__":
    main()
