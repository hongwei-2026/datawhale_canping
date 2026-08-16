/**
 * 学生端：本学期作业列表 / 详情提交 / 使用手册 + 框选助手
 */
const state = {
  mode: "assignments",
  user: null,
  items: [],
  detailId: null,
  detail: null,
  agentRefs: [],
  agentBoxing: false,
};

const $ = (id) => document.getElementById(id);
const escapeHtml = (s) =>
  String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");

async function api(path, opts = {}) {
  const r = await fetch(path, { credentials: "include", ...opts });
  let data = {};
  try {
    data = await r.json();
  } catch (_) {
    /* ignore */
  }
  if (!r.ok) {
    const err = new Error(data.error || `${path} -> ${r.status}`);
    err.data = data;
    throw err;
  }
  return data;
}

async function downloadAuthed(url, fallbackName = "download.bin") {
  const r = await fetch(url, { credentials: "include" });
  if (!r.ok) {
    let msg = `下载失败 ${r.status}`;
    try {
      const j = await r.json();
      if (j.error) msg = j.error;
    } catch (_) {}
    throw new Error(msg);
  }
  const blob = await r.blob();
  const cd = r.headers.get("Content-Disposition") || "";
  let fname = fallbackName;
  const m = /filename\*=UTF-8''([^;]+)|filename="([^"]+)"/i.exec(cd);
  if (m) {
    try {
      fname = decodeURIComponent((m[1] || m[2] || "").trim()) || fallbackName;
    } catch (_) {
      fname = (m[1] || m[2] || fallbackName).trim();
    }
  }
  const obj = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = obj;
  a.download = fname;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(obj);
  return fname;
}

function fmtTime(iso) {
  if (!iso) return "—";
  return String(iso).replace("T", " ").replace("Z", " UTC");
}

function fmtBytes(n) {
  const x = Number(n) || 0;
  if (x < 1024) return `${x} B`;
  if (x < 1024 * 1024) return `${(x / 1024).toFixed(1)} KB`;
  return `${(x / (1024 * 1024)).toFixed(1)} MB`;
}

function statusClass(st) {
  if (st === "accepted") return "ok";
  if (st === "returned" || st === "precheck_fail" || st === "rejected") return "warn";
  if (st === "submitted") return "info";
  return "";
}

async function boot() {
  const user = await AAAuth.requireRole(["student"]);
  if (!user) return;
  state.user = user;
  $("userBox").innerHTML = `
    <div class="user-chip">
      <div>
        <div><strong>${escapeHtml(user.display_name)}</strong> · ${escapeHtml(user.username)}</div>
        <div>角色 student · 仅本课作业与手册</div>
      </div>
      <button type="button" class="btn tip" id="btnLogout">退出</button>
    </div>`;
  $("btnLogout").onclick = () => AAAuth.logoutAndGoLogin();

  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.mode = btn.dataset.mode;
      state.detailId = null;
      render();
    });
  });

  wireAgent();
  await render();
}

async function render() {
  if (state.mode === "handbook") return renderHandbook();
  if (state.detailId) return renderDetail(state.detailId);
  return renderList();
}

