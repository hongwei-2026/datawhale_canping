/**
 * 教师端：材料与打包 / 作业与提交 / 课程反馈 / 本课金字塔 / 手册
 */
const state = {
  mode: "courses",
  user: null,
  courses: [],
  courseId: null,
  overview: null,
  agentRefs: [],
  agentBoxing: false,
  assignmentId: null,
  openLayer: "experiments",
  workSub: "list", // list | students | create | detail
  insightSub: "graph", // graph | feedback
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

/** 带登录态下载附件（避免 <a href> 丢 Cookie / 中文名异常） */
async function downloadAuthed(url, fallbackName = "download.bin") {
  const r = await fetch(url, { credentials: "include" });
  const ctype = r.headers.get("Content-Type") || "";
  if (!r.ok || ctype.includes("application/json")) {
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

function courseName(cid) {
  const c = state.courses.find((x) => x.course_id === cid);
  return c?.name || cid || "—";
}

function needCourse() {
  return ["pack", "work", "insight", "feedback", "graph"].includes(state.mode);
}

async function boot() {
  const user = await AAAuth.requireRole(["teacher"]);
  if (!user) return;
  state.user = user;
  $("userBox").innerHTML = `
    <div class="user-chip">
      <div>
        <div><strong>${escapeHtml(user.display_name)}</strong> · ${escapeHtml(user.username)}</div>
        <div>角色 teacher · 仅本人实验课</div>
      </div>
      <button type="button" class="btn tip" id="btnLogout">退出</button>
    </div>`;
  $("btnLogout").onclick = () => AAAuth.logoutAndGoLogin();

  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      let mode = btn.dataset.mode;
      // 兼容旧书签：反馈/图谱 → 本课诊断
      if (mode === "feedback" || mode === "graph") {
        state.insightSub = mode === "feedback" ? "feedback" : "graph";
        mode = "insight";
      }
      state.mode = mode;
      state.assignmentId = null;
      state.workSub = "list";
      render();
    });
  });

  $("courseSelect").onchange = () => {
    const next = $("courseSelect").value || null;
    if (next === state.courseId) return;
    state.courseId = next;
    state.assignmentId = null;
    state.workSub = "list";
    render();
  };

  wireAgent();
  await loadCourses();
  await render();
}

async function loadCourses() {
  const data = await api("/api/teacher/courses");
  state.courses = data.items || [];
  if (!state.courseId && state.courses.length) {
    state.courseId = state.courses[0].course_id;
  }
  paintCourseBar();
}

function paintCourseBar() {
  const bar = $("courseBar");
  const sel = $("courseSelect");
  if (!needCourse()) {
    bar.hidden = true;
    return;
  }
  bar.hidden = false;
  // 更新选项时暂时摘掉 onchange，避免重建 DOM 触发 change → 冲掉刚点的课程
  const prev = sel.onchange;
  sel.onchange = null;
  sel.innerHTML = state.courses
    .map(
      (c) =>
        `<option value="${escapeHtml(c.course_id)}">${escapeHtml(c.name)}</option>`
    )
    .join("");
  if (state.courseId) sel.value = state.courseId;
  sel.onchange = prev;
}

async function render() {
  paintCourseBar();
  if (state.mode === "handbook") return renderHandbook();
  if (state.mode === "courses") return renderCourses();
  if (!state.courseId) {
    $("main").innerHTML = `<div class="card stu-empty"><h2>暂无课程</h2>
      <p class="muted">演示期按账号绑定若干实验课。</p></div>`;
    return;
  }
  if (state.mode === "pack") return renderPack();
  if (state.mode === "work") return renderWork();
  if (state.mode === "insight" || state.mode === "feedback" || state.mode === "graph") {
    if (state.mode === "feedback") state.insightSub = "feedback";
    if (state.mode === "graph") state.insightSub = "graph";
    state.mode = "insight";
    return renderInsight();
  }
}

async function renderCourses() {
  $("main").innerHTML = `<div class="card"><p class="muted">加载我的课程…</p></div>`;
  try {
    await loadCourses();
  } catch (e) {
    $("main").innerHTML = `<div class="card"><p class="warn">${escapeHtml(e.message)}</p></div>`;
    return;
  }
  if (!state.courses.length) {
    $("main").innerHTML = `<div class="card stu-empty"><h2>暂无绑定课程</h2>
      <p class="muted">本期不做课程分配工作流；演示账号已预置绑定。</p></div>`;
    return;
  }
  $("main").innerHTML = `
    <div class="stu-list-head">
      <h2>我的课程（${state.courses.length}）</h2>
      <p class="muted">点击课程卡片进入「作业与提交」；右侧 ZIP 只打包静态材料 + 已采信作业。</p>
    </div>
    <div class="stu-list">
      ${state.courses
        .map(
          (c) => `
        <div class="stu-item tea-course-card" data-cid="${escapeHtml(c.course_id)}" role="button" tabindex="0">
          <div class="stu-item-top">
            <div>
              <strong>${escapeHtml(c.name)}</strong>
              <div class="stu-item-meta muted" style="margin-top:6px">
                实验 ${c.experiment_count || 0} · 布置 ${c.assignment_count || 0} ·
                材料 ${c.material_count || 0}
                ${c.semester ? ` · ${escapeHtml(c.semester)}` : ""}
              </div>
            </div>
            <div class="stu-item-badges">
              ${c.pending_count ? `<span class="stu-badge info">待批 ${c.pending_count}</span>` : ""}
              ${c.accepted_count ? `<span class="stu-badge ok">已采信 ${c.accepted_count}</span>` : ""}
              <button type="button" class="btn tip tea-dl-course-zip" data-cid="${escapeHtml(c.course_id)}" data-name="${escapeHtml(c.name)}">下载本课 ZIP</button>
            </div>
          </div>
        </div>`
        )
        .join("")}
    </div>`;
  const openCourse = (cid) => {
    if (!cid) return;
    state.courseId = cid;
    state.mode = "work";
    state.assignmentId = null;
    state.workSub = "list";
    document.querySelectorAll(".tab").forEach((b) => {
      b.classList.toggle("active", b.dataset.mode === "work");
    });
    render();
  };
  $("main").querySelectorAll(".tea-course-card").forEach((card) => {
    card.onclick = (ev) => {
      if (ev.target.closest(".tea-dl-course-zip")) return;
      openCourse(card.dataset.cid);
    };
    card.onkeydown = (ev) => {
      if (ev.key === "Enter" || ev.key === " ") {
        ev.preventDefault();
        openCourse(card.dataset.cid);
      }
    };
  });
  $("main").querySelectorAll(".tea-dl-course-zip").forEach((btn) => {
    btn.onclick = async (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      const old = btn.textContent;
      btn.disabled = true;
      btn.textContent = "打包中…";
      try {
        await downloadAuthed(
          `/api/teacher/courses/${encodeURIComponent(btn.dataset.cid)}/zip`,
          `${btn.dataset.name || "course"}_课程包.zip`
        );
      } catch (e) {
        alert(e.message || "下载失败");
      } finally {
        btn.disabled = false;
        btn.textContent = old;
      }
    };
  });
}

