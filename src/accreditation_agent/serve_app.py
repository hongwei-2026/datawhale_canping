from __future__ import annotations

import email
import email.policy
import functools
import json
import re
import sqlite3
import tempfile
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

from .db import ROOT, STANDARDS_DIR, connect
from .lab_import import DEFAULT_DB
from .serve_data import TABLE_META, _enrich_relation, _json_response, _row_to_dict

WEB_DIR = ROOT / "web-app"


def _esc_html(s: str) -> str:
    return (
        str(s or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _render_spec_html(md: str) -> str:
    """轻量 Markdown→HTML（标题/段落/表格/代码），用于入库规范页。"""
    import html as _html
    import re

    lines = md.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    i = 0
    in_code = False
    code_buf: list[str] = []
    in_table = False
    table_rows: list[list[str]] = []

    def flush_table() -> None:
        nonlocal in_table, table_rows
        if not table_rows:
            return
        out.append('<table class="spec-table">')
        for ri, row in enumerate(table_rows):
            tag = "th" if ri == 0 else "td"
            if ri == 1 and all(set(c.strip()) <= set("-:| ") for c in row):
                continue
            cells = "".join(f"<{tag}>{_esc_html(c.strip())}</{tag}>" for c in row)
            out.append(f"<tr>{cells}</tr>")
        out.append("</table>")
        table_rows = []
        in_table = False

    while i < len(lines):
        line = lines[i]
        if line.strip().startswith("```"):
            if in_code:
                out.append("<pre><code>" + _esc_html("\n".join(code_buf)) + "</code></pre>")
                code_buf = []
                in_code = False
            else:
                flush_table()
                in_code = True
            i += 1
            continue
        if in_code:
            code_buf.append(line)
            i += 1
            continue
        if "|" in line and line.strip().startswith("|"):
            in_table = True
            cells = [c for c in line.strip().strip("|").split("|")]
            table_rows.append(cells)
            i += 1
            continue
        else:
            flush_table()
        if line.startswith("# "):
            out.append(f"<h1>{_esc_html(line[2:].strip())}</h1>")
        elif line.startswith("## "):
            out.append(f"<h2>{_esc_html(line[3:].strip())}</h2>")
        elif line.startswith("> "):
            out.append(f'<p class="callout">{_esc_html(line[2:].strip())}</p>')
        elif line.startswith("- "):
            out.append(f"<li>{_esc_html(line[2:].strip())}</li>")
        elif line.strip() == "---":
            out.append("<hr/>")
        elif line.strip():
            # 粗体 **x**
            text = _esc_html(line.strip())
            text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
            text = re.sub(r"`(.+?)`", r"<code>\1</code>", text)
            out.append(f"<p>{text}</p>")
        i += 1
    flush_table()
    body = "\n".join(out)
    # 把连续 li 包进 ul
    body = re.sub(
        r"(?:<li>.*?</li>\n?)+",
        lambda m: "<ul>" + m.group(0) + "</ul>",
        body,
        flags=re.S,
    )
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"/>
<title>课程 ZIP 入库说明</title>
<style>
body{{font-family:"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;max-width:820px;margin:32px auto;padding:0 20px;color:#18231f;line-height:1.65;background:#f4f7f5}}
h1{{font-size:1.6rem;margin:0 0 12px}} h2{{font-size:1.15rem;margin:28px 0 10px;border-left:4px solid #0f5f4c;padding-left:10px}}
p{{margin:8px 0}} .callout{{background:#d9ebe4;border-radius:10px;padding:12px 14px;color:#0f5f4c}}
pre{{background:#18231f;color:#e8f2ee;padding:14px;border-radius:10px;overflow:auto;font-size:.86rem}}
code{{background:#e7eee9;padding:1px 6px;border-radius:4px;font-size:.9em}}
pre code{{background:transparent;color:inherit;padding:0}}
.spec-table{{width:100%;border-collapse:collapse;margin:12px 0;background:#fff;border-radius:10px;overflow:hidden}}
.spec-table th,.spec-table td{{border:1px solid #cfd8d2;padding:8px 10px;text-align:left;font-size:.92rem}}
.spec-table th{{background:#0f5f4c;color:#f3faf7}}
ul{{padding-left:1.2rem}} li{{margin:4px 0}} hr{{border:0;border-top:1px solid #cfd8d2;margin:20px 0}}
.tip{{background:#fff;border:1px solid #cfd8d2;border-radius:12px;padding:14px 16px;margin-bottom:18px}}
</style></head><body>
<div class="tip"><strong>先看这三句：</strong>规范是参考不是门槛；任意 ZIP 可导入；Agent 会自动分类，分不了也照样入库。</div>
{body}
</body></html>"""


def _render_handbook_html(md: str, *, role: str = "accred") -> str:
    """使用手册独立页：目录可跳转 + 表格/列表/粗体。"""
    import re

    from .handbook_kb import ROLE_TITLES, handbook_anchor, handbook_toc, normalize_role

    role = normalize_role(role)
    page_title = ROLE_TITLES.get(role, "使用说明")
    tip = {
        "accred": "左侧目录可点击跳转（仅认证端内容）。",
        "teacher": "左侧目录可点击跳转（仅教师端内容）。",
        "student": "左侧目录可点击跳转（仅学生端内容）。",
    }.get(role, "左侧目录可点击跳转。")

    toc = handbook_toc(md)
    lines = md.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    in_code = False
    code_buf: list[str] = []
    table_rows: list[list[str]] = []
    list_buf: list[str] = []
    list_ol = False
    mux_buf: dict | None = None

    def flush_list() -> None:
        nonlocal list_buf, list_ol
        if not list_buf:
            return
        tag = "ol" if list_ol else "ul"
        out.append(f"<{tag}>" + "".join(f"<li>{x}</li>" for x in list_buf) + f"</{tag}>")
        list_buf = []

    def flush_table() -> None:
        nonlocal table_rows
        if not table_rows:
            return
        out.append('<table class="spec-table">')
        for ri, row in enumerate(table_rows):
            if ri == 1 and all(set(c.strip()) <= set("-:| ") for c in row):
                continue
            tag = "th" if ri == 0 else "td"
            cells = "".join(f"<{tag}>{_esc_html(c.strip())}</{tag}>" for c in row)
            out.append(f"<tr>{cells}</tr>")
        out.append("</table>")
        table_rows = []

    def flush_mux() -> None:
        nonlocal mux_buf
        if not mux_buf:
            return
        pid = re.sub(r"[^A-Za-z0-9_-]", "", str(mux_buf.get("id") or ""))
        ratio = re.sub(r"[^0-9./]", "", str(mux_buf.get("ratio") or "16/9")) or "16/9"
        title = " ".join(mux_buf.get("title_lines") or []).strip() or "演示视频"
        if pid:
            cap = f'<div class="hb-video-cap">{_esc_html(title)}</div>' if title else ""
            out.append(
                f'<figure class="hb-video">{cap}'
                f'<iframe src="https://player.mux.com/{pid}" '
                f'style="width:100%;border:none;aspect-ratio:{ratio};" '
                f'allow="accelerometer; gyroscope; autoplay; encrypted-media; picture-in-picture;" '
                f'allowfullscreen loading="lazy" title="{_esc_html(title)}"></iframe></figure>'
            )
        mux_buf = None

    def inline(s: str) -> str:
        t = _esc_html(s)
        t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
        t = re.sub(r"`(.+?)`", r"<code>\1</code>", t)
        return t

    for line in lines:
        mux_open = re.match(
            r"^:::\s*mux\s+([A-Za-z0-9_-]+)\s*(?:\|\s*([0-9./]+))?\s*$",
            line.strip(),
            re.I,
        )
        if mux_open:
            flush_list()
            flush_table()
            flush_mux()
            mux_buf = {"id": mux_open.group(1), "ratio": mux_open.group(2) or "16/9", "title_lines": []}
            continue
        if mux_buf is not None:
            if line.strip() == ":::":
                flush_mux()
                continue
            if line.strip():
                mux_buf["title_lines"].append(line.strip())
            continue
        if line.strip().startswith("```"):
            if in_code:
                flush_list()
                flush_table()
                out.append("<pre><code>" + _esc_html("\n".join(code_buf)) + "</code></pre>")
                code_buf = []
                in_code = False
            else:
                flush_list()
                flush_table()
                in_code = True
            continue
        if in_code:
            code_buf.append(line)
            continue
        if "|" in line and line.strip().startswith("|"):
            flush_list()
            table_rows.append([c for c in line.strip().strip("|").split("|")])
            continue
        flush_table()
        m_ul = re.match(r"^[-*]\s+(.+)$", line)
        m_ol = re.match(r"^(\d+)[.)、]\s+(.+)$", line)
        if m_ul:
            if list_buf and list_ol:
                flush_list()
            list_ol = False
            list_buf.append(inline(m_ul.group(1)))
            continue
        if m_ol:
            if list_buf and not list_ol:
                flush_list()
            list_ol = True
            list_buf.append(inline(m_ol.group(2)))
            continue
        flush_list()
        if line.startswith("# "):
            out.append(f"<h1>{_esc_html(line[2:].strip())}</h1>")
        elif line.startswith("## "):
            title = line[3:].strip()
            aid = handbook_anchor(title)
            out.append(f'<h2 id="hb-{_esc_html(aid)}">{_esc_html(title)}</h2>')
        elif line.startswith("### "):
            title = line[4:].strip()
            aid = handbook_anchor(title)
            out.append(f'<h3 id="hb-{_esc_html(aid)}">{_esc_html(title)}</h3>')
        elif line.startswith("> "):
            out.append(f'<p class="callout">{inline(line[2:].strip())}</p>')
        elif line.strip() == "---":
            out.append("<hr/>")
        elif line.strip():
            out.append(f"<p>{inline(line.strip())}</p>")
    flush_list()
    flush_table()
    flush_mux()
    body = "\n".join(out)
    toc_html = "".join(
        f'<li class="lv{t["level"]}"><a href="#hb-{_esc_html(t["anchor"])}">{_esc_html(t["title"])}</a></li>'
        for t in toc
    )
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>{page_title} · 工程教育认证支撑系统</title>
<style>
body{{font-family:"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;margin:0;color:#1a2332;background:#f0f3f6;line-height:1.65}}
.wrap{{max-width:1100px;margin:0 auto;padding:24px 16px 48px;display:grid;grid-template-columns:240px 1fr;gap:18px}}
@media(max-width:860px){{.wrap{{grid-template-columns:1fr}}}}
.toc{{position:sticky;top:12px;align-self:start;background:#fff;border:1px solid #d5dde6;border-radius:12px;padding:14px;max-height:85vh;overflow:auto}}
.toc strong{{display:block;margin-bottom:8px}}
.toc ul{{list-style:none;padding:0;margin:0}}
.toc li{{margin:0 0 6px;font-size:.86rem}}
.toc li.lv3{{padding-left:12px;font-size:.82rem}}
.toc a{{color:#1a4f7a;text-decoration:none}}
.toc a:hover{{text-decoration:underline}}
.main{{background:#fff;border:1px solid #d5dde6;border-radius:12px;padding:20px 22px 36px}}
h1{{font-size:1.45rem;margin:0 0 12px}}
h2{{font-size:1.12rem;margin:28px 0 10px;border-left:4px solid #1a4f7a;padding-left:10px;scroll-margin-top:12px}}
h3{{font-size:1rem;margin:18px 0 8px;scroll-margin-top:12px}}
p{{margin:8px 0}} .callout{{background:#e4eef6;border-radius:10px;padding:12px 14px;color:#1a4f7a}}
pre{{background:#1a2332;color:#e8eef4;padding:14px;border-radius:10px;overflow:auto;font-size:.86rem}}
code{{background:#eef2f6;padding:1px 6px;border-radius:4px;font-size:.9em}}
pre code{{background:transparent;color:inherit;padding:0}}
.spec-table{{width:100%;border-collapse:collapse;margin:12px 0;background:#fff}}
.spec-table th,.spec-table td{{border:1px solid #d5dde6;padding:8px 10px;text-align:left;font-size:.9rem}}
.spec-table th{{background:#1a4f7a;color:#fff}}
ul,ol{{padding-left:1.25rem}} li{{margin:4px 0}} hr{{border:0;border-top:1px solid #d5dde6;margin:20px 0}}
.hb-video{{margin:12px 0 18px;padding:0;border:1px solid #d5dde6;border-radius:12px;overflow:hidden;background:#0b1220}}
.hb-video-cap{{padding:8px 12px;font-size:.86rem;color:#1a2332;background:#f7faf8;border-bottom:1px solid #d5dde6}}
.hb-video iframe{{display:block;width:100%;background:#000}}
.tip{{grid-column:1/-1;background:#fff;border:1px solid #d5dde6;border-radius:12px;padding:14px 16px}}
</style></head><body>
<div class="wrap">
<div class="tip"><strong>{_esc_html(page_title)}</strong> · {_esc_html(tip)}</div>
<nav class="toc"><strong>目录</strong><ul>{toc_html}</ul></nav>
<article class="main">{body}</article>
</div>
<script>
document.querySelectorAll('.toc a[href^="#"]').forEach(function(a){{
  a.addEventListener('click', function(e){{
    var id = decodeURIComponent((a.getAttribute('href')||'').slice(1));
    var el = document.getElementById(id);
    if(!el) return;
    e.preventDefault();
    el.scrollIntoView({{behavior:'smooth', block:'start'}});
  }});
}});
</script>
</body></html>"""


def _parse_multipart(handler: SimpleHTTPRequestHandler) -> dict:
    """解析 multipart/form-data。

    返回 {字段名: str|dict(file)|list}；同名文件字段会聚合成 list。
    另设 ``_files``：所有带 filename 的部件列表（便于多文件上传）。
    """
    ctype = handler.headers.get("Content-Type", "")
    length = int(handler.headers.get("Content-Length", 0) or 0)
    body = handler.rfile.read(length)
    msg = email.message_from_bytes(
        f"Content-Type: {ctype}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8") + body,
        policy=email.policy.default,
    )
    out: dict = {}
    all_files: list[dict] = []
    if not msg.is_multipart():
        out["_files"] = all_files
        return out
    for part in msg.iter_parts():
        disp = part.get("Content-Disposition", "")
        if "form-data" not in disp:
            continue
        name = part.get_param("name", header="Content-Disposition")
        filename = part.get_param("filename", header="Content-Disposition")
        payload = part.get_payload(decode=True) or b""
        if filename:
            item = {"filename": filename, "data": payload, "field": name}
            all_files.append(item)
            prev = out.get(name)
            if prev is None:
                out[name] = item
            elif isinstance(prev, list):
                prev.append(item)
            else:
                out[name] = [prev, item]
        else:
            out[name] = payload.decode("utf-8", errors="replace")
    out["_files"] = all_files
    return out


def _read_json_body(handler: SimpleHTTPRequestHandler) -> dict:
    try:
        length = int(handler.headers.get("Content-Length") or 0)
    except ValueError:
        length = 0
    raw = handler.rfile.read(length) if length else b"{}"
    try:
        return json.loads(raw.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return {}


def _session_cookie(token: str) -> str:
    from .auth_db import COOKIE_NAME, SESSION_DAYS

    return (
        f"{COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax; "
        f"Max-Age={SESSION_DAYS * 86400}"
    )


def _clear_cookie() -> str:
    from .auth_db import COOKIE_NAME

    return f"{COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"


def _handle_auth_post(handler: SimpleHTTPRequestHandler, db_path: Path, path: str) -> bool:
    from .auth_db import (
        change_password,
        ensure_auth_tables,
        extract_token_from_handler,
        login_user,
        logout_token,
    )
    from .db import connect

    ensure_auth_tables(db_path=db_path)
    body = _read_json_body(handler)
    ua = (handler.headers.get("User-Agent") or "")[:240]
    ip = handler.client_address[0] if handler.client_address else ""

    conn = connect(db_path)
    try:
        if path == "/api/auth/register":
            _json_response(
                handler,
                {
                    "ok": False,
                    "error": "账号由认证端导入，不支持自助注册。请用「修改密码」更换初始密码后登录。",
                },
                400,
            )
            return True

        if path == "/api/auth/change-password":
            result = change_password(
                conn,
                login_id=str(
                    body.get("login_id")
                    or body.get("username")
                    or body.get("org_code")
                    or body.get("teacher_no")
                    or body.get("student_no")
                    or ""
                ),
                old_password=str(body.get("old_password") or body.get("password") or ""),
                new_password=str(body.get("new_password") or body.get("password2") or ""),
            )
            _json_response(handler, result, 200 if result.get("ok") else 400)
            return True

        if path == "/api/auth/login":
            logged = login_user(
                conn,
                str(body.get("username") or body.get("login_id") or ""),
                str(body.get("password") or ""),
                user_agent=ua,
                ip=ip,
            )
            if not logged.get("ok"):
                _json_response(handler, logged, 401)
                return True
            _json_response(
                handler,
                {"ok": True, "user": logged["user"], "expires_at": logged.get("expires_at")},
                cookies=[_session_cookie(logged["token"])],
            )
            return True

        if path == "/api/auth/logout":
            logout_token(conn, extract_token_from_handler(handler))
            _json_response(handler, {"ok": True}, cookies=[_clear_cookie()])
            return True

        _json_response(handler, {"error": "unknown auth endpoint"}, 404)
        return True
    finally:
        conn.close()


def _send_file_download(handler: SimpleHTTPRequestHandler, blob: bytes, name: str, content_type: str) -> None:
    # HTTP 头必须 latin-1：filename 仅 ASCII；中文放到 filename*
    raw_name = str(name or "download.bin")
    ascii_name = "".join(
        ch if 32 <= ord(ch) < 127 and ch not in '\\"' else "_" for ch in raw_name
    )
    ascii_name = re.sub(r"_+", "_", ascii_name).strip("._") or "download"
    if "." not in ascii_name:
        suf = Path(raw_name).suffix.encode("ascii", "ignore").decode("ascii")
        if suf:
            ascii_name = f"{ascii_name}{suf}"
    handler.send_response(200)
    handler.send_header("Content-Type", content_type or "application/octet-stream")
    handler.send_header("Content-Length", str(len(blob)))
    handler.send_header(
        "Content-Disposition",
        f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(raw_name, safe='')}",
    )
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(blob)


def _handle_teacher_get(handler: SimpleHTTPRequestHandler, db_path: Path, path: str) -> bool:
    from .auth_db import ensure_auth_tables
    from .db import connect
    from .teacher_api import (
        build_accreditation_zip,
        build_pack_plan,
        course_feedback_summary,
        course_graph_summary,
        get_course_overview,
        get_material_file,
        get_course_artifact_file,
        get_submission_file,
        preview_submission_file,
        list_assignments,
        list_course_submissions,
        list_course_students,
        list_course_handoffs,
        list_courses_for_teacher,
        list_materials,
        list_submissions_for_assignment,
        require_teacher,
    )

    conn = connect(db_path)
    try:
        ensure_auth_tables(conn=conn)
        user = require_teacher(handler, conn)
        if not user:
            _json_response(handler, {"ok": False, "error": "需要教师登录"}, 401)
            return True

        tid = user["user_id"]

        if path == "/api/teacher/courses":
            _json_response(handler, {"ok": True, "items": list_courses_for_teacher(conn, tid)})
            return True

        m = re.match(r"^/api/teacher/courses/([^/]+)/overview$", path)
        if m:
            r = get_course_overview(conn, tid, unquote(m.group(1)))
            _json_response(handler, r, 200 if r.get("ok") else 404)
            return True

        m = re.match(r"^/api/teacher/courses/([^/]+)/materials$", path)
        if m:
            r = list_materials(conn, tid, unquote(m.group(1)))
            _json_response(handler, r, 200 if r.get("ok") else 404)
            return True

        m = re.match(r"^/api/teacher/courses/([^/]+)/assignments$", path)
        if m:
            r = list_assignments(conn, tid, unquote(m.group(1)))
            _json_response(handler, r, 200 if r.get("ok") else 404)
            return True

        m = re.match(r"^/api/teacher/courses/([^/]+)/submissions$", path)
        if m:
            # ?status=submitted
            from urllib.parse import parse_qs, urlparse

            qs = parse_qs(urlparse(handler.path).query)
            status = (qs.get("status") or [None])[0]
            r = list_course_submissions(conn, tid, unquote(m.group(1)), status=status)
            _json_response(handler, r, 200 if r.get("ok") else 404)
            return True

        m = re.match(r"^/api/teacher/courses/([^/]+)/students$", path)
        if m:
            r = list_course_students(conn, tid, unquote(m.group(1)))
            _json_response(handler, r, 200 if r.get("ok") else 404)
            return True

        m = re.match(r"^/api/teacher/courses/([^/]+)/pack-plan$", path)
        if m:
            from .teacher_api import build_pack_plan

            r = build_pack_plan(conn, tid, unquote(m.group(1)))
            _json_response(handler, r, 200 if r.get("ok") else 404)
            return True

        m = re.match(r"^/api/teacher/courses/([^/]+)/handoffs$", path)
        if m:
            r = list_course_handoffs(conn, tid, unquote(m.group(1)))
            _json_response(handler, r, 200 if r.get("ok") else 404)
            return True

        m = re.match(
            r"^/api/teacher/courses/([^/]+)/materials/draft/([^/]+)/items/([^/]+)/preview$",
            path,
        )
        if m:
            from .teacher_api import preview_material_draft_item

            r = preview_material_draft_item(
                conn, tid, unquote(m.group(1)), unquote(m.group(2)), unquote(m.group(3))
            )
            _json_response(handler, r, 200 if r.get("ok") else 404)
            return True

        m = re.match(
            r"^/api/teacher/courses/([^/]+)/materials/jobs/([^/]+)$",
            path,
        )
        if m:
            from .teacher_api import get_materials_preview_job

            r = get_materials_preview_job(
                conn, tid, unquote(m.group(1)), unquote(m.group(2))
            )
            _json_response(handler, r, 200 if r.get("ok") else 404)
            return True

        m = re.match(r"^/api/teacher/courses/([^/]+)/feedback$", path)
        if m:
            r = course_feedback_summary(conn, tid, unquote(m.group(1)), db_path=db_path)
            _json_response(handler, r, 200 if r.get("ok") else 404)
            return True

        m = re.match(r"^/api/teacher/courses/([^/]+)/graph$", path)
        if m:
            r = course_graph_summary(conn, tid, unquote(m.group(1)))
            _json_response(handler, r, 200 if r.get("ok") else 404)
            return True

        m = re.match(r"^/api/teacher/courses/([^/]+)/zip$", path)
        if m:
            r = build_accreditation_zip(conn, tid, unquote(m.group(1)))
            if not r.get("ok"):
                _json_response(handler, r, 400)
                return True
            _send_file_download(handler, r["bytes"], r["filename"], "application/zip")
            return True

        m = re.match(r"^/api/teacher/assignments/([^/]+)/submissions$", path)
        if m:
            r = list_submissions_for_assignment(conn, tid, unquote(m.group(1)))
            _json_response(handler, r, 200 if r.get("ok") else 404)
            return True

        m = re.match(r"^/api/teacher/submissions/([^/]+)/file$", path)
        if m:
            info = get_submission_file(conn, tid, unquote(m.group(1)))
            if not info.get("ok"):
                _json_response(handler, info, 404)
                return True
            _send_file_download(
                handler,
                info["path"].read_bytes(),
                info["file_name"],
                info.get("content_type") or "application/octet-stream",
            )
            return True

        m = re.match(r"^/api/teacher/submissions/([^/]+)/preview$", path)
        if m:
            r = preview_submission_file(conn, tid, unquote(m.group(1)))
            _json_response(handler, r, 200 if r.get("ok") else 404)
            return True

        m = re.match(
            r"^/api/teacher/courses/([^/]+)/artifacts/([^/]+)/file$", path
        )
        if m:
            info = get_course_artifact_file(
                conn, tid, unquote(m.group(1)), unquote(m.group(2))
            )
            if not info.get("ok"):
                _json_response(handler, info, 404)
                return True
            _send_file_download(
                handler,
                info["path"].read_bytes(),
                info["file_name"],
                info.get("content_type") or "application/octet-stream",
            )
            return True

        m = re.match(r"^/api/teacher/materials/([^/]+)/file$", path)
        if m:
            info = get_material_file(conn, tid, unquote(m.group(1)))
            if not info.get("ok"):
                _json_response(handler, info, 404)
                return True
            _send_file_download(
                handler, info["path"].read_bytes(), info["file_name"], "application/octet-stream"
            )
            return True

        _json_response(handler, {"error": "unknown teacher api"}, 404)
        return True
    finally:
        conn.close()


def _handle_teacher_post(handler: SimpleHTTPRequestHandler, db_path: Path, path: str) -> bool:
    from .auth_db import ensure_auth_tables
    from .db import connect
    from .teacher_api import (
        confirm_materials_ingest,
        create_assignment,
        polish_assignment_description,
        delete_material,
        preview_materials_ingest,
        require_teacher,
        review_submission,
        update_assignment,
    )

    conn = connect(db_path)
    try:
        ensure_auth_tables(conn=conn)
        user = require_teacher(handler, conn)
        if not user:
            _json_response(handler, {"ok": False, "error": "需要教师登录"}, 401)
            return True
        tid = user["user_id"]

        m = re.match(r"^/api/teacher/courses/([^/]+)/transfer-to-accred$", path)
        if m:
            from .teacher_api import transfer_course_to_accred

            body = _read_json_body(handler)
            r = transfer_course_to_accred(
                conn,
                tid,
                unquote(m.group(1)),
                note=str(body.get("note") or ""),
            )
            _json_response(handler, r, 200 if r.get("ok") else 400)
            return True

        m = re.match(r"^/api/teacher/courses/([^/]+)/materials/confirm$", path)
        if m:
            body = _read_json_body(handler)
            r = confirm_materials_ingest(
                conn,
                tid,
                unquote(m.group(1)),
                draft_id=str(body.get("draft_id") or ""),
                items=body.get("items") or [],
            )
            _json_response(handler, r, 200 if r.get("ok") else 400)
            return True

        m = re.match(r"^/api/teacher/courses/([^/]+)/materials/preview$", path)
        if m or re.match(r"^/api/teacher/courses/([^/]+)/materials$", path):
            m = m or re.match(r"^/api/teacher/courses/([^/]+)/materials$", path)
            form = _parse_multipart(handler)
            files = list(form.get("_files") or [])
            if not files:
                file_part = form.get("file")
                if isinstance(file_part, dict) and file_part.get("data"):
                    files = [file_part]
                elif isinstance(file_part, list):
                    files = [x for x in file_part if isinstance(x, dict) and x.get("data")]
            if not files:
                _json_response(handler, {"ok": False, "error": "请选择文件（可多选或拖入 ZIP）"}, 400)
                return True
            mode = str(form.get("mode") or "auto").strip().lower()
            use_ai = str(form.get("use_ai") or "1").strip().lower() not in {"0", "false", "no"}
            r = preview_materials_ingest(
                conn,
                tid,
                unquote(m.group(1)),
                files=files,
                mode=mode,
                slot=str(form.get("slot") or "03_course"),
                note=str(form.get("note") or ""),
                use_ai=use_ai,
            )
            _json_response(handler, r, 200 if r.get("ok") else 400)
            return True

        m = re.match(r"^/api/teacher/materials/([^/]+)/delete$", path)
        if m:
            r = delete_material(conn, tid, unquote(m.group(1)))
            _json_response(handler, r, 200 if r.get("ok") else 400)
            return True

        m = re.match(r"^/api/teacher/courses/([^/]+)/assignments/polish$", path)
        if m:
            body = _read_json_body(handler)
            # 关联实验名：前端可直接传；也可只传 experiment_id
            exp_name = str(body.get("experiment_name") or "").strip()
            exp_id = str(body.get("experiment_id") or "").strip()
            if not exp_name and exp_id:
                row = conn.execute(
                    "SELECT name FROM experiment WHERE experiment_id=? AND course_id=?",
                    (exp_id, unquote(m.group(1))),
                ).fetchone()
                exp_name = (row["name"] if row else "") or ""
            r = polish_assignment_description(
                conn,
                tid,
                unquote(m.group(1)),
                draft=str(body.get("draft") or body.get("description") or ""),
                title=str(body.get("title") or ""),
                experiment_name=exp_name,
            )
            _json_response(handler, r, 200 if r.get("ok") else 400)
            return True

        m = re.match(r"^/api/teacher/courses/([^/]+)/assignments$", path)
        if m:
            body = _read_json_body(handler)
            r = create_assignment(conn, tid, unquote(m.group(1)), body)
            _json_response(handler, r, 200 if r.get("ok") else 400)
            return True

        m = re.match(r"^/api/teacher/assignments/([^/]+)/update$", path)
        if m:
            body = _read_json_body(handler)
            r = update_assignment(conn, tid, unquote(m.group(1)), body)
            _json_response(handler, r, 200 if r.get("ok") else 400)
            return True

        m = re.match(r"^/api/teacher/submissions/([^/]+)/review$", path)
        if m:
            body = _read_json_body(handler)
            r = review_submission(
                conn,
                tid,
                unquote(m.group(1)),
                status=str(body.get("status") or ""),
                teacher_note=str(body.get("teacher_note") or ""),
            )
            _json_response(handler, r, 200 if r.get("ok") else 400)
            return True

        _json_response(handler, {"error": "unknown teacher api"}, 404)
        return True
    finally:
        conn.close()


def _handle_student_get(handler: SimpleHTTPRequestHandler, db_path: Path, path: str) -> bool:
    from .auth_db import ensure_auth_tables
    from .db import connect
    from .student_api import (
        get_assignment_detail,
        get_own_submission_file,
        list_assignments_for_student,
        require_student,
    )

    conn = connect(db_path)
    try:
        ensure_auth_tables(conn=conn)
        user = require_student(handler, conn)
        if not user:
            _json_response(handler, {"ok": False, "error": "需要学生登录"}, 401)
            return True

        if path == "/api/student/assignments":
            items = list_assignments_for_student(conn, user["user_id"])
            _json_response(handler, {"ok": True, "items": items})
            return True

        if path == "/api/student/report-template.docx":
            from .report_template import build_report_template_docx

            blob, fname = build_report_template_docx(student_name=user.get("display_name") or "")
            _send_docx(handler, blob, fname)
            return True

        m = re.match(r"^/api/student/assignments/([^/]+)/report-template\.docx$", path)
        if m:
            from .report_template import build_report_template_docx

            detail = get_assignment_detail(conn, user["user_id"], unquote(m.group(1)))
            if not detail.get("ok"):
                _json_response(handler, detail, 404)
                return True
            a = detail["assignment"]
            blob, fname = build_report_template_docx(
                course_name=a.get("course_name") or "",
                experiment_name=a.get("experiment_name") or a.get("title") or "",
                student_name=user.get("display_name") or "",
            )
            _send_docx(handler, blob, fname)
            return True

        m = re.match(r"^/api/student/assignments/([^/]+)$", path)
        if m:
            detail = get_assignment_detail(conn, user["user_id"], unquote(m.group(1)))
            code = 200 if detail.get("ok") else 404
            _json_response(handler, detail, code)
            return True

        m = re.match(r"^/api/student/submissions/([^/]+)/file$", path)
        if m:
            info = get_own_submission_file(conn, user["user_id"], unquote(m.group(1)))
            if not info.get("ok"):
                _json_response(handler, info, 404)
                return True
            _send_file_download(
                handler,
                info["path"].read_bytes(),
                info["file_name"],
                "application/octet-stream",
            )
            return True

        _json_response(handler, {"error": "unknown student api"}, 404)
        return True
    finally:
        conn.close()


def _send_docx(handler: SimpleHTTPRequestHandler, blob: bytes, filename: str) -> None:
    # HTTP 头必须 latin-1：filename 固定 ASCII，中文文件名走 filename*
    ascii_name = "lab_report_template.docx"
    encoded = quote(filename, safe="")
    handler.send_response(200)
    handler.send_header(
        "Content-Type",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    handler.send_header("Content-Length", str(len(blob)))
    handler.send_header(
        "Content-Disposition",
        f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{encoded}",
    )
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(blob)

def _handle_student_post(handler: SimpleHTTPRequestHandler, db_path: Path, path: str) -> bool:
    from .auth_db import ensure_auth_tables
    from .db import connect
    from .student_api import confirm_draft_submit, require_student, review_assignment

    m_review = re.match(r"^/api/student/assignments/([^/]+)/review$", path)
    m_submit = re.match(r"^/api/student/assignments/([^/]+)/submit$", path)
    m_confirm = re.match(r"^/api/student/assignments/([^/]+)/confirm$", path)
    if not (m_review or m_submit or m_confirm):
        _json_response(handler, {"error": "unknown student api"}, 404)
        return True

    conn = connect(db_path)
    try:
        ensure_auth_tables(conn=conn)
        user = require_student(handler, conn)
        if not user:
            _json_response(handler, {"ok": False, "error": "需要学生登录"}, 401)
            return True

        aid = unquote((m_review or m_submit or m_confirm).group(1))

        if m_confirm:
            body = _read_json_body(handler)
            result = confirm_draft_submit(
                conn, user["user_id"], aid, str(body.get("draft_id") or "")
            )
            code = 200 if result.get("ok") else 400
            _json_response(handler, result, code)
            return True

        # review / submit(兼容旧路径)：multipart 上传 → 仅评审草稿
        form = _parse_multipart(handler)
        file_part = form.get("file")
        if not isinstance(file_part, dict) or not file_part.get("data"):
            _json_response(handler, {"ok": False, "error": "请选择要上传的文件"}, 400)
            return True
        result = review_assignment(
            conn,
            user["user_id"],
            aid,
            filename=str(file_part.get("filename") or "upload.bin"),
            data=file_part["data"],
        )
        code = 200 if result.get("ok") else 400
        _json_response(handler, result, code)
        return True
    finally:
        conn.close()


def _handle_accred_desks_post(handler: SimpleHTTPRequestHandler, db_path: Path) -> bool:
    from .accred_desk import create_accred_staff, set_accred_desks
    from .auth_db import ensure_auth_tables, extract_token_from_handler, get_user_by_token
    from .db import connect

    conn = connect(db_path)
    try:
        ensure_auth_tables(conn=conn)
        user = get_user_by_token(conn, extract_token_from_handler(handler))
        if not user or user.get("role") != "accred":
            _json_response(handler, {"ok": False, "error": "需要认证端登录"}, 401)
            return True
        body = _read_json_body(handler)
        action = str(body.get("action") or "update").strip().lower()
        if action == "create":
            r = create_accred_staff(
                conn,
                actor=user,
                username=str(body.get("username") or ""),
                display_name=str(body.get("display_name") or ""),
                password=str(body.get("password") or ""),
                desk_courses=bool(body.get("desk_courses", True)),
                desk_materials=bool(body.get("desk_materials", True)),
            )
        else:
            r = set_accred_desks(
                conn,
                actor=user,
                user_id=str(body.get("user_id") or ""),
                desk_courses=bool(body.get("desk_courses")),
                desk_materials=bool(body.get("desk_materials")),
            )
        _json_response(handler, r, 200 if r.get("ok") else 400)
    finally:
        conn.close()
    return True


def _handle_accred_courses_post(
    handler: SimpleHTTPRequestHandler, db_path: Path, path: str
) -> bool:
    from .accred_course_admin import assign_teachers_to_course, create_course, set_course_offering
    from .auth_db import ensure_auth_tables, extract_token_from_handler, get_user_by_token
    from .db import connect

    conn = connect(db_path)
    try:
        ensure_auth_tables(conn=conn)
        user = get_user_by_token(conn, extract_token_from_handler(handler))
        if not user or user.get("role") != "accred":
            _json_response(handler, {"ok": False, "error": "需要认证端登录"}, 401)
            return True
        from .accred_desk import deny_unless_desk

        denied = deny_unless_desk(user, "courses")
        if denied:
            _json_response(handler, denied, int(denied.get("http") or 403))
            return True
        body = _read_json_body(handler)

        if path == "/api/accred/courses":
            r = create_course(
                conn,
                name=str(body.get("name") or ""),
                course_code=str(body.get("course_code") or ""),
                year_term=str(body.get("year_term") or body.get("semester") or ""),
                teacher_ids=list(body.get("teacher_ids") or []),
                notes=str(body.get("notes") or ""),
            )
            _json_response(handler, r, 200 if r.get("ok") else 400)
            return True

        m = re.match(r"^/api/accred/courses/([^/]+)/teachers$", path)
        if m:
            r = assign_teachers_to_course(
                conn,
                unquote(m.group(1)),
                list(body.get("teacher_ids") or []),
                replace=bool(body.get("replace", True)),
                commit=True,
            )
            _json_response(handler, r, 200 if r.get("ok") else 400)
            return True

        m = re.match(r"^/api/accred/courses/([^/]+)/offering$", path)
        if m:
            r = set_course_offering(
                conn,
                unquote(m.group(1)),
                offering_status=str(body.get("offering_status") or body.get("status") or ""),
                close_assignments=bool(body.get("close_assignments", True)),
            )
            _json_response(handler, r, 200 if r.get("ok") else 400)
            return True

        _json_response(handler, {"ok": False, "error": "unknown accred courses api"}, 404)
        return True
    finally:
        conn.close()


def handle_api_post(handler: SimpleHTTPRequestHandler, db_path: Path, path: str) -> bool:
    # 账号：注册 / 登录 / 注销
    if path.startswith("/api/auth/"):
        return _handle_auth_post(handler, db_path, path)

    # 学生端提交
    if path.startswith("/api/student/"):
        return _handle_student_post(handler, db_path, path)

    # 教师端写操作
    if path.startswith("/api/teacher/"):
        return _handle_teacher_post(handler, db_path, path)

    if path == "/api/accred/desks":
        return _handle_accred_desks_post(handler, db_path)

    # 认证端：课程管理
    if path.startswith("/api/accred/courses"):
        return _handle_accred_courses_post(handler, db_path, path)

    # 认证端：学生与老师数据导入
    if path == "/api/accred/roster/import":
        from .accred_roster import import_roster_file
        from .auth_db import ensure_auth_tables, extract_token_from_handler, get_user_by_token
        from .db import connect

        try:
            form = _parse_multipart(handler)
        except Exception as e:
            _json_response(handler, {"ok": False, "error": f"表单解析失败: {e}"}, 400)
            return True
        file_info = form.get("file")
        if not isinstance(file_info, dict) or not file_info.get("data"):
            _json_response(handler, {"ok": False, "error": "请上传 CSV 或 Excel（字段 file）"}, 400)
            return True
        role = str(form.get("role") or "").strip().lower() or None
        reset_pw = str(form.get("reset_password") or "0").strip().lower() in {"1", "true", "yes", "on"}
        default_pw = str(form.get("default_password") or "demo123").strip() or "demo123"
        conn = connect(db_path)
        try:
            ensure_auth_tables(conn=conn)
            user = get_user_by_token(conn, extract_token_from_handler(handler))
            if not user or user.get("role") != "accred":
                _json_response(handler, {"ok": False, "error": "需要认证端登录"}, 401)
                return True
            from .accred_desk import deny_unless_desk

            denied = deny_unless_desk(user, "courses")
            if denied:
                _json_response(handler, denied, int(denied.get("http") or 403))
                return True
            r = import_roster_file(
                conn,
                filename=str(file_info.get("filename") or "import.csv"),
                data=file_info["data"],
                role=role,
                default_password=default_pw,
                reset_password_if_exists=reset_pw,
            )
            _json_response(handler, r, 200 if r.get("ok") else 400)
        finally:
            conn.close()
        return True

    if path == "/api/agent/chat":
        try:
            length = int(handler.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        raw = handler.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            _json_response(handler, {"error": "invalid json"}, 400)
            return True
        from .agent_chat import chat

        try:
            result = chat(
                str(body.get("message") or ""),
                context=body.get("context") or {},
                selections=body.get("selections") or [],
                db_path=db_path,
            )
            _json_response(handler, result)
        except Exception as e:
            _json_response(handler, {"error": f"对话失败: {e}"}, 500)
        return True

    # 未完成终审闸门：放弃（POST）
    if path == "/api/import/pending/abandon":
        length = int(handler.headers.get("Content-Length") or 0)
        raw = handler.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            body = {}
        from .import_session import abandon_pending_import

        result = abandon_pending_import(str(body.get("session_id") or "") or None)
        status = 200 if result.get("ok") else 400
        _json_response(handler, result, status)
        return True

    m = re.match(r"^/api/accred/inbox/([^/]+)/accept$", path)
    if m:
        from .accred_desk import deny_unless_desk
        from .auth_db import extract_token_from_handler, get_user_by_token

        _c = connect(db_path)
        try:
            u = get_user_by_token(_c, extract_token_from_handler(handler))
            denied = deny_unless_desk(u, "materials")
            if denied:
                _json_response(handler, denied, int(denied.get("http") or 403))
                return True
        finally:
            _c.close()
        length = int(handler.headers.get("Content-Length") or 0)
        raw = handler.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            body = {}
        from .package_handoff import accept_inbox_to_preview

        mode = str(body.get("mode") or "supplement").strip().lower()
        # 教师传送包默认规则分析；显式传 use_ai=true 才开 AI
        use_ai = str(body.get("use_ai") or "0").strip().lower() in {"1", "true", "yes", "on"}
        result = accept_inbox_to_preview(
            unquote(m.group(1)), mode=mode, use_ai=use_ai
        )
        status = 200 if result.get("ok") else (409 if result.get("blocked") else 400)
        _json_response(handler, result, status)
        return True

    m = re.match(r"^/api/accred/inbox/([^/]+)/dismiss$", path)
    if m:
        from .package_handoff import mark_inbox_status

        result = mark_inbox_status(unquote(m.group(1)), "dismissed")
        _json_response(handler, result, 200 if result.get("ok") else 404)
        return True

    if path != "/api/import/zip" and path not in {
        "/api/import/zip/preview",
        "/api/import/zip/commit",
    }:
        return False

    if path == "/api/import/zip/commit":
        length = int(handler.headers.get("Content-Length") or 0)
        raw = handler.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            _json_response(handler, {"ok": False, "error": "invalid json"}, 400)
            return True
        from .auth_db import extract_token_from_handler, get_user_by_token
        from .import_session import commit_import_session

        committed_by = None
        try:
            _c = connect(db_path)
            try:
                u = get_user_by_token(_c, extract_token_from_handler(handler))
                from .accred_desk import deny_unless_desk

                denied = deny_unless_desk(u, "materials")
                if denied:
                    _json_response(handler, denied, int(denied.get("http") or 403))
                    return True
                if u:
                    committed_by = {
                        "user_id": u.get("user_id"),
                        "username": u.get("username"),
                        "display_name": u.get("display_name"),
                        "role": u.get("role"),
                    }
            finally:
                _c.close()
        except Exception:
            committed_by = None
        try:
            result = commit_import_session(
                str(body.get("session_id") or ""),
                body.get("decisions") or [],
                db_path=db_path,
                committed_by=committed_by,
            )
            status = 200 if result.get("ok") else (409 if result.get("blocked") else 400)
            _json_response(handler, result, status)
        except Exception as e:
            _json_response(handler, {"ok": False, "error": f"确认入库异常: {e}"}, 500)
        return True

    try:
        form = _parse_multipart(handler)
    except Exception as e:
        _json_response(handler, {"ok": False, "error": f"表单解析失败: {e}"}, 400)
        return True

    file_info = form.get("file")
    if path == "/api/import/zip/preview":
        if not isinstance(file_info, dict) or not file_info.get("data"):
            _json_response(handler, {"ok": False, "error": "请上传 ZIP 文件（字段 file）"}, 400)
            return True
        filename = str(file_info.get("filename") or "upload.zip")
        if not filename.lower().endswith(".zip"):
            _json_response(handler, {"ok": False, "error": "仅支持 ZIP 文件"}, 400)
            return True
        mode = str(form.get("mode") or "create").strip().lower()
        if mode not in {"create", "replace", "supplement"}:
            mode = "create"
        use_ai = str(form.get("use_ai") or "1").strip().lower() in {"1", "true", "yes", "on"}
        course_id = str(form.get("course_id") or "").strip() or None
        course_name = str(form.get("course_name") or "").strip() or None
        year_term = str(form.get("year_term") or "").strip() or None
        raw_tids = form.get("teacher_ids") or form.get("teacher_id") or ""
        if isinstance(raw_tids, list):
            teacher_ids = [str(x).strip() for x in raw_tids if str(x).strip()]
        else:
            teacher_ids = [
                x.strip() for x in str(raw_tids).replace(";", ",").split(",") if x.strip()
            ]
        if mode in {"replace", "supplement"} and not course_id:
            _json_response(
                handler,
                {"ok": False, "blocked": True, "error": "补充/重新导入时请先选择目标课程"},
                400,
            )
            return True
        from .import_session import start_import_preview_job

        try:
            result = start_import_preview_job(
                file_info["data"],
                filename=str(file_info.get("filename") or "upload.zip"),
                mode=mode,
                use_ai=use_ai,
                course_id_override=course_id,
                course_name_override=course_name,
                year_term_override=year_term,
                teacher_ids=teacher_ids or None,
            )
            status = 200 if result.get("ok") else (409 if result.get("blocked") else 400)
            _json_response(handler, result, status)
        except Exception as e:
            _json_response(handler, {"ok": False, "error": f"预览异常: {e}"}, 500)
        return True

    if path != "/api/import/zip":
        return False

    if not isinstance(file_info, dict) or not file_info.get("data"):
        _json_response(handler, {"ok": False, "error": "请上传 ZIP 文件（字段 file）"}, 400)
        return True
    filename = str(file_info.get("filename") or "upload.zip")
    if not filename.lower().endswith(".zip"):
        _json_response(handler, {"ok": False, "error": "仅支持 ZIP 文件"}, 400)
        return True

    mode = str(form.get("mode") or "create").strip().lower()
    if mode not in {"create", "replace", "supplement"}:
        mode = "create"
    use_ai = str(form.get("use_ai") or "1").strip().lower() in {"1", "true", "yes", "on"}
    force_duplicates = str(form.get("force_duplicates") or "0").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    course_id = str(form.get("course_id") or "").strip() or None
    course_name = str(form.get("course_name") or "").strip() or None
    year_term = str(form.get("year_term") or "").strip() or None

    if mode in {"replace", "supplement"} and not course_id:
        _json_response(
            handler,
            {"ok": False, "blocked": True, "error": "补充/重新导入时请先选择目标课程"},
            400,
        )
        return True
    if mode == "create" and not course_name:
        # 仍允许：ZIP 内 meta.name；但若都没有，后端会再校验
        pass

    from .zip_import import import_course_zip

    with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tmp:
        tmp.write(file_info["data"])
        tmp_path = Path(tmp.name)
    try:
        result = import_course_zip(
            tmp_path,
            mode=mode,  # type: ignore[arg-type]
            db_path=db_path,
            use_ai_lint=use_ai,
            course_id_override=course_id,
            course_name_override=course_name,
            year_term_override=year_term,
            force_duplicates=force_duplicates,
        )
        status = 200 if result.get("ok") else (409 if result.get("blocked") else 400)
        _json_response(handler, result, status)
    except Exception as e:
        _json_response(handler, {"ok": False, "error": f"入库异常: {e}"}, 500)
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass
    return True


def _cnt(conn, table: str) -> int:
    try:
        return conn.execute(f"SELECT COUNT(*) c FROM {table}").fetchone()["c"]
    except sqlite3.Error:
        return 0


def handle_api(handler: SimpleHTTPRequestHandler, db_path: Path, path: str, query: dict) -> bool:
    if not path.startswith("/api/"):
        return False

    # 当前登录用户
    if path == "/api/auth/me":
        from .auth_db import ensure_auth_tables, extract_token_from_handler, get_user_by_token

        conn = connect(db_path)
        try:
            ensure_auth_tables(conn=conn)
            user = get_user_by_token(conn, extract_token_from_handler(handler))
            if not user:
                _json_response(handler, {"ok": False, "authenticated": False}, 200)
            else:
                _json_response(handler, {"ok": True, "authenticated": True, "user": user})
        finally:
            conn.close()
        return True

    # 可注册教师号 / 学号名单（公开，供注册页提示）
    if path == "/api/auth/org-codes":
        from .auth_db import ensure_auth_tables, list_available_org_codes

        conn = connect(db_path)
        try:
            ensure_auth_tables(conn=conn)
            role = (query.get("role") or [""])[0]
            _json_response(handler, list_available_org_codes(conn, role))
        finally:
            conn.close()
        return True

    # 学生端
    if path.startswith("/api/student/"):
        return _handle_student_get(handler, db_path, path)

    # 教师端
    if path.startswith("/api/teacher/"):
        return _handle_teacher_get(handler, db_path, path)

    # 未完成终审闸门：查询（GET）
    if path == "/api/import/pending":
        from .import_session import get_pending_import

        _json_response(handler, get_pending_import())
        return True

    m = re.match(r"^/api/import/jobs/([^/]+)$", path)
    if m:
        from .import_session import get_import_preview_job

        r = get_import_preview_job(unquote(m.group(1)))
        _json_response(handler, r, 200 if r.get("ok") or r.get("status") else 404)
        return True

    # 认证端：教师传送包收件箱
    if path == "/api/accred/inbox":
        from .package_handoff import list_accred_inbox

        _json_response(handler, list_accred_inbox())
        return True

    if path == "/api/accred/desks":
        from .accred_desk import list_accred_staff
        from .auth_db import ensure_auth_tables, extract_token_from_handler, get_user_by_token

        conn = connect(db_path)
        try:
            ensure_auth_tables(conn=conn)
            user = get_user_by_token(conn, extract_token_from_handler(handler))
            if not user or user.get("role") != "accred":
                _json_response(handler, {"ok": False, "error": "需要认证端登录"}, 401)
                return True
            _json_response(handler, list_accred_staff(conn))
        finally:
            conn.close()
        return True

    if path.rstrip("/") == "/api/accred/provenance":
        from .accred_desk import deny_unless_desk
        from .auth_db import ensure_auth_tables, extract_token_from_handler, get_user_by_token
        from .evidence_pack import course_provenance

        cid = unquote((query.get("course_id") or query.get("id") or [""])[0]).strip()
        if not cid:
            _json_response(handler, {"ok": False, "error": "missing course_id"}, 400)
            return True
        conn = connect(db_path)
        try:
            ensure_auth_tables(conn=conn)
            user = get_user_by_token(conn, extract_token_from_handler(handler))
            denied = deny_unless_desk(user, "materials")
            if denied:
                _json_response(handler, denied, int(denied.get("http") or 403))
                return True
            try:
                payload = course_provenance(conn, cid)
            except Exception as e:
                _json_response(handler, {"ok": False, "error": f"溯源读取失败: {e}"}, 500)
                return True
            _json_response(handler, payload)
        finally:
            conn.close()
        return True

    if path == "/api/accred/teachers":
        from .accred_course_admin import list_teachers
        from .auth_db import ensure_auth_tables

        conn = connect(db_path)
        try:
            ensure_auth_tables(conn=conn)
            _json_response(handler, list_teachers(conn))
        finally:
            conn.close()
        return True

    if path == "/api/accred/roster":
        from .accred_roster import list_roster
        from .auth_db import ensure_auth_tables, extract_token_from_handler, get_user_by_token

        conn = connect(db_path)
        try:
            ensure_auth_tables(conn=conn)
            user = get_user_by_token(conn, extract_token_from_handler(handler))
            if not user or user.get("role") != "accred":
                _json_response(handler, {"ok": False, "error": "需要认证端登录"}, 401)
                return True
            _json_response(handler, list_roster(conn))
        finally:
            conn.close()
        return True

    if path.startswith("/api/accred/roster/template"):
        from .accred_roster import download_template_csv
        from .auth_db import extract_token_from_handler, get_user_by_token, ensure_auth_tables

        role = (query.get("role") or ["student"])[0]
        conn = connect(db_path)
        try:
            ensure_auth_tables(conn=conn)
            user = get_user_by_token(conn, extract_token_from_handler(handler))
            if not user or user.get("role") != "accred":
                _json_response(handler, {"ok": False, "error": "需要认证端登录"}, 401)
                return True
        finally:
            conn.close()
        name, blob = download_template_csv(role)
        _send_file_download(handler, blob, name, "text/csv; charset=utf-8")
        return True

    if path == "/api/accred/courses":
        from .accred_course_admin import list_courses_with_teachers
        from .auth_db import ensure_auth_tables

        conn = connect(db_path)
        try:
            ensure_auth_tables(conn=conn)
            _json_response(handler, list_courses_with_teachers(conn))
        finally:
            conn.close()
        return True

    m = re.match(r"^/api/accred/inbox/([^/]+)/download$", path)
    if m:
        from .package_handoff import get_inbox_package

        info = get_inbox_package(unquote(m.group(1)))
        if not info.get("ok"):
            _json_response(handler, info, 404)
            return True
        _send_file_download(handler, info["bytes"], info["filename"], "application/zip")
        return True

    # 使用手册（JSON：markdown + toc；HTML：独立页）— 按 role 只返回本端
    if path == "/api/handbook":
        from .handbook_kb import build_handbook_payload

        role = (query.get("role") or ["accred"])[0]
        _json_response(handler, build_handbook_payload(role=role))
        return True
    if path == "/api/handbook.html":
        from .handbook_kb import load_handbook_for_role

        role = (query.get("role") or ["accred"])[0]
        md = load_handbook_for_role(role)
        html = _render_handbook_html(md, role=role)
        raw = html.encode("utf-8")
        handler.send_response(200)
        handler.send_header("Content-Type", "text/html; charset=utf-8")
        handler.send_header("Content-Length", str(len(raw)))
        handler.send_header("Cache-Control", "no-cache")
        handler.end_headers()
        handler.wfile.write(raw)
        return True

    # 入库会话：人工查看单份材料正文 / 下载原文件
    if path.startswith("/api/import/session/"):
        parts = path.strip("/").split("/")
        if len(parts) >= 5:
            sid = parts[3]
            action = parts[4]
            rel = unquote((query.get("path") or [""])[0])
            if action == "file":
                from .import_session import get_session_file

                _json_response(handler, get_session_file(sid, rel))
                return True
            if action == "download":
                from .import_session import get_session_file_bytes
                from urllib.parse import quote

                payload = get_session_file_bytes(sid, rel)
                if not payload.get("ok"):
                    _json_response(handler, payload, 404)
                    return True
                blob = payload["bytes"]
                name = str(payload.get("name") or "file")
                # SimpleHTTP 响应头须为 latin-1：filename 只用 ASCII，中文放 filename*
                ascii_name = "".join(ch if 32 <= ord(ch) < 127 and ch not in '\\"' else "_" for ch in name)
                if not ascii_name.strip("._") or ascii_name == "_" * len(ascii_name):
                    suffix = Path(name).suffix.encode("ascii", "ignore").decode("ascii") or ".bin"
                    ascii_name = f"download{suffix}"
                cd = (
                    f'attachment; filename="{ascii_name}"; '
                    f"filename*=UTF-8''{quote(name, safe='')}"
                )
                try:
                    handler.send_response(200)
                    handler.send_header("Content-Type", "application/octet-stream")
                    handler.send_header("Content-Disposition", cd)
                    handler.send_header("Content-Length", str(len(blob)))
                    handler.send_header("Cache-Control", "no-store")
                    handler.end_headers()
                    handler.wfile.write(blob)
                except Exception as e:
                    # 若头已部分发出则无法再 JSON；尽量不崩进程
                    try:
                        _json_response(handler, {"ok": False, "error": f"下载失败: {e}"}, 500)
                    except Exception:
                        pass
                return True
        _json_response(handler, {"ok": False, "error": "bad session path"}, 400)
        return True

    # standards JSON files (from old standards site)
    if path.startswith("/api/standards/") or path.startswith("/data/standards/"):
        prefix = "/api/standards/" if path.startswith("/api/standards/") else "/data/standards/"
        name = path[len(prefix) :]
        target = (STANDARDS_DIR / name).resolve()
        if not str(target).startswith(str(STANDARDS_DIR.resolve())) or not target.is_file():
            _json_response(handler, {"error": "not found"}, 404)
            return True
        raw = target.read_bytes()
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json; charset=utf-8")
        handler.send_header("Content-Length", str(len(raw)))
        handler.end_headers()
        handler.wfile.write(raw)
        return True

    if path == "/api/import/spec":
        # 友好 HTML 展示（不再丢给浏览器生吃 Markdown）
        spec = ROOT / "docs" / "COURSE_ZIP_SPEC.md"
        if not spec.is_file():
            _json_response(handler, {"error": "spec missing"}, 404)
            return True
        md = spec.read_text(encoding="utf-8")
        html = _render_spec_html(md)
        raw = html.encode("utf-8")
        handler.send_response(200)
        handler.send_header("Content-Type", "text/html; charset=utf-8")
        handler.send_header("Content-Length", str(len(raw)))
        handler.send_header("Cache-Control", "no-store")
        handler.end_headers()
        handler.wfile.write(raw)
        return True

    if path.startswith("/api/import/demos/"):
        from .demo_zips import build_all_demo_zips

        name = path.split("/")[-1]
        built = build_all_demo_zips()
        mapping = {
            "new-course.zip": built["new_course"],
            "supplement-mcu.zip": built["supplement_mcu"],
            "new-course-photo.zip": built.get("new_course_photo") or built["new_course"],
            "supplement-mcu-quality-v2.zip": built.get("supplement_mcu_quality_v2")
            or built["supplement_mcu"],
            "supplement-score-up.zip": built.get("supplement_score_up") or built["supplement_mcu"],
            "supplement-score-down.zip": built.get("supplement_score_down")
            or built["supplement_mcu"],
            "dsp-standard.zip": ROOT / "storage" / "demos" / "dsp_standard_materials_test.zip",
        }
        target = mapping.get(name)
        if not target or not Path(target).is_file():
            _json_response(handler, {"error": "demo not found"}, 404)
            return True
        blob = Path(target).read_bytes()
        handler.send_response(200)
        handler.send_header("Content-Type", "application/zip")
        handler.send_header("Content-Disposition", f'attachment; filename="{name}"')
        handler.send_header("Content-Length", str(len(blob)))
        handler.send_header("Cache-Control", "no-store")
        handler.end_headers()
        handler.wfile.write(blob)
        return True

    if path == "/api/import/template.zip":
        from .zip_import import build_template_zip

        try:
            out = build_template_zip()
            blob = out.read_bytes()
        except Exception as e:
            _json_response(handler, {"error": f"生成模板失败: {e}"}, 500)
            return True
        handler.send_response(200)
        handler.send_header("Content-Type", "application/zip")
        handler.send_header(
            "Content-Disposition",
            'attachment; filename="course_package_template.zip"',
        )
        handler.send_header("Content-Length", str(len(blob)))
        handler.send_header("Cache-Control", "no-store")
        handler.end_headers()
        handler.wfile.write(blob)
        return True

    if not db_path.exists():
        _json_response(handler, {"error": "db missing; run import-labs first"}, 404)
        return True

    conn = connect(db_path)
    try:
        if path == "/api/stats":
            clauses_n = _cnt(conn, "standard_clause")
            _json_response(
                handler,
                {
                    "db_name": db_path.name,
                    "courses": _cnt(conn, "course"),
                    "experiments": _cnt(conn, "experiment"),
                    "resources": _cnt(conn, "resource"),
                    "student_works": _cnt(conn, "student_work"),
                    "artifacts": _cnt(conn, "artifact"),
                    "relations": _cnt(conn, "support_relation"),
                    "clauses": clauses_n,
                },
            )
            return True

        if path == "/api/clauses":
            rows = conn.execute(
                "SELECT clause_id, parent_id, level, chapter, title, text, focus_lab FROM standard_clause ORDER BY clause_id"
            ).fetchall()
            _json_response(handler, {"items": [_row_to_dict(r) for r in rows]})
            return True

        if path == "/api/schema":
            tables = []
            for meta in TABLE_META:
                name = meta["name"]
                exists = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
                ).fetchone()
                row_count = 0
                sample_columns, sample_rows = [], []
                if exists:
                    row_count = _cnt(conn, name)
                    rows = conn.execute(f"SELECT * FROM {name} LIMIT 12").fetchall()
                    if rows:
                        sample_columns = list(rows[0].keys())
                        sample_rows = [_row_to_dict(r) for r in rows]
                tables.append(
                    {
                        **meta,
                        "row_count": row_count,
                        "sample_columns": sample_columns,
                        "sample_rows": sample_rows,
                    }
                )
            _json_response(handler, {"tables": tables})
            return True

        if path == "/api/courses":
            from .accred_course_admin import ensure_course_offering_col

            ensure_course_offering_col(conn)
            teacher_rows = conn.execute(
                """SELECT m.course_id, u.user_id, u.username, u.display_name
                   FROM course_member m
                   JOIN app_user u ON u.user_id=m.user_id
                   WHERE m.member_role='teacher'
                   ORDER BY u.display_name, u.username"""
            ).fetchall()
            teachers_by_c: dict[str, list[dict]] = {}
            for tr in teacher_rows:
                teachers_by_c.setdefault(tr["course_id"], []).append(
                    {
                        "user_id": tr["user_id"],
                        "username": tr["username"],
                        "display_name": tr["display_name"] or tr["username"],
                    }
                )
            items = []
            for c in conn.execute("SELECT * FROM course ORDER BY name").fetchall():
                d = _row_to_dict(c)
                d["experiment_count"] = conn.execute(
                    "SELECT COUNT(*) c FROM experiment WHERE course_id=?", (c["course_id"],)
                ).fetchone()["c"]
                d["relation_count"] = conn.execute(
                    """SELECT COUNT(*) c FROM support_relation
                       WHERE (from_type='course' AND from_id=?)
                          OR from_id IN (SELECT experiment_id FROM experiment WHERE course_id=?)""",
                    (c["course_id"], c["course_id"]),
                ).fetchone()["c"]
                teas = teachers_by_c.get(c["course_id"]) or []
                d["teachers"] = teas
                d["teacher_count"] = len(teas)
                d["teacher_names"] = "、".join(
                    t.get("display_name") or t.get("username") or "" for t in teas
                )
                items.append(d)
            _json_response(handler, {"items": items})
            return True

        m = re.match(r"^/api/courses/([^/]+)/package\.zip$", path)
        if m:
            from .file_access import build_course_package_zip

            r = build_course_package_zip(conn, unquote(m.group(1)))
            if not r.get("ok"):
                _json_response(handler, r, 404)
                return True
            _send_file_download(
                handler, r["bytes"], r["filename"], "application/zip"
            )
            return True

        m = re.match(r"^/api/courses/([^/]+)/evidence-pack\.zip$", path)
        if m:
            from .auth_db import extract_token_from_handler, get_user_by_token
            from .evidence_pack import build_course_evidence_pack

            try:
                pack_user = get_user_by_token(conn, extract_token_from_handler(handler))
            except Exception:
                pack_user = None
            if not pack_user or pack_user.get("role") != "accred":
                _json_response(handler, {"ok": False, "error": "需要认证端登录"}, 401)
                return True
            from .accred_desk import deny_unless_desk

            denied = deny_unless_desk(pack_user, "materials")
            if denied:
                _json_response(handler, denied, int(denied.get("http") or 403))
                return True
            r = build_course_evidence_pack(conn, unquote(m.group(1)))
            if not r.get("ok"):
                _json_response(handler, r, 404)
                return True
            _send_file_download(
                handler, r["bytes"], r["filename"], "application/zip"
            )
            return True

        m = re.match(r"^/api/courses/([^/]+)/provenance$", path)
        if m:
            from .accred_desk import deny_unless_desk
            from .auth_db import extract_token_from_handler, get_user_by_token
            from .evidence_pack import course_provenance

            try:
                prov_user = get_user_by_token(conn, extract_token_from_handler(handler))
            except Exception:
                prov_user = None
            denied = deny_unless_desk(prov_user, "materials")
            if denied:
                _json_response(handler, denied, int(denied.get("http") or 403))
                return True
            try:
                payload = course_provenance(conn, unquote(m.group(1)))
            except Exception as e:
                _json_response(handler, {"ok": False, "error": f"溯源读取失败: {e}"}, 500)
                return True
            _json_response(handler, payload)
            return True

        m = re.match(r"^/api/artifacts/([^/]+)/file$", path)
        if m:
            from .file_access import get_artifact_file

            info = get_artifact_file(conn, unquote(m.group(1)))
            if not info.get("ok"):
                _json_response(handler, info, 404)
                return True
            _send_file_download(
                handler,
                info["path"].read_bytes(),
                info["file_name"],
                info.get("content_type") or "application/octet-stream",
            )
            return True

        if path.startswith("/api/courses/"):
            rest = unquote(path[len("/api/courses/") :])
            if "/" in rest:
                _json_response(handler, {"error": "unknown course api"}, 404)
                return True
            cid = rest
            course = conn.execute("SELECT * FROM course WHERE course_id=?", (cid,)).fetchone()
            if not course:
                _json_response(handler, {"error": "not found"}, 404)
                return True
            program = conn.execute(
                "SELECT * FROM program WHERE program_id=?", (course["program_id"],)
            ).fetchone()
            experiments = [
                _row_to_dict(r)
                for r in conn.execute(
                    "SELECT * FROM experiment WHERE course_id=? ORDER BY seq", (cid,)
                )
            ]
            resources = [
                _row_to_dict(r)
                for r in conn.execute(
                    "SELECT * FROM resource WHERE course_id=? ORDER BY name", (cid,)
                )
            ]
            works = [
                _row_to_dict(r)
                for r in conn.execute(
                    "SELECT * FROM student_work WHERE course_id=? ORDER BY title", (cid,)
                )
            ]
            artifacts = [
                _row_to_dict(r)
                for r in conn.execute(
                    """SELECT a.artifact_id, a.file_name, a.evidence_code, a.storage_path,
                              a.size_bytes, al.role
                       FROM artifact_link al JOIN artifact a ON a.artifact_id=al.artifact_id
                       WHERE al.entity_type='course' AND al.entity_id=?
                       ORDER BY al.role, a.file_name""",
                    (cid,),
                )
            ]
            for a in artifacts:
                a["download_url"] = f"/api/artifacts/{a['artifact_id']}/file"
            rels = [
                _enrich_relation(conn, r)
                for r in conn.execute(
                    """SELECT * FROM support_relation
                       WHERE (from_type='course' AND from_id=?)
                          OR from_id IN (SELECT experiment_id FROM experiment WHERE course_id=?)
                          OR from_id IN (SELECT work_id FROM student_work WHERE course_id=?)
                       ORDER BY relation_type""",
                    (cid, cid, cid),
                )
            ]
            _json_response(
                handler,
                {
                    "course": _row_to_dict(course),
                    "program": _row_to_dict(program),
                    "experiments": experiments,
                    "resources": resources,
                    "student_works": works,
                    "artifacts": artifacts,
                    "relations": rels,
                    "assessment_schemes": [
                        _row_to_dict(r)
                        for r in conn.execute(
                            "SELECT * FROM assessment_scheme WHERE course_id=?", (cid,)
                        )
                    ],
                    "package_zip_url": f"/api/courses/{cid}/package.zip",
                },
            )
            return True

        if path == "/api/graduation-requirements":
            items = []
            for g in conn.execute(
                "SELECT * FROM graduation_requirement ORDER BY clause_id"
            ).fetchall():
                d = _row_to_dict(g)
                ind = conn.execute(
                    "SELECT indicator_id, code, statement FROM indicator WHERE gr_id=? ORDER BY code LIMIT 1",
                    (g["gr_id"],),
                ).fetchone()
                d["indicator_id"] = ind["indicator_id"] if ind else None
                d["indicator_code"] = ind["code"] if ind else None
                d["indicator_statement"] = ind["statement"] if ind else None
                items.append(d)
            _json_response(handler, {"items": items})
            return True

        if path == "/api/relations":
            rows = conn.execute(
                "SELECT * FROM support_relation ORDER BY relation_type LIMIT 300"
            ).fetchall()
            items = [_enrich_relation(conn, r) for r in rows]
            by_type = {
                r["relation_type"]: r["c"]
                for r in conn.execute(
                    "SELECT relation_type, COUNT(*) c FROM support_relation GROUP BY relation_type"
                )
            }
            total = _cnt(conn, "support_relation")
            _json_response(handler, {"items": items, "by_type": by_type, "total": total})
            return True

        if path == "/api/artifacts":
            rows = conn.execute(
                "SELECT evidence_code, file_name, storage_path, artifact_id FROM artifact ORDER BY file_name LIMIT 400"
            ).fetchall()
            items = []
            for r in rows:
                d = _row_to_dict(r)
                d["download_url"] = f"/api/artifacts/{d['artifact_id']}/file"
                items.append(d)
            _json_response(
                handler,
                {"items": items, "total": _cnt(conn, "artifact")},
            )
            return True

        if path == "/api/insights/refresh":
            from .artifact_insight import refresh_course_insights

            cid = unquote((query.get("course_id") or query.get("id") or [""])[0]).strip()
            use_ai = (query.get("ai") or ["0"])[0] in {"1", "true", "yes"}
            if not cid:
                _json_response(handler, {"error": "missing course_id"}, 400)
                return True
            conn.close()
            try:
                _json_response(
                    handler,
                    refresh_course_insights(cid, db_path=db_path, use_ai=use_ai),
                )
            except Exception as e:
                _json_response(handler, {"error": str(e)}, 500)
            return True

        if path == "/api/entity":
            etype = (query.get("type") or [""])[0]
            eid = unquote((query.get("id") or [""])[0])
            course_id = unquote((query.get("course_id") or [""])[0]) or None
            from .trace_view import build_trace_view

            _json_response(handler, build_trace_view(conn, etype, eid, course_id))
            return True

        if path == "/api/graph":
            clause_id = unquote((query.get("clause_id") or ["4.3.4"])[0]) or "4.3.4"
            from .graph_view import build_clause_graph

            _json_response(handler, build_clause_graph(conn, clause_id))
            return True

        if path == "/api/analyze/program":
            from .lab_analyze import analyze_program_lab

            profile = (query.get("profile") or ["lab-support-v1"])[0]
            deep = (query.get("deep") or ["0"])[0] in {"1", "true", "yes"}
            conn.close()
            _json_response(
                handler,
                analyze_program_lab(profile_id=profile, db_path=db_path, content_ai=deep),
            )
            return True

        if path == "/api/analyze/course":
            from .lab_analyze import analyze_course_lab

            cid = unquote((query.get("id") or [""])[0])
            profile = (query.get("profile") or ["lab-support-v1"])[0]
            deep = (query.get("deep") or ["1"])[0] in {"1", "true", "yes"}
            if not cid:
                _json_response(handler, {"error": "missing id"}, 400)
                return True
            conn.close()
            try:
                _json_response(
                    handler,
                    analyze_course_lab(
                        cid,
                        profile_id=profile,
                        db_path=db_path,
                        content_audit=True,
                        content_ai=deep,
                    ),
                )
            except ValueError as e:
                _json_response(handler, {"error": str(e)}, 404)
            return True

        if path == "/api/analyze/export.zip":
            from .analyze_export import build_export_bundle

            conn.close()
            try:
                blob = build_export_bundle(db_path=db_path)
            except Exception as e:
                _json_response(handler, {"error": f"导出失败: {e}"}, 500)
                return True
            handler.send_response(200)
            handler.send_header("Content-Type", "application/zip")
            handler.send_header(
                "Content-Disposition",
                'attachment; filename="accreditation_pdf_bundle.zip"',
            )
            handler.send_header("Content-Length", str(len(blob)))
            handler.send_header("Cache-Control", "no-store")
            handler.end_headers()
            handler.wfile.write(blob)
            return True

        if path == "/api/analyze/pdf/program":
            from .analyze_export import build_program_pdf

            conn.close()
            try:
                blob = build_program_pdf(db_path=db_path)
            except Exception as e:
                _json_response(handler, {"error": f"生成总册 PDF 失败: {e}"}, 500)
                return True
            handler.send_response(200)
            handler.send_header("Content-Type", "application/pdf")
            handler.send_header(
                "Content-Disposition",
                'attachment; filename="00_program_summary.pdf"',
            )
            handler.send_header("Content-Length", str(len(blob)))
            handler.send_header("Cache-Control", "no-store")
            handler.end_headers()
            handler.wfile.write(blob)
            return True

        if path == "/api/analyze/pdf/course":
            from .analyze_export import build_course_pdf

            cid = unquote((query.get("id") or [""])[0]).strip()
            if not cid:
                _json_response(handler, {"error": "missing course id"}, 400)
                return True
            conn.close()
            try:
                blob = build_course_pdf(cid, db_path=db_path)
            except Exception as e:
                _json_response(handler, {"error": f"生成课程 PDF 失败: {e}"}, 500)
                return True
            safe = "".join(ch if ch.isascii() and (ch.isalnum() or ch in "-_") else "_" for ch in cid)[:40]
            handler.send_response(200)
            handler.send_header("Content-Type", "application/pdf")
            handler.send_header(
                "Content-Disposition",
                f'attachment; filename="course_{safe}.pdf"',
            )
            handler.send_header("Content-Length", str(len(blob)))
            handler.send_header("Cache-Control", "no-store")
            handler.end_headers()
            handler.wfile.write(blob)
            return True

        if path == "/api/analyze/history":
            from .analyze_history import list_snapshots, load_latest_diff

            cid = unquote((query.get("course_id") or query.get("id") or [""])[0]).strip()
            if not cid:
                _json_response(handler, {"error": "missing course_id"}, 400)
                return True
            conn.close()
            _json_response(
                handler,
                {
                    "course_id": cid,
                    "snapshots": list_snapshots(cid),
                    "latest_diff": load_latest_diff(cid),
                },
            )
            return True

        if path == "/api/analyze/history/diff":
            from .analyze_history import diff_snapshots, load_latest_diff, load_snapshot

            cid = unquote((query.get("course_id") or query.get("id") or [""])[0]).strip()
            a = unquote((query.get("a") or [""])[0]).strip()
            b = unquote((query.get("b") or [""])[0]).strip()
            if not cid:
                _json_response(handler, {"error": "missing course_id"}, 400)
                return True
            conn.close()
            if not a and not b:
                diff = load_latest_diff(cid)
                if not diff:
                    _json_response(handler, {"error": "尚无历史对比，请先补充/重导一次材料"}, 404)
                    return True
                _json_response(handler, diff)
                return True
            before = load_snapshot(cid, a) if a else None
            after = load_snapshot(cid, b) if b else None
            if not after:
                _json_response(handler, {"error": "找不到 after 快照"}, 404)
                return True
            _json_response(handler, diff_snapshots(before, after))
            return True

        _json_response(handler, {"error": "unknown api"}, 404)
        return True
    finally:
        try:
            conn.close()
        except Exception:
            pass


# 旧 build_entity 已由 trace_view.build_trace_view 替代

class AppHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, web_dir: Path, db_path: Path, **kwargs):
        self.web_dir = web_dir
        self.db_path = db_path
        super().__init__(*args, directory=str(web_dir), **kwargs)

    def do_GET(self):  # noqa: N802
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        if handle_api(self, self.db_path, parsed.path, query):
            return
        if parsed.path in ("/",):
            self.path = "/login.html"
        return SimpleHTTPRequestHandler.do_GET(self)

    def do_POST(self):  # noqa: N802
        parsed = urlparse(self.path)
        if handle_api_post(self, self.db_path, parsed.path):
            return
        _json_response(self, {"error": "unknown api"}, 404)

    def log_message(self, fmt: str, *args) -> None:
        print(f"[app] {self.address_string()} - {fmt % args}")


def serve_app(
    host: str = "127.0.0.1",
    port: int = 8766,
    db_path: Path | str | None = None,
    open_browser: bool = True,
) -> None:
    db = Path(db_path) if db_path else DEFAULT_DB
    if not WEB_DIR.exists():
        raise FileNotFoundError(WEB_DIR)
    from .auth_db import ensure_auth_tables

    ensure_auth_tables(db_path=db)
    handler = functools.partial(AppHandler, web_dir=WEB_DIR, db_path=db)
    server = ThreadingHTTPServer((host, port), handler)
    url = f"http://{host}:{port}/login.html"
    print(f"统一浏览站点: {url}")
    print(f"数据库: {db}")
    print("含：登录注册 / 认证工作台 / 教师端 / 学生端")
    print("演示账号: accred / teacher~teacher5 / student~student5 ，密码均为 demo123")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        server.server_close()