async function renderList() {
  $("main").innerHTML = `<div class="card"><p class="muted">加载本学期作业…</p></div>`;
  try {
    const data = await api("/api/student/assignments");
    state.items = data.items || [];
    if (!state.items.length) {
      $("main").innerHTML = `
        <div class="card stu-empty">
          <h2>暂无作业</h2>
          <p class="muted">教师发布布置且你已选课后，会出现在这里。不会看到其他课程或认证端功能。</p>
        </div>`;
      return;
    }
    const sorted = [...state.items].sort((x, y) => {
      const rx = x.my_latest_status === "returned" || x.my_latest_status === "rejected" ? 0 : 1;
      const ry = y.my_latest_status === "returned" || y.my_latest_status === "rejected" ? 0 : 1;
      return rx - ry;
    });
    $("main").innerHTML = `
      <div class="stu-list-head">
        <div>
          <h2>本学期实验 / 作业</h2>
          <p class="muted">按布置提交；被退回的会排在前面，点进去即可修改后重新交。</p>
        </div>
        <label class="stu-course-search">
          <span class="muted small">搜课程 / 作业</span>
          <input type="search" id="stuCourseQ" placeholder="课程名、作业标题…" autocomplete="off" />
        </label>
      </div>
      <p class="muted small" id="stuFilterHint" hidden></p>
      <div class="stu-list" id="stuList">
        ${sorted
          .map((a) => {
            const badge = a.my_latest_status
              ? `<span class="stu-badge ${statusClass(a.my_latest_status)}">${escapeHtml(
                  a.my_latest_status_label
                )}</span>`
              : `<span class="stu-badge">未提交</span>`;
            const dueWarn = a.overdue
              ? a.allow_late
                ? `<span class="stu-badge warn">已截止·可迟交</span>`
                : `<span class="stu-badge warn">已截止</span>`
              : "";
            const asgState = a.status_label
              ? `<span class="stu-badge ${a.overdue ? "warn" : "ok"}">${escapeHtml(a.status_label)}</span>`
              : "";
            const needsRevise = a.my_latest_status === "returned" || a.my_latest_status === "rejected";
            const reviseHint = needsRevise
              ? `<div class="stu-revise-hint">老师已退回 · 点进本条，在「修改后重新提交」处上传新文件</div>`
              : "";
            const q = [
              a.course_name,
              a.course_id,
              a.title,
              a.experiment_name,
              a.course_code,
            ]
              .filter(Boolean)
              .join(" ")
              .toLowerCase();
            return `
            <button type="button" class="stu-item${needsRevise ? " needs-revise" : ""}" data-id="${escapeHtml(
              a.assignment_id
            )}" data-q="${escapeHtml(q)}">
              <div class="stu-item-top">
                <strong>${escapeHtml(a.title)}</strong>
                <div class="stu-item-badges">${badge}${asgState}${dueWarn}${
                  needsRevise ? `<span class="stu-badge warn">去修改</span>` : ""
                }</div>
              </div>
              <div class="stu-item-meta muted">
                ${escapeHtml(a.course_name || a.course_id)}
                ${a.experiment_name ? ` · ${escapeHtml(a.experiment_name)}` : ""}
                · 截止 ${escapeHtml(fmtTime(a.due_at))}
                · ${escapeHtml(
                  a.unlimited_submissions || !a.max_submissions
                    ? `已交 ${a.attempts_used} 次`
                    : `已交 ${a.attempts_used}/${a.max_submissions}`
                )}
              </div>
              ${reviseHint}
            </button>`;
          })
          .join("")}
      </div>`;
    const paintFilter = () => {
      const q = String($("stuCourseQ")?.value || "")
        .trim()
        .toLowerCase();
      let shown = 0;
      $("main").querySelectorAll(".stu-item").forEach((el) => {
        const hit = !q || (el.dataset.q || "").includes(q);
        el.hidden = !hit;
        if (hit) shown += 1;
      });
      const hint = $("stuFilterHint");
      if (!hint) return;
      if (!q) {
        hint.hidden = true;
        hint.textContent = "";
        return;
      }
      hint.hidden = false;
      hint.textContent = shown
        ? `筛到 ${shown} 条（共 ${sorted.length}）`
        : "没有匹配的课程或作业，换个关键词试试。";
    };
    $("stuCourseQ").oninput = paintFilter;
    $("main").querySelectorAll(".stu-item").forEach((el) => {
      el.onclick = () => {
        state.detailId = el.dataset.id;
        render();
      };
    });
  } catch (err) {
    $("main").innerHTML = `<div class="card"><p class="warn">${escapeHtml(err.message)}</p></div>`;
  }
}

function attemptLabel(a) {
  if (a.unlimited_submissions || !a.max_submissions)
    return `已交 ${a.attempts_used} 次（不限次数）`;
  return `已交 ${a.attempts_used}/${a.max_submissions}`;
}

function hasMismatchPrecheck(pre) {
  if (!pre) return false;
  if (pre.mismatch) return true;
  const codes = new Set(["cross_course", "content_mismatch", "cover_course_wrong"]);
  return (pre.warnings || []).some((w) => codes.has(w && w.code));
}

function mismatchAlertHtml(pre) {
  const items = (pre?.warnings || []).filter((w) =>
    ["cross_course", "content_mismatch", "cover_course_wrong"].includes(w && w.code)
  );
  const lis = items
    .map(
      (w) =>
        `<li><strong>${escapeHtml(w.where || "提示")}</strong>：${escapeHtml(w.problem || "")}</li>`
    )
    .join("");
  return `
    <p>检测到<strong>疑似交错布置或内容不匹配</strong>（乱交作业风险）。</p>
    <p class="muted small">不强制修改，你仍可确认提交；老师终审会看到本警告。</p>
    ${lis ? `<ul class="stu-precheck-list warn">${lis}</ul>` : ""}`;
}