/* —— 材料与打包（步骤可视） —— */
async function renderPack() {
  $("main").innerHTML = `<div class="card"><p class="muted">整理本课材料清单…</p></div>`;
  try {
    const [ov, plan, handoffs] = await Promise.all([
      api(`/api/teacher/courses/${encodeURIComponent(state.courseId)}/overview`),
      api(`/api/teacher/courses/${encodeURIComponent(state.courseId)}/pack-plan`),
      api(`/api/teacher/courses/${encodeURIComponent(state.courseId)}/handoffs`),
    ]);
    state.overview = ov;
    const slots = ov.slots || [];
    const steps = plan.steps || [];
    const warnings = plan.warnings || [];

    $("main").innerHTML = `
      <div class="stu-list-head">
        <h2>材料与打包 · ${escapeHtml(courseName(state.courseId))}</h2>
        <p class="muted">把课程设计材料与已采信学生作业整理成课程包。下面每一步可展开核对，避免「点一下就出 ZIP」说不清。</p>
      </div>

      ${
        warnings.length
          ? `<div class="card static tea-warn-box"><strong>整理提示</strong><ul>${warnings
              .map((w) => `<li>${escapeHtml(w)}</li>`)
              .join("")}</ul></div>`
          : ""
      }

      <div class="card static">
        <h3>上传 / 合入其它材料</h3>
        <p class="muted small">拖拽或选择文件 / ZIP → <strong>系统抽读正文</strong>归类，勾选 AI 时再按内容复核 → 你核对并可改目录 → 确认合入。只看路径的快分类已废弃。</p>
        <form id="matForm" class="tea-form">
          <div class="tea-match-modes">
            <label class="tea-radio">
              <input type="radio" name="mode" value="auto" checked />
              系统/AI 先建议目录（推荐，可改）
            </label>
            <label class="tea-radio">
              <input type="radio" name="mode" value="manual" />
              先统一指定默认目录（仍可在核对表里改）
            </label>
            <label class="tea-check" id="useAiWrap">
              <input type="checkbox" name="use_ai" value="1" checked /> 启用 AI 辅助归类（无 Key 时仍用规则）
            </label>
          </div>
          <div class="tea-form-grid" id="manualSlotRow" style="opacity:.55">
            <label>默认目录 slot
              <select name="slot" id="matSlot" disabled>${slots
                .map(
                  (s) =>
                    `<option value="${escapeHtml(s.id)}">${escapeHtml(s.id)} · ${escapeHtml(s.label)}</option>`
                )
                .join("")}</select>
            </label>
            <label>说明 <input name="note" type="text" placeholder="可选，如：实验一指导书" /></label>
          </div>
          <div class="tea-drop" id="matDrop" tabindex="0">
            <input type="file" id="matFiles" name="files" multiple accept=".pdf,.doc,.docx,.txt,.md,.xls,.xlsx,.ppt,.pptx,.png,.jpg,.jpeg,.zip,application/zip" hidden />
            <p class="tea-drop-title">拖拽文件到此处，或点击选择</p>
            <p class="muted small">单文件 / 多文件 / ZIP。上传后进入人工核对，不会立刻写入材料库。</p>
            <ul class="tea-file-list" id="matFileList"><li class="muted">尚未选择文件</li></ul>
          </div>
          <button type="submit" class="btn primary" id="matSubmit">解析并预览分类</button>
        </form>
        <p id="matMsg" class="muted small"></p>
        <div id="matJobProg" class="tea-job-prog" hidden>
          <div class="tea-job-prog-bar"><i id="matJobPct" style="width:0%"></i></div>
          <p id="matJobStep" class="muted small"></p>
        </div>
        <div id="matResult" hidden></div>
      </div>

      <div class="tea-steps" id="packSteps">
        ${steps
          .map((s) => {
            const stCls = s.status === "empty" ? "empty" : s.status === "ready" ? "ready" : "ok";
            return `
          <details class="tea-step card static" ${s.step <= 2 ? "open" : ""}>
            <summary>
              <span class="tea-step-no">${s.step}</span>
              <span class="tea-step-title">${escapeHtml(s.title)}</span>
              <span class="stu-badge ${stCls === "empty" ? "warn" : stCls === "ready" ? "ok" : "info"}">${escapeHtml(
                s.summary || s.status
              )}</span>
            </summary>
            <p class="muted small">${escapeHtml(s.explain || "")}</p>
            ${renderPackStepBody(s)}
          </details>`;
          })
          .join("")}
      </div>

      <div class="card static" style="margin-top:14px">
        <h3>下载 / 传送课程包</h3>
        <p class="muted small">
          静态 ${plan.material_count || 0} + 布置设计对照 + 采信作业 ${plan.accepted_count || 0}
          <span class="muted">（按课程汇总，含同课其他教师采信）</span>。
          文件名含<strong>教师账号 + 课程名 + 时间</strong>。下载自用，或一键传送认证端收件箱。
        </p>
        <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center">
          <button type="button" class="btn tip" id="btnZip">下载课程包 ZIP</button>
          <button type="button" class="btn primary" id="btnTransfer">传送给认证端</button>
        </div>
        <p id="zipMsg" class="muted small"></p>
        <div id="handoffBox">${handoffListHtml(handoffs)}</div>
      </div>`;

    state._matDraft = null;
    state._matSlots = slots;

    $("matForm").onsubmit = async (e) => {
      e.preventDefault();
      const msg = $("matMsg");
      const resultBox = $("matResult");
      const input = $("matFiles");
      const files = input?.files ? [...input.files] : [];
      if (!files.length) {
        msg.textContent = "请先选择或拖入文件";
        return;
      }
      const mode =
        document.querySelector('#matForm input[name="mode"]:checked')?.value || "auto";
      const fd = new FormData();
      fd.append("mode", mode);
      fd.append("slot", $("matSlot")?.value || "03_course");
      fd.append("note", document.querySelector('#matForm input[name="note"]')?.value || "");
      const useAi = !!document.querySelector('#matForm input[name="use_ai"]')?.checked;
      fd.append("use_ai", useAi ? "1" : "0");
      files.forEach((f) => fd.append("files", f, f.name));
      const expect = useAi
        ? "启用 AI 时通常需数十秒～1～2 分钟，属正常；请看进度，勿重复点击。"
        : "仅规则+正文，通常数秒到半分钟。";
      msg.textContent = "已提交分析任务…" + expect;
      resultBox.hidden = true;
      resultBox.innerHTML = "";
      const prog = $("matJobProg");
      const pctEl = $("matJobPct");
      const stepEl = $("matJobStep");
      if (prog) prog.hidden = false;
      if (pctEl) pctEl.style.width = "4%";
      if (stepEl) stepEl.textContent = "排队中…";
      $("matSubmit").disabled = true;
      try {
        const r = await fetch(
          `/api/teacher/courses/${encodeURIComponent(state.courseId)}/materials/preview`,
          { method: "POST", credentials: "include", body: fd }
        );
        const data = await r.json();
        if (!r.ok || !data.ok) throw new Error(data.error || "预览失败");

        let result = data;
        if (data.async || data.job_id) {
          const jobId = data.job_id || data.draft_id;
          msg.textContent = data.message || expect;
          result = await pollMaterialsJob(jobId, {
            onProgress: (j) => {
              const pct = Math.max(0, Math.min(100, Number(j.pct) || 0));
              if (pctEl) pctEl.style.width = `${pct}%`;
              if (stepEl) {
                stepEl.textContent = `${pct}% · ${j.message || j.step || "分析中…"}`;
              }
              msg.textContent = j.expect || data.expect || expect;
            },
          });
        }
        if (prog) prog.hidden = true;
        state._matDraft = result;
        msg.textContent = result.message || "请核对下方分类";
        paintMaterialReview(result);
      } catch (err) {
        if (prog) prog.hidden = true;
        msg.textContent = err.message;
      } finally {
        $("matSubmit").disabled = false;
      }
    };

    wireMaterialDropzone();
    document.querySelectorAll('#matForm input[name="mode"]').forEach((r) => {
      r.onchange = () => {
        const auto = document.querySelector('#matForm input[name="mode"]:checked')?.value === "auto";
        $("manualSlotRow").style.opacity = auto ? "0.55" : "1";
        $("matSlot").disabled = auto;
      };
    });
    $("btnZip").onclick = async () => {
      const msg = $("zipMsg");
      msg.textContent = "按上面步骤打包中…";
      try {
        const r = await fetch(
          `/api/teacher/courses/${encodeURIComponent(state.courseId)}/zip`,
          { credentials: "include" }
        );
        if (!r.ok) {
          const data = await r.json().catch(() => ({}));
          throw new Error(data.error || `打包失败 ${r.status}`);
        }
        const blob = await r.blob();
        const cd = r.headers.get("Content-Disposition") || "";
        let fname = "course_pack.zip";
        const m = /filename\*=UTF-8''([^;]+)|filename="([^"]+)"/i.exec(cd);
        if (m) fname = decodeURIComponent(m[1] || m[2]);
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = fname;
        a.click();
        URL.revokeObjectURL(url);
        msg.textContent = `已下载 ${fname}（${fmtBytes(blob.size)}）。也可点「传送给认证端」。`;
      } catch (e) {
        msg.textContent = e.message;
      }
    };
    $("btnTransfer").onclick = async () => {
      const msg = $("zipMsg");
      const btn = $("btnTransfer");
      msg.textContent = "正在打包并传送认证端…";
      if (btn) btn.disabled = true;
      try {
        const data = await api(
          `/api/teacher/courses/${encodeURIComponent(state.courseId)}/transfer-to-accred`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ note: "教师端一键传送" }),
          }
        );
        if (!data.ok) throw new Error(data.error || "传送失败");
        msg.textContent = `${data.message || "已传送"} 文件：${data.filename || ""}（包号 ${data.package_id || ""}）`;
        try {
          const h = await api(
            `/api/teacher/courses/${encodeURIComponent(state.courseId)}/handoffs`
          );
          const box = $("handoffBox");
          if (box) box.innerHTML = handoffListHtml(h);
        } catch (_) {}
      } catch (e) {
        msg.textContent = e.message;
      } finally {
        if (btn) btn.disabled = false;
      }
    };
  } catch (e) {
    $("main").innerHTML = `<div class="card"><p class="warn">${escapeHtml(e.message)}</p></div>`;
  }
}

async function pollMaterialsJob(jobId, { onProgress } = {}) {
  const url = `/api/teacher/courses/${encodeURIComponent(
    state.courseId
  )}/materials/jobs/${encodeURIComponent(jobId)}`;
  const started = Date.now();
  const maxMs = 5 * 60 * 1000;
  while (Date.now() - started < maxMs) {
    await new Promise((r) => setTimeout(r, 900));
    const j = await api(url);
    if (!j.ok && j.status !== "running" && j.status !== "done") {
      throw new Error(j.error || j.message || "任务查询失败");
    }
    if (typeof onProgress === "function") onProgress(j);
    if (j.status === "error") throw new Error(j.error || j.message || "分析失败");
    if (j.status === "done") {
      const result = j.result;
      if (!result?.ok) throw new Error(result?.error || j.message || "无结果");
      return result;
    }
  }
  throw new Error("分析超时（超过 5 分钟）。可取消勾选 AI 后重试，或稍后重试。");
}