/** 自定义弹窗（替代浏览器 alert/confirm） */
function showStuDialog(opts = {}) {
  return new Promise((resolve) => {
    const existing = document.querySelector(".stu-modal-back");
    if (existing) existing.remove();
    const title = opts.title || "提示";
    const body = opts.bodyHtml || `<p>${escapeHtml(opts.message || "")}</p>`;
    const confirmText = opts.confirmText || "知道了";
    const cancelText = opts.cancelText || "";
    const wrap = document.createElement("div");
    wrap.className = "stu-modal-back";
    wrap.setAttribute("role", "dialog");
    wrap.setAttribute("aria-modal", "true");
    wrap.innerHTML = `
      <div class="stu-modal ${opts.tone === "warn" ? "is-warn" : ""}">
        <h3>${escapeHtml(title)}</h3>
        <div class="stu-modal-body">${body}</div>
        <div class="stu-modal-actions">
          ${
            cancelText
              ? `<button type="button" class="btn tip" data-act="cancel">${escapeHtml(cancelText)}</button>`
              : ""
          }
          <button type="button" class="btn primary" data-act="ok">${escapeHtml(confirmText)}</button>
        </div>
      </div>`;
    const finish = (val) => {
      wrap.remove();
      resolve(val);
    };
    wrap.addEventListener("click", (e) => {
      if (e.target === wrap && !cancelText) finish(true);
    });
    wrap.querySelector('[data-act="ok"]').onclick = () => finish(true);
    wrap.querySelector('[data-act="cancel"]')?.addEventListener("click", () => finish(false));
    document.addEventListener(
      "keydown",
      function onKey(e) {
        if (e.key === "Escape") {
          document.removeEventListener("keydown", onKey);
          finish(!cancelText);
        }
      }
    );
    document.body.appendChild(wrap);
    wrap.querySelector('[data-act="ok"]')?.focus();
  });
}

function renderPrecheckHtml(pre, opts = {}) {
  if (!pre) return "";
  const level = pre.level || (pre.passed ? "ok" : "concern");
  const levelCn = { ok: "较规范", caution: "可改进", concern: "问题较多" }[level] || level;
  const issues = pre.issues || [];
  const warnings = pre.warnings || [];
  const draftId = opts.draftId || "";
  const showActions = !!opts.showActions;
  const historic = !!opts.historic;
  const mismatch = hasMismatchPrecheck(pre);
  return `
    <div class="stu-precheck ${level}${mismatch ? " mismatch" : ""}">
      ${
        mismatch
          ? `<div class="stu-mismatch-banner"><strong>系统警告：疑似交错 / 乱交作业</strong>
             <p>文件名或正文课程与本布置不一致。不强制修改；若仍提交，老师会看到本警告。</p></div>`
          : ""
      }
      <div class="stu-precheck-head">
        <strong>${historic ? "当时初步评审" : "初步评审"} · ${escapeHtml(levelCn)}${
          mismatch ? " · 疑似乱交" : ""
        }</strong>
        <span class="muted">${pre.ai_used ? "· 已结合 AI" : "· 规则评审"} · 不强制修改</span>
      </div>
      <p>${escapeHtml(pre.summary || "")}</p>
      ${
        issues.length
          ? `<ul class="stu-precheck-list fail">${issues
              .map(
                (it) =>
                  `<li><strong>${escapeHtml(it.where || "问题")}</strong>：${escapeHtml(
                    it.problem || ""
                  )}<br/><span class="muted">建议：${escapeHtml(it.fix || "")}</span></li>`
              )
              .join("")}</ul>`
          : ""
      }
      ${
        warnings.length
          ? `<ul class="stu-precheck-list warn">${warnings
              .map(
                (it) =>
                  `<li><strong>${escapeHtml(it.where || "提示")}</strong>：${escapeHtml(
                    it.problem || ""
                  )}${
                    it.fix
                      ? `<br/><span class="muted">${escapeHtml(it.fix)}</span>`
                      : ""
                  }</li>`
              )
              .join("")}</ul>`
          : ""
      }
      ${
        pre.encouragement
          ? `<p class="muted small">${escapeHtml(pre.encouragement)}</p>`
          : ""
      }
      ${
        showActions
          ? `<p class="muted small">想改：点「先不提交」改完再选文件（会自动重新评审）。不想改：点「确认提交给老师」。</p>
            <div class="stu-precheck-actions">
              <button type="button" class="btn primary" id="stuConfirmSubmit" data-draft="${escapeHtml(
                draftId
              )}">确认提交给老师</button>
              <button type="button" class="btn tip" id="stuAbortDraft">先不提交，我再改</button>
            </div>`
          : historic
            ? `<p class="muted small">以上为该次已提交记录的评审快照，不是本次新上传。</p>`
            : ""
      }
    </div>`;
}