function paintMaterialReview(data) {
  const resultBox = $("matResult");
  const msg = $("matMsg");
  if (!resultBox) return;
  const slots = data.slots || state._matSlots || [];
  const items = data.items || [];
  const skipped = data.skipped || [];
  const normalizeSlot = (id) =>
    !id || id === "uncategorized" || id === "未分类" ? "__exclude__" : id;
  const slotOpts = (selected) => {
    const sel = normalizeSlot(selected);
    return slots
      .map(
        (s) =>
          `<option value="${escapeHtml(s.id)}" ${s.id === sel ? "selected" : ""}>${escapeHtml(
            s.id === "__exclude__" ? "排除" : s.id
          )} · ${escapeHtml(s.label || s.id)}</option>`
      )
      .join("");
  };
  const slotLabel = (id) => {
    if (!id || id === "uncategorized" || id === "未分类") {
      return slots.find((s) => s.id === "__exclude__")?.label || "不写入材料库";
    }
    return slots.find((s) => s.id === id)?.label || id || "—";
  };

  const groups = new Map();
  items.forEach((it) => {
    const key = normalizeSlot(it.suggested_slot || it.slot || "__exclude__");
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(it);
  });

  const legend = `
    <div class="tea-review-legend">
      <strong>目录含义（能力链）</strong>
      <ul>${slots
        .map(
          (s) =>
            `<li><code>${escapeHtml(s.id === "__exclude__" ? "排除" : s.id)}</code> ${escapeHtml(
              s.label || s.id
            )}</li>`
        )
        .join("")}</ul>
      <p class="muted small">系统按「正文 / 路径 / AI」建议目录；蓝色说明写清<strong>为何这样分</strong>。元数据默认「不写入」。点「预览」核对后再改目录或取消勾选。蓝色框旁的百分比是<strong>归类置信度</strong>，不是进度条。</p>
    </div>`;

  const groupHtml = [...groups.entries()]
    .map(([slotKey, rows]) => {
      const label = slotLabel(slotKey);
      const included = rows.filter((r) => r.include !== false).length;
      return `
      <details class="tea-review-group" open>
        <summary>
          <span class="tea-review-slot">${escapeHtml(slotKey)}</span>
          <span class="tea-review-slot-name">${escapeHtml(label)}</span>
          <span class="stu-badge">${rows.length}</span>
          <span class="muted small">建议合入 ${included}</span>
        </summary>
        <div class="tea-review-cards">
          ${rows
            .map((it) => {
              const conf =
                typeof it.confidence === "number"
                  ? Math.round(it.confidence * 100)
                  : null;
              const editedHint =
                it.slot && it.suggested_slot && it.slot !== it.suggested_slot
                  ? " tea-row-edited"
                  : "";
              const metaCls = it.is_meta || it.include === false ? " tea-card-meta" : "";
              const zipHint = it.zip_path
                ? `<div class="muted small">ZIP 内路径：${escapeHtml(it.zip_path)}</div>`
                : it.from_zip
                  ? `<div class="muted small">来自：${escapeHtml(it.from_zip)}</div>`
                  : "";
              const how = it.how || "分类建议";
              const why =
                it.why ||
                [it.method, it.matched_by, it.note].filter(Boolean).join(" · ") ||
                "暂无详细说明，请预览后人工判断。";
              return `
            <article class="tea-review-card${editedHint}${metaCls}" data-item-id="${escapeHtml(
                it.item_id
              )}">
              <header class="tea-review-card-head">
                <label class="tea-inc-wrap">
                  <input type="checkbox" class="tea-inc" ${it.include === false ? "" : "checked"} />
                  <span>合入</span>
                </label>
                <div class="tea-review-card-title">
                  <strong>${escapeHtml(it.file_name)}</strong>
                  <span class="muted small">${fmtBytes(it.file_size || 0)}</span>
                  ${
                    it.is_meta
                      ? `<span class="stu-badge warn">交接/元数据</span>`
                      : ""
                  }
                  ${zipHint}
                </div>
                <button type="button" class="btn tip tea-mat-pv" data-item="${escapeHtml(
                  it.item_id
                )}">预览</button>
              </header>
              <div class="tea-review-why">
                <div class="tea-why-tag">${escapeHtml(how)}${
                  conf != null ? ` · ${conf}%` : ""
                }</div>
                <p>${escapeHtml(why)}</p>
              </div>
              <div class="tea-review-card-ctrl">
                <label>
                  <span class="muted small">系统建议</span>
                  <code>${escapeHtml(
                    it.suggested_slot === "uncategorized" || it.is_meta
                      ? "不写入"
                      : it.suggested_slot || it.slot || "—"
                  )} · ${escapeHtml(slotLabel(it.suggested_slot || it.slot))}</code>
                </label>
                <label>
                  <span class="muted small">最终目录（可改）</span>
                  <select class="tea-slot-sel">${slotOpts(
                    it.slot || (it.is_meta ? "__exclude__" : it.suggested_slot)
                  )}</select>
                </label>
              </div>
              <div class="tea-mat-pv-box" id="mat-pv-${escapeHtml(it.item_id)}" hidden></div>
            </article>`;
            })
            .join("")}
        </div>
      </details>`;
    })
    .join("");

  resultBox.hidden = false;
  resultBox.innerHTML = `
    <div class="tea-review-panel">
      <div class="tea-review-head">
        <h4>人工核对分类（共 ${items.length} 项）</h4>
        <p class="muted small">系统只给建议。请先<strong>预览</strong> → 看「为何这样分」→ 改目录或取消勾选 → 再点「确认合入」写入材料库。</p>
      </div>
      ${legend}
      ${groupHtml || `<p class="muted">没有可核对文件</p>`}
      ${
        skipped.length
          ? `<details class="tea-review-skipped"><summary class="muted">解析时跳过 ${skipped.length} 个</summary>
             <ul class="muted">${skipped
               .map((s) => `<li>${escapeHtml(s.file || s.filename || "")} — ${escapeHtml(s.reason || "")}</li>`)
               .join("")}</ul></details>`
          : ""
      }
      <div class="tea-review-actions">
        <button type="button" class="btn primary" id="btnMatConfirm">确认合入</button>
        <button type="button" class="btn" id="btnMatCancel">取消本次预览</button>
      </div>
    </div>`;

  resultBox.querySelectorAll(".tea-slot-sel").forEach((sel) => {
    sel.onchange = () => {
      const card = sel.closest(".tea-review-card");
      const inc = card?.querySelector(".tea-inc");
      if (sel.value === "__exclude__") {
        if (inc) inc.checked = false;
        card?.classList.add("tea-card-meta");
      } else if (inc && !inc.checked) {
        inc.checked = true;
        card?.classList.remove("tea-card-meta");
      }
      const rawSug = card?.querySelector(".tea-review-card-ctrl code")?.textContent?.split("·")[0]?.trim();
      const sugNorm =
        !rawSug || rawSug === "不写入" || rawSug === "uncategorized"
          ? "__exclude__"
          : rawSug;
      if (sugNorm && sel.value !== sugNorm) card?.classList.add("tea-row-edited");
      else card?.classList.remove("tea-row-edited");
    };
  });

  resultBox.querySelectorAll(".tea-mat-pv").forEach((btn) => {
    btn.onclick = async () => {
      const itemId = btn.getAttribute("data-item");
      const box = $(`mat-pv-${itemId}`);
      const draftId = data.draft_id || state._matDraft?.draft_id;
      if (!box || !draftId || !itemId) return;
      if (!box.hidden && box.dataset.loaded === "1") {
        box.hidden = true;
        btn.textContent = "预览";
        return;
      }
      box.hidden = false;
      box.innerHTML = `<p class="muted small">加载预览…</p>`;
      btn.textContent = "收起";
      try {
        const r = await api(
          `/api/teacher/courses/${encodeURIComponent(state.courseId)}/materials/draft/${encodeURIComponent(
            draftId
          )}/items/${encodeURIComponent(itemId)}/preview`
        );
        if (!r.ok) throw new Error(r.error || "预览失败");
        box.dataset.loaded = "1";
        box.innerHTML = `
          <div class="tea-preview-panel">
            <div class="tea-preview-head">
              <strong>${escapeHtml(r.file_name || itemId)}</strong>
              ${r.truncated ? `<span class="muted small">已截断</span>` : ""}
            </div>
            ${
              r.why
                ? `<p class="tea-pv-why muted small">${escapeHtml(r.how || "")} — ${escapeHtml(r.why)}</p>`
                : ""
            }
            <pre class="tea-preview-text">${escapeHtml(r.text || "（无正文）")}</pre>
          </div>`;
      } catch (err) {
        box.innerHTML = `<p class="warn">${escapeHtml(err.message)}</p>`;
      }
    };
  });

  $("btnMatConfirm").onclick = async () => {
    const draftId = data.draft_id || state._matDraft?.draft_id;
    if (!draftId) {
      msg.textContent = "草稿已失效，请重新上传";
      return;
    }
    const payloadItems = [...resultBox.querySelectorAll(".tea-review-card")].map((row) => ({
      item_id: row.getAttribute("data-item-id"),
      include: !!row.querySelector(".tea-inc")?.checked,
      slot: row.querySelector(".tea-slot-sel")?.value || "03_course",
    }));
    msg.textContent = "正在按核对结果合入…";
    $("btnMatConfirm").disabled = true;
    try {
      const r = await fetch(
        `/api/teacher/courses/${encodeURIComponent(state.courseId)}/materials/confirm`,
        {
          method: "POST",
          credentials: "include",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ draft_id: draftId, items: payloadItems }),
        }
      );
      const out = await r.json();
      if (!r.ok || !out.ok) throw new Error(out.error || "合入失败");
      state._matDraft = null;
      msg.textContent = out.message || "已合入";
      const mats = out.materials || [];
      const sk = out.skipped || [];
      resultBox.innerHTML = `
        <div class="tea-ingest-result">
          <p><strong>已合入 ${mats.length}</strong></p>
          ${
            mats.length
              ? `<ul>${mats
                  .map((m) => {
                    const ed = m.match?.human_edited
                      ? ` <span class="tea-edited-tag">已改目录</span>`
                      : "";
                    return `<li><code>${escapeHtml(m.slot)}</code> ${escapeHtml(m.file_name)}${ed}</li>`;
                  })
                  .join("")}</ul>`
              : ""
          }
          ${
            sk.length
              ? `<p class="muted"><strong>跳过 ${sk.length}</strong></p><ul class="muted">${sk
                  .map((s) => `<li>${escapeHtml(s.file)} — ${escapeHtml(s.reason)}</li>`)
                  .join("")}</ul>`
              : ""
          }
        </div>`;
      setTimeout(() => renderPack(), 500);
    } catch (err) {
      msg.textContent = err.message;
      $("btnMatConfirm").disabled = false;
    }
  };

  $("btnMatCancel").onclick = () => {
    state._matDraft = null;
    resultBox.hidden = true;
    resultBox.innerHTML = "";
    msg.textContent = "已取消本次预览（未写入材料库）。可重新上传。";
  };
}

function wireMaterialDropzone() {
  const drop = $("matDrop");
  const input = $("matFiles");
  const list = $("matFileList");
  if (!drop || !input || !list) return;

  const paintList = () => {
    const files = input.files ? [...input.files] : [];
    if (!files.length) {
      list.innerHTML = `<li class="muted">尚未选择文件</li>`;
      return;
    }
    list.innerHTML = files
      .map(
        (f) =>
          `<li><strong>${escapeHtml(f.name)}</strong> <span class="muted">${fmtBytes(f.size)}${
            f.name.toLowerCase().endsWith(".zip") ? " · ZIP 将解压" : ""
          }</span></li>`
      )
      .join("");
  };

  drop.onclick = () => input.click();
  drop.ondragover = (e) => {
    e.preventDefault();
    drop.classList.add("is-drag");
  };
  drop.ondragleave = () => drop.classList.remove("is-drag");
  drop.ondrop = (e) => {
    e.preventDefault();
    drop.classList.remove("is-drag");
    const incoming = e.dataTransfer?.files;
    if (!incoming?.length) return;
    const dt = new DataTransfer();
    [...(input.files || []), ...incoming].forEach((f) => dt.items.add(f));
    input.files = dt.files;
    paintList();
  };
  input.onchange = () => paintList();
  paintList();
}

function handoffStatusClass(st) {
  if (st === "imported") return "ok";
  if (st === "accepted_preview") return "info";
  if (st === "dismissed") return "warn";
  return "";
}

function handoffListHtml(data) {
  const items = (data && data.items) || [];
  if (!items.length) {
    return `<p class="muted small" style="margin-top:10px">还没有传送记录。点「传送给认证端」后，这里会显示认证端收没收到、入没入库。</p>`;
  }
  const rows = items
    .slice(0, 30)
    .map((it) => {
      const when = it.updated_at || it.created_at || "";
      const counts = it.counts || {};
      const scope = it.this_course ? "本课" : it.course_name || "其它课";
      return `<li class="tea-handoff-item">
        <span class="stu-badge ${handoffStatusClass(it.status)}">${escapeHtml(it.status_label || it.status)}</span>
        <span class="badge">${escapeHtml(scope)}</span>
        <span class="tea-handoff-name">${escapeHtml(it.filename || it.package_id || "")}</span>
        <span class="muted small">材料 ${counts.materials ?? "—"} · 采信 ${counts.accepted_submissions ?? "—"}</span>
        <span class="muted small">${escapeHtml(String(when).replace("T", " ").slice(0, 19))}</span>
      </li>`;
    })
    .join("");
  return `<h4 class="tea-handoff-h">传送记录</h4>
    <p class="muted small">含本账号历史传送。认证端接收或入库后状态会变，刷新本页即可。</p>
    <ul class="tea-handoff-list">${rows}</ul>`;
}

function renderPackStepBody(s) {
  if (s.tree) {
    return `<div class="tea-tree">${s.tree
      .map(
        (t) => `
      <div class="tea-tree-slot">
        <strong>${escapeHtml(t.slot)}</strong> <span class="muted">${escapeHtml(t.label)}</span>
        <span class="stu-badge">${t.count}</span>
        ${
          t.items?.length
            ? `<ul>${t.items
                .map(
                  (it) =>
                    `<li>${escapeHtml(it.name)}${
                      it.student ? ` · ${escapeHtml(it.student)}` : ""
                    }</li>`
                )
                .join("")}</ul>`
            : `<p class="muted small">（空，允许）</p>`
        }
      </div>`
      )
      .join("")}</div>`;
  }
  if (s.meta_preview) {
    return `<pre class="tea-pre">${escapeHtml(JSON.stringify(s.meta_preview, null, 2))}</pre>`;
  }
  const items = s.items || [];
  if (!items.length) return `<p class="muted">本步暂无条目。</p>`;
  return `<ul class="tea-step-list">${items
    .map((it) => {
      if (it.file_name && it.slot) {
        return `<li><code>${escapeHtml(it.slot)}</code> ${escapeHtml(it.file_name)}
          ${it.note ? ` · ${escapeHtml(it.note)}` : ""} · ${fmtBytes(it.file_size)}</li>`;
      }
      return `<li>${escapeHtml(it.student_name || it.student || it.username || "")}
        · ${escapeHtml(it.file_name || it.name || "")}
        · ${escapeHtml(it.assignment_title || it.assignment || "")}
        ${it.precheck_note ? `<div class="muted small">${escapeHtml(String(it.precheck_note).slice(0, 160))}</div>` : ""}
      </li>`;
    })
    .join("")}</ul>`;
}

/* —— 作业与提交（合并） —— */
async function renderWork() {
  if (state.assignmentId) return renderWorkDetail(state.assignmentId);
  $("main").innerHTML = `<div class="card"><p class="muted">加载布置与提交…</p></div>`;
  try {
    const [ov, asg, subs, roster] = await Promise.all([
      api(`/api/teacher/courses/${encodeURIComponent(state.courseId)}/overview`),
      api(`/api/teacher/courses/${encodeURIComponent(state.courseId)}/assignments`),
      api(`/api/teacher/courses/${encodeURIComponent(state.courseId)}/submissions`),
      api(`/api/teacher/courses/${encodeURIComponent(state.courseId)}/students`),
    ]);
    const experiments = ov.experiments || [];
    const items = asg.items || [];
    const allSubs = subs.items || [];
    const pending = allSubs.filter((s) => s.status === "submitted");
    const students = roster.items || [];
    const stuSum = roster.summary || {};

    $("main").innerHTML = `
      <div class="stu-list-head">
        <h2>作业与提交 · ${escapeHtml(courseName(state.courseId))}</h2>
        <p class="muted">布置实验任务，批改学生提交；「采信通过」的作业才会进入课程包 ZIP。本课学生名单只用于看谁交了、谁没交。</p>
      </div>

      <div class="subtabs" id="workTabs">
        <button type="button" class="subtab ${state.workSub !== "create" && state.workSub !== "students" ? "active" : ""}" data-ws="list">布置与待批</button>
        <button type="button" class="subtab ${state.workSub === "students" ? "active" : ""}" data-ws="students">本课学生${stuSum.enrolled ? ` ${stuSum.enrolled}` : ""}</button>
        <button type="button" class="subtab ${state.workSub === "create" ? "active" : ""}" data-ws="create">新建布置</button>
      </div>

      <div id="workBody"></div>`;

    const paint = () => {
      const body = $("workBody");
      if (state.workSub === "create") {
        body.innerHTML = `
          <div class="card static">
            <form id="asgForm" class="tea-form tea-form-grid">
              <label>标题 <input name="title" required placeholder="如：实验一 · 实验报告" /></label>
              <label>截止 <input name="due_at" type="datetime-local" /></label>
              <label>允许格式 <input name="allow_ext" value=".pdf,.docx" /></label>
              <label>次数上限（0=不限） <input name="max_submissions" type="number" value="0" min="0" /></label>
              <label class="tea-span">关联实验（可选）
                <select name="experiment_id" id="asgExp">
                  <option value="">（不关联）</option>
                  ${experiments
                    .map(
                      (e) =>
                        `<option value="${escapeHtml(e.experiment_id)}">${escapeHtml(e.name)}</option>`
                    )
                    .join("")}
                </select>
                <span class="muted small">把本次作业挂到本课某个「实验项目」上，方便图谱/认证证据对齐。没有对应实验可选「不关联」。</span>
              </label>
              <label class="tea-check"><input name="allow_late" type="checkbox" /> 允许迟交</label>
              <label class="tea-span">布置说明
                <textarea name="description" id="asgDesc" rows="5" placeholder="先写要点：要交什么、评分看什么、注意事项…"></textarea>
                <div class="tea-polish-row">
                  <button type="button" class="btn tip" id="asgPolish">AI 润色说明</button>
                  <span class="muted small" id="asgPolishMsg">写完草稿后点润色；可再改，再发布。</span>
                </div>
              </label>
              <button type="submit" class="btn primary">发布（开放）</button>
            </form>
            <p id="asgMsg" class="muted small"></p>
          </div>`;
        $("asgPolish").onclick = async () => {
          const msg = $("asgPolishMsg");
          const ta = $("asgDesc");
          const title = String($("asgForm").title?.value || document.querySelector('#asgForm [name="title"]')?.value || "");
          const expSel = $("asgExp");
          const experiment_name = expSel?.selectedOptions?.[0]?.textContent?.trim() || "";
          const experiment_id = expSel?.value || "";
          msg.textContent = "润色中…";
          $("asgPolish").disabled = true;
          try {
            const r = await api(
              `/api/teacher/courses/${encodeURIComponent(state.courseId)}/assignments/polish`,
              {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                  draft: ta.value,
                  title,
                  experiment_id: experiment_id || undefined,
                  experiment_name: experiment_id ? experiment_name : "",
                }),
              }
            );
            if (r.polished) ta.value = r.polished;
            const tips = (r.tips || []).filter(Boolean);
            msg.textContent =
              (r.message || "已润色") + (tips.length ? ` · ${tips[0]}` : "");
          } catch (err) {
            msg.textContent = err.message || "润色失败";
          } finally {
            $("asgPolish").disabled = false;
          }
        };
        $("asgForm").onsubmit = async (e) => {
          e.preventDefault();
          const fd = new FormData(e.target);
          const dueRaw = fd.get("due_at");
          let due_at = null;
          if (dueRaw) {
            const d = new Date(String(dueRaw));
            if (!Number.isNaN(d.getTime())) due_at = d.toISOString().replace(/\.\d{3}Z$/, "Z");
          }
          const body = {
            title: String(fd.get("title") || "").trim(),
            description: String(fd.get("description") || ""),
            allow_ext: String(fd.get("allow_ext") || ".pdf,.docx"),
            max_submissions: Number(fd.get("max_submissions") || 0),
            experiment_id: String(fd.get("experiment_id") || "") || null,
            allow_late: !!fd.get("allow_late"),
            due_at,
            status: "open",
          };
          const msg = $("asgMsg");
          msg.textContent = "发布中…";
          try {
            await api(`/api/teacher/courses/${encodeURIComponent(state.courseId)}/assignments`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(body),
            });
            msg.textContent = "已发布";
            state.workSub = "list";
            renderWork();
          } catch (err) {
            msg.textContent = err.message;
          }
        };
        return;
      }

      if (state.workSub === "students") {
        const kindClass = (k) =>
          ({ missing: "warn", partial: "warn", pending: "info", done: "ok", ok: "", idle: "" }[k] || "");
        body.innerHTML = `
          <div class="card static">
            <h3>本课学生</h3>
            <p class="muted small">${escapeHtml(roster.hint || "")}</p>
            <p class="muted small">
              共 ${stuSum.enrolled || 0} 人
              ${stuSum.open_assignments ? ` · 开放作业 ${stuSum.open_assignments} 份` : ""}
              ${stuSum.never_submitted ? ` · 未交 ${stuSum.never_submitted}` : ""}
              ${stuSum.pending ? ` · 待批 ${stuSum.pending}` : ""}
            </p>
            ${
              students.length
                ? `<div class="tea-stu-roster" role="list">
                    <div class="tea-stu-row tea-stu-head">
                      <span>姓名</span><span>学号</span><span>最近一次</span><span>进度</span>
                    </div>
                    ${students
                      .map(
                        (s) => `
                    <div class="tea-stu-row" role="listitem">
                      <span>${escapeHtml(s.display_name || s.username || "—")}</span>
                      <span class="muted">${escapeHtml(s.student_no || "—")}</span>
                      <span class="muted small">${
                        s.latest_at
                          ? `${escapeHtml(s.latest_assignment_title || "作业")} · ${fmtTime(s.latest_at)}`
                          : "尚无提交"
                      }</span>
                      <span class="stu-badge ${kindClass(s.progress_kind)}">${escapeHtml(s.progress || "—")}</span>
                    </div>`
                      )
                      .join("")}
                  </div>`
                : `<p class="muted">暂无本课学生。</p>`
            }
          </div>`;
        return;
      }

      body.innerHTML = `
        <div class="card static">
          <h3>布置列表</h3>
          ${
            items.length
              ? `<div class="stu-list">${items
                  .map(
                    (a) => `
              <div class="stu-item static" style="cursor:default">
                <div class="stu-item-top">
                  <div>
                    <strong>${escapeHtml(a.title)}</strong>
                    <div class="muted small">
                      ${escapeHtml(a.status_label || a.status)} · 截止 ${fmtTime(a.due_at)} ·
                      提交 ${a.submission_count || 0}
                      ${a.pending_count ? ` · 待批 ${a.pending_count}` : ""}
                      ${a.accepted_count ? ` · 采信 ${a.accepted_count}` : ""}
                    </div>
                  </div>
                  <div class="stu-item-badges">
                    <button type="button" class="btn tip" data-open="${escapeHtml(a.assignment_id)}">看提交</button>
                    ${
                      a.status === "open"
                        ? `<button type="button" class="btn tip" data-close="${escapeHtml(a.assignment_id)}">关闭</button>`
                        : `<button type="button" class="btn tip" data-reopen="${escapeHtml(a.assignment_id)}">重新开放</button>`
                    }
                  </div>
                </div>
              </div>`
                  )
                  .join("")}</div>`
              : `<p class="muted">暂无布置，可点「新建布置」。</p>`
          }
        </div>
        <div class="card static" style="margin-top:14px">
          <h3>待批提交（本课）</h3>
          ${
            pending.length
              ? `<div class="stu-list">${pending.map((s) => submissionCard(s)).join("")}</div>`
              : `<p class="muted">暂无待批。学生在布置下上传后会出现在这里。</p>`
          }
          ${
            allSubs.length && !pending.length
              ? `<p class="muted small" style="margin-top:8px">本课共 ${allSubs.length} 份历史提交；点布置的「看提交」可查看全部。</p>`
              : ""
          }
        </div>`;

      body.querySelectorAll("[data-open]").forEach((btn) => {
        btn.onclick = () => {
          state.assignmentId = btn.dataset.open;
          renderWork();
        };
      });
      const patchStatus = async (aid, status) => {
        await api(`/api/teacher/assignments/${encodeURIComponent(aid)}/update`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status }),
        });
        renderWork();
      };
      body.querySelectorAll("[data-close]").forEach((btn) => {
        btn.onclick = () => patchStatus(btn.dataset.close, "closed");
      });
      body.querySelectorAll("[data-reopen]").forEach((btn) => {
        btn.onclick = () => patchStatus(btn.dataset.reopen, "open");
      });
      wireReviewButtons(() => renderWork());
    };

    $("workTabs").querySelectorAll("[data-ws]").forEach((btn) => {
      btn.onclick = () => {
        state.workSub = btn.dataset.ws;
        $("workTabs").querySelectorAll(".subtab").forEach((b) => {
          b.classList.toggle("active", b.dataset.ws === state.workSub);
        });
        paint();
      };
    });
    paint();
  } catch (e) {
    $("main").innerHTML = `<div class="card"><p class="warn">${escapeHtml(e.message)}</p></div>`;
  }
}