async function renderDetail(id) {
  $("main").innerHTML = `<div class="card"><p class="muted">加载布置详情…</p></div>`;
  try {
    const data = await api(`/api/student/assignments/${encodeURIComponent(id)}`);
    if (!data.ok) throw new Error(data.error || "加载失败");
    state.detail = data;
    const a = data.assignment;
    const subs = data.submissions || [];
    const standards = a.precheck_standards || [];
    const latest = subs[0] || null;
    const needsRevise =
      latest && (latest.status === "returned" || latest.status === "rejected");
    const submitTitle = needsRevise ? "修改后重新提交" : "提交入口";
    const submitHint = needsRevise
      ? "请按老师反馈改好后，重新选择文件上传（会新增一次提交，不覆盖历史）。"
      : "选好文件后<strong>自动生成初步评审</strong>；确认无误再点「确认提交给老师」。";
    $("main").innerHTML = `
      <div class="stu-detail">
        <button type="button" class="btn tip" id="stuBack">← 返回列表</button>
        <header class="stu-detail-head">
          <div>
            <p class="eyebrow">${escapeHtml(a.course_name || "")}</p>
            <h2>${escapeHtml(a.title)}</h2>
            <p class="muted">${a.experiment_name ? escapeHtml(a.experiment_name) + " · " : ""}布置
              <strong>${escapeHtml(a.status_label || a.status)}</strong>
              · 我的提交 <strong>${escapeHtml(a.my_latest_status_label)}</strong>
              · ${escapeHtml(attemptLabel(a))}
            </p>
          </div>
        </header>

        ${
          needsRevise
            ? `<section class="card stu-revise-card" id="stuReviseCard">
                <h3>老师要求修改</h3>
                <p>状态：<span class="stu-badge warn">${escapeHtml(
                  latest.status_label || latest.status
                )}</span>
                ${latest.reviewed_at ? ` · ${escapeHtml(fmtTime(latest.reviewed_at))}` : ""}</p>
                <p><strong>教师反馈：</strong>${
                  latest.teacher_note
                    ? escapeHtml(latest.teacher_note)
                    : "（老师未写评语，请按布置要求修改后重交）"
                }</p>
                <p class="muted small">修改入口就在下方「${escapeHtml(
                  submitTitle
                )}」：下载上次文件 → 改好 → 重新选文件上传即可。</p>
                <div class="stu-revise-actions">
                  <button type="button" class="btn tip stu-dl-own"
                    data-url="/api/student/submissions/${encodeURIComponent(latest.submission_id)}/file"
                    data-name="${escapeHtml(latest.file_name)}">下载上次提交</button>
                  <button type="button" class="btn primary" id="stuJumpSubmit">去重新提交</button>
                </div>
              </section>`
            : ""
        }

        <section class="card stu-rules">
          <h3>布置要求</h3>
          <dl class="stu-dl">
            <div><dt>截止时间</dt><dd>${escapeHtml(fmtTime(a.due_at))}${
              a.overdue ? "（已过）" : ""
            }</dd></div>
            <div><dt>允许格式</dt><dd><code>${escapeHtml(a.allow_ext)}</code></dd></div>
            <div><dt>大小上限</dt><dd>${escapeHtml(fmtBytes(a.max_file_bytes))}</dd></div>
            <div><dt>提交次数</dt><dd>${
              a.unlimited_submissions || !a.max_submissions ? "不限（可反复改）" : `最多 ${a.max_submissions} 次`
            }</dd></div>
            <div><dt>迟交</dt><dd>${a.allow_late ? "允许" : "不允许"}</dd></div>
          </dl>
          <div class="stu-desc">${escapeHtml(a.description || "（无额外说明）").replace(
            /\n/g,
            "<br/>"
          )}</div>
          <div class="stu-tpl-box">
            <p class="muted small">实验报告建议用《通用实验报告模板》。内容意见不强制；<strong>仅文件类型与命名强制</strong>。</p>
            <button type="button" class="btn primary" id="stuDlTpl">下载实验报告模板（Word）</button>
            <p class="muted small" id="stuDlTplMsg" hidden></p>
          </div>
          ${
            a.filename_rule
              ? `<div class="stu-name-rule">
                  <h4>强制命名（不满足无法上传）</h4>
                  <p>${escapeHtml(a.filename_rule.rule || "")}</p>
                  <p>示例：<code id="stuNameExample">${escapeHtml(
                    a.filename_rule.example || ""
                  )}</code>
                  <button type="button" class="btn tip" id="stuCopyName">复制示例名</button></p>
                </div>`
              : ""
          }
        </section>

        <section class="card">
          <h3>作业规范标准（系统预检）</h3>
          <p class="muted small">标准供参考：系统/AI 只给初步意见，<strong>不强制修改</strong>。你看完意见再决定交或不交；交了则意见同步给老师终审。</p>
          <ol class="stu-standards">
            ${standards
              .map(
                (s) =>
                  `<li><strong>${escapeHtml(s.title)}</strong> — ${escapeHtml(s.detail)}</li>`
              )
              .join("")}
          </ol>
        </section>

        <section class="card${needsRevise ? " stu-submit-highlight" : ""}" id="stuSubmitBox">
          <h3>${escapeHtml(submitTitle)}</h3>
          ${
            a.can_submit
              ? `<form id="stuSubmitForm" class="stu-submit">
                  <label class="stu-file-label">${
                    needsRevise ? "选择修改后的作业文件" : "选择作业文件"
                  }
                    <input type="file" name="file" id="stuFileInput" required accept="${escapeHtml(a.allow_ext || "")}" />
                  </label>
                  <p class="muted small">${submitHint}</p>
                  <p class="auth-err" id="stuSubmitErr" hidden></p>
                </form>
                <div id="stuPrecheckResult"></div>`
              : `<p class="warn">当前不可提交：${
                  a.status !== "open"
                    ? "布置已关闭"
                    : a.overdue && !a.allow_late
                    ? "已截止且不允许迟交"
                    : !a.unlimited_submissions && a.max_submissions && a.attempts_used >= a.max_submissions
                    ? "已达提交次数上限"
                    : "条件不满足"
                }</p>
                <div id="stuPrecheckResult"></div>`
          }
        </section>

        <section class="card">
          <h3>提交历史</h3>
          <p class="muted small">以下是<strong>已经交给老师</strong>的记录；里面的评审是当时快照，不是本次新选文件。</p>
          ${
            subs.length
              ? `<ul class="stu-history">
                ${subs
                  .map(
                    (s) => `
                  <li>
                    <div>
                      <strong>第 ${s.attempt} 次</strong>
                      <span class="stu-badge ${statusClass(s.status)}">${escapeHtml(
                        s.status_label
                      )}</span>
                      <span class="muted">${escapeHtml(fmtTime(s.created_at))}</span>
                    </div>
                    <div class="stu-hist-file">
                      <button type="button" class="btn tip stu-dl-own"
                        data-url="/api/student/submissions/${encodeURIComponent(s.submission_id)}/file"
                        data-name="${escapeHtml(s.file_name)}">下载 ${escapeHtml(s.file_name)}</button>
                      <span class="muted">${escapeHtml(fmtBytes(s.file_size))}</span>
                    </div>
                    ${s.precheck ? renderPrecheckHtml(s.precheck, { showActions: false, historic: true }) : s.precheck_note
                      ? `<pre class="stu-precheck-note">${escapeHtml(s.precheck_note)}</pre>`
                      : ""}
                    ${
                      s.teacher_note
                        ? `<p class="small"><strong>教师反馈：</strong>${escapeHtml(
                            s.teacher_note
                          )}</p>`
                        : ""
                    }
                  </li>`
                  )
                  .join("")}
              </ul>`
              : `<p class="muted">尚无提交记录。</p>`
          }
        </section>
      </div>`;

    $("stuBack").onclick = () => {
      state.detailId = null;
      render();
    };
    $("stuJumpSubmit")?.addEventListener("click", () => {
      const box = $("stuSubmitBox");
      box?.scrollIntoView({ behavior: "smooth", block: "start" });
      $("stuFileInput")?.focus();
    });
    $("stuDlTpl")?.addEventListener("click", async () => {
      const msg = $("stuDlTplMsg");
      const btn = $("stuDlTpl");
      if (msg) {
        msg.hidden = false;
        msg.textContent = "正在生成 Word…";
      }
      if (btn) btn.disabled = true;
      try {
        const r = await fetch(
          `/api/student/assignments/${encodeURIComponent(id)}/report-template.docx`,
          { credentials: "include" }
        );
        if (!r.ok) {
          let err = `下载失败 ${r.status}`;
          try {
            const j = await r.json();
            if (j.error) err = j.error;
          } catch (_) {}
          throw new Error(err);
        }
        const blob = await r.blob();
        const cd = r.headers.get("Content-Disposition") || "";
        let fname = "实验报告模板.docx";
        const m = /filename\*=UTF-8''([^;]+)|filename="([^"]+)"/i.exec(cd);
        if (m) fname = decodeURIComponent((m[1] || m[2] || "").trim());
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = fname;
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(url);
        if (msg) msg.textContent = `已下载：${fname}（请另存为强制命名后再交，勿直接交模板原名）`;
      } catch (e) {
        if (msg) msg.textContent = e.message || "下载失败";
      } finally {
        if (btn) btn.disabled = false;
      }
    });
    $("stuCopyName")?.addEventListener("click", async () => {
      const t = $("stuNameExample")?.textContent || "";
      if (!t) return;
      try {
        await navigator.clipboard.writeText(t);
        $("stuCopyName").textContent = "已复制";
        setTimeout(() => {
          if ($("stuCopyName")) $("stuCopyName").textContent = "复制示例名";
        }, 1200);
      } catch (_) {
        prompt("请手动复制文件名", t);
      }
    });
    $("main").querySelectorAll(".stu-dl-own").forEach((btn) => {
      btn.onclick = async () => {
        try {
          await downloadAuthed(btn.dataset.url, btn.dataset.name || "submission.bin");
        } catch (e) {
          await showStuDialog({
            title: "下载失败",
            message: e.message || "下载失败",
            tone: "warn",
          });
        }
      };
    });
    const form = $("stuSubmitForm");
    if (form) {
      const fileInput = form.querySelector('input[type="file"]');
      const runReview = async () => {
        const err = $("stuSubmitErr");
        if (err) {
          err.hidden = true;
          err.textContent = "";
        }
        if (!fileInput?.files?.length) return;
        const fd = new FormData();
        fd.append("file", fileInput.files[0]);
        const box = $("stuPrecheckResult");
        if (box) box.innerHTML = `<p class="muted">正在自动生成初步评审（可能调用 AI）…</p>`;
        fileInput.disabled = true;
        try {
          const r = await fetch(
            `/api/student/assignments/${encodeURIComponent(id)}/review`,
            { method: "POST", body: fd, credentials: "include" }
          );
          const res = await r.json();
          if (!res.ok) {
            if (err) {
              err.hidden = false;
              err.textContent = res.error || "评审失败";
            }
            if (box) box.innerHTML = "";
            return;
          }
          if (box) {
            box.innerHTML = renderPrecheckHtml(res.precheck, {
              showActions: true,
              draftId: res.draft_id,
            });
            const lastPrecheck = res.precheck || {};
            if (hasMismatchPrecheck(lastPrecheck)) {
              await showStuDialog({
                title: "系统警告 · 疑似乱交",
                bodyHtml: mismatchAlertHtml(lastPrecheck),
                confirmText: "我知道了",
                tone: "warn",
              });
            }
            $("stuConfirmSubmit").onclick = async () => {
              if (hasMismatchPrecheck(lastPrecheck)) {
                const ok = await showStuDialog({
                  title: "确认仍要提交？",
                  bodyHtml:
                    mismatchAlertHtml(lastPrecheck) +
                    `<p class="muted small" style="margin-top:10px">仍提交则老师会看到「疑似乱交」警告。</p>`,
                  confirmText: "仍要提交给老师",
                  cancelText: "先不交，我再改",
                  tone: "warn",
                });
                if (!ok) return;
              }
              $("stuConfirmSubmit").disabled = true;
              try {
                const cr = await fetch(
                  `/api/student/assignments/${encodeURIComponent(id)}/confirm`,
                  {
                    method: "POST",
                    credentials: "include",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ draft_id: res.draft_id }),
                  }
                );
                const cj = await cr.json();
                if (!cj.ok) {
                  await showStuDialog({
                    title: "提交失败",
                    message: cj.error || "提交失败",
                    tone: "warn",
                  });
                  $("stuConfirmSubmit").disabled = false;
                  return;
                }
                await renderDetail(id);
                const box2 = $("stuPrecheckResult");
                if (box2)
                  box2.innerHTML = `<div class="stu-precheck ok"><strong>已提交给老师</strong><p class="muted">初步评审已同步，等待教师终审。</p></div>`;
              } catch (ex) {
                await showStuDialog({
                  title: "提交失败",
                  message: String(ex.message || ex),
                  tone: "warn",
                });
                $("stuConfirmSubmit").disabled = false;
              }
            };
            $("stuAbortDraft").onclick = () => {
              box.innerHTML = `<p class="muted">已取消本次。改完后重新选择文件，会自动重新评审。</p>`;
              fileInput.value = "";
            };
          }
        } catch (ex) {
          if (err) {
            err.hidden = false;
            err.textContent = String(ex.message || ex);
          }
        } finally {
          fileInput.disabled = false;
        }
      };
      form.onsubmit = (e) => e.preventDefault();
      fileInput.onchange = () => runReview();
    }
  } catch (err) {
    $("main").innerHTML = `<div class="card"><p class="warn">${escapeHtml(
      err.message
    )}</p><button type="button" class="btn tip" id="stuBack2">返回</button></div>`;
    $("stuBack2").onclick = () => {
      state.detailId = null;
      render();
    };
  }
}