async function renderWorkDetail(aid) {
  $("main").innerHTML = `<div class="card"><p class="muted">加载布置提交…</p></div>`;
  try {
    const data = await api(`/api/teacher/assignments/${encodeURIComponent(aid)}/submissions`);
    const items = data.items || [];
    const a = data.assignment || {};
    // 保证顶栏课程与当前布置一致
    if (a.course_id && a.course_id !== state.courseId) {
      state.courseId = a.course_id;
      paintCourseBar();
    }
    const pending = items.filter((s) => s.status === "submitted").length;
    const reviewed = items.length - pending;
    $("main").innerHTML = `
      <div class="stu-list-head">
        <button type="button" class="btn tip" id="backWork">← 返回作业与提交</button>
        <h2>${escapeHtml(a.title || "布置")}</h2>
        <p class="muted">${escapeHtml(a.course_name || "")} · 共 ${items.length} 份
          （待批 ${pending} · 已批改 ${reviewed}）</p>
      </div>
      ${
        items.length
          ? `<div class="stu-list">${items.map((s) => submissionCard(s, true)).join("")}</div>`
          : `<div class="card"><p class="muted">该布置尚无提交。</p></div>`
      }`;
    $("backWork").onclick = () => {
      state.assignmentId = null;
      renderWork();
    };
    wireReviewButtons(() => renderWorkDetail(aid));
  } catch (e) {
    $("main").innerHTML = `<div class="card"><p class="warn">${escapeHtml(e.message)}</p></div>`;
  }
}

function submissionCard(s, hideAsg) {
  const pc = s.precheck || null;
  const level = (pc && pc.level) || "";
  const levelCn = { ok: "较规范", caution: "可改进", concern: "问题较多" }[level] || level;
  const issues = (pc && pc.issues) || [];
  const warnings = (pc && pc.warnings) || [];
  const aiUsed = pc && pc.ai_used;
  const st = s.status || "submitted";
  const reviewed = ["accepted", "returned", "rejected"].includes(st);
  const statusLabel = s.status_label || st;
  return `
    <div class="stu-item static ${reviewed ? "tea-sub-reviewed" : "tea-sub-pending"}" style="cursor:default" data-sid="${escapeHtml(s.submission_id)}">
      <div class="stu-item-top">
        <div>
          <strong>${escapeHtml(s.student_name || s.student_username)}</strong>
          <span class="muted"> · ${escapeHtml(s.student_username)}</span>
          <div class="stu-item-badges" style="margin-top:6px">
            <span class="stu-badge ${statusCls(st)}">${escapeHtml(statusLabel)}</span>
            ${s.is_late ? `<span class="stu-badge warn">迟交</span>` : ""}
            ${
              (pc && (pc.mismatch || (pc.warnings || []).some((w) => ["cross_course", "content_mismatch", "cover_course_wrong"].includes(w && w.code))))
                ? `<span class="stu-badge warn">疑似乱交</span>`
                : ""
            }
            ${reviewed ? `<span class="stu-badge ok">已批改</span>` : `<span class="stu-badge info">待你处理</span>`}
            ${!hideAsg && s.assignment_title ? `<span class="stu-badge">${escapeHtml(s.assignment_title)}</span>` : ""}
            ${level ? `<span class="stu-badge ${level === "ok" ? "ok" : "warn"}">系统/AI：${escapeHtml(levelCn)}</span>` : ""}
            ${aiUsed ? `<span class="stu-badge info">含 AI 意见</span>` : level ? `<span class="stu-badge">规则预检</span>` : ""}
          </div>
          <div class="stu-hist-file muted">
            ${escapeHtml(s.file_name)} · ${fmtBytes(s.file_size)} · 第 ${s.attempt} 次 · 提交于 ${fmtTime(s.created_at)}
          </div>
          ${
            reviewed
              ? `<p class="tea-review-result"><strong>批改结果：${escapeHtml(statusLabel)}</strong>
                 ${s.reviewed_at ? ` · ${escapeHtml(fmtTime(s.reviewed_at))}` : ""}
                 ${s.teacher_note ? `<br/>评语：${escapeHtml(s.teacher_note)}` : " · 无评语"}</p>`
              : s.teacher_note
                ? `<div class="muted small">评语：${escapeHtml(s.teacher_note)}</div>`
                : ""
          }
          ${
            pc
              ? `<details class="stu-precheck ${escapeHtml(level)}" ${reviewed ? "" : "open"}>
                  <summary><strong>系统 / AI 预检（建议，不强制）</strong> — ${escapeHtml(pc.summary || s.precheck_note || "")}</summary>
                  ${
                    pc.sections_found != null
                      ? `<p class="muted small">模板章节命中 ${pc.sections_found}/${pc.sections_total || "—"} · 正文约 ${pc.chars || 0} 字</p>`
                      : ""
                  }
                  ${
                    issues.length
                      ? `<ul class="stu-precheck-list fail">${issues
                          .map(
                            (it) =>
                              `<li><strong>${escapeHtml(it.where || "")}</strong>：${escapeHtml(it.problem || "")}<br/><span class="muted">建议：${escapeHtml(it.fix || "")}</span></li>`
                          )
                          .join("")}</ul>`
                      : ""
                  }
                  ${
                    warnings.length
                      ? `<ul class="stu-precheck-list warn">${warnings
                          .map(
                            (it) =>
                              `<li><strong>${escapeHtml(it.where || "")}</strong>：${escapeHtml(it.problem || "")}<br/><span class="muted">建议：${escapeHtml(it.fix || "")}</span></li>`
                          )
                          .join("")}</ul>`
                      : ""
                  }
                  ${pc.teacher_hint ? `<p class="small"><strong>给老师：</strong>${escapeHtml(pc.teacher_hint)}</p>` : ""}
                </details>`
              : s.precheck_note
                ? `<div class="stu-precheck"><strong>系统预检</strong><pre class="stu-precheck-note">${escapeHtml(s.precheck_note)}</pre></div>`
                : `<p class="muted small">暂无系统预检记录。</p>`
          }
        </div>
      </div>
      <div class="tea-review-row">
        <button type="button" class="btn tip tea-dl-sub"
          data-url="/api/teacher/submissions/${encodeURIComponent(s.submission_id)}/file"
          data-name="${escapeHtml(s.file_name || "submission.bin")}">下载作业</button>
        <button type="button" class="btn tip tea-pv-sub"
          data-id="${escapeHtml(s.submission_id)}"
          data-name="${escapeHtml(s.file_name || "")}">在线预览</button>
        <input type="text" class="tea-note" placeholder="评语（可选）" data-note="${escapeHtml(s.submission_id)}" value="${escapeHtml(s.teacher_note || "")}" />
        ${
          reviewed
            ? `<span class="muted small">可改判：</span>
               <button type="button" class="btn tip" data-rv="accepted" data-id="${escapeHtml(s.submission_id)}">改为采信</button>
               <button type="button" class="btn tip" data-rv="returned" data-id="${escapeHtml(s.submission_id)}">改为退回</button>
               <button type="button" class="btn tip" data-rv="rejected" data-id="${escapeHtml(s.submission_id)}">改为不采信</button>`
            : `<button type="button" class="btn primary" data-rv="accepted" data-id="${escapeHtml(s.submission_id)}">采信通过</button>
               <button type="button" class="btn tip" data-rv="returned" data-id="${escapeHtml(s.submission_id)}">退回</button>
               <button type="button" class="btn tip" data-rv="rejected" data-id="${escapeHtml(s.submission_id)}">不采信</button>`
        }
      </div>
      <div class="tea-preview-box" id="pv-${escapeHtml(s.submission_id)}" hidden></div>
    </div>`;
}

function statusCls(st) {
  if (st === "accepted") return "ok";
  if (st === "returned" || st === "rejected" || st === "precheck_fail") return "warn";
  if (st === "submitted") return "info";
  return "";
}

function wireReviewButtons(onDone) {
  $("main").querySelectorAll(".tea-dl-sub").forEach((btn) => {
    btn.onclick = async () => {
      const old = btn.textContent;
      btn.disabled = true;
      btn.textContent = "下载中…";
      try {
        await downloadAuthed(btn.dataset.url, btn.dataset.name || "submission.bin");
      } catch (e) {
        alert(e.message || "下载失败");
      } finally {
        btn.disabled = false;
        btn.textContent = old;
      }
    };
  });
  $("main").querySelectorAll(".tea-pv-sub").forEach((btn) => {
    btn.onclick = async () => {
      const sid = btn.dataset.id;
      const box = document.getElementById(`pv-${sid}`);
      if (!box) return;
      box.hidden = false;
      box.innerHTML = `<p class="muted">加载预览…</p>`;
      try {
        const data = await api(`/api/teacher/submissions/${encodeURIComponent(sid)}/preview`);
        box.innerHTML = `
          <div class="tea-preview-panel">
            <div class="tea-preview-head">
              <strong>在线预览 · ${escapeHtml(data.file_name || btn.dataset.name || "")}</strong>
              <button type="button" class="btn tip" data-close-pv="${escapeHtml(sid)}">收起</button>
            </div>
            <pre class="tea-preview-text">${escapeHtml(data.text || "")}</pre>
            ${data.truncated ? `<p class="muted small">正文较长，已截断。完整内容请下载。</p>` : ""}
          </div>`;
        box.querySelector("[data-close-pv]")?.addEventListener("click", () => {
          box.hidden = true;
          box.innerHTML = "";
        });
      } catch (e) {
        box.innerHTML = `<p class="warn">${escapeHtml(e.message || "无法预览")}</p>
          <p class="muted small">请改用「下载作业」用 Word / 本地软件打开。</p>`;
      }
    };
  });
  $("main").querySelectorAll("[data-rv]").forEach((btn) => {
    btn.onclick = async () => {
      const sid = btn.dataset.id;
      const noteEl = $("main").querySelector(`[data-note="${CSS.escape(sid)}"]`);
      const teacher_note = noteEl ? noteEl.value : "";
      try {
        await api(`/api/teacher/submissions/${encodeURIComponent(sid)}/review`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status: btn.dataset.rv, teacher_note }),
        });
        onDone?.();
      } catch (e) {
        alert(e.message);
      }
    };
  });
}

/* —— 本课诊断：图谱 + 反馈合页 —— */
async function renderInsight() {
  $("main").innerHTML = `
    <div class="stu-list-head">
      <h2>本课诊断 · ${escapeHtml(courseName(state.courseId))}</h2>
      <p class="muted">最新达成分、与上次入库对比、本批导入影响，与认证端共用同一库与分析快照。</p>
    </div>
    <div class="subtabs" id="insightTabs">
      <button type="button" class="subtab ${state.insightSub === "graph" || (!state.insightSub) ? "active" : ""}" data-is="graph">本课图谱</button>
      <button type="button" class="subtab ${state.insightSub === "feedback" ? "active" : ""}" data-is="feedback">最新达成</button>
      <button type="button" class="subtab ${state.insightSub === "sync" ? "active" : ""}" data-is="sync">导入对比</button>
    </div>
    <div id="insightBody"><div class="card"><p class="muted">加载中…</p></div></div>`;

  $("insightTabs").querySelectorAll("[data-is]").forEach((btn) => {
    btn.onclick = () => {
      state.insightSub = btn.dataset.is;
      $("insightTabs").querySelectorAll(".subtab").forEach((b) => {
        b.classList.toggle("active", b.dataset.is === state.insightSub);
      });
      paintInsightBody();
    };
  });
  await paintInsightBody();
}

async function paintInsightBody() {
  const body = $("insightBody");
  if (!body) return;
  if (state.insightSub === "feedback") return paintFeedbackPanel(body);
  if (state.insightSub === "sync") return paintAnalyzeSyncPanel(body);
  return paintGraphPanel(body);
}

async function paintFeedbackPanel(body) {
  body.innerHTML = `<div class="card"><p class="muted">加载本课反馈…</p></div>`;
  try {
    const data = await api(
      `/api/teacher/courses/${encodeURIComponent(state.courseId)}/feedback`
    );
    const st = data.stats || {};
    const weak = data.weak_clauses || [];
    const bars = data.score_bars || [];
    const plan = data.action_plan || [];
    const mgmt = data.management_plan || {};

    body.innerHTML = `
      <p class="muted" style="margin:0 0 12px">${escapeHtml(data.note || "")}</p>
      <div class="card static">
        <h3>最新达成结论</h3>
        <p class="muted small">基于库内当前材料现算（认证端入库后刷新本页即同步）。</p>
        <p>${escapeHtml(data.conclusion || "—")}</p>
        <dl class="stu-dl" style="margin-top:12px">
          <div><dt>加权达成指数</dt><dd>${st.attainment_index ?? "—"}</dd></div>
          <div><dt>条款均分</dt><dd>${st.avg_score ?? "—"}</dd></div>
          <div><dt>支撑覆盖率</dt><dd>${st.support_coverage ?? "—"}%</dd></div>
          <div><dt>风险权重和</dt><dd>${st.risk_weight ?? "—"}</dd></div>
        </dl>
      </div>

      <div class="card static" style="margin-top:12px">
        <h3>条款得分（可视化）</h3>
        <p class="muted small">条越长分越高；红/琥珀表示薄弱，需按下方「要补什么文件」行动。</p>
        <div class="tea-bars">
          ${
            bars.length
              ? bars
                  .map((b) => {
                    const sc = Number(b.score);
                    const pct = Number.isFinite(sc) && sc >= 0 ? Math.min(100, sc) : 0;
                    const tone =
                      b.status === "支撑充分"
                        ? "good"
                        : b.status === "弱支撑"
                          ? "warn"
                          : "bad";
                    return `<div class="tea-bar-row">
                      <div class="tea-bar-label"><strong>${escapeHtml(b.clause_id)}</strong> ${escapeHtml(
                        (b.title || "").slice(0, 18)
                      )}
                      <span class="stu-badge ${tone === "good" ? "ok" : "warn"}">${escapeHtml(b.status || "")}</span></div>
                      <div class="tea-bar-track"><div class="tea-bar-fill tone-${tone}" style="width:${pct}%"></div></div>
                      <div class="tea-bar-score">${Number.isFinite(sc) ? sc : "—"}</div>
                    </div>`;
                  })
                  .join("")
              : `<p class="muted">暂无可视化数据。</p>`
          }
        </div>
      </div>

      <div class="card static" style="margin-top:12px">
        <h3>薄弱条款 · 要补什么（说人话）</h3>
        ${
          weak.length
            ? weak
                .map(
                  (w) => `
            <article class="tea-weak-card">
              <header>
                <strong>${escapeHtml(w.clause_id)}</strong> ${escapeHtml(w.title || "")}
                <span class="stu-badge warn">${escapeHtml(w.status || "")}</span>
                ${w.score != null ? `<span class="muted">得分 ${escapeHtml(w.score)}</span>` : ""}
              </header>
              <p><strong>这条在查什么：</strong>${escapeHtml(w.plain || "")}</p>
              <p><strong>请准备这些文件：</strong></p>
              <ul>${(w.need_files || []).map((f) => `<li>${escapeHtml(f)}</li>`).join("")}</ul>
              <p><strong>放到 ZIP 哪个目录：</strong> <code>${escapeHtml(w.zip_slot || "")}</code></p>
              <p><strong>你现在怎么做：</strong>${escapeHtml(w.how || "")}</p>
            </article>`
                )
                .join("")
            : `<p class="muted">暂无明显薄弱项，或库内证据尚少。</p>`
        }
      </div>

      <div class="card static" style="margin-top:12px">
        <h3>教学改进清单（按优先级）</h3>
        <p class="muted small">${escapeHtml(mgmt.headline || "对照薄弱条款补材料并采信作业。")}</p>
        ${
          plan.length
            ? `<ol class="tea-action-plan">${plan
                .map(
                  (a) => `<li>
                  <strong>${escapeHtml(a.clause_id)}</strong> ${escapeHtml(a.title || "")}
                  <span class="stu-badge">${escapeHtml(a.priority || "")}</span>
                  <div class="muted small">${escapeHtml(a.what_it_means || "")}</div>
                  <div>上传：${(a.upload_these || []).map((x) => escapeHtml(x)).join("；")}</div>
                  <div>目录：<code>${escapeHtml(a.put_where || "")}</code></div>
                  <div class="muted">${escapeHtml(a.next_step || "")}</div>
                </li>`
                )
                .join("")}</ol>`
            : `<p class="muted">暂无优先改进项。</p>`
        }
        ${mgmt.close_loop ? `<p class="muted small" style="margin-top:10px">${escapeHtml(mgmt.close_loop)}</p>` : ""}
      </div>`;
  } catch (e) {
    body.innerHTML = `<div class="card"><p class="warn">${escapeHtml(e.message)}</p></div>`;
  }
}