/* —— 使用说明（本端内容，共用 handbook.js） —— */
async function renderHandbook() {
  $("main").innerHTML = `<div class="handbook-panel"><p class="muted">正在加载使用说明…</p></div>`;
  try {
    const data = await api("/api/handbook?role=student");
    const toc = data.toc || [];
    const md = data.markdown || "";
    const HB = window.AAHandbook;
    if (!HB) throw new Error("handbook.js 未加载");

    $("main").innerHTML = `
      <div class="handbook-panel">
        <div class="handbook-head">
          <div>
            <h2>${escapeHtml(data.title || "学生端 · 使用说明")}</h2>
            <p class="muted">${escapeHtml(
              data.note || "仅学生端操作说明。左侧目录可跳转；支持引用/框选后问学习助手。"
            )}</p>
          </div>
          <div class="handbook-actions">
            <a class="btn tip" href="/api/handbook.html?role=student" target="_blank">新窗口打开</a>
            <button type="button" class="btn tip" id="hbBoxMode">引用/框选模式</button>
            <button type="button" class="btn tip" id="hbAsk">问学习助手</button>
          </div>
        </div>
        <div class="handbook-layout">
          <nav class="handbook-toc card" id="hbToc">
            <strong>目录</strong>
            <p class="muted small" style="margin:6px 0 0">点击跳转正文</p>
            <ul>${HB.renderTocHtml(toc)}</ul>
          </nav>
          <article class="handbook-body card" id="hbBody">${HB.renderMarkdown(md, {
            wrapSection: (inner, meta) => {
              const ref = {
                ref_id:
                  meta.index < 0
                    ? "handbook-preamble"
                    : `handbook-${meta.index}-${meta.anchor}`.slice(0, 80),
                ref_type: "handbook_section",
                title: meta.title,
                snippet: meta.text,
                meta: { source: "docs/handbook/使用手册.md", anchor: meta.anchor },
              };
              return `<section class="hb-sec" data-ref='${escapeHtml(
                JSON.stringify(ref)
              )}'><button type="button" class="ref-add" hidden>引用</button>${inner}</section>`;
            },
          })}</article>
        </div>
      </div>`;
    bindHandbookRefs($("hbBody"));
    HB.bindToc($("hbToc"), $("hbBody"));
    $("hbBoxMode").onclick = () => {
      toggleBoxing();
      $("hbBoxMode").textContent = state.agentBoxing ? "退出框选" : "引用/框选模式";
    };
    $("hbAsk").onclick = () => {
      openAgentPanel();
      const input = $("agentInput");
      if (input) {
        input.value = state.agentRefs.length
          ? "请根据我选中的说明章节，说明学生该怎么交作业？"
          : "学生端怎么提交实验报告？命名有什么强制要求？";
        input.focus();
      }
      renderAgentQuick();
    };
    renderAgentQuick();
  } catch (err) {
    $("main").innerHTML = `<div class="card"><p class="warn">使用说明加载失败：${escapeHtml(
      err.message
    )}</p></div>`;
  }
}

function bindHandbookRefs(root) {
  if (!root) return;
  root.querySelectorAll(".hb-sec[data-ref]").forEach((sec) => {
    const btn = sec.querySelector(".ref-add");
    if (btn) {
      btn.hidden = !state.agentBoxing;
      btn.onclick = (e) => {
        e.preventDefault();
        e.stopPropagation();
        try {
          addAgentRef(JSON.parse(sec.dataset.ref));
        } catch (_) {
          /* ignore */
        }
      };
    }
    sec.onclick = () => {
      if (!state.agentBoxing) return;
      try {
        addAgentRef(JSON.parse(sec.dataset.ref));
      } catch (_) {
        /* ignore */
      }
    };
  });
  paintRefHighlights();
}

/* —— 助手 —— */
function wireAgent() {
  $("agentFab").onclick = () => openAgentPanel();
  $("agentClose").onclick = () => closeAgentPanel();
  $("agentBoxMode").onclick = () => toggleBoxing();
  $("agentClearRefs").onclick = () => {
    state.agentRefs = [];
    renderAgentRefs();
    paintRefHighlights();
  };
  $("agentForm").onsubmit = async (e) => {
    e.preventDefault();
    const message = ($("agentInput").value || "").trim();
    if (!message) return;
    $("agentInput").value = "";
    const msgs = $("agentMsgs");
    msgs.insertAdjacentHTML(
      "beforeend",
      `<div class="agent-bubble user">${escapeHtml(message)}</div>`
    );
    msgs.insertAdjacentHTML(
      "beforeend",
      `<div class="agent-bubble bot" id="agentPending">检索中…</div>`
    );
    msgs.scrollTop = msgs.scrollHeight;
    try {
      const r = await fetch("/api/agent/chat", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message,
          context: { page: state.mode === "handbook" ? "handbook" : "student", role: "student" },
          selections: state.agentRefs,
        }),
      });
      const data = await r.json();
      const pending = $("agentPending");
      if (pending) pending.remove();
      const body = data.answer_markdown || data.error || "无回答";
      msgs.insertAdjacentHTML(
        "beforeend",
        `<div class="agent-bubble bot">${escapeHtml(body).replace(/\n/g, "<br/>")}</div>`
      );
    } catch (err) {
      const pending = $("agentPending");
      if (pending) pending.remove();
      msgs.insertAdjacentHTML(
        "beforeend",
        `<div class="agent-bubble bot warn">${escapeHtml(err.message)}</div>`
      );
    }
    msgs.scrollTop = msgs.scrollHeight;
  };
  renderAgentQuick();
}

function toggleBoxing() {
  state.agentBoxing = !state.agentBoxing;
  document.body.classList.toggle("agent-boxing", state.agentBoxing);
  $("agentBoxMode").textContent = state.agentBoxing ? "退出框选" : "引用/框选模式";
  const mq = $("agentMarquee");
  if (mq) mq.classList.toggle("is-on", state.agentBoxing);
  document.querySelectorAll(".ref-add").forEach((b) => {
    b.hidden = !state.agentBoxing;
  });
  if (state.agentBoxing) openAgentPanel();
}

function addAgentRef(ref) {
  if (!ref?.ref_id) return;
  if (state.agentRefs.some((r) => r.ref_id === ref.ref_id)) return;
  state.agentRefs.push(ref);
  renderAgentRefs();
  paintRefHighlights();
  openAgentPanel();
}

function renderAgentRefs() {
  const box = $("agentRefs");
  if (!state.agentRefs.length) {
    box.innerHTML = `<span class="muted">未选择引用 — 打开「引用/框选模式」可连续多选</span>`;
    return;
  }
  box.innerHTML = state.agentRefs
    .map(
      (r) =>
        `<span class="agent-ref-chip">${escapeHtml(r.title || r.ref_id)}
        <button type="button" data-rm="${escapeHtml(r.ref_id)}">×</button></span>`
    )
    .join("");
  box.querySelectorAll("[data-rm]").forEach((b) => {
    b.onclick = () => {
      state.agentRefs = state.agentRefs.filter((r) => r.ref_id !== b.dataset.rm);
      renderAgentRefs();
      paintRefHighlights();
    };
  });
}

function paintRefHighlights() {
  const ids = new Set(state.agentRefs.map((r) => r.ref_id));
  document.querySelectorAll("[data-ref]").forEach((el) => {
    try {
      const ref = JSON.parse(el.dataset.ref);
      el.classList.toggle("ref-on", ids.has(ref.ref_id));
    } catch (_) {
      el.classList.remove("ref-on");
    }
  });
}

function openAgentPanel() {
  $("agentPanel").classList.add("is-open");
  renderAgentRefs();
  renderAgentQuick();
}

function closeAgentPanel() {
  $("agentPanel").classList.remove("is-open");
  state.agentBoxing = false;
  document.body.classList.remove("agent-boxing");
  $("agentMarquee")?.classList.remove("is-on");
  $("agentBoxMode").textContent = "引用/框选模式";
  document.querySelectorAll(".ref-add").forEach((b) => {
    b.hidden = true;
  });
}

function renderAgentQuick() {
  const q = $("agentQuick");
  if (!q) return;
  const items =
    state.mode === "handbook"
      ? state.agentRefs.length
        ? ["根据选中章节，学生下一步怎么做？", "交作业要注意什么？"]
        : ["学生端能看什么？", "怎么提交实验报告？", "系统预检和教师批改有何不同？"]
      : ["截止后还能交吗？", "提交次数用完了怎么办？", "退回修改后如何再交？"];
  q.innerHTML = items
    .map((t) => `<button type="button" data-q="${escapeHtml(t)}">${escapeHtml(t)}</button>`)
    .join("");
  q.querySelectorAll("[data-q]").forEach((b) => {
    b.onclick = () => {
      $("agentInput").value = b.dataset.q;
      $("agentForm").requestSubmit();
    };
  });
}

boot();