function teaScoreTone(sc) {
  const n = Number(sc);
  if (!Number.isFinite(n)) return "#8a9a92";
  if (n >= 75) return "#2f6f4e";
  if (n >= 55) return "#9a6b16";
  return "#9b2c2c";
}

function renderTeacherImpactDiff(diff) {
  if (!diff) return `<p class="muted">无对比数据。</p>`;
  const att = diff.attainment || {};
  const delta = att.delta ?? 0;
  const deltaCls = delta > 0.05 ? "up" : delta < -0.05 ? "down" : "flat";
  const deltaTxt = delta > 0 ? `+${delta}` : `${delta}`;
  const batch = (diff.files && diff.files.batch_accepted) || [];
  const dualBars = (diff.clause_deltas || [])
    .map((r) => {
      const b = Math.max(0, Math.min(100, r.before ?? 0));
      const a = Math.max(0, Math.min(100, r.after ?? 0));
      const d = r.delta ?? 0;
      const dCls = r.direction === "up" ? "up" : r.direction === "down" ? "down" : "flat";
      let dTxt = d > 0 ? `+${d}` : `${d}`;
      if (r.entry === "new") {
        dTxt = r.direction === "down" ? `新纳入·拉低 ${d}` : r.direction === "up" ? `新纳入·抬升 +${Math.abs(d)}` : "新纳入·持平";
      } else if (r.entry === "drop") {
        dTxt = r.direction === "down" ? `退出·拉低 ${d}` : r.direction === "up" ? `退出·抬升 +${Math.abs(d)}` : "退出·持平";
      }
      return `<div class="dual-bar-row ${dCls}">
        <div class="dual-label"><strong>${escapeHtml(r.clause_id)}</strong> ${escapeHtml(r.title || "")}
          <span class="muted">${escapeHtml(r.before_level || "—")}→${escapeHtml(r.after_level || "—")}${
        r.entry === "new" ? " ·新纳入" : r.entry === "drop" ? " ·退出评分" : ""
      }</span>
        </div>
        <div class="dual-tracks">
          <div class="dual-track" title="导入前"><i style="width:${r.before == null ? 0 : b}%;background:#a8b5ae"></i><em>前 ${r.before ?? "未纳入"}</em></div>
          <div class="dual-track" title="导入后"><i style="width:${r.after == null ? 0 : a}%;background:${teaScoreTone(r.after)}"></i><em>后 ${r.after ?? "未纳入"}</em></div>
        </div>
        <div class="dual-delta ${dCls}">${dTxt}</div>
        <p class="muted dual-why">${escapeHtml(r.why || "")}${
        (r.related_files || []).length
          ? " · 相关：" + escapeHtml((r.related_files || []).join("、"))
          : ""
      }</p>
      </div>`;
    })
    .join("");

  const fileCards = (diff.file_impacts || [])
    .map((f) => {
      let ocls = f.overall || "none";
      const nd = Number(f.net_delta);
      if (Number.isFinite(nd)) {
        if (nd < -0.05 && ocls === "up") ocls = "down";
        else if (nd > 0.05 && ocls === "down") ocls = "up";
        else if (Math.abs(nd) <= 0.05 && (ocls === "up" || ocls === "down") && (f.hit_clauses || []).length)
          ocls = "mapped";
      }
      const badge =
        ocls === "up" ? "抬分" : ocls === "down" ? "拉分" : ocls === "mapped" ? "关联未变分" : "未命中";
      const deltaNum = Number.isFinite(nd) ? nd : 0;
      const deltaTxt = deltaNum > 0 ? `+${deltaNum}` : `${deltaNum}`;
      const dCls = deltaNum > 0.05 ? "up" : deltaNum < -0.05 ? "down" : "flat";
      const hits = (f.hit_clauses || []).join("、") || "未命中焦点条款";
      return `<div class="file-impact-card ${ocls}">
        <div class="fic-top"><strong>${escapeHtml(f.file)}</strong><span class="badge">${escapeHtml(badge)}</span></div>
        <div class="muted">命中 ${escapeHtml(hits)}</div>
        <div class="fic-delta dual-delta ${dCls}">净影响 Δ ${deltaTxt}</div>
        <p>${escapeHtml(f.explain || "")}</p>
      </div>`;
    })
    .join("");

  const matrix = diff.impact_matrix || {};
  const cols = matrix.cols || [];
  const rows = matrix.rows || [];
  const cells = matrix.cells || {};
  let matrixHtml = "";
  if (rows.length && cols.length) {
    matrixHtml = `<div class="table-wrap impact-matrix-wrap tea-sync-scroll"><table class="data impact-matrix">
      <thead><tr><th>本批文件 \\ 条款</th>${cols.map((c) => `<th>${escapeHtml(c)}</th>`).join("")}</tr></thead>
      <tbody>${rows
        .map(
          (fn) => `<tr><th class="rowhead">${escapeHtml(fn)}</th>${cols
            .map((c) => {
              const v = cells[`${fn}||${c}`];
              if (!v) return `<td class="miss">·</td>`;
              const label = v === "up" ? "↑抬分" : v === "down" ? "↓拉分" : "●关联";
              return `<td class="hit-${v}">${label}</td>`;
            })
            .join("")}</tr>`
        )
        .join("")}</tbody></table></div>`;
  }

  return `
    <div class="hint-box">
      <strong>最近一次入库对比</strong>
      <p style="margin:6px 0 0">${escapeHtml(diff.summary || "")}</p>
      <p class="muted small" style="margin:6px 0 0">达成指数：${att.before ?? "—"} → <strong>${att.after ?? "—"}</strong>
        （Δ <span class="dual-delta ${deltaCls}">${deltaTxt}</span>）
        · 本批入库文件 ${batch.length} 个</p>
    </div>
    <div class="card static" style="margin-top:12px">
      <h3>条款导入前后（只看本批影响相关）</h3>
      <div class="tea-sync-scroll">${dualBars || `<p class="muted">无条款对比。</p>`}</div>
    </div>
    <div class="card static" style="margin-top:12px">
      <h3>本批文件影响（仅最新导入）</h3>
      <div class="file-impact-grid tea-sync-scroll">${fileCards || `<p class="muted">无本批文件影响明细。</p>`}</div>
    </div>
    ${
      matrixHtml
        ? `<div class="card static" style="margin-top:12px"><h3>本批文件 × 条款矩阵</h3>${matrixHtml}</div>`
        : ""
    }`;
}

async function paintAnalyzeSyncPanel(body) {
  body.innerHTML = `<div class="card"><p class="muted">同步认证端分析快照…</p></div>`;
  try {
    const data = await api(
      `/api/teacher/courses/${encodeURIComponent(state.courseId)}/feedback`
    );
    const sync = data.analyze_sync || {};
    const snaps = sync.snapshots || [];
    const diff = sync.latest_diff;
    const latest = sync.latest_snapshot;

    body.innerHTML = `
      <p class="muted" style="margin:0 0 12px">${escapeHtml(sync.message || data.note || "")}</p>
      <div class="card static">
        <h3>快照时间线（与认证端共用）</h3>
        ${
          snaps.length
            ? `<ul class="opt-ol">${snaps
                .map(
                  (s, i) => `<li>${i === 0 ? "<strong>最新</strong> · " : ""}${escapeHtml(
                    s.ts || ""
                  )} · ${escapeHtml(s.trigger || "")} · 达成 ${s.attainment_index ?? "—"} · 文件 ${
                    s.file_count ?? "—"
                  }</li>`
                )
                .join("")}</ul>`
            : `<p class="muted">尚无快照。请先在认证端对本课完成入库终审。</p>`
        }
        ${
          latest
            ? `<p class="muted small" style="margin-top:8px">当前最新快照：${escapeHtml(
                latest.snapshot_id || ""
              )}</p>`
            : ""
        }
      </div>
      <div style="margin-top:12px">${
        sync.has_diff
          ? renderTeacherImpactDiff(diff)
          : `<div class="card static"><p class="muted">${escapeHtml(
              sync.message || "暂无导入前后对比。"
            )}</p></div>`
      }</div>
      <p class="muted small" style="margin-top:12px">说明：上方「最新达成」页是库内现算总分；本页聚焦<strong>最近一次认证入库</strong>相对上一快照的升降与本批文件归因。</p>`;
  } catch (e) {
    body.innerHTML = `<div class="card"><p class="warn">${escapeHtml(e.message)}</p></div>`;
  }
}

async function paintGraphPanel(body) {
  body.innerHTML = `<div class="card"><p class="muted">加载本课金字塔…</p></div>`;
  try {
    const data = await api(
      `/api/teacher/courses/${encodeURIComponent(state.courseId)}/graph`
    );
    const c = data.course || {};
    const layers = data.layers || [];
    const open = layers.find((l) => l.key === state.openLayer) || layers[0];
    if (open) state.openLayer = open.key;
    const items = open?.items || [];
    const clauses = data.related_clauses || [];
    state._graphItems = items;

    body.innerHTML = `
      <div style="display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin-bottom:12px">
        <p class="muted" style="margin:0;flex:1">${escapeHtml(data.note || "")} 点第二层切换类别；点第三层看详情并可下载。</p>
        <button type="button" class="btn primary" id="teaGraphZip">下载本课资料 ZIP</button>
      </div>
      <div class="card static">
        <div class="pyramid" id="teaPyramid">
          <div class="pyr-level">
            <div class="pyr-node course-node">
              <span class="v">${escapeHtml(c.name || "")}</span>
              <span class="k">第一级 · 课程</span>
            </div>
          </div>
          <div class="pyr-connector"></div>
          <div class="pyr-level">
            ${layers
              .map(
                (l) => `
              <button type="button" class="pyr-node ${state.openLayer === l.key ? "active" : ""}" data-layer="${escapeHtml(l.key)}">
                <span class="k">第二级 · ${escapeHtml(l.standard)}</span>
                <span class="v">${escapeHtml(l.label)}</span>
                <span class="k" style="margin-top:4px">${l.count} 项</span>
              </button>`
              )
              .join("")}
          </div>
          <div class="pyr-connector"></div>
          <div class="pyr-level pyr-level-scroll">
            ${
              items.length
                ? items
                    .map(
                      (it, idx) => `
              <button type="button" class="pyr-node" data-item="${idx}">
                <span class="k">${escapeHtml(it.type)}</span>
                <span class="v">${escapeHtml(it.label)}</span>
              </button>`
                    )
                    .join("")
                : `<p class="muted" style="padding:8px">该层暂无入库节点。材料经认证端终审入库后会出现在此。</p>`
            }
          </div>
        </div>
      </div>
      <div class="card static" id="graphDetail" style="margin-top:12px">
        <h3>节点详情</h3>
        <p class="muted">点击上方第三层某个节点，这里显示名称、关联文件与说明。</p>
      </div>
      <div class="card static" style="margin-top:12px">
        <h3>本课相关条款（摘要）</h3>
        ${
          clauses.length
            ? `<div class="tea-clause-chips">${clauses
                .map(
                  (cl) =>
                    `<span class="stu-badge" title="${escapeHtml(cl.title || "")}"><strong>${escapeHtml(cl.clause_id)}</strong> ${escapeHtml(
                      (cl.title || "").slice(0, 24)
                    )}</span>`
                )
                .join("")}</div>`
            : `<p class="muted">暂无映射摘要。</p>`
        }
      </div>`;

    $("teaPyramid").querySelectorAll("[data-layer]").forEach((btn) => {
      btn.onclick = () => {
        state.openLayer = btn.dataset.layer;
        paintGraphPanel(body);
      };
    });
    $("teaPyramid").querySelectorAll("[data-item]").forEach((btn) => {
      btn.onclick = () => {
        const it = state._graphItems[Number(btn.dataset.item)];
        showGraphDetail(it);
        $("teaPyramid").querySelectorAll("[data-item]").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
      };
    });
    $("teaGraphZip").onclick = async () => {
      const btn = $("teaGraphZip");
      const old = btn.textContent;
      btn.disabled = true;
      btn.textContent = "打包中…";
      try {
        await downloadAuthed(
          `/api/teacher/courses/${encodeURIComponent(state.courseId)}/zip`,
          `${c.name || "course"}_课程包.zip`
        );
      } catch (e) {
        alert(e.message || "下载失败");
      } finally {
        btn.disabled = false;
        btn.textContent = old;
      }
    };
  } catch (e) {
    body.innerHTML = `<div class="card"><p class="warn">${escapeHtml(e.message)}</p></div>`;
  }
}

async function renderFeedback() {
  state.insightSub = "feedback";
  return renderInsight();
}
async function renderGraph() {
  state.insightSub = "graph";
  return renderInsight();
}

function showGraphDetail(it) {
  const box = $("graphDetail");
  if (!box || !it) return;
  const d = it.detail || {};
  const files = d.linked_files || [];
  const dlUrl = d.download_url || "";
  box.innerHTML = `
    <h3>节点详情 · ${escapeHtml(it.label || "")}</h3>
    <dl class="stu-dl">
      <div><dt>类型</dt><dd>${escapeHtml(it.type || "")}</dd></div>
      <div><dt>ID</dt><dd><code>${escapeHtml(it.id || "")}</code></dd></div>
      ${d.file_name ? `<div><dt>文件名</dt><dd>${escapeHtml(d.file_name)}</dd></div>` : ""}
      ${d.code ? `<div><dt>编号</dt><dd>${escapeHtml(d.code)}</dd></div>` : ""}
      ${d.role ? `<div><dt>角色</dt><dd>${escapeHtml(d.role)}</dd></div>` : ""}
      ${d.evidence_code ? `<div><dt>证据码</dt><dd>${escapeHtml(d.evidence_code)}</dd></div>` : ""}
      ${d.linked_to ? `<div><dt>挂接</dt><dd>${escapeHtml(d.linked_to)}</dd></div>` : ""}
      ${d.size_bytes != null ? `<div><dt>大小</dt><dd>${fmtBytes(d.size_bytes)}</dd></div>` : ""}
      ${d.resource_type ? `<div><dt>资源类型</dt><dd>${escapeHtml(d.resource_type)}</dd></div>` : ""}
      ${d.location ? `<div><dt>位置</dt><dd>${escapeHtml(d.location)}</dd></div>` : ""}
      ${d.work_type ? `<div><dt>作品类型</dt><dd>${escapeHtml(d.work_type)}</dd></div>` : ""}
      ${d.student_label ? `<div><dt>学生标识</dt><dd>${escapeHtml(d.student_label)}</dd></div>` : ""}
    </dl>
    ${d.description ? `<p>${escapeHtml(d.description)}</p>` : ""}
    ${
      dlUrl
        ? `<p><button type="button" class="btn primary" id="teaNodeDl">下载此文件</button>
           <span class="muted small" id="teaNodeDlMsg"></span></p>`
        : ""
    }
    ${
      files.length
        ? `<p><strong>关联文件</strong></p><ul>${files
            .map(
              (f) =>
                `<li>${escapeHtml(f.file_name)} <span class="muted">${escapeHtml(f.role || "")}</span>
                ${
                  f.download_url
                    ? ` <button type="button" class="btn tip tea-linked-dl" data-url="${escapeHtml(
                        f.download_url
                      )}" data-name="${escapeHtml(f.file_name)}">下载</button>`
                    : ""
                }</li>`
            )
            .join("")}</ul>`
        : ""
    }
    <p class="muted small">${escapeHtml(d.hint || "")}</p>`;

  $("teaNodeDl")?.addEventListener("click", async () => {
    const msg = $("teaNodeDlMsg");
    try {
      if (msg) msg.textContent = "下载中…";
      await downloadAuthed(dlUrl, d.file_name || it.label || "file.bin");
      if (msg) msg.textContent = "已开始下载";
    } catch (e) {
      if (msg) msg.textContent = e.message || "失败";
      else alert(e.message);
    }
  });
  box.querySelectorAll(".tea-linked-dl").forEach((btn) => {
    btn.onclick = async () => {
      try {
        await downloadAuthed(btn.dataset.url, btn.dataset.name || "file.bin");
      } catch (e) {
        alert(e.message || "下载失败");
      }
    };
  });
}

async function renderHandbook() {
  $("main").innerHTML = `<div class="handbook-panel"><p class="muted">正在加载使用说明…</p></div>`;
  try {
    const data = await api("/api/handbook?role=teacher");
    const toc = data.toc || [];
    const md = data.markdown || "";
    const HB = window.AAHandbook;
    if (!HB) throw new Error("handbook.js 未加载");

    $("main").innerHTML = `
      <div class="handbook-panel">
        <div class="handbook-head">
          <div>
            <h2>${escapeHtml(data.title || "教师端 · 使用说明")}</h2>
            <p class="muted">${escapeHtml(
              data.note || "仅教师端操作说明。左侧目录可跳转；支持引用/框选后问教学助手。"
            )}</p>
          </div>
          <div class="handbook-actions">
            <a class="btn tip" href="/api/handbook.html?role=teacher" target="_blank">新窗口打开</a>
            <button type="button" class="btn tip" id="hbBoxMode">引用/框选模式</button>
            <button type="button" class="btn tip" id="hbAsk">问教学助手</button>
          </div>
        </div>
        <div class="handbook-layout">
          <nav class="handbook-toc card" id="hbToc">
            <strong>目录</strong>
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
    bindHandbookRefs();
    if (HB.bindToc) HB.bindToc($("hbToc"), $("hbBody"));
    $("hbBoxMode")?.addEventListener("click", () => toggleBoxing());
    $("hbAsk")?.addEventListener("click", () => openAgentPanel());
  } catch (e) {
    $("main").innerHTML = `<div class="card"><p class="warn">${escapeHtml(e.message)}</p></div>`;
  }
}

function bindHandbookRefs() {
  document.querySelectorAll(".hb-sec[data-ref]").forEach((sec) => {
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
          context: { page: state.mode === "handbook" ? "handbook" : "teacher", role: "teacher" },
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
  const box = $("agentQuick");
  if (!box) return;
  const qs =
    state.mode === "handbook"
      ? ["教师端能做什么？", "课程包 ZIP 怎么生成？", "采信通过是什么意思？"]
      : ["如何采信学生作业？", "本课图谱看什么？", "课程反馈和认证有何不同？"];
  box.innerHTML = qs
    .map((q) => `<button type="button" class="agent-q">${escapeHtml(q)}</button>`)
    .join("");
  box.querySelectorAll(".agent-q").forEach((b) => {
    b.onclick = () => {
      $("agentInput").value = b.textContent;
      $("agentForm").requestSubmit();
    };
  });
}

boot().catch((e) => {
  $("main").innerHTML = `<div class="card"><p class="warn">${escapeHtml(e.message)}</p></div>`;
});
