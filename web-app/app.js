/**
 * 关联浏览（不再锁死向上/向下模式）
 * - 路径防循环：同一对象不重复进入
 * - 认证侧 / 教学侧 两栏自由点选
 * - 条款页若无课程映射，会明确说明原因
 */
const RANK = {
  clause: 0, gr: 1, indicator: 1, course: 2,
  experiment: 3, resource: 3, student_work: 3, artifact: 4, table: -1, info: 2,
};

const state = {
  mode: "import",
  importPreview: null,
  kgView: "teaching", // teaching | accreditation
  ledgerView: "grs", // grs | clauses | schema | artifacts
  usersView: "courses", // courses | teachers | students
  path: [],
  courses: [],
  grs: [],
  clauses: [],
  schema: [],
  stats: null,
  selectedCourseId: null,
  selectedClauseId: "4.3.4",
  openLayer: "experiments",
  courseDetail: null,
  viewCache: {},
  analyzeData: null,
  analyzeCacheAt: null,
  analyzeCacheReason: "",
  analyzeFocus: { layer: "program", courseId: null, clauseId: null, reasonIdx: 0, pyramidCourse: null },
  analyzeReveal: false,
  /** null = 全部课程；Set<course_id> = 仅看勾选课 */
  analyzeCourseFilter: null,
};

const $ = (id) => document.getElementById(id);

/** 课程名 + 任课老师（认证端列表/下拉统一口径） */
function courseTeacherLabel(c, { withId = false } = {}) {
  const name = c?.name || c?.course_name || c?.course_id || "（未命名课）";
  const names =
    c?.teacher_names ||
    (c?.teachers || [])
      .map((t) => t.display_name || t.username)
      .filter(Boolean)
      .join("、");
  const tea = names ? ` · 任课 ${names}` : " · 未分配教师";
  const idBit = withId && c?.course_id ? `（${c.course_id}）` : "";
  return `${name}${idBit}${tea}`;
}

/** 紧凑可搜索的教师多选（按姓名或教师号） */
function buildTeacherPickerHtml(teachers, opts = {}) {
  const nameAttr = opts.nameAttr || "tid";
  const dataAttr = opts.dataAttr || "";
  const selected = new Set(opts.selectedIds || []);
  const id = opts.id ? ` id="${escapeHtml(opts.id)}"` : "";
  const list = teachers || [];
  if (!list.length) {
    return `<div class="accred-teacher-picker"${id}><p class="muted small" style="margin:0">${escapeHtml(
      opts.emptyText || "暂无教师账号"
    )}</p></div>`;
  }
  const rows = list
    .map((t) => {
      const uid = t.user_id || t.id;
      const tno = (t.teacher_no || t.org_code || "").trim();
      const dname = t.display_name || t.username || uid;
      const q = `${dname} ${t.username || ""} ${tno}`.toLowerCase();
      const checked = selected.has(uid) ? "checked" : "";
      const extra = dataAttr ? ` ${dataAttr}="${escapeHtml(uid)}"` : "";
      const noBit = tno
        ? `<code class="accred-t-no">${escapeHtml(tno)}</code>`
        : `<span class="muted">无教师号</span>`;
      return `<label class="accred-t-pick" data-q="${escapeHtml(q)}">
        <input type="checkbox" name="${escapeHtml(nameAttr)}" value="${escapeHtml(uid)}"${extra} ${checked} />
        <span class="accred-t-pick-text">
          <strong>${escapeHtml(dname)}</strong>
          ${noBit}
          <span class="muted">@${escapeHtml(t.username || "")}</span>
        </span>
      </label>`;
    })
    .join("");
  return `<div class="accred-teacher-picker"${id}>
    <div class="accred-teacher-picker-bar">
      <input type="search" class="accred-teacher-search" placeholder="搜索姓名或教师号…" autocomplete="off" />
      <span class="muted small accred-teacher-count"></span>
    </div>
    <div class="accred-teacher-picks">${rows}</div>
  </div>`;
}

function wireTeacherPickers(root = document) {
  root.querySelectorAll(".accred-teacher-picker").forEach((picker) => {
    if (picker.dataset.wired === "1") return;
    picker.dataset.wired = "1";
    const search = picker.querySelector(".accred-teacher-search");
    const picks = picker.querySelector(".accred-teacher-picks");
    const countEl = picker.querySelector(".accred-teacher-count");
    const refreshCount = () => {
      if (!countEl || !picks) return;
      const n = picks.querySelectorAll("input[type=checkbox]:checked").length;
      const total = picks.querySelectorAll("input[type=checkbox]").length;
      countEl.textContent = `已选 ${n} / ${total}`;
    };
    search?.addEventListener("input", () => {
      const q = (search.value || "").trim().toLowerCase();
      picks?.querySelectorAll(".accred-t-pick").forEach((lab) => {
        const hay = lab.getAttribute("data-q") || "";
        lab.hidden = !!(q && !hay.includes(q));
      });
    });
    picks?.addEventListener("change", refreshCount);
    refreshCount();
  });
}

/** 当前登录用户（认证端工作台） */
state.user = null;

const ROLE_HOME = {
  accred: "/index.html",
  teacher: "/teacher.html",
  student: "/student.html",
};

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
    err.status = r.status;
    err.data = data;
    throw err;
  }
  return data;
}

async function ensureAccredSession() {
  const me = await api("/api/auth/me");
  if (!me.authenticated || !me.user) {
    location.replace("/login.html");
    return false;
  }
  if (me.user.role !== "accred") {
    location.replace(ROLE_HOME[me.user.role] || "/login.html");
    return false;
  }
  state.user = me.user;
  applyAccredNav();
  return true;
}

function accredDesks() {
  const d = (state.user && state.user.desks) || {};
  return {
    courses: d.courses !== false,
    materials: d.materials !== false,
    full_office: d.full_office !== false && d.courses !== false && d.materials !== false,
  };
}

function applyAccredNav() {
  const d = accredDesks();
  const need = {
    import: "materials",
    kg: "materials",
    analyze: "materials",
    provenance: "materials",
    users: "courses",
    courses: "courses",
    roster: "courses",
  };
  document.querySelectorAll(".tab[data-mode]").forEach((btn) => {
    const desk = need[btn.dataset.mode];
    btn.hidden = Boolean(desk && !d[desk]);
  });
  const active = document.querySelector(".tab.active");
  if (active && active.hidden) {
    const first = document.querySelector(".tab[data-mode]:not([hidden])");
    if (first) {
      document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
      first.classList.add("active");
      state.mode = first.dataset.mode;
    }
  } else if (!d.materials && d.courses) {
    state.mode = "users";
    document.querySelectorAll(".tab").forEach((b) => {
      b.classList.toggle("active", b.dataset.mode === "users");
    });
  }
}

async function logout() {
  await fetch("/api/auth/logout", {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: "{}",
  });
  location.replace("/login.html");
}

function paintAccredHeader(stats) {
  const box = $("statsBox");
  if (!box) return;
  const u = state.user || {};
  const st = stats || state.stats || {};
  const clauseN = (state.clauses || []).length;
  box.innerHTML = `
    <div class="user-chip accred-user-chip">
      <div class="accred-user-meta">
        <div><strong>支撑诊断工作台</strong> · CEEAA-2024</div>
        <div>课程 ${st.courses ?? "—"} · 实验 ${st.experiments ?? "—"} · 条款 ${clauseN || "—"}</div>
        <div>${escapeHtml(u.display_name || "认证用户")}（${escapeHtml(u.username || "")}）· ${escapeHtml(deskLabel())}</div>
      </div>
      <button type="button" class="btn tip" id="btnLogout" title="退出并回到登录页">退出登录</button>
    </div>`;
  $("btnLogout")?.addEventListener("click", () => logout());
}

function deskLabel() {
  const d = accredDesks();
  if (d.courses && d.materials) return "认证端 · 课程管理 / 材料负责";
  if (d.courses) return "认证端 · 课程管理";
  if (d.materials) return "认证端 · 材料负责";
  return "认证端";
}

async function downloadBinary(url, filename) {
  const r = await fetch(url, { credentials: "include" });
  const ctype = r.headers.get("Content-Type") || "";
  if (!r.ok || ctype.includes("application/json")) {
    let msg = `${url} -> ${r.status}`;
    try {
      const j = await r.json();
      msg = j.error || j.message || msg;
    } catch (_) { /* ignore */ }
    throw new Error(msg);
  }
  const blob = await r.blob();
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}

async function boot() {
  if (!(await ensureAccredSession())) return;

  const [stats, courses, grs, clauses, schema] = await Promise.all([
    api("/api/stats"),
    api("/api/courses"),
    api("/api/graduation-requirements"),
    api("/api/clauses"),
    api("/api/schema"),
  ]);
  state.stats = stats;
  state.courses = courses.items;
  state.grs = grs.items;
  state.clauses = clauses.items;
  state.schema = schema.tables;
  state.selectedCourseId = state.courses[0]?.course_id || null;

  paintAccredHeader(stats);

  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.mode = btn.dataset.mode;
      resetPath();
      render();
    });
  });
  render();
}

function resetPath() {
  state.path = [];
  state.viewCache = {};
}

/** 异步页渲染世代号：后点的页签作废先点的迟到回调，避免「点达成分析却闪回用户页」 */
let renderGen = 0;

function render() {
  const gen = ++renderGen;
  $("main")?.classList.remove("prov-page");
  renderCrumb();
  if (state.path.length) return renderTracePage();
  if (state.mode === "handbook") return renderHandbookHome();
  if (state.mode === "kg") return renderKgHome();
  if (state.mode === "analyze") {
    // 立刻盖住上一页，避免异步分析未完成时仍显示课程与用户管理等
    $("workspace").classList.add("solo");
    $("side").style.display = "none";
    if (!state.analyzeData) {
      $("main").innerHTML = `<p class="muted">正在打开达成分析…</p>`;
    }
    return renderAnalyzeHome({ gen });
  }
  if (state.mode === "ledger") return renderLedgerHome();
  if (state.mode === "import") return renderImportHome({ gen });
  if (state.mode === "provenance") return renderProvenanceHome({ gen });
  if (state.mode === "users" || state.mode === "courses" || state.mode === "roster") {
    if (state.mode === "courses") state.usersView = state.usersView || "courses";
    if (state.mode === "roster") state.usersView = state.usersView === "teachers" ? "teachers" : "students";
    state.mode = "users";
    $("main").innerHTML = `<div class="card"><p class="muted">加载课程与用户…</p></div>`;
    return renderUsersAdminHome({ gen });
  }
  // 兼容旧书签/深链
  if (state.mode === "pyramid" || state.mode === "graph") {
    state.kgView = state.mode === "graph" ? "accreditation" : "teaching";
    state.mode = "kg";
    return renderKgHome();
  }
  if (["grs", "clauses", "schema", "artifacts"].includes(state.mode)) {
    state.ledgerView = state.mode;
    state.mode = "ledger";
    return renderLedgerHome();
  }
}

function stillCurrent(gen) {
  return gen == null || gen === renderGen;
}

function renderCrumb() {
  const el = $("crumb");
  if (!state.path.length) {
    el.hidden = true;
    el.innerHTML = "";
    return;
  }
  el.hidden = false;
  const parts = [
    `<span class="badge accent">当前路径</span>`,
    `<button type="button" data-goto="-1">首页·${modeLabel(state.mode)}</button>`,
  ];
  state.path.forEach((p, i) => {
    parts.push(`<span class="sep">/</span>`);
    if (i === state.path.length - 1) parts.push(`<span class="here">${escapeHtml(p.label)}</span>`);
    else parts.push(`<button type="button" data-goto="${i}">${escapeHtml(p.label)}</button>`);
  });
  parts.push(`<button type="button" class="btn" style="margin-left:auto" data-goto="${state.path.length - 2}">返回上一级</button>`);
  el.innerHTML = parts.join("");
  el.querySelectorAll("[data-goto]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const g = Number(btn.dataset.goto);
      if (g < 0) resetPath();
      else state.path = state.path.slice(0, g + 1);
      render();
    });
  });
}

function sideList(primary, fallback) {
  if (Array.isArray(primary) && primary.length) return primary;
  if (Array.isArray(fallback) && fallback.length) return fallback;
  return [];
}

function modeLabel(m) {
  return {
    kg: "能力图谱",
    pyramid: "能力图谱·教学端",
    analyze: "达成分析",
    graph: "能力图谱·认证端",
    ledger: "标准与台账",
    grs: "毕业要求",
    clauses: "工程标准",
    schema: "库表地图",
    artifacts: "佐证材料",
    import: "课程入库",
    provenance: "溯源",
    users: "课程与用户管理",
    courses: "课程与用户管理",
    roster: "课程与用户管理",
    handbook: "使用说明",
  }[m] || m;
}

/** 能力图谱：教学端金字塔 + 认证端关系图谱 合页 */
async function renderKgHome() {
  $("workspace").classList.remove("solo");
  $("side").style.display = "";
  const view = state.kgView === "accreditation" ? "accreditation" : "teaching";
  // 先画公共视角切换条到 main 顶部：由各 paint 函数负责；侧栏按视角切换
  if (view === "teaching") {
    await renderPyramidHome();
    injectKgSubtabs();
  } else {
    await renderGraphHome();
    injectKgSubtabs();
  }
}

function injectKgSubtabs() {
  const main = $("main");
  if (!main || main.querySelector(".kg-subtabs")) return;
  const bar = document.createElement("div");
  bar.className = "kg-subtabs";
  bar.innerHTML = `
    <div class="perspective-banner">
      <span class="tag">双视角</span>
      <div>
        <strong>能力图谱</strong>
        <p class="muted" style="margin:4px 0 0">同一套能力链数据：教学端看一门课材料齐不齐；认证端从标准条款看谁在支撑。</p>
      </div>
    </div>
    <div class="subtabs" role="tablist">
      <button type="button" class="subtab ${state.kgView !== "accreditation" ? "active" : ""}" data-kg="teaching">教学端 · 课程金字塔</button>
      <button type="button" class="subtab ${state.kgView === "accreditation" ? "active" : ""}" data-kg="accreditation">认证端 · 关系图谱</button>
    </div>`;
  main.insertBefore(bar, main.firstChild);
  bar.querySelectorAll("[data-kg]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      state.kgView = btn.dataset.kg;
      resetPath();
      await renderKgHome();
    });
  });
}

/** 标准与台账：毕业要求 / 工程标准 / 佐证 / 库表 合页 */
function renderLedgerHome() {
  const v = state.ledgerView || "grs";
  const shell = (innerSide, paintMain) => {
    $("workspace").classList.toggle("solo", v === "schema");
    $("side").style.display = v === "schema" ? "none" : "";
    if (v !== "schema") {
      $("side").innerHTML = `
        <h2>台账目录</h2>
        <button class="nav-item ${v === "grs" ? "active" : ""}" data-lv="grs">毕业要求<span class="sub">4.3 能力主轴</span></button>
        <button class="nav-item ${v === "clauses" ? "active" : ""}" data-lv="clauses">工程标准<span class="sub">CEEAA 条款树</span></button>
        <button class="nav-item ${v === "artifacts" ? "active" : ""}" data-lv="artifacts">佐证材料<span class="sub">证据文件</span></button>
        <button class="nav-item ${v === "schema" ? "active" : ""}" data-lv="schema">库表地图<span class="sub">图谱 schema</span></button>
        <div class="hint-box" style="margin-top:12px">答辩展示：标准与库内数据关系一站查看。</div>`;
      $("side").querySelectorAll("[data-lv]").forEach((b) =>
        b.addEventListener("click", () => {
          state.ledgerView = b.dataset.lv;
          renderLedgerHome();
        })
      );
    }
    paintMain();
    // 在 main 顶部再加一层横条（schema 无侧栏时）
    if (v === "schema") {
      const main = $("main");
      if (main && !main.querySelector(".ledger-subtabs")) {
        const bar = document.createElement("div");
        bar.className = "ledger-subtabs subtabs";
        bar.innerHTML = `
          <button type="button" class="subtab" data-lv="grs">毕业要求</button>
          <button type="button" class="subtab" data-lv="clauses">工程标准</button>
          <button type="button" class="subtab" data-lv="artifacts">佐证材料</button>
          <button type="button" class="subtab active" data-lv="schema">库表地图</button>`;
        main.insertBefore(bar, main.firstChild);
        bar.querySelectorAll("[data-lv]").forEach((b) =>
          b.addEventListener("click", () => {
            state.ledgerView = b.dataset.lv;
            renderLedgerHome();
          })
        );
      }
    }
  };

  if (v === "grs") {
    shell(null, () => {
      $("main").innerHTML = `
        <div class="perspective-banner">
          <span class="tag">台账</span>
          <div><strong>标准与台账</strong><p class="muted" style="margin:4px 0 0">毕业要求 · 工程标准 · 佐证材料 · 库表地图</p></div>
        </div>
        <div class="head"><h2>11 条毕业要求</h2></div>
        <div class="grid cols-2">${state.grs.map((g) => `
          <div class="card" data-go='${jattr({ type: "gr", id: g.gr_id, label: `${g.clause_id} ${g.title}` })}'>
            <span class="badge accent">${g.clause_id}</span>
            <h3 style="margin-top:8px">${escapeHtml(g.title)}</h3>
            <p>${escapeHtml((g.statement || "").slice(0, 72))}…</p>
          </div>`).join("")}</div>`;
      bindGo($("main"));
    });
    return;
  }
  if (v === "clauses") {
    shell(null, () => renderClausesHomeBody());
    return;
  }
  if (v === "artifacts") {
    shell(null, () => {
      $("main").innerHTML = `<p class="muted">加载佐证…</p>`;
    });
    renderArtifactsHomeBody();
    return;
  }
  shell(null, () => {
    $("main").innerHTML = `<div class="head"><h2>库表地图</h2>
      <p class="muted">每张表对应标准意图与当前行数，便于答辩说明「库如何服务认证」。</p></div>
      <div class="grid cols-3">${state.schema.map((t) => `
        <div class="map-node" data-go='${jattr({ type: "table", id: t.name, label: `表 ${t.name}` })}'>
          <div class="std">标准 ${escapeHtml(t.standard)}</div>
          <h3 style="margin:0 0 6px;font-family:var(--display)">${escapeHtml(t.name)}</h3>
          <p class="muted">${escapeHtml(t.meaning)}</p>
          <div class="badge" style="margin-top:8px">${t.row_count} 条</div>
        </div>`).join("")}</div>`;
    bindGo($("main"));
  });
}

function renderClausesHomeBody() {
  const chapters = [...new Set(state.clauses.filter((c) => c.level === 1).map((c) => c.chapter))];
  let chap = chapters[0];
  const paint = () => {
    // 保留侧栏台账目录，在 main 里放章节切换
    const kids = state.clauses.filter((c) => c.level === 2 && c.chapter === chap);
    $("main").innerHTML = `
      <div class="perspective-banner">
        <span class="tag">台账</span>
        <div><strong>工程标准条款</strong><p class="muted" style="margin:4px 0 0">点条款可看教学侧是否有支撑映射。</p></div>
      </div>
      <div class="subtabs">${chapters.map((ch) =>
        `<button type="button" class="subtab ${chap === ch ? "active" : ""}" data-ch="${ch}">${escapeHtml(ch)}</button>`
      ).join("")}</div>
      <div class="head"><h2>${escapeHtml(chap)}</h2></div>
      <div class="grid">${kids.map((c) => `
        <div class="card" data-go='${jattr({ type: "clause", id: c.clause_id, label: `${c.clause_id} ${c.title}` })}'>
          <span class="badge accent">${c.clause_id}</span>
          ${c.focus_lab ? `<span class="badge lab">实验高相关</span>` : `<span class="badge">通用</span>`}
          <h3 style="margin-top:8px">${escapeHtml(c.title)}</h3>
          <p>${escapeHtml((c.text || "").slice(0, 90))}…</p>
        </div>`).join("")}</div>`;
    $("main").querySelectorAll("[data-ch]").forEach((b) =>
      b.addEventListener("click", () => {
        chap = b.dataset.ch;
        paint();
      })
    );
    bindGo($("main"));
  };
  paint();
}

async function renderArtifactsHomeBody() {
  const data = await api("/api/artifacts");
  const byCode = {};
  for (const a of data.items) (byCode[a.evidence_code || "未分类"] ||= []).push(a);
  const codes = Object.keys(byCode);
  let cur = codes[0] || "未分类";
  const paint = () => {
    $("main").innerHTML = `
      <div class="perspective-banner">
        <span class="tag">台账</span>
        <div><strong>佐证材料</strong><p class="muted" style="margin:4px 0 0">按证据编码归类；可点开追溯挂载实体。</p></div>
      </div>
      <div class="subtabs">${codes.map((c) =>
        `<button type="button" class="subtab ${cur === c ? "active" : ""}" data-c="${escapeHtml(c)}">${escapeHtml(c)} · ${byCode[c].length}</button>`
      ).join("")}</div>
      <div class="head"><h2>${escapeHtml(cur)}</h2></div>
      <div class="grid">${(byCode[cur] || []).slice(0, 40).map((a) => `
        <div class="card">
          <h3>${escapeHtml(a.file_name)}</h3><p class="muted">${escapeHtml(a.storage_path)}</p>
          <div style="display:flex;gap:8px;margin-top:10px;flex-wrap:wrap">
            <button type="button" class="btn tip" data-go='${jattr({ type: "artifact", id: a.artifact_id || a.storage_path, label: a.file_name })}'>查看详情</button>
            <button type="button" class="btn primary" data-dl-art="${escapeHtml(a.artifact_id || "")}" data-name="${escapeHtml(a.file_name)}">下载文件</button>
          </div>
        </div>`).join("")}</div>`;
    $("main").querySelectorAll("[data-c]").forEach((b) =>
      b.addEventListener("click", () => {
        cur = b.dataset.c;
        paint();
      })
    );
    bindGo($("main"));
    $("main").querySelectorAll("[data-dl-art]").forEach((btn) => {
      btn.addEventListener("click", async (ev) => {
        ev.stopPropagation();
        if (!btn.dataset.dlArt) return;
        try {
          await downloadBinary(
            `/api/artifacts/${encodeURIComponent(btn.dataset.dlArt)}/file`,
            btn.dataset.name || "file.bin"
          );
        } catch (err) {
          alert("下载失败：" + err.message);
        }
      });
    });
  };
  paint();
}

function sameNode(a, b) {
  if (!a || !b) return false;
  if (a.type !== b.type) return false;
  if (String(a.id) === String(b.id)) return true;
  // 佐证文件偶发用 storage_path / file_name 两种 id
  if (a.type === "artifact") {
    const al = String(a.label || "");
    const bl = String(b.label || "");
    if (al && bl && al === bl) return true;
    const aid = String(a.id || "");
    const bid = String(b.id || "");
    if (aid && bid && (aid.endsWith(bid) || bid.endsWith(aid))) return true;
  }
  return false;
}

function openNode(node) {
  if (!node || !node.type || node.id == null || node.id === "") return;
  const idx = state.path.findIndex((p) => sameNode(p, node));
  if (idx >= 0) {
    // 已在路径中：跳回该层（等同点面包屑），不再弹窗拦死
    if (idx === state.path.length - 1) return;
    state.path = state.path.slice(0, idx + 1);
    render();
    return;
  }
  state.path.push({ ...node, rank: RANK[node.type] ?? 9 });
  render();
}

function replaceWith(node) {
  state.path = [{ ...node, rank: RANK[node.type] ?? 9 }];
  render();
}

/* ===== 分析结果：结论首屏 + 金字塔 + 课程色 + 分块解释 ===== */
function invalidateAnalyzeCache(reason) {
  state.analyzeData = null;
  state.analyzeCacheAt = null;
  state.analyzeCacheReason = reason || "";
}

async function renderAnalyzeHome(opts = {}) {
  const force = !!opts.force;
  const gen = opts.gen;
  $("workspace").classList.add("solo");
  $("side").style.display = "none";

  // 切换页签回来：有缓存则直接展示完整分析（不再卡在结论门页）
  if (!force && state.analyzeData) {
    if (!stillCurrent(gen)) return;
    state.analyzeReveal = true;
    paintAnalyzeMain(state.analyzeData);
    return;
  }

  state.analyzeReveal = true;
  state.analyzeFocus = { layer: "program", courseId: null, clauseId: null, reasonIdx: 0, pyramidCourse: null };
  if (stillCurrent(gen)) {
    $("main").innerHTML = `<p class="muted">正在按工程认证规则分析课程材料…</p>`;
  }
  try {
    state.analyzeData = await api("/api/analyze/program");
    state.analyzeCacheAt = new Date().toISOString();
    if (!stillCurrent(gen)) return;
    paintAnalyzeMain(state.analyzeData);
  } catch (err) {
    if (!stillCurrent(gen)) return;
    $("main").innerHTML = `<p class="warn">分析失败：${escapeHtml(err.message || String(err))}</p>
      <button type="button" class="btn primary" id="retryAnalyze">重试</button>`;
    $("retryAnalyze").onclick = () => renderAnalyzeHome({ force: true, gen: ++renderGen });
  }
}

async function forceReanalyze() {
  invalidateAnalyzeCache("manual");
  await renderAnalyzeHome({ force: true });
}

function paintAnalyzeMain(data) {
  const focus = state.analyzeFocus;
  if (focus.courseId) {
    const rep = (data.course_reports || []).find((r) => r.course_id === focus.courseId);
    if (!rep) {
      $("main").innerHTML = `<p class="muted">未找到课程报告</p>`;
      return;
    }
    return paintCourseAnalyze(rep, data);
  }
  return paintProgramAnalyze(data);
}

function courseColor(data, courseId) {
  const hit = (data.courses || []).find((c) => c.course_id === courseId);
  return scoreColor(hit?.attainment_index ?? hit?.stats?.attainment_index);
}

function scoreColor(score) {
  if (score == null || score < 0) return "#8A9690";
  if (score >= 75) return "#2F6F4E";
  if (score >= 55) return "#B7791F";
  if (score >= 35) return "#C05621";
  return "#9B2C2C";
}

function verdictTone(v) {
  if (!v) return "tone-na";
  if (v.includes("局部可支撑") || v.includes("支撑充分")) return "tone-good";
  if (v.includes("仅支撑") || v.includes("弱支撑") || v.includes("机制") || v.includes("缺口")) return "tone-warn";
  return "tone-bad";
}

function scoreTone(score) {
  // 与 scoreColor 档位一致：条长=分数，颜色也按分数（不要用「结论徽章」上色）
  if (score == null || score < 0) return "tone-na";
  if (score >= 75) return "tone-good";
  if (score >= 55) return "tone-warn";
  if (score >= 35) return "tone-mid";
  return "tone-bad";
}

function blockHead(guide, fallbackTitle, fallbackPurpose) {
  const title = guide?.title || fallbackTitle;
  const purpose = guide?.purpose || fallbackPurpose;
  return `<header class="block-head"><h3>${escapeHtml(title)}</h3><p class="block-purpose">${escapeHtml(purpose)}</p></header>`;
}

function guideOf(data, id) {
  return (data.block_guides || []).find((g) => g.id === id);
}

function ringSvg(value, tone, color) {
  const v = Math.max(0, Math.min(100, value ?? 0));
  const r = 54;
  const c = 2 * Math.PI * r;
  const off = c * (1 - v / 100);
  const stroke = color || null;
  return `<svg class="ring ${tone}" viewBox="0 0 140 140" aria-hidden="true">
    <circle class="ring-bg" cx="70" cy="70" r="${r}"/>
    <circle class="ring-fg" cx="70" cy="70" r="${r}" stroke-dasharray="${c}" stroke-dashoffset="${off}" ${stroke ? `style="stroke:${stroke}"` : ""}/>
    <text x="70" y="66" text-anchor="middle" class="ring-num">${Number.isFinite(v) ? v.toFixed(0) : "—"}</text>
    <text x="70" y="88" text-anchor="middle" class="ring-lbl">达成指数</text>
  </svg>`;
}

function radarSvg(indicators) {
  const items = (indicators || []).slice(0, 6);
  if (!items.length) return "";
  const n = items.length;
  const cx = 120;
  const cy = 120;
  const R = 88;
  const pts = items.map((ind, i) => {
    const ang = -Math.PI / 2 + (i * 2 * Math.PI) / n;
    const sc = ind.avg_score == null || ind.avg_score < 0 ? 0 : ind.avg_score;
    const rr = (R * sc) / 100;
    return [cx + rr * Math.cos(ang), cy + rr * Math.sin(ang)];
  });
  const poly = pts.map((p) => p.join(",")).join(" ");
  const axes = items
    .map((_, i) => {
      const ang = -Math.PI / 2 + (i * 2 * Math.PI) / n;
      const x = cx + R * Math.cos(ang);
      const y = cy + R * Math.sin(ang);
      return `<line x1="${cx}" y1="${cy}" x2="${x}" y2="${y}" class="radar-axis"/>`;
    })
    .join("");
  const labels = items
    .map((ind, i) => {
      const ang = -Math.PI / 2 + (i * 2 * Math.PI) / n;
      const x = cx + (R + 18) * Math.cos(ang);
      const y = cy + (R + 18) * Math.sin(ang);
      return `<text x="${x}" y="${y}" text-anchor="middle" class="radar-label">${ind.clause_id}</text>`;
    })
    .join("");
  return `<svg class="radar" viewBox="0 0 240 240">${axes}<polygon points="${poly}" class="radar-poly"/>${labels}</svg>`;
}

function isCourseVisible(courseId) {
  const f = state.analyzeCourseFilter;
  if (!f || f.size === 0) return true;
  return f.has(courseId);
}

function visibleCourses(data) {
  return (data.courses || []).filter((c) => isCourseVisible(c.course_id));
}

/** 按当前课程筛选重算雷达均分（仅前端展示） */
function filteredIndicators(data) {
  const vis = new Set(visibleCourses(data).map((c) => c.course_id));
  const allVis = !state.analyzeCourseFilter || state.analyzeCourseFilter.size === 0;
  if (allVis) return data.indicators || [];
  return (data.indicators || []).map((ind) => {
    const scores = [];
    for (const rep of data.course_reports || []) {
      if (!vis.has(rep.course_id)) continue;
      const row = (rep.indicators || []).find((x) => x.clause_id === ind.clause_id);
      if (row && row.score != null && row.score >= 0) scores.push(row.score);
    }
    const avg = scores.length ? Math.round((scores.reduce((a, b) => a + b, 0) / scores.length) * 10) / 10 : null;
    return { ...ind, avg_score: avg };
  });
}

function renderCreditConstraints(data) {
  const el = $("creditChecks");
  if (!el) return;
  const cc = data.credit_constraints;
  if (!cc || !(cc.checks || []).length) {
    el.innerHTML = "";
    return;
  }
  const cards = (cc.checks || [])
    .map((c) => {
      const cls = c.status === "pass" ? "ok" : c.status === "fail" ? "fail" : "na";
      const ratio =
        c.ratio == null ? "—" : `${c.ratio}%`;
      const st =
        c.status === "pass" ? "达标" : c.status === "fail" ? "未达标" : "数据不足";
      return `<div class="credit-card ${cls}">
        <div class="badge">${escapeHtml(c.rule_id)} · ${escapeHtml(c.clause_id)}</div>
        <div style="margin-top:6px;font-weight:600">${escapeHtml(c.title)}</div>
        <div class="ratio">${ratio}</div>
        <div class="muted">${escapeHtml(c.program_name || "")} · ${st}</div>
        <p class="muted" style="margin-top:6px;font-size:.85rem">${escapeHtml(c.detail || "")}</p>
      </div>`;
    })
    .join("");
  el.innerHTML = `
    <article class="card static az-block">
      <h3 style="margin:0 0 8px">专业层学分硬约束</h3>
      <p class="muted" style="margin:0 0 10px">EXP-08/09：有学分数据才自动判定；不计入单课实验达成指数。</p>
      <div class="credit-checks">${cards}</div>
    </article>`;
}

function renderAnalyzeFilter(data) {
  const courses = data.courses || [];
  const f = state.analyzeCourseFilter;
  const allOn = !f || f.size === 0;
  const chips = courses
    .map((c) => {
      const on = allOn || f.has(c.course_id);
      return `<label class="filter-chip ${on ? "on" : ""}">
        <input type="checkbox" data-fid="${c.course_id}" ${on ? "checked" : ""} />
        ${escapeHtml(c.course_name)}
      </label>`;
    })
    .join("");
  return `<article class="card static analyze-filter az-block">
    <div class="filter-head">
      <div>
        <strong>课程筛选</strong>
        <span class="muted">只看关注的课；热力图 / 金字塔 / 雷达 / 分课卡片同步过滤</span>
      </div>
      <div class="filter-actions">
        <button type="button" class="btn tip" id="filterAll">全选</button>
        <button type="button" class="btn tip" id="filterNone">清空</button>
      </div>
    </div>
    <div class="filter-chips" id="filterChips">${chips || `<span class="muted">暂无课程</span>`}</div>
  </article>`;
}

function bindAnalyzeFilter(data) {
  const apply = () => {
    const boxes = [...document.querySelectorAll("#filterChips [data-fid]")];
    const checked = boxes.filter((b) => b.checked).map((b) => b.dataset.fid);
    if (checked.length === 0 || checked.length === boxes.length) state.analyzeCourseFilter = null;
    else state.analyzeCourseFilter = new Set(checked);
    paintProgramAnalyze(data);
  };
  $("filterAll")?.addEventListener("click", () => {
    state.analyzeCourseFilter = null;
    paintProgramAnalyze(data);
  });
  $("filterNone")?.addEventListener("click", () => {
    // 清空后仍保留空集语义：什么都不显示，避免误以为“全选”
    state.analyzeCourseFilter = new Set(["__none__"]);
    paintProgramAnalyze(data);
  });
  document.querySelectorAll("#filterChips [data-fid]").forEach((box) => {
    box.addEventListener("change", apply);
  });
}

function donutSvg(parts, color) {
  // parts: [{label,value,color?}]
  const total = Math.max(1, parts.reduce((s, p) => s + (p.value || 0), 0));
  let acc = 0;
  const r = 40;
  const c = 2 * Math.PI * r;
  const segs = parts
    .map((p, i) => {
      const frac = (p.value || 0) / total;
      const dash = c * frac;
      const gap = c - dash;
      const offset = c * 0.25 - c * acc;
      acc += frac;
      const col = p.color || ["#2E6B6B", "#B8734A", "#C4A35A", "#5B6B7D"][i % 4];
      return `<circle cx="50" cy="50" r="${r}" fill="none" stroke="${col}" stroke-width="14"
        stroke-dasharray="${dash} ${gap}" stroke-dashoffset="${offset}"/>`;
    })
    .join("");
  return `<div class="donut-wrap"><svg viewBox="0 0 100 100" class="donut">${segs}</svg>
    <ul class="donut-legend">${parts.map((p) => `<li><i style="background:${p.color || "#2E6B6B"}"></i>${escapeHtml(p.label)} ${p.value}</li>`).join("")}</ul></div>`;
}

function paintProgramAnalyze(data) {
  const c = data.conclusion;
  const st = data.stats || {};
  const tone = verdictTone(c.verdict);
  const main = $("main");

  if (!state.analyzeReveal) {
    const cachedHint = state.analyzeCacheAt
      ? `<p class="muted verdict-hint">已缓存（${escapeHtml(String(state.analyzeCacheAt).replace("T", " ").slice(0, 19))}）。切换页面不重跑；入库后或点「重新分析」才更新。</p>`
      : `<p class="muted verdict-hint">先读结论；展开后含金字塔、热力图、雷达与分块说明。</p>`;
    main.innerHTML = `
      <section class="verdict-screen ${tone}">
        <p class="verdict-kicker">样本诊断结论（实验室景 · 非专业全要素达标认定）</p>
        <p class="verdict-tag">${escapeHtml(c.verdict)}</p>
        <h2 class="verdict-line">${escapeHtml(c.headline)}</h2>
        <div class="verdict-focus">
          ${ringSvg(c.attainment_index ?? st.attainment_index, tone)}
          <div class="verdict-meta">
            <div><span>已入库课程</span><strong>${c.course_count}</strong></div>
            <div><span>可谈达成课</span><strong>${c.counts.courses_E2}</strong></div>
            <div><span>仅诊断课</span><strong>${c.counts.courses_E1_only}</strong></div>
            <div><span>证据不足课</span><strong>${c.counts.courses_E0}</strong></div>
          </div>
        </div>
        <div class="verdict-actions">
          <button type="button" class="btn primary verdict-cta" id="revealAnalyze">查看依据与可视化</button>
          <button type="button" class="btn verdict-ghost" id="reanalyzeBtn">重新分析</button>
        </div>
        ${cachedHint}
      </section>`;
    $("revealAnalyze").onclick = () => {
      state.analyzeReveal = true;
      paintProgramAnalyze(data);
    };
    $("reanalyzeBtn").onclick = () => forceReanalyze();
    return;
  }

  const pyrCourse = state.analyzeFocus.pyramidCourse;

  $("main").innerHTML = `
    <div class="analyze-toolbar">
      <button type="button" class="btn" id="backVerdict">← 只看结论</button>
      <div class="toolbar-actions">
        <button type="button" class="btn" id="reanalyzeBtn2" title="入库变更后或需最新结果时再点">重新分析</button>
        <button type="button" class="btn" id="dlProgramPdf">下载总册 PDF</button>
        <button type="button" class="btn" id="dlCoursePdf" hidden>下载本课 PDF</button>
        <button type="button" class="btn primary" id="dlEvidencePack" hidden>下载专家佐证包</button>
        <button type="button" class="btn" id="dlExportZip">下载全部分册 ZIP（PDF）</button>
      </div>
    </div>

    <section class="verdict-banner ${tone} refable" data-ref='${jattr({
      ref_id: "verdict-program",
      ref_type: "verdict",
      title: `结论：${c.verdict}`,
      payload: {
        verdict: c.verdict,
        headline: c.headline,
        attainment_index: c.attainment_index ?? st.attainment_index,
        counts: c.counts,
      },
    })}'>
      <button type="button" class="ref-add" data-ref-add>引用</button>
      <div>
        <div class="verdict-tag">${escapeHtml(c.verdict)}</div>
        <h2>${escapeHtml(c.headline)}</h2>
      </div>
      ${ringSvg(c.attainment_index ?? st.attainment_index, tone)}
    </section>

    <div id="creditChecks"></div>

    ${renderAnalyzeFilter(data)}

    <article class="card static az-block" id="block-pyramid">
      ${blockHead(guideOf(data, "pyramid"), "支撑关系金字塔", "从全部课程钻到单课→条款→原因")}
      <div class="pyramid-board" id="pyramidBoard"></div>
    </article>

    <section class="metric-grid az-block" id="metricGrid"></section>
    <p class="muted metric-note">${escapeHtml(guideOf(data, "metrics")?.purpose || "点指标查看算法说明")}</p>

    <div class="grid cols-2">
      <article class="card static az-block refable" data-ref='${jattr({
        ref_id: "radar-program",
        ref_type: "radar",
        title: "指标维度雷达",
        payload: {
          indicators: (filteredIndicators(data) || []).map((i) => ({
            clause_id: i.clause_id,
            title: i.title,
            avg_score: i.avg_score,
            verdict: i.verdict,
          })),
        },
      })}'>
        <button type="button" class="ref-add" data-ref-add>引用</button>
        ${blockHead(guideOf(data, "radar"), "指标维度雷达", "看短板集中在哪几条标准")}
        <div class="radar-box" id="radarBox"></div>
      </article>
      <article class="card static az-block refable" data-ref='${jattr({
        ref_id: "heatmap-program",
        ref_type: "heatmap",
        title: "课程×条款热力图",
        payload: { note: "可再 Alt+点单个格子引用", cols: (data.heatmap || {}).cols },
      })}'>
        <button type="button" class="ref-add" data-ref-add>引用整表</button>
        ${blockHead(guideOf(data, "heatmap"), "课程×条款热力图", "格底色=课程色，深浅=得分；Alt+点击单格可单独引用")}
        <div class="heat-wrap" id="heatWrap"></div>
        <div class="palette-legend" id="paletteLegend"></div>
      </article>
    </div>

    <article class="card static az-block" style="margin-top:14px">
      ${blockHead(guideOf(data, "courses"), "分课程证据卡片", "每课专属色 + 材料数量")}
      <div class="course-score-grid" id="courseCards"></div>
    </article>

    <article class="card static az-block" id="block-impact" style="margin-top:14px">
      <header class="block-head">
        <h3>补充材料影响（文件 → 工程标准）</h3>
        <p class="block-purpose">入库后在此查看：哪些文件命中哪些条款、分数升/降/持平，以及双条对比。选择课程后加载最近一次补充对比。</p>
      </header>
      <div class="impact-toolbar">
        <label>课程
          <select id="impactCourseSel">
            <option value="">— 选择课程 —</option>
            ${(data.courses || [])
              .map(
                (c) =>
                  `<option value="${c.course_id}" ${
                    (state.analyzeFocus.pyramidCourse || state.analyzeFocus.courseId) === c.course_id
                      ? "selected"
                      : ""
                  }>${escapeHtml(courseTeacherLabel(c))}</option>`
              )
              .join("")}
          </select>
        </label>
        <button type="button" class="btn tip" id="impactReload">刷新对比</button>
      </div>
      <div id="impactPanel"><p class="muted">请选择课程查看最近一次补充/重导的材料影响。</p></div>
    </article>

    <article class="card static az-block" style="margin-top:14px">
      ${blockHead(guideOf(data, "reasons"), "工程指标结果", "点开看跨课原因")}
      <div class="ind-list" id="indList"></div>
    </article>

    <article class="card static" style="margin-top:14px">
      <header class="block-head"><h3>优化方向（按权重）</h3>
      <p class="block-purpose">优先补权重大且证据不足的条款。</p></header>
      <div id="optList"></div>
    </article>

    <article class="card static az-block" id="block-mgmt" style="margin-top:14px">
      <header class="block-head"><h3>教学管理方案</h3>
      <p class="block-purpose">把优化建议落成「谁改、改什么、交什么、谁验收」。</p></header>
      <div id="mgmtPlan"></div>
    </article>
  `;

  $("backVerdict").onclick = () => {
    state.analyzeReveal = false;
    paintProgramAnalyze(data);
  };
  const re2 = $("reanalyzeBtn2");
  if (re2) re2.onclick = () => forceReanalyze();
  const courseFocus = state.analyzeFocus.pyramidCourse || state.analyzeFocus.courseId;
  const btnCourse = $("dlCoursePdf");
  if (courseFocus) {
    btnCourse.hidden = false;
    btnCourse.textContent = "下载本课 PDF";
    btnCourse.onclick = async () => {
      try {
        await downloadBinary(
          `/api/analyze/pdf/course?id=${encodeURIComponent(courseFocus)}`,
          `course_${courseFocus}.pdf`
        );
      } catch (err) {
        alert("下载本课 PDF 失败：" + err.message);
      }
    };
    const btnPack = $("dlEvidencePack");
    if (btnPack) {
      btnPack.hidden = false;
      btnPack.onclick = async () => {
        const c = (state.courses || []).find((x) => x.course_id === courseFocus);
        try {
          await downloadEvidencePack(courseFocus, c?.name || courseFocus);
        } catch (err) {
          await showAppDialog({
            title: "专家佐证包下载失败",
            message: err.message,
            confirmText: "知道了",
          });
        }
      };
    }
  }
  $("dlProgramPdf").onclick = async () => {
    try {
      await downloadBinary("/api/analyze/pdf/program", "00_program_summary.pdf");
    } catch (err) {
      alert("下载总册 PDF 失败：" + err.message);
    }
  };
  $("dlExportZip").onclick = async () => {
    try {
      await downloadBinary("/api/analyze/export.zip", "accreditation_pdf_bundle.zip");
    } catch (err) {
      alert("下载分册 ZIP 失败：" + err.message);
    }
  };

  bindAnalyzeFilter(data);
  renderCreditConstraints(data);
  renderPyramid(data, pyrCourse);
  renderMetrics(data);
  $("radarBox").innerHTML = radarSvg(filteredIndicators(data));
  renderHeatmap(data);
  renderPaletteLegend(data);
  renderCourseScoreCards(data);
  renderProgramIndicators(data);
  bindImpactPanel(data);
  $("optList").innerHTML = (data.optimize_priority || []).length
    ? `<ol class="opt-ol">${data.optimize_priority
        .map(
          (o) => withRef(
            {
              ref_id: `opt-${o.clause_id}`,
              ref_type: "optimize_item",
              title: `优化 ${o.clause_id} ${o.title || ""}`,
              clause_id: o.clause_id,
              payload: {
                clause_id: o.clause_id,
                title: o.title,
                weight: o.weight,
                courses: o.courses,
                actions: o.actions,
              },
            },
            `<strong>${o.clause_id} ${escapeHtml(o.title)}</strong>
          <div class="muted">权重 ${o.weight} · ${(o.courses || []).length} 门课</div>
          <div>${escapeHtml((o.actions || []).join("；"))}</div>`,
            { tag: "li", className: "opt-ref-item" }
          )
        )
        .join("")}</ol>`
    : `<div class="hint-box">暂无</div>`;
  renderMgmtPlan($("mgmtPlan"), data.mgmt_plan);
  bindAllRefs($("main"));
}

function renderPyramid(data, selectedCourseId) {
  const courses = visibleCourses(data);
  const L1 = courses.length
    ? courses
        .map((c) => {
          const dim = selectedCourseId && selectedCourseId !== c.course_id ? "dim" : "";
          const on = selectedCourseId === c.course_id ? "on" : "";
          const cc = scoreColor(c.attainment_index);
          return `<button type="button" class="pyr-chip ${dim} ${on} refable" data-cid="${c.course_id}" style="--cc:${cc}"
            data-ref='${jattr({
              ref_id: `pyr-course-${c.course_id}`,
              ref_type: "pyramid_course",
              title: c.course_name,
              course_id: c.course_id,
              payload: { course_id: c.course_id, course_name: c.course_name, attainment_index: c.attainment_index },
            })}'>
        <span class="dot"></span>${escapeHtml(c.course_name)}
        <em>${c.attainment_index ?? "—"}</em>
      </button>`;
        })
        .join("")
    : `<div class="hint-box">当前筛选下无课程，请调整上方课程筛选</div>`;

  let L2 = `<div class="hint-box">点击上层课程色块，展开该课条款层</div>`;
  let L3 = "";
  if (selectedCourseId) {
    const rep = (data.course_reports || []).find((r) => r.course_id === selectedCourseId);
    const color = scoreColor(rep?.stats?.attainment_index ?? rep?.conclusion?.attainment_index);
    if (rep) {
      L2 = (rep.indicators || [])
        .map(
          (ind) => `<button type="button" class="pyr-chip mid refable" data-cid="${selectedCourseId}" data-clause="${ind.clause_id}" style="--cc:${color};opacity:.85"
            data-ref='${jattr({
              ref_id: `pyr-ind-${selectedCourseId}-${ind.clause_id}`,
              ref_type: "pyramid_indicator",
              title: `${ind.clause_id} ${ind.title || ""}`,
              course_id: selectedCourseId,
              clause_id: ind.clause_id,
              payload: {
                clause_id: ind.clause_id,
                title: ind.title,
                score: ind.score,
                evidence_level: ind.evidence_level,
                headline: ind.headline,
              },
            })}'>
            ${ind.clause_id} ${escapeHtml(ind.title)}
            <em>${ind.evidence_level} · ${ind.score < 0 ? "—" : ind.score}</em>
          </button>`
        )
        .join("");
      const focusClause = state.analyzeFocus.clauseId;
      const ind = (rep.indicators || []).find((x) => x.clause_id === focusClause) || rep.indicators?.[0];
      if (ind) {
        L3 = (ind.reasons || [])
          .map(
            (r, i) => `<button type="button" class="pyr-chip leaf refable" data-cid="${selectedCourseId}" data-clause="${ind.clause_id}" data-ri="${i}" style="--cc:${color}"
              data-ref='${jattr({
                ref_id: `pyr-reason-${selectedCourseId}-${ind.clause_id}-${i}`,
                ref_type: "reason_card",
                title: `原因：${r.title}`,
                course_id: selectedCourseId,
                clause_id: ind.clause_id,
                payload: {
                  title: r.title,
                  detail: r.detail,
                  optimize: r.optimize,
                  evidence: r.evidence,
                  method: r.method,
                },
              })}'>
              原因${i + 1} · ${escapeHtml(r.title)}
            </button>`
          )
          .join("");
      }
    }
  }

  $("pyramidBoard").innerHTML = `
    <div class="pyr-level-label">L1 全部课程（专属色）· Alt+点击可引用</div>
    <div class="pyr-row wide scroll-y">${L1}</div>
    <div class="pyr-connector"></div>
    <div class="pyr-level-label">L2 条款指标</div>
    <div class="pyr-row scroll-y">${L2}</div>
    <div class="pyr-connector"></div>
    <div class="pyr-level-label">L3 原因（点进详情，一次一条）</div>
    <div class="pyr-row scroll-y">${L3 || `<div class="hint-box">先选课程与条款</div>`}</div>`;

  $("pyramidBoard").querySelectorAll("[data-cid]").forEach((btn) => {
    btn.addEventListener("click", (ev) => {
      if (ev.altKey || ev.target.closest("[data-ref-add]")) return;
      const cid = btn.dataset.cid;
      const clause = btn.dataset.clause;
      const ri = btn.dataset.ri;
      state.analyzeFocus.pyramidCourse = cid;
      if (clause) state.analyzeFocus.clauseId = clause;
      if (ri != null) {
        state.analyzeFocus.courseId = cid;
        state.analyzeFocus.clauseId = clause;
        state.analyzeFocus.reasonIdx = Number(ri);
        paintAnalyzeMain(data);
        return;
      }
      if (clause) {
        // stay on program view but expand L3
        paintProgramAnalyze(data);
        return;
      }
      state.analyzeFocus.pyramidCourse = cid;
      state.analyzeFocus.clauseId = null;
      paintProgramAnalyze(data);
    });
  });
  bindAllRefs($("pyramidBoard"));
}

function renderMgmtPlan(el, plan) {
  if (!el) return;
  if (!plan) {
    el.innerHTML = `<div class="hint-box">暂无管理方案（需先有优化建议）。</div>`;
    return;
  }
  const steps = plan.steps || [];
  const stepsHtml = steps.length
    ? `<ol class="mgmt-ol">${steps
        .map(
          (s) => withRef(
            {
              ref_id: `mgmt-${s.clause_id}-${s.seq}`,
              ref_type: "mgmt_step",
              title: `管理步骤 ${s.seq} · ${s.clause_id}`,
              clause_id: s.clause_id,
              payload: s,
            },
            `<div class="mgmt-step-head"><strong>${s.seq}. ${escapeHtml(s.clause_id)} ${escapeHtml(s.title || "")}</strong>
              <span class="badge">${escapeHtml(s.priority || "")}</span></div>
            <p><strong>谁改：</strong>${escapeHtml(s.owner || "")}</p>
            <p><strong>改什么：</strong>${escapeHtml(s.change_what || "")}</p>
            <p><strong>交付物：</strong>${escapeHtml(s.deliverable || "")}</p>
            <p><strong>验收：</strong>${escapeHtml(s.acceptance || "")}</p>
            <p class="muted"><strong>验收人：</strong>${escapeHtml(s.reviewer || "")}</p>`,
            { tag: "li", className: "mgmt-step" }
          )
        )
        .join("")}</ol>`
    : `<div class="hint-box">暂无优先整改步骤。</div>`;
  el.innerHTML = `
    <p>${escapeHtml(plan.headline || "")}</p>
    ${stepsHtml}
    <div class="hint-box" style="margin-top:12px"><strong>闭环：</strong>${escapeHtml(plan.close_loop || "")}</div>
    ${plan.out_of_scope_note ? `<p class="muted" style="margin-top:10px">${escapeHtml(plan.out_of_scope_note)}</p>` : ""}
  `;
  bindAllRefs(el);
}

function renderMetrics(data) {
  const st = data.stats || {};
  $("metricGrid").innerHTML = [
    { key: "attainment_index", val: st.attainment_index, unit: "" },
    { key: "support_coverage", val: st.support_coverage, unit: "%" },
    { key: "content_signal_rate", val: st.content_signal_rate, unit: "%" },
    { key: "e2_course_rate", val: st.e2_course_rate, unit: "%" },
  ]
    .map((m) => {
      const exp = (st.metric_explain || []).find((x) => x.key === m.key) || { name: m.key, how: "" };
      return withRef(
        {
          ref_id: `metric-${m.key}`,
          ref_type: "metric",
          title: exp.name || m.key,
          payload: { key: m.key, name: exp.name, value: m.val, unit: m.unit, how: exp.how },
        },
        `<div class="metric-name">${escapeHtml(exp.name)}</div>
        <div class="metric-val">${m.val ?? "—"}${m.unit}</div>
        <div class="metric-how">${escapeHtml(exp.how || "")}</div>`,
        { tag: "div", className: `metric-card ${scoreTone(m.val)}`, extraAttrs: `data-metric="${m.key}" role="button" tabindex="0"` }
      );
    })
    .join("");
  $("metricGrid").querySelectorAll("[data-metric]").forEach((btn) => {
    btn.addEventListener("click", (ev) => {
      if (ev.target.closest("[data-ref-add]") || ev.altKey) return;
      const exp = (st.metric_explain || []).find((x) => x.key === btn.dataset.metric);
      if (exp) alert(`${exp.name}\n\n${exp.how}`);
    });
  });
  bindAllRefs($("metricGrid"));
}

function renderPaletteLegend(data) {
  const legend = data.score_legend || [
    { label: "高 ≥75", color: "#2F6F4E" },
    { label: "中 55–74", color: "#B7791F" },
    { label: "偏低 35–54", color: "#C05621" },
    { label: "低 <35", color: "#9B2C2C" },
  ];
  $("paletteLegend").innerHTML =
    `<span class="muted">配色按课程总评分（达成指数）变化：</span>` +
    legend.map((c) => `<span class="pal-item"><i style="background:${c.color}"></i>${escapeHtml(c.label)}</span>`).join("");
}

function renderHeatmap(data) {
  const heat = data.heatmap;
  if (!heat) {
    $("heatWrap").innerHTML = `<div class="hint-box">无热力数据</div>`;
    return;
  }
  const cols = heat.cols || [];
  const rows = (heat.rows || []).filter((row) => isCourseVisible(row.id));
  if (!rows.length) {
    $("heatWrap").innerHTML = `<div class="hint-box">当前筛选下无课程行</div>`;
    return;
  }
  let html = `<table class="heat"><thead><tr><th>课程</th>${cols.map((c) => `<th>${c}</th>`).join("")}<th>达成</th></tr></thead><tbody>`;
  for (const row of rows) {
    html += `<tr><th class="heat-course"><i class="dot" style="background:${scoreColor(row.attainment)}"></i>${escapeHtml(row.label)}</th>`;
    for (const col of cols) {
      const cell = heat.cells[`${row.id}||${col}`] || {};
      const sc = cell.score;
      const colColor = scoreColor(sc);
      const label = sc == null || sc < 0 ? "—" : Math.round(sc);
      html += `<td class="heat-cell refable" data-cid="${row.id}" data-clause="${col}"
        data-ref='${jattr({
          ref_id: `heat-${row.id}-${col}`,
          ref_type: "heatmap_cell",
          title: `${row.label} × ${col}`,
          course_id: row.id,
          clause_id: col,
          payload: { course: row.label, course_id: row.id, clause_id: col, score: sc, attainment: row.attainment },
        })}'
        style="background:${colColor};color:#fff;font-weight:700" title="Alt+点击引用本格">${label}</td>`;
    }
    html += `<td class="heat-cell refable" data-cid="${row.id}"
      data-ref='${jattr({
        ref_id: `heat-${row.id}-att`,
        ref_type: "heatmap_cell",
        title: `${row.label} 达成`,
        course_id: row.id,
        payload: { course: row.label, attainment: row.attainment },
      })}'
      style="background:${scoreColor(row.attainment)};color:#fff;font-weight:700">${row.attainment ?? "—"}</td></tr>`;
  }
  html += `</tbody></table>`;
  $("heatWrap").innerHTML = html;
  $("heatWrap").querySelectorAll("[data-cid]").forEach((td) => {
    td.addEventListener("click", (ev) => {
      if (ev.altKey || ev.target.closest("[data-ref-add]")) return;
      if (!td.dataset.clause) return;
      state.analyzeFocus = {
        layer: "course",
        courseId: td.dataset.cid,
        clauseId: td.dataset.clause,
        reasonIdx: 0,
        pyramidCourse: td.dataset.cid,
      };
      state.analyzeReveal = true;
      paintAnalyzeMain(data);
    });
  });
  bindAllRefs($("heatWrap"));
}

function renderProgramIndicators(data) {
  $("indList").innerHTML =
    `<p class="viz-legend muted">条<strong>长度</strong>=均分；条<strong>颜色</strong>按分数档（绿≥75 / 黄55–74 / 橙35–54 / 红&lt;35）。右上角徽章是证据结论（E0/E1/E2 语义），与条颜色分开看。</p>` +
    (data.indicators || [])
      .map((ind) => {
        const pct = ind.avg_score == null ? 0 : Math.max(0, Math.min(100, ind.avg_score));
        const barTone = scoreTone(ind.avg_score);
        const badgeTone = verdictTone(ind.verdict);
        const barColor = scoreColor(ind.avg_score);
        return `<div class="ind-row ${barTone} refable" data-clause="${ind.clause_id}" role="button" tabindex="0"
          data-ref='${jattr({
            ref_id: `ind-${ind.clause_id}`,
            ref_type: "indicator_row",
            title: `${ind.clause_id} ${ind.title || ""}`,
            clause_id: ind.clause_id,
            payload: {
              avg_score: ind.avg_score,
              verdict: ind.verdict,
              counts: ind.counts,
              headline: ind.headline,
            },
          })}'>
        <button type="button" class="ref-add" data-ref-add title="加入对话引用">引用</button>
        <div class="ind-top">
          <strong>${ind.clause_id} ${escapeHtml(ind.title)}</strong>
          <span class="badge ${badgeTone}" title="证据结论（与条颜色无关）">${escapeHtml(ind.verdict)}</span>
        </div>
        <div class="muted" style="margin:4px 0 8px">权重 ${ind.weight} · 均分 ${ind.avg_score ?? "—"} · E0/E1/E2 = ${ind.counts.E0}/${ind.counts.E1}/${ind.counts.E2}</div>
        <div class="score-bar ${barTone}"><i style="width:${pct}%;background:${barColor}"></i></div>
        <p class="muted" style="margin-top:8px">${escapeHtml(ind.headline)}</p>
      </div>`;
      })
      .join("");
  $("indList").querySelectorAll("[data-clause]").forEach((btn) => {
    btn.addEventListener("click", (ev) => {
      if (ev.target.closest("[data-ref-add]")) return;
      const ind = data.indicators.find((x) => x.clause_id === btn.dataset.clause);
      showIndicatorDrillModal(ind);
    });
  });
  bindRefAddButtons($("indList"));
}

function renderCourseScoreCards(data) {
  const list = visibleCourses(data);
  if (!list.length) {
    $("courseCards").innerHTML = `<div class="hint-box">当前筛选下无课程</div>`;
    return;
  }
  $("courseCards").innerHTML = list
    .map((c) => {
      const tone = verdictTone(c.verdict);
      const att = c.attainment_index ?? c.stats?.attainment_index;
      const color = scoreColor(att);
      const inv = c.inventory_summary || {};
      const cas = c.content_audit_summary || {};
      return withRef(
        {
          ref_id: `course-card-${c.course_id}`,
          ref_type: "course_card",
          title: c.course_name,
          course_id: c.course_id,
          payload: {
            course_id: c.course_id,
            course_name: c.course_name,
            verdict: c.verdict,
            attainment_index: att,
            headline: c.headline,
            inventory: inv,
          },
        },
        `<div class="csc-top">
          <strong><i class="dot" style="background:${color}"></i> ${escapeHtml(c.course_name)}</strong>
          <span class="score-chip" style="background:${color};color:#fff">${att ?? "—"}</span>
        </div>
        <div class="muted">${escapeHtml(c.verdict)} · 实验 ${inv.experiments ?? "—"} · 文件 ${inv.files ?? "—"} · 正文实质均分 ${cas.avg_substance ?? "—"}</div>
        <div class="score-bar" style="margin-top:8px"><i style="width:${att ?? 0}%;background:${color}"></i></div>
        <p class="csc-line">${escapeHtml(c.headline)}</p>`,
        {
          tag: "div",
          className: `course-score-card ${tone}`,
          extraAttrs: `data-cid="${c.course_id}" role="button" tabindex="0" style="border-left-color:${color}"`,
        }
      );
    })
    .join("");
  $("courseCards").querySelectorAll("[data-cid]").forEach((el) => {
    el.addEventListener("click", async (ev) => {
      if (ev.altKey || ev.target.closest("[data-ref-add]")) return;
      state.analyzeFocus = {
        layer: "course",
        courseId: el.dataset.cid,
        clauseId: null,
        reasonIdx: 0,
        pyramidCourse: el.dataset.cid,
      };
      state.analyzeReveal = true;
      $("main").innerHTML = `<p class="muted">正在对该课关键文件做正文抽检（含 AI 质检，首次较慢）…</p>`;
      try {
        const deep = await api(`/api/analyze/course?id=${encodeURIComponent(el.dataset.cid)}&deep=1`);
        const idx = (state.analyzeData.course_reports || []).findIndex((r) => r.course_id === deep.course_id);
        if (idx >= 0) state.analyzeData.course_reports[idx] = deep;
        else (state.analyzeData.course_reports || []).push(deep);
        paintAnalyzeMain(state.analyzeData);
      } catch (err) {
        $("main").innerHTML = `<p class="muted">正文抽检失败：${escapeHtml(err.message)}；回退结构分析。</p>`;
        paintAnalyzeMain(state.analyzeData);
      }
    });
  });
  bindAllRefs($("courseCards"));
}

function paintCourseAnalyze(rep, programData) {
  const c = rep.conclusion;
  const st = rep.stats || {};
  const color = scoreColor(c.attainment_index ?? st.attainment_index);
  const tone = verdictTone(c.verdict);
  const focus = state.analyzeFocus;
  const ind =
    (rep.indicators || []).find((x) => x.clause_id === focus.clauseId) ||
    (rep.indicators || []).find((x) => x.status !== "未纳入") ||
    (rep.indicators || [])[0];
  if (ind && focus.clauseId !== ind.clause_id) {
    state.analyzeFocus.clauseId = ind.clause_id;
    state.analyzeFocus.reasonIdx = 0;
  }
  const reasons = ind?.reasons || [];
  const ridx = Math.min(state.analyzeFocus.reasonIdx || 0, Math.max(0, reasons.length - 1));
  state.analyzeFocus.reasonIdx = ridx;
  const reason = reasons[ridx];
  const inv = rep.inventory || {};
  const ca = rep.content_analysis || {};

  $("main").innerHTML = `
    <div class="analyze-toolbar">
      <button type="button" class="btn" id="backProg">← 全部课程</button>
      <span class="muted" style="margin-left:8px">点「引用」或 Alt+点击模块可加入助手</span>
    </div>
    ${withRef(
      {
        ref_id: `verdict-course-${rep.course_id}`,
        ref_type: "verdict",
        title: `结论：${c.verdict} · ${rep.course_name}`,
        course_id: rep.course_id,
        payload: {
          course_id: rep.course_id,
          course_name: rep.course_name,
          verdict: c.verdict,
          headline: c.headline,
          attainment_index: c.attainment_index ?? st.attainment_index,
        },
      },
      `<div>
        <div class="verdict-tag">${escapeHtml(c.verdict)}</div>
        <h2>${escapeHtml(c.headline)}</h2>
        <p class="muted" style="margin-top:8px;color:inherit;opacity:.9">${escapeHtml(rep.course_name)} · 内容解析模式：${escapeHtml(ca.mode || "")}</p>
      </div>
      ${ringSvg(c.attainment_index ?? st.attainment_index, tone, color)}`,
      { tag: "section", className: `verdict-banner ${tone}`, extraAttrs: `style="border-left:6px solid ${color}"` }
    )}

    <div id="courseHistDiff" class="card static hist-diff" style="margin:14px 0">
      <p class="muted">加载与上次补充对比…</p>
    </div>

    <div class="grid cols-2 course-mat-grid">
      ${withRef(
        {
          ref_id: `inventory-${rep.course_id}`,
          ref_type: "inventory",
          title: `${rep.course_name} · 材料构成`,
          course_id: rep.course_id,
          payload: {
            experiments: (inv.experiments || []).length,
            files: (inv.files || []).length,
            resources: (inv.resources || []).length,
            student_works: inv.student_works || 0,
          },
        },
        `<header class="block-head"><h3>本课材料构成</h3>
        <p class="block-purpose">环形图展示实验/文件/资源数量，证明解析覆盖了哪些实体。</p></header>
        ${donutSvg(
          [
            { label: "实验", value: (inv.experiments || []).length, color },
            { label: "文件", value: (inv.files || []).length, color: "#B8734A" },
            { label: "资源", value: (inv.resources || []).length, color: "#C4A35A" },
            { label: "学生产出", value: inv.student_works || 0, color: "#5B6B7D" },
          ],
          color
        )}`,
        { tag: "article", className: "card static" }
      )}
      <article class="card static audit-panel">
        <header class="block-head"><h3>正文抽检（防「虚胖」材料）</h3>
        <p class="block-purpose">读取具体 PDF/文档正文：实质分 vs 表面丰富度。每张卡可引用。</p></header>
        <div class="audit-scroll">${renderContentAudits(rep.content_audits || [], rep.course_id)}</div>
      </article>
    </div>

    <div class="grid cols-2" style="margin-top:14px">
      ${withRef(
        {
          ref_id: `exps-${rep.course_id}`,
          ref_type: "experiment_list",
          title: `${rep.course_name} · 实验清单`,
          course_id: rep.course_id,
          payload: { experiments: (inv.experiments || []).slice(0, 12) },
        },
        `<header class="block-head"><h3>具体实验清单</h3>
        <p class="block-purpose">精确到实验编号与名称。</p></header>
        <ul class="inv-list">${(inv.experiments || [])
          .slice(0, 12)
          .map((e) => `<li><code>${escapeHtml(e.code || "")}</code> ${escapeHtml(e.name)}</li>`)
          .join("") || "<li class='muted'>无</li>"}</ul>`,
        { tag: "article", className: "card static" }
      )}
      ${withRef(
        {
          ref_id: `files-${rep.course_id}`,
          ref_type: "file_list",
          title: `${rep.course_name} · 文件清单`,
          course_id: rep.course_id,
          payload: { files: (inv.files || []).slice(0, 10).map((f) => ({ name: f.name, evidence_code: f.evidence_code || f.entity_type })) },
        },
        `<header class="block-head"><h3>具体文件（节选）</h3>
        <p class="block-purpose">文件名级证据索引。</p></header>
        <ul class="inv-list files">${(inv.files || [])
          .slice(0, 10)
          .map((f) => `<li><span class="badge">${escapeHtml(f.evidence_code || f.entity_type || "file")}</span> ${escapeHtml(f.name)}</li>`)
          .join("") || "<li class='muted'>无</li>"}</ul>`,
        { tag: "article", className: "card static" }
      )}
    </div>

    <section class="metric-grid" style="margin-top:14px">
      ${(st.metric_explain || [])
        .slice(0, 4)
        .map((m) => {
          const val = st[m.key];
          return withRef(
            {
              ref_id: `metric-course-${rep.course_id}-${m.key}`,
              ref_type: "metric",
              title: `${rep.course_name} · ${m.name}`,
              course_id: rep.course_id,
              payload: { key: m.key, name: m.name, value: val, how: m.how },
            },
            `<div class="metric-name">${escapeHtml(m.name)}</div>
            <div class="metric-val">${val ?? "—"}</div>
            <div class="metric-how">${escapeHtml(m.how)}</div>`,
            { tag: "div", className: `metric-card ${scoreTone(val)}` }
          );
        })
        .join("")}
    </section>

    <article class="card static" style="margin-top:14px">
      <header class="block-head"><h3>本课条款得分</h3>
      <p class="block-purpose">点选条款后，下方只展开一条原因；芯片可「引用」。</p></header>
      <div class="ind-chips" id="indList"></div>
    </article>

    ${
      ind
        ? withRef(
            {
              ref_id: `clause-${rep.course_id}-${ind.clause_id}`,
              ref_type: "course_indicator",
              title: `${ind.clause_id} ${ind.title || ""}`,
              course_id: rep.course_id,
              clause_id: ind.clause_id,
              payload: {
                clause_id: ind.clause_id,
                title: ind.title,
                status: ind.status,
                score: ind.score,
                evidence_level: ind.evidence_level,
                headline: ind.headline,
                text: (ind.text || "").slice(0, 400),
              },
            },
            `<header class="block-head"><h3>当前条款：${ind.clause_id} ${escapeHtml(ind.title)}</h3>
      <p class="block-purpose">先看条款结论，再读标准原文摘要与原因链。</p></header>
            <div class="pill-row" style="margin-bottom:8px">
              <span class="badge ${verdictTone(ind.status)}">${escapeHtml(ind.status)}</span>
              <span class="badge lab">${ind.evidence_level} · ${levelLabel(ind.evidence_level)}</span>
              <span class="badge">分 ${ind.score < 0 ? "—" : ind.score}</span>
              <span class="badge">权重 ${ind.weight}</span>
            </div>
            <p>${escapeHtml(ind.headline)}</p>
            <div class="score-bar ${scoreTone(ind.score)}" style="margin:10px 0"><i style="width:${ind.score < 0 ? 0 : ind.score}%;background:${color}"></i></div>
            ${renderMiniViz(ind.viz)}
            <p class="muted" style="margin-top:8px"><strong>标准原文：</strong>${escapeHtml(ind.text || "")}</p>`,
            { tag: "article", className: "card static", extraAttrs: 'style="margin-top:14px"' }
          )
        : ""
    }

    <article class="card static" style="margin-top:14px" id="reasonAnchor">
      <header class="block-head"><h3>原因钻取（一次一条）</h3>
      <p class="block-purpose">含规则依据、具体实验/文件名、内容命中与优化动作。</p></header>
      ${
        reason
          ? withRef(
              {
                ref_id: `reason-${rep.course_id}-${ind.clause_id}-${ridx}`,
                ref_type: "reason_card",
                title: `原因：${reason.title}`,
                course_id: rep.course_id,
                clause_id: ind?.clause_id,
                payload: {
                  title: reason.title,
                  detail: reason.detail,
                  optimize: reason.optimize,
                  evidence: reason.evidence,
                  method: reason.method,
                  content_hits: reason.content_hits,
                },
              },
              `<div class="muted">原因 ${ridx + 1} / ${reasons.length} · 方法 ${escapeHtml(reason.method || "structure_rule")}</div>
              <h4 style="margin:6px 0;font-family:var(--display)">${escapeHtml(reason.title)}</h4>
              <p>${escapeHtml(reason.detail)}</p>
              ${renderContentHits(reason.content_hits)}
              ${reason.optimize ? `<div class="hint-box" style="margin-top:10px"><strong>优化：</strong>${escapeHtml(reason.optimize)}</div>` : ""}
              ${reason.evidence?.length ? `<div class="evidence-chips">${reason.evidence.map((e) => `<span class="chip">${escapeHtml(e)}</span>`).join("")}</div>` : ""}
              ${renderMiniViz(reason.viz)}
              <div style="display:flex;gap:8px;margin-top:12px">
                <button type="button" class="btn" id="prevReason" ${ridx <= 0 ? "disabled" : ""}>上一条</button>
                <button type="button" class="btn primary" id="nextReason" ${ridx >= reasons.length - 1 ? "disabled" : ""}>下一条</button>
              </div>`,
              { tag: "div", className: "reason-card", extraAttrs: `style="border-left:4px solid ${color}"` }
            )
          : `<div class="hint-box">暂无原因</div>`
      }
    </article>

    <article class="card static" style="margin-top:14px">
      <header class="block-head"><h3>优化方向</h3>
      <p class="block-purpose">按本课缺口给出可执行补齐建议；每条可引用。</p></header>
      ${(rep.optimize_priority || []).length
        ? `<ol class="opt-ol">${rep.optimize_priority
            .map((o) =>
              withRef(
                {
                  ref_id: `opt-course-${rep.course_id}-${o.clause_id}`,
                  ref_type: "optimize_item",
                  title: `优化 ${o.clause_id}`,
                  course_id: rep.course_id,
                  clause_id: o.clause_id,
                  payload: { clause_id: o.clause_id, actions: o.actions, title: o.title },
                },
                `<strong>${o.clause_id}</strong> ${escapeHtml((o.actions || []).join("；"))}`,
                { tag: "li", className: "opt-ref-item" }
              )
            )
            .join("")}</ol>`
        : `<div class="hint-box">暂无</div>`}
      <p class="muted" style="margin-top:10px">${escapeHtml(ca.note || "")}</p>
    </article>

    <article class="card static" style="margin-top:14px">
      <header class="block-head"><h3>教学管理方案</h3>
      <p class="block-purpose">针对本课优化建议：责任人、交付物与验收标准。</p></header>
      <div id="courseMgmtPlan"></div>
    </article>
  `;

  $("backProg").onclick = () => {
    state.analyzeFocus = { layer: "program", courseId: null, clauseId: null, reasonIdx: 0, pyramidCourse: rep.course_id };
    paintAnalyzeMain(programData);
  };

  $("indList").innerHTML = (rep.indicators || [])
    .map((x) => {
      const active = ind && x.clause_id === ind.clause_id ? "active" : "";
      return `<button type="button" class="ind-chip ${scoreTone(x.score)} ${active} refable" data-clause="${x.clause_id}" style="border-color:${color}"
        data-ref='${jattr({
          ref_id: `ind-chip-${rep.course_id}-${x.clause_id}`,
          ref_type: "course_indicator",
          title: `${x.clause_id} ${x.title || ""}`,
          course_id: rep.course_id,
          clause_id: x.clause_id,
          payload: {
            clause_id: x.clause_id,
            title: x.title,
            score: x.score,
            evidence_level: x.evidence_level,
            status: x.status,
            headline: x.headline,
          },
        })}'>
        <strong>${x.clause_id}</strong>
        <span>${x.score < 0 ? "—" : x.score}</span>
        <em>${x.evidence_level}</em>
      </button>`;
    })
    .join("");
  $("indList").querySelectorAll("[data-clause]").forEach((btn) => {
    btn.addEventListener("click", (ev) => {
      if (ev.altKey || ev.target.closest("[data-ref-add]")) return;
      state.analyzeFocus.clauseId = btn.dataset.clause;
      state.analyzeFocus.reasonIdx = 0;
      paintCourseAnalyze(rep, programData);
    });
  });

  const prev = $("prevReason");
  const next = $("nextReason");
  if (prev)
    prev.onclick = () => {
      state.analyzeFocus.reasonIdx = Math.max(0, ridx - 1);
      paintCourseAnalyze(rep, programData);
    };
  if (next)
    next.onclick = () => {
      state.analyzeFocus.reasonIdx = Math.min(reasons.length - 1, ridx + 1);
      paintCourseAnalyze(rep, programData);
    };

  const histBox = $("courseHistDiff");
  if (histBox) {
    api(`/api/analyze/history?course_id=${encodeURIComponent(rep.course_id)}`)
      .then((h) => {
        if (!histBox.isConnected) return;
        if (h.latest_diff) {
          histBox.outerHTML = renderHistoryDiffCard(h.latest_diff);
          bindAllRefs($("main"));
        } else
          histBox.innerHTML = `<h3>与上次对比</h3><p class="muted">尚无补充/重导对比。请在「课程入库」用补充材料导入后再看。</p>
            <p class="muted">历史快照 ${((h.snapshots || []).length)} 条。</p>`;
      })
      .catch(() => {
        if (histBox.isConnected)
          histBox.innerHTML = `<h3>与上次对比</h3><p class="muted">暂无法加载历史。</p>`;
      });
  }
  renderMgmtPlan($("courseMgmtPlan"), rep.mgmt_plan);
  bindAllRefs($("main"));
}

function renderContentAudits(audits, courseId) {
  if (!audits?.length) {
    return `<div class="hint-box">尚未抽检正文。进入本课会自动对大纲/指导书做正文质检。</div>`;
  }
  return audits
    .map((a, i) => {
      const sc = a.final_substance_score;
      const surf = a.superficial_richness;
      const tone = scoreTone(sc);
      const fid = a.file_id || a.entity_id || i;
      return withRef(
        {
          ref_id: `audit-${courseId || "c"}-${fid}`,
          ref_type: "content_audit",
          title: `抽检：${a.file_name || fid}`,
          course_id: courseId || null,
          payload: {
            file_name: a.file_name,
            verdict: a.verdict,
            substance: sc,
            superficial: surf,
            gap_note: a.gap_note,
            red_flags: (a.red_flags || []).slice(0, 4),
            quotes: (a.evidence_quotes || []).slice(0, 2),
          },
        },
        `<div class="csc-top"><strong>${escapeHtml(a.file_name || "")}</strong>
          <span class="badge">${escapeHtml(a.verdict || "")}</span></div>
        <div class="muted">抽取 ${(a.extract || {}).method || "—"} · ${(a.extract || {}).chars || 0} 字</div>
        <div class="viz-bars" style="margin-top:8px">
          <div class="viz-bar-row"><span>实质分</span><div class="score-bar ${tone}"><i style="width:${sc || 0}%;background:${scoreColor(sc)}"></i></div><strong>${sc ?? "—"}</strong></div>
          <div class="viz-bar-row"><span>表面丰富</span><div class="score-bar"><i style="width:${surf || 0}%;background:#5B6B7D"></i></div><strong>${surf ?? "—"}</strong></div>
        </div>
        ${a.gap_note ? `<div class="md-block" style="margin-top:6px">${renderMarkdownLite(a.gap_note)}</div>` : ""}
        ${(a.red_flags || []).length ? `<ul class="inv-list">${a.red_flags.slice(0, 4).map((f) => `<li>${escapeHtml(f)}</li>`).join("")}</ul>` : ""}
        ${(a.evidence_quotes || []).length ? `<p class="muted">摘录：${escapeHtml(a.evidence_quotes.slice(0, 2).join(" / "))}</p>` : ""}
        ${a.ai_error ? `<p class="muted">AI：${escapeHtml(a.ai_error)}</p>` : ""}`,
        { tag: "div", className: `audit-card ${tone}` }
      );
    })
    .join("");
}

/** 轻量 Markdown → HTML（先转义再排版，防 XSS） */
function renderMarkdownLite(src) {
  let s = String(src ?? "");
  s = escapeHtml(s);
  // code blocks
  s = s.replace(/```([\s\S]*?)```/g, (_, code) => `<pre class="md-pre"><code>${code.trim()}</code></pre>`);
  // headings
  s = s.replace(/^### (.+)$/gm, "<h4 class='md-h'>$1</h4>");
  s = s.replace(/^## (.+)$/gm, "<h3 class='md-h'>$1</h3>");
  s = s.replace(/^# (.+)$/gm, "<h3 class='md-h'>$1</h3>");
  // blockquote
  s = s.replace(/^&gt; (.+)$/gm, "<blockquote class='md-quote'>$1</blockquote>");
  // unordered lists (group consecutive lines)
  s = s.replace(/(?:^(?:[-*]|&bull;|•) (.+)$\n?)+/gm, (block) => {
    const items = block
      .trim()
      .split("\n")
      .map((line) => line.replace(/^(?:[-*]|&bull;|•) /, ""))
      .map((t) => `<li>${t}</li>`)
      .join("");
    return `<ul class="md-ul">${items}</ul>`;
  });
  // ordered lists
  s = s.replace(/(?:^\d+\. (.+)$\n?)+/gm, (block) => {
    const items = block
      .trim()
      .split("\n")
      .map((line) => line.replace(/^\d+\. /, ""))
      .map((t) => `<li>${t}</li>`)
      .join("");
    return `<ol class="md-ol">${items}</ol>`;
  });
  // inline
  s = s.replace(/`([^`]+)`/g, "<code class='md-code'>$1</code>");
  s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/(^|[^*])\*([^*]+)\*(?!\*)/g, "$1<em>$2</em>");
  // paragraphs: blank lines
  s = s
    .split(/\n{2,}/)
    .map((para) => {
      const t = para.trim();
      if (!t) return "";
      if (/^<(h[34]|ul|ol|pre|blockquote)/.test(t)) return t;
      return `<p class="md-p">${t.replace(/\n/g, "<br/>")}</p>`;
    })
    .join("");
  return s;
}

function renderContentHits(hits) {
  if (!hits?.length) return `<div class="hint-box" style="margin-top:8px">本条未命中文件名/实体名关键词（或本条款未映射）。</div>`;
  return `<div class="hit-list"><div class="muted">内容线索（实验/资源/文件名解析）</div>${hits
    .slice(0, 8)
    .map(
      (h) => `<div class="hit-item"><span class="badge">${escapeHtml(h.source)}</span>
      <strong>${escapeHtml(h.name)}</strong>
      <span class="muted">${escapeHtml((h.signals || []).join("、"))}</span></div>`
    )
    .join("")}</div>`;
}

function levelLabel(lv) {
  return { E0: "无法判定", E1: "支撑诊断", E2: "可谈达成" }[lv] || lv;
}

function renderMiniViz(viz) {
  if (!viz || !viz.type) return "";
  if (viz.type === "count") {
    const pct = viz.threshold ? Math.min(100, (100 * (viz.value || 0)) / Math.max(1, viz.threshold)) : 0;
    return `<div class="muted">${escapeHtml(viz.label || "")}: <strong>${viz.value}</strong>（门槛 ${viz.threshold ?? "—"}）</div>
      <div class="score-bar"><i style="width:${pct}%"></i></div>`;
  }
  if (viz.type === "bars" && viz.items) {
    const max = Math.max(1, ...viz.items.map((x) => x.v || 0));
    return `<div class="viz-bars">${viz.items
      .map(
        (it) => `<div class="viz-bar-row"><span>${escapeHtml(it.k)}</span>
        <div class="score-bar"><i style="width:${(100 * (it.v || 0)) / max}%"></i></div>
        <strong>${it.v}</strong></div>`
      )
      .join("")}</div>`;
  }
  if (viz.type === "gauge") {
    const sc = viz.score < 0 ? 0 : viz.score || 0;
    return `<div class="score-bar ${scoreTone(viz.score)}"><i style="width:${sc}%"></i></div>`;
  }
  if (viz.type === "course_scores" && viz.items) {
    return `<div class="viz-bars">${viz.items
      .slice(0, 12)
      .map((it) => {
        const sc = it.score < 0 || it.score == null ? 0 : it.score;
        return `<div class="viz-bar-row"><span>${escapeHtml(it.course)}</span>
          <div class="score-bar ${scoreTone(it.score)}"><i style="width:${sc}%"></i></div>
          <strong>${it.level}</strong></div>`;
      })
      .join("")}</div>`;
  }
  return "";
}

function showIndicatorDrillModal(ind) {
  if (!ind) return;
  const wrap = document.createElement("div");
  wrap.className = "modal-back";
  let idx = 0;
  const reasons = ind.courses
    ? ind.courses.map((c) => ({
        title: c.course_name,
        detail: c.headline,
        evidence: [`${c.evidence_level} / ${c.status}`],
        viz: { type: "gauge", score: c.score },
      }))
    : ind.reasons || [];
  const paint = () => {
    const r = reasons[idx];
    wrap.innerHTML = `<div class="modal">
      <h3>${ind.clause_id} ${escapeHtml(ind.title)}</h3>
      <p>${escapeHtml(ind.headline)}</p>
      <div class="score-bar ${scoreTone(ind.avg_score)}" style="margin:10px 0"><i style="width:${ind.avg_score ?? 0}%"></i></div>
      ${
        r
          ? `<div class="reason-card"><div class="muted">条目 ${idx + 1}/${reasons.length}</div>
            <h4>${escapeHtml(r.title)}</h4><p>${escapeHtml(r.detail)}</p>
            ${renderContentHits(r.content_hits)}
            ${renderMiniViz(r.viz)}</div>`
          : ""
      }
      <div style="display:flex;gap:8px;margin-top:12px;flex-wrap:wrap">
        <button type="button" class="btn" id="mPrev">上一条</button>
        <button type="button" class="btn primary" id="mNext">下一条</button>
        <button type="button" class="btn" id="mClose" style="margin-left:auto">关闭</button>
      </div>
    </div>`;
    wrap.querySelector("#mClose").onclick = () => wrap.remove();
    wrap.querySelector("#mPrev").onclick = () => {
      idx = Math.max(0, idx - 1);
      paint();
    };
    wrap.querySelector("#mNext").onclick = () => {
      idx = Math.min(reasons.length - 1, idx + 1);
      paint();
    };
  };
  document.body.appendChild(wrap);
  paint();
  wrap.addEventListener("click", (e) => {
    if (e.target === wrap) wrap.remove();
  });
}

/* ===== 从工程标准出发的关系图谱 ===== */
async function renderGraphHome() {
  $("workspace").classList.remove("solo");
  $("side").style.display = "";
  const labFirst = [...state.clauses]
    .filter((c) => c.level === 2)
    .sort((a, b) => Number(b.focus_lab) - Number(a.focus_lab) || a.clause_id.localeCompare(b.clause_id));
  if (!state.selectedClauseId) state.selectedClauseId = labFirst.find((c) => c.focus_lab)?.clause_id || labFirst[0]?.clause_id;

  $("side").innerHTML = `
    <h2>从标准出发</h2>
    <div class="hint-box" style="margin-bottom:10px">
      根节点是工程认证条款，向右展开：毕业要求 → 课程 → 实验 → 文件。
    </div>
    <input class="search" id="q" placeholder="筛选条款…" />
    <div id="nav"></div>`;

  const paintNav = (q = "") => {
    const list = labFirst.filter(
      (c) => !q || c.clause_id.includes(q) || (c.title || "").includes(q)
    );
    $("nav").innerHTML = list
      .map(
        (c) => `<button class="nav-item ${state.selectedClauseId === c.clause_id ? "active" : ""}" data-id="${c.clause_id}">
        ${c.clause_id} ${escapeHtml(c.title)}
        <span class="sub">${c.focus_lab ? "实验高相关 · 有数据概率高" : "通用条款 · 可能暂无课"}</span>
      </button>`
      )
      .join("");
    $("nav").querySelectorAll("[data-id]").forEach((b) =>
      b.addEventListener("click", async () => {
        state.selectedClauseId = b.dataset.id;
        paintNav($("q").value.trim());
        await paintGraphMain();
      })
    );
  };
  $("q").addEventListener("input", (e) => paintNav(e.target.value.trim()));
  paintNav();
  await paintGraphMain();
}

async function paintGraphMain() {
  const main = $("main");
  main.innerHTML = `<p class="muted">加载关系图谱…</p>`;
  const data = await api(`/api/graph?clause_id=${encodeURIComponent(state.selectedClauseId)}`);
  if (data.error) {
    main.innerHTML = `<p class="muted">${escapeHtml(data.error)}</p>`;
    return;
  }
  const cov = data.coverage || {};
  main.innerHTML = `
    <div class="head">
      <div>
        <h2>${escapeHtml(data.title)}</h2>
        <p class="muted" style="margin-top:6px">${escapeHtml(data.chain_legend || "认证根基在左，教学证据向右生长。")} 节点可引用。</p>
      </div>
      <button class="btn primary" id="openClause">打开条款详情</button>
    </div>
    <div class="graph-chain" aria-hidden="true">
      <b>主线</b>
      <span>标准</span><span>→</span><span>毕业要求</span><span>→</span>
      <span>技能</span><span>→</span><span>课程</span><span>→</span>
      <span>实验/知识点</span><span>→</span><span>资源/佐证</span>
    </div>
    ${withRef(
      {
        ref_id: `graph-cov-${data.clause_id}`,
        ref_type: "graph_coverage",
        title: `图谱覆盖 · ${data.clause_id}`,
        clause_id: data.clause_id,
        payload: {
          clause_id: data.clause_id,
          title: data.title,
          reason: cov.reason,
          has_teaching_links: cov.has_teaching_links,
          suggested: (data.suggested_clauses || []).slice(0, 6),
        },
      },
      `${escapeHtml(cov.reason || "")}
      ${
        !cov.has_teaching_links && data.suggested_clauses?.length
          ? `<div style="margin-top:8px">可先看：${data.suggested_clauses
              .slice(0, 6)
              .map((c) => `<button type="button" class="btn tip" data-tip="${c.clause_id}">${c.clause_id}</button>`)
              .join(" ")}</div>`
          : ""
      }`,
      {
        tag: "div",
        className: "hint-box",
        extraAttrs: `style="margin-bottom:12px;${cov.has_teaching_links ? "" : "border-color:#c98b4a;background:#fff7ef"}"`,
      }
    )}
    <p class="graph-scroll-hint">图谱较长（约 6 层链路）· 在下方灰框内左右拖动滚动条查看完整列</p>
    <div class="graph-board" id="graphBoard">${renderLayerGraph(data)}</div>
    ${
      data.standard_text
        ? withRef(
            {
              ref_id: `graph-std-${data.clause_id}`,
              ref_type: "standard_text",
              title: `标准原文 · ${data.clause_id}`,
              clause_id: data.clause_id,
              payload: { clause_id: data.clause_id, text: String(data.standard_text).slice(0, 800) },
            },
            `<h3>标准原文</h3><p>${escapeHtml(data.standard_text)}</p>`,
            { tag: "article", className: "card static", extraAttrs: 'style="margin-top:14px"' }
          )
        : ""
    }
  `;
  $("openClause").addEventListener("click", () =>
    replaceWith({ type: "clause", id: data.clause_id, label: data.title })
  );
  main.querySelectorAll("[data-tip]").forEach((b) =>
    b.addEventListener("click", async (ev) => {
      if (ev.altKey || ev.target.closest("[data-ref-add]")) return;
      state.selectedClauseId = b.dataset.tip;
      await renderGraphHome();
    })
  );
  main.querySelectorAll("[data-go]").forEach((el) =>
    el.addEventListener("click", (ev) => {
      if (ev.altKey || ev.target.closest("[data-ref-add]") || state.agentBoxing) return;
      const go = JSON.parse(el.dataset.go);
      // 技能/知识点/资源暂无独立详情页：点一下加入助手引用
      if (["skill", "knowledge", "resource"].includes(go.type)) {
        try {
          if (el.dataset.ref) addAgentRef(JSON.parse(el.dataset.ref));
        } catch (_) {}
        return;
      }
      openNode(go);
    })
  );
  bindAllRefs(main);
}

function renderLayerGraph(data) {
  const layers = data.layers || [];
  const clauseId = data.clause_id || state.selectedClauseId || "clause";
  return `<div class="rel-graph">${layers
    .map(
      (lv) => `<section class="rel-col">
      <header>
        <span class="badge accent">L${lv.layer}</span>
        <strong>${escapeHtml(lv.title)}</strong>
        <span class="muted">${escapeHtml(lv.hint || "")}</span>
      </header>
      <div class="rel-nodes">
        ${
          (lv.nodes || []).length
            ? lv.nodes
                .slice(0, lv.layer >= 3 ? 18 : 20)
                .map((n) => {
                  const go = { type: n.type, id: n.id, label: n.label };
                  return `<button type="button" class="rel-node t-${n.type} refable" data-go='${jattr(go)}'
              data-ref='${jattr({
                ref_id: `graph-node-${clauseId}-L${lv.layer}-${n.type}-${n.id}`,
                ref_type: "graph_node",
                title: `${n.type}: ${n.label}`,
                clause_id: clauseId,
                course_id: n.type === "course" ? n.id : null,
                payload: {
                  layer: lv.layer,
                  layer_title: lv.title,
                  node_type: n.type,
                  node_id: n.id,
                  label: n.label,
                  clause_id: clauseId,
                },
              })}'>
              <span class="ref-add" data-ref-add title="加入对话引用">引用</span>
              <span class="k">${escapeHtml(n.type)}</span>
              <span class="v">${escapeHtml(n.label)}</span>
            </button>`;
                })
                .join("")
            : `<div class="hint-box">本层空</div>`
        }
      </div>
    </section>`
    )
    .join('<div class="rel-arrow" aria-hidden="true">→</div>')}</div>`;
}

/* ===== 课程金字塔 ===== */
async function renderPyramidHome() {
  $("workspace").classList.remove("solo");
  $("side").style.display = "";
  try {
    const courses = await api("/api/courses");
    state.courses = courses.items || [];
  } catch (_) {}
  $("side").innerHTML = `
    <h2>课程</h2>
    <input class="search" id="q" placeholder="筛选…" />
    <div id="nav"></div>
    <div class="hint-box" style="margin-top:12px">
      点对象进入详情。详情页分两栏：<br/>
      <strong>认证侧</strong>（标准/毕业要求）<br/>
      <strong>教学侧</strong>（课程/实验/文件）
    </div>`;
  const paintNav = (q = "") => {
    const list = state.courses.filter((c) => !q || c.name.includes(q) || (c.course_code || "").includes(q));
    $("nav").innerHTML = list
      .map(
        (c) => `<button class="nav-item ${state.selectedCourseId === c.course_id ? "active" : ""}" data-id="${c.course_id}">
      ${escapeHtml(c.name)}<span class="sub">${escapeHtml(
          c.teacher_names || (c.teachers || []).map((t) => t.display_name || t.username).join("、") || "未分配教师"
        )} · ${c.course_code || "无代码"} · 实验 ${c.experiment_count ?? 0}</span></button>`
      )
      .join("");
    $("nav").querySelectorAll("[data-id]").forEach((b) =>
      b.addEventListener("click", async () => {
        state.selectedCourseId = b.dataset.id;
        paintNav($("q").value.trim());
        await paintPyramidMain();
      })
    );
  };
  $("q").addEventListener("input", (e) => paintNav(e.target.value.trim()));
  paintNav();
  await paintPyramidMain();
}

async function paintPyramidMain() {
  const main = $("main");
  if (!state.selectedCourseId) {
    main.innerHTML = `<p class="muted">请选择课程</p>`;
    return;
  }
  main.innerHTML = `<p class="muted">加载…</p>`;
  const data = await api(`/api/courses/${encodeURIComponent(state.selectedCourseId)}`);
  state.courseDetail = data;
  const c = data.course;
  const layers = [
    { key: "experiments", label: "实验项目", count: data.experiments.length, standard: "4.4.4" },
    { key: "resources", label: "教学资源", count: data.resources.length, standard: "4.6.1" },
    { key: "works", label: "学生产出", count: data.student_works.length, standard: "4.1.3" },
    { key: "artifacts", label: "佐证文件", count: data.artifacts.length, standard: "证据" },
  ];
  const items = layerItems(data, state.openLayer);

  main.innerHTML = `
    <div class="head">
      <div>
        <h2>${escapeHtml(c.name)}</h2>
        <p class="muted" style="margin-top:6px">概览：金字塔 + 矩阵。专家组要材料时下「专家佐证包」（含人员、提交/批改、入库与分数变化）。</p>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button class="btn primary" id="dlEvidencePackHome">下载专家佐证包</button>
        <button class="btn tip" id="dlCoursePkg">下载本课资料 ZIP</button>
        <button class="btn primary" id="openCourse">打开本课程详情</button>
      </div>
    </div>
    <div class="pyramid">
      <div class="pyr-level">
        ${withRef(
          {
            ref_id: `pyr-home-course-${c.course_id}`,
            ref_type: "pyramid_course",
            title: `课程：${c.name}`,
            course_id: c.course_id,
            payload: {
              course_id: c.course_id,
              course_name: c.name,
              course_code: c.course_code,
              layer_counts: Object.fromEntries(layers.map((l) => [l.key, l.count])),
            },
          },
          `${escapeHtml(c.name)}<span class="k" style="display:block;margin-top:4px">第一级 · 课程</span>`,
          { tag: "div", className: "pyr-node course-node" }
        )}
      </div>
      <div class="pyr-connector"></div>
      <div class="pyr-level">
        ${layers
          .map((l) =>
            withRef(
              {
                ref_id: `pyr-home-layer-${c.course_id}-${l.key}`,
                ref_type: "pyramid_layer",
                title: `${c.name} · ${l.label}`,
                course_id: c.course_id,
                payload: { layer: l.key, label: l.label, count: l.count, standard: l.standard },
              },
              `<span class="k">第二级 · ${l.standard}</span><span class="v">${l.label}</span>
          <span class="k" style="margin-top:4px">${l.count} 项</span>`,
              {
                tag: "div",
                className: `pyr-node ${state.openLayer === l.key ? "active" : ""}`,
                extraAttrs: `data-open="${l.key}"`,
              }
            )
          )
          .join("")}
      </div>
      <div class="pyr-connector"></div>
      <div class="pyr-level pyr-level-scroll">
        ${
          items.length
            ? items
                .map((it) =>
                  withRef(
                    {
                      ref_id: `pyr-home-item-${it.type}-${it.id}`,
                      ref_type: "pyramid_item",
                      title: `${it.type}: ${it.label}`,
                      course_id: c.course_id,
                      payload: { type: it.type, id: it.id, label: it.label, layer: state.openLayer },
                    },
                    `<span class="k">第三级</span><span class="v">${escapeHtml(it.label)}</span>`,
                    {
                      tag: "div",
                      className: "pyr-node",
                      extraAttrs: `data-open-node='${jattr(it)}'`,
                    }
                  )
                )
                .join("")
            : `<div class="hint-box">本层缺失</div>`
        }
      </div>
    </div>
    ${withRef(
      {
        ref_id: `pyr-home-matrix-${c.course_id}`,
        ref_type: "support_matrix",
        title: `${c.name} · 支撑矩阵`,
        course_id: c.course_id,
        payload: {
          course_id: c.course_id,
          experiment_count: (data.experiments || []).length,
          note: "有 ● 表示实验已映射条款",
        },
      },
      `<h3>支撑矩阵</h3>
      <p class="muted">有 ● 的条款才表示本课实验已映射；点 ● 打开对应实验。可整体引用本矩阵。</p>
      ${courseMatrix(data)}`,
      { tag: "article", className: "card static", extraAttrs: 'style="margin-top:16px"' }
    )}
  `;

  $("openCourse").addEventListener("click", () => replaceWith({ type: "course", id: c.course_id, label: c.name }));
  $("dlEvidencePackHome")?.addEventListener("click", async () => {
    const btn = $("dlEvidencePackHome");
    const old = btn.textContent;
    btn.disabled = true;
    btn.textContent = "打包中…";
    try {
      await downloadEvidencePack(c.course_id, c.name);
    } catch (err) {
      await showAppDialog({ title: "专家佐证包下载失败", message: err.message, confirmText: "知道了" });
    } finally {
      btn.disabled = false;
      btn.textContent = old;
    }
  });
  $("dlCoursePkg")?.addEventListener("click", async () => {
    const btn = $("dlCoursePkg");
    const old = btn.textContent;
    btn.disabled = true;
    btn.textContent = "打包中…";
    try {
      await downloadBinary(
        data.package_zip_url || `/api/courses/${encodeURIComponent(c.course_id)}/package.zip`,
        `${c.name || c.course_id}_课程资料包.zip`
      );
    } catch (err) {
      alert("下载失败：" + err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = old;
    }
  });
  main.querySelectorAll("[data-open]").forEach((el) =>
    el.addEventListener("click", (ev) => {
      if (ev.altKey || ev.target.closest("[data-ref-add]") || state.agentBoxing) return;
      state.openLayer = el.dataset.open;
      paintPyramidMain();
    })
  );
  main.querySelectorAll("[data-open-node]").forEach((el) =>
    el.addEventListener("click", (ev) => {
      if (ev.altKey || ev.target.closest("[data-ref-add]") || state.agentBoxing) return;
      openNode(JSON.parse(el.dataset.openNode));
    })
  );
  main.querySelectorAll("[data-cell]").forEach((el) =>
    el.addEventListener("click", (ev) => {
      if (ev.altKey || ev.target.closest("[data-ref-add]") || state.agentBoxing) return;
      const cell = JSON.parse(el.dataset.cell);
      openNode({ type: "experiment", id: cell.expId, label: cell.expLabel });
    })
  );
  bindAllRefs(main);
}

function layerItems(data, layer) {
  if (layer === "experiments")
    return data.experiments.map((e) => ({ type: "experiment", id: e.experiment_id, label: `${e.code || ""} ${e.name}`.trim() }));
  if (layer === "resources")
    return data.resources.map((r) => ({ type: "resource", id: r.resource_id, label: r.name }));
  if (layer === "works")
    return data.student_works.map((w) => ({ type: "student_work", id: w.work_id, label: w.student_label || "anon" }));
  if (layer === "artifacts")
    return data.artifacts.map((a) => ({
      type: "artifact",
      id: a.artifact_id || a.storage_path,
      label: a.file_name,
      download_url: a.download_url || (a.artifact_id ? `/api/artifacts/${a.artifact_id}/file` : ""),
    }));
  return [];
}

function courseMatrix(data) {
  const exps = data.experiments || [];
  if (!exps.length) return `<p class="muted">无实验</p>`;
  const clauses = new Set(["4.3.4", "4.3.5"]);
  const cell = {};
  for (const r of data.relations || []) {
    if (r.relation_type !== "EXP_SUPPORTS_INDICATOR" || !r.bind_clause) continue;
    clauses.add(r.bind_clause);
    cell[`${r.from_id}||${r.bind_clause}`] = 1;
  }
  const cols = [...clauses].sort();
  return `<div class="matrix-wrap"><table class="matrix">
    <thead><tr><th class="rowhead">实验</th>${cols.map((c) => `<th>${c}</th>`).join("")}</tr></thead>
    <tbody>${exps.map((e) => {
      const expLabel = `${e.code || ""} ${e.name}`.trim();
      return `<tr><td class="rowhead">${escapeHtml(expLabel)}</td>${cols.map((cl) => {
        if (!cell[`${e.experiment_id}||${cl}`]) return `<td class="miss">·</td>`;
        return `<td class="hit" data-cell='${jattr({ expId: e.experiment_id, expLabel })}'>●</td>`;
      }).join("")}</tr>`;
    }).join("")}</tbody></table></div>`;
}

/* ===== 详情页 ===== */
async function renderTracePage() {
  $("workspace").classList.add("solo");
  $("side").style.display = "none";
  const main = $("main");
  const cur = state.path[state.path.length - 1];
  main.innerHTML = `<p class="muted">加载…</p>`;

  const key = `${cur.type}:${cur.id}`;
  let view = state.viewCache[key];
  if (!view) {
    view = await api(`/api/entity?type=${encodeURIComponent(cur.type)}&id=${encodeURIComponent(cur.id)}`);
    state.viewCache[key] = view;
  }

  const authSide = sideList(view.to_standard, view.upward);
  const teachSide = sideList(view.to_teaching, view.downward);
  const cov = view.coverage;

  main.innerHTML = `
    <div class="head">
      <div>
        <div class="pill-row" style="margin-bottom:8px">
          <span class="badge accent">${escapeHtml(view.kind)}</span>
          <span class="badge">${escapeHtml(view.layer_name || "")}</span>
          ${view.clause_id ? `<span class="badge lab">${escapeHtml(view.clause_id)}</span>` : ""}
        </div>
        <h2>${escapeHtml(view.title)}</h2>
      </div>
      ${
        cur.type === "artifact"
          ? `<button type="button" class="btn primary" id="dlArtifactFile">下载此文件</button>`
          : cur.type === "course"
            ? `<div style="display:flex;gap:8px;flex-wrap:wrap">
                <button type="button" class="btn primary" id="dlEvidencePackTrace">下载专家佐证包</button>
                <button type="button" class="btn tip" id="dlCoursePkgTrace">下载本课资料 ZIP</button>
              </div>`
            : ""
      }
    </div>

    <div class="what"><strong>这是什么：</strong>${escapeHtml(view.what || "")}</div>

    ${
      cov
        ? `<div class="hint-box" style="margin-bottom:12px;${cov.has_teaching_links ? "" : "border-color:#c98b4a;background:#fff7ef"}">
        <strong>教学映射情况：</strong>${escapeHtml(cov.reason || "")}<br/>
        毕业要求 ${cov.gr_count ?? 0} · 课程 ${cov.course_count ?? 0} · 实验 ${cov.experiment_count ?? 0}
        ${!cov.has_hard_links ? "<br/>提示：没有硬映射不等于网站坏了，而是这类条款还没有对应实验材料入库。" : ""}
      </div>`
        : ""
    }

    ${view.standard_text ? `<article class="card static"><h3>标准/能力表述</h3><p>${escapeHtml(view.standard_text)}</p></article>` : ""}

    ${
      view.fields?.length
        ? `<article class="card static" style="margin-top:12px"><h3>补充信息</h3>
           <dl class="kv">${view.fields.map((f) => `<dt>${escapeHtml(f.label)}</dt><dd>${escapeHtml(f.value)}</dd>`).join("")}</dl></article>`
        : ""
    }

    <article class="card static" style="margin-top:12px">
      <h3>上下文金字塔</h3>
      ${renderMiniPyramid(view.pyramid_levels || [])}
    </article>

    ${view.matrix ? `<article class="card static" style="margin-top:12px"><h3>支撑矩阵</h3>${renderMatrix(view.matrix)}</article>` : ""}

    <div class="grid cols-2 side-assoc" style="margin-top:12px">
      <article class="card static side-panel">
        <h3>认证侧关联（标准 / 同章条款 / 毕业要求）</h3>
        <p class="muted" style="margin-bottom:8px">用来理解「对应哪条认证要求」。</p>
        <div class="side-scroll">${renderCards(authSide)}</div>
      </article>
      <article class="card static side-panel">
        <h3>教学侧关联（课程 / 实验 / 文件）</h3>
        <p class="muted" style="margin-bottom:8px">用来查看「哪些课/实验与它有关」。</p>
        <div class="side-scroll">${renderCards(teachSide)}</div>
      </article>
    </div>
  `;

  main.querySelectorAll("[data-go]").forEach((el) => {
    el.addEventListener("click", () => openNode(JSON.parse(el.dataset.go)));
  });
  main.querySelectorAll("[data-mx]").forEach((el) => {
    el.addEventListener("click", () => {
      const mx = JSON.parse(el.dataset.mx);
      openNode({ type: "experiment", id: mx.rowId, label: mx.rowLabel });
    });
  });
  $("dlArtifactFile")?.addEventListener("click", async () => {
    try {
      await downloadBinary(
        `/api/artifacts/${encodeURIComponent(cur.id)}/file`,
        cur.label || "artifact.bin"
      );
    } catch (err) {
      alert("下载失败：" + err.message);
    }
  });
  $("dlEvidencePackTrace")?.addEventListener("click", async () => {
    try {
      await downloadEvidencePack(cur.id, cur.label);
    } catch (err) {
      await showAppDialog({ title: "专家佐证包下载失败", message: err.message, confirmText: "知道了" });
    }
  });
  $("dlCoursePkgTrace")?.addEventListener("click", async () => {
    try {
      await downloadBinary(
        `/api/courses/${encodeURIComponent(cur.id)}/package.zip`,
        `${cur.label || cur.id}_课程资料包.zip`
      );
    } catch (err) {
      alert("下载失败：" + err.message);
    }
  });
}

function renderMiniPyramid(levels) {
  if (!levels.length) return `<p class="muted">无</p>`;
  return `<div class="pyramid">${levels
    .map((lv, i) => {
      const nodes = (lv.nodes || []).slice(0, 12);
      const isCurrent = String(lv.title || "").includes("当前");
      const body = nodes.length
        ? nodes
            .map((n) => {
              const cls = [
                "pyr-node",
                n.type === "course" ? "course-node" : "",
                isCurrent || n.kind === "当前" ? "active" : "",
              ]
                .filter(Boolean)
                .join(" ");
              return `<div class="${cls}" data-go='${jattr(n)}'>
          <span class="k">${escapeHtml(n.kind || n.type || "")}</span>
          <span class="v">${escapeHtml(n.label)}</span>
        </div>`;
            })
            .join("")
        : `<div class="hint-box">本层暂无节点</div>`;
      const connector = i < levels.length - 1 ? `<div class="pyr-connector" aria-hidden="true"></div>` : "";
      return `<div class="pyr-band">
        <div class="pyr-band-title">${escapeHtml(lv.title)}</div>
        <div class="pyr-level">${body}</div>
      </div>${connector}`;
    })
    .join("")}</div>`;
}

function renderMatrix(m) {
  if (!m?.rows?.length || !m?.cols?.length) return `<p class="muted">无矩阵</p>`;
  return `<div class="matrix-wrap"><table class="matrix">
    <thead><tr><th class="rowhead">${escapeHtml(m.row_header || "")}</th>
      ${m.cols.map((c) => `<th>${escapeHtml(c)}</th>`).join("")}</tr></thead>
    <tbody>${m.rows.map((row) => `<tr><td class="rowhead">${escapeHtml(row.label)}</td>${m.cols.map((col) => {
      const s = m.cells?.[`${row.id}||${col}`];
      if (!s) return `<td class="miss">·</td>`;
      return `<td class="hit" data-mx='${jattr({ rowId: row.id, rowLabel: row.label, colId: col })}'>●</td>`;
    }).join("")}</tr>`).join("")}</tbody></table></div>`;
}

function renderCards(nodes) {
  if (!nodes?.length) return `<div class="hint-box">暂无关联项</div>`;
  return `<div class="grid">${nodes.slice(0, 30).map((n) => `
    <div class="card" data-go='${jattr(n)}'>
      <div class="badge">${escapeHtml(n.kind || n.type)}</div>
      <h3 style="margin-top:8px">${escapeHtml(n.label)}</h3>
      <p>${escapeHtml(n.hint || "")}</p>
    </div>`).join("")}</div>`;
}

/* ===== 其它首页 ===== */
function renderGrsHome() {
  $("workspace").classList.remove("solo");
  $("side").style.display = "";
  $("side").innerHTML = `<h2>毕业要求</h2><div class="hint-box">点开后可看认证侧标准原文，以及教学侧支撑课程/实验。</div>`;
  $("main").innerHTML = `<div class="head"><h2>11 条毕业要求</h2></div>
    <div class="grid cols-2">${state.grs.map((g) => `
      <div class="card" data-go='${jattr({ type: "gr", id: g.gr_id, label: `${g.clause_id} ${g.title}` })}'>
        <span class="badge accent">${g.clause_id}</span>
        <h3 style="margin-top:8px">${escapeHtml(g.title)}</h3>
        <p>${escapeHtml((g.statement || "").slice(0, 72))}…</p>
      </div>`).join("")}</div>`;
  bindGo($("main"));
}

function renderClausesHome() {
  $("workspace").classList.remove("solo");
  $("side").style.display = "";
  const chapters = [...new Set(state.clauses.filter((c) => c.level === 1).map((c) => c.chapter))];
  let chap = chapters[0];
  const paint = () => {
    $("side").innerHTML = `<h2>标准章节</h2>` +
      chapters.map((ch) => `<button class="nav-item ${chap === ch ? "active" : ""}" data-ch="${ch}">${ch}</button>`).join("") +
      `<div class="hint-box" style="margin-top:12px">
        点条款看「有没有课在支撑它」。<br/>
        如 4.1.2 可能暂无课程映射（会说明原因）；<br/>
        4.3.4 / 4.4.4 等通常有实验数据。
      </div>`;
    $("side").querySelectorAll("[data-ch]").forEach((b) =>
      b.addEventListener("click", () => {
        chap = b.dataset.ch;
        paint();
      })
    );
    const kids = state.clauses.filter((c) => c.level === 2 && c.chapter === chap);
    $("main").innerHTML = `<div class="head"><h2>${chap}</h2></div><div class="grid">${kids.map((c) => `
      <div class="card" data-go='${jattr({ type: "clause", id: c.clause_id, label: `${c.clause_id} ${c.title}` })}'>
        <span class="badge accent">${c.clause_id}</span>
        ${c.focus_lab ? `<span class="badge lab">实验高相关</span>` : `<span class="badge">通用</span>`}
        <h3 style="margin-top:8px">${escapeHtml(c.title)}</h3>
        <p>${escapeHtml((c.text || "").slice(0, 90))}…</p>
      </div>`).join("")}</div>`;
    bindGo($("main"));
  };
  paint();
}

function renderSchemaHome() {
  $("workspace").classList.add("solo");
  $("side").style.display = "none";
  $("main").innerHTML = `<div class="head"><h2>库表地图</h2></div>
    <div class="grid cols-3">${state.schema.map((t) => `
      <div class="map-node" data-go='${jattr({ type: "table", id: t.name, label: `表 ${t.name}` })}'>
        <div class="std">标准 ${escapeHtml(t.standard)}</div>
        <h3 style="margin:0 0 6px;font-family:var(--display)">${escapeHtml(t.name)}</h3>
        <p class="muted">${escapeHtml(t.meaning)}</p>
        <div class="badge" style="margin-top:8px">${t.row_count} 条</div>
      </div>`).join("")}</div>`;
  bindGo($("main"));
}

async function renderArtifactsHome() {
  $("workspace").classList.remove("solo");
  $("side").style.display = "";
  $("side").innerHTML = `<h2>佐证材料</h2><div id="nav"></div>`;
  const data = await api("/api/artifacts");
  const byCode = {};
  for (const a of data.items) (byCode[a.evidence_code || "未分类"] ||= []).push(a);
  const codes = Object.keys(byCode);
  let cur = codes[0];
  const paint = () => {
    $("nav").innerHTML = codes.map((c) => `<button class="nav-item ${cur === c ? "active" : ""}" data-c="${c}">${c}<span class="sub">${byCode[c].length}</span></button>`).join("");
    $("nav").querySelectorAll("[data-c]").forEach((b) => b.addEventListener("click", () => { cur = b.dataset.c; paint(); }));
    $("main").innerHTML = `<div class="head"><h2>${escapeHtml(cur)}</h2></div><div class="grid">${byCode[cur].slice(0, 40).map((a) => `
      <div class="card">
        <h3>${escapeHtml(a.file_name)}</h3><p class="muted">${escapeHtml(a.storage_path)}</p>
        <div style="display:flex;gap:8px;margin-top:10px;flex-wrap:wrap">
          <button type="button" class="btn tip" data-go='${jattr({ type: "artifact", id: a.artifact_id || a.storage_path, label: a.file_name })}'>查看详情</button>
          <button type="button" class="btn primary" data-dl-art="${escapeHtml(a.artifact_id || "")}" data-name="${escapeHtml(a.file_name)}">下载文件</button>
        </div>
      </div>`).join("")}</div>`;
    bindGo($("main"));
    $("main").querySelectorAll("[data-dl-art]").forEach((btn) => {
      btn.addEventListener("click", async (ev) => {
        ev.stopPropagation();
        if (!btn.dataset.dlArt) return;
        try {
          await downloadBinary(
            `/api/artifacts/${encodeURIComponent(btn.dataset.dlArt)}/file`,
            btn.dataset.name || "file.bin"
          );
        } catch (err) {
          alert("下载失败：" + err.message);
        }
      });
    });
  };
  paint();
}

async function renderHandbookHome() {
  $("workspace").classList.add("solo");
  $("side").style.display = "none";
  $("main").innerHTML = `<div class="handbook-panel"><p class="muted">正在加载使用说明…</p></div>`;
  try {
  const data = await api("/api/handbook?role=accred");
  const toc = data.toc || [];
  const md = data.markdown || "";
  const HB = window.AAHandbook;
  if (!HB) throw new Error("handbook.js 未加载");
  $("main").innerHTML = `
      <div class="handbook-panel">
        <div class="handbook-head">
          <div>
            <h2>${escapeHtml(data.title || "认证端 · 使用说明")}</h2>
            <p class="muted">${escapeHtml(
              data.note || "仅认证端操作说明。左侧目录可跳转；支持引用/框选章节后向助手提问。"
            )}</p>
          </div>
          <div class="handbook-actions">
            <a class="btn tip" href="/api/handbook.html?role=accred" target="_blank">新窗口打开</a>
            <button type="button" class="btn tip" id="hbBoxMode">引用/框选模式</button>
            <button type="button" class="btn tip" id="hbAsk">问认证助手</button>
          </div>
        </div>
        <div class="handbook-layout">
          <nav class="handbook-toc card" id="hbToc">
            <strong>目录</strong>
            <p class="muted small" style="margin:6px 0 0">点击条目跳转到正文；框选模式下可引用章节。</p>
            <ul>${HB.renderTocHtml(toc)}</ul>
          </nav>
          <article class="handbook-body card" id="hbBody">${HB.renderMarkdown(md, {
            wrapSection: (inner, meta) => {
              if (meta.index < 0) {
                return withRef(
                  {
                    ref_id: "handbook-preamble",
                    ref_type: "handbook_section",
                    title: "使用说明 · 前言",
                    payload: {
                      title: "前言",
                      text: meta.text,
                      source: "docs/handbook/使用手册.md",
                    },
                  },
                  inner,
                  { className: "hb-sec" }
                );
              }
              return withRef(
                {
                  ref_id: `handbook-${meta.index}-${meta.anchor}`.slice(0, 80),
                  ref_type: "handbook_section",
                  title: `使用说明 · ${meta.title}`,
                  payload: {
                    title: meta.title,
                    text: meta.text,
                    level: meta.level,
                    source: "docs/handbook/使用手册.md",
                  },
                },
                inner,
                { className: "hb-sec" }
              );
            },
          })}</article>
        </div>
      </div>`;
  bindAllRefs($("hbBody"));
  HB.bindToc($("hbToc"), $("hbBody"));
  $("hbBoxMode").onclick = () => {
    const btn = $("agentBoxMode");
    if (btn) btn.click();
    else {
      openAgentPanel();
      const b = $("agentBoxMode");
      if (b) b.click();
    }
    const self = $("hbBoxMode");
    if (self) self.textContent = state.agentBoxing ? "退出框选" : "引用/框选模式";
  };
  $("hbAsk").onclick = () => {
    openAgentPanel();
    const input = $("agentInput");
    if (input) {
      input.value = state.agentRefs.length
        ? "请根据我选中的说明章节，说明该怎么操作？"
        : "请根据使用说明，说明课程入库四步怎么做？";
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

function renderHandbookMarkdown(src) {
  const HB = window.AAHandbook;
  if (!HB) return `<p class="warn">handbook.js 未加载</p>`;
  return HB.renderMarkdown(src);
}

function renderHandbookFragment(lines) {
  const HB = window.AAHandbook;
  if (!HB) return "";
  return HB.renderFragment(lines);
}

async function renderProvenanceHome(opts = {}) {
  const gen = opts.gen;
  $("workspace").classList.add("solo");
  $("side").style.display = "none";
  $("main").classList.add("prov-page");
  const courses = state.courses || [];
  const cid = state.selectedCourseId || courses[0]?.course_id || "";
  if (!stillCurrent(gen)) return;
  $("main").innerHTML = `
    <div class="head">
      <div>
        <h2>材料溯源</h2>
        <p class="muted">只看认证链路：谁传送、谁接收、谁终审入库、分数怎么变。教师端未入库的作业/材料不在此页。</p>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
        <select id="provCourse">${courses
          .map(
            (c) =>
              `<option value="${escapeHtml(c.course_id)}" ${c.course_id === cid ? "selected" : ""}>${escapeHtml(
                courseTeacherLabel(c)
              )}</option>`
          )
          .join("")}</select>
        <button type="button" class="btn primary" id="provPack" ${cid ? "" : "disabled"}>下载专家佐证包</button>
      </div>
    </div>
    <div id="provBody"><p class="muted">加载溯源…</p></div>`;
  $("provCourse")?.addEventListener("change", () => {
    state.selectedCourseId = $("provCourse").value;
    renderProvenanceHome();
  });
  $("provPack")?.addEventListener("click", async () => {
    const c = courses.find((x) => x.course_id === ($("provCourse")?.value || cid));
    try {
      await downloadEvidencePack(c?.course_id || cid, c?.name);
    } catch (err) {
      await showAppDialog({ title: "下载失败", message: err.message, confirmText: "知道了" });
    }
  });
  if (!cid) {
    if (stillCurrent(gen)) {
      $("provBody").innerHTML = `<div class="card"><p class="muted">还没有课程。先在「课程与用户管理」开课并入库。</p></div>`;
    }
    return;
  }
  let data;
  try {
    data = await api(`/api/accred/provenance?course_id=${encodeURIComponent(cid)}`);
  } catch (err) {
    if (!stillCurrent(gen)) return;
    $("provBody").innerHTML = `<div class="card"><p class="warn">${escapeHtml(err.message)}</p></div>`;
    return;
  }
  if (!stillCurrent(gen)) return;
  if (!data.ok) {
    $("provBody").innerHTML = `<div class="card"><p class="warn">${escapeHtml(data.error || "无法加载")}</p></div>`;
    return;
  }
  const people = data.people || {};
  const teachers = people.teachers || [];
  const timeline = data.timeline || [];
  const kindLabel = {
    student_submit: "学生作业入库",
    teacher_review: "教师批改",
    teacher_upload: "教学材料入库",
    teacher_handoff: "传送认证端",
    accred_receive: "认证端接收",
    accred_commit: "终审入库",
    score_change: "分数变化",
  };
  const fileRows = (files, eventActor) =>
    (files || [])
      .map((f) => {
        const who = f.decided_by || {};
        const writer =
          who.display_name || who.username || eventActor || "认证端";
        const reason =
          f.reason ||
          f.override_reason ||
          (f.decision === "accept" ? "按系统建议入库" : f.decision === "reject" ? "按系统建议不入库" : "—");
        const tone = f.reason_kind === "override" ? "warn" : "";
        return `<tr class="${tone}">
          <td>${escapeHtml(f.name || "")}</td>
          <td>${escapeHtml(f.suggest || "")} → <strong>${escapeHtml(f.decision || "")}</strong></td>
          <td>${escapeHtml(reason)}</td>
          <td><strong>${escapeHtml(writer)}</strong>${
            f.decided_at ? `<div class="muted small">操作时间 ${escapeHtml(f.decided_at)}</div>` : ""
          }</td>
        </tr>`;
      })
      .join("");
  const tl = timeline
    .map((ev) => {
      const filesHtml = ev.files?.length
        ? `<div class="table-wrap" style="margin-top:8px"><table class="data">
            <thead><tr><th>文件</th><th>建议 → 决定</th><th>理由</th><th>谁写的</th></tr></thead>
            <tbody>${fileRows(ev.files, ev.actor)}</tbody>
          </table></div>`
        : "";
      const deltas = (ev.clause_deltas || [])
        .slice(0, 12)
        .map(
          (d) =>
            `<tr><td>${escapeHtml(d.clause_id || "")}</td><td>${d.before ?? "—"}</td><td>${d.after ?? "—"}</td>
            <td>${d.delta ?? "—"} ${escapeHtml(d.direction || "")}</td><td>${escapeHtml(d.why || "")}</td></tr>`
        )
        .join("");
      const deltaHtml = deltas
        ? `<div class="table-wrap" style="margin-top:8px"><table class="data">
            <thead><tr><th>条款</th><th>前</th><th>后</th><th>Δ</th><th>说明</th></tr></thead>
            <tbody>${deltas}</tbody></table></div>`
        : "";
      return `<article class="prov-event kind-${escapeHtml(ev.kind || "")}">
        <div class="prov-event-meta">
          <span class="badge">${escapeHtml(kindLabel[ev.kind] || ev.title || ev.kind)}</span>
          <strong>${escapeHtml(ev.actor || "—")}</strong>
          <span class="muted small">${escapeHtml(ev.at || "")}</span>
        </div>
        <p>${escapeHtml(ev.detail || ev.title || "")}</p>
        ${filesHtml}${deltaHtml}
      </article>`;
    })
    .join("");
  $("provBody").innerHTML = `
    <div class="card hint-box" style="margin-bottom:12px">
      <strong>口径</strong>
      <p class="muted small" style="margin:6px 0 0">${escapeHtml(
        data.scope_note ||
          "本页只展示已进入认证链路的记录；教师端未传送或未终审的作业/材料不会出现。"
      )}</p>
    </div>
    <div class="card">
      <h3>谁对这门课的条款佐证负责</h3>
      <p>${escapeHtml(people.clause_owner_rule || "")}</p>
      <p class="muted">${escapeHtml(people.accred_duty || "")}</p>
      <ul class="opt-ol">${
        teachers.length
          ? teachers
              .map(
                (t) =>
                  `<li>${escapeHtml(t.display_name)}（${escapeHtml(t.username)}）· ${escapeHtml(t.duty || "")}</li>`
              )
              .join("")
          : "<li>尚未分配任课教师</li>"
      }</ul>
      <p class="muted small">在课学生 ${people.student_count || 0} 人</p>
    </div>
    <div class="card" style="margin-top:12px">
      <h3>材料归属</h3>
      <p>${escapeHtml(people.ownership_headline || "过程证据跟产生它的师生走；认证端只负责收包、终审和交专家，不改变教学侧归属。")}</p>
      <ul class="prov-own-list">${
        (people.ownership_rules || [])
          .map(
            (r) =>
              `<li><strong>${escapeHtml(r.title || "")}</strong> → ${escapeHtml(r.owner || "")}
                <div class="muted small">${escapeHtml(r.note || "")}</div></li>`
          )
          .join("") ||
        `<li>学生作业 → 学生 + 布置/批改老师</li>
         <li>老师上传的大纲/指导书等 → 上传并传送的老师</li>
         <li>认证端终审 / 直接上传 → 任课老师仍是日常负责人；操作人记为认证端</li>`
      }</ul>
      <p class="muted small">时间线里的「谁写的」只记这一步谁点的，不是把材料改姓。</p>
    </div>
    <div class="card" style="margin-top:12px">
      <h3>时间线</h3>
      <div class="prov-timeline">${tl || "<p class=muted>还没有传送或终审入库记录。教师端作业需传送并终审后才会出现。</p>"}</div>
    </div>`;
}

async function renderUsersAdminHome(opts = {}) {
  const gen = opts.gen;
  $("workspace").classList.add("solo");
  $("side").style.display = "none";
  const view = ["courses", "teachers", "students", "desks"].includes(state.usersView)
    ? state.usersView
    : "courses";
  state.usersView = view;
  if (stillCurrent(gen)) {
    $("main").innerHTML = `<div class="card"><p class="muted">加载课程与用户…</p></div>`;
  }

  let courses = { items: [], active_count: 0, stopped_count: 0 };
  let teachersList = { items: [] };
  let roster = { teachers: [], students: [], import_template: {} };
  try {
    [courses, teachersList, roster] = await Promise.all([
      api("/api/accred/courses"),
      api("/api/accred/teachers"),
      api("/api/accred/roster"),
    ]);
  } catch (e) {
    if (!stillCurrent(gen)) return;
    $("main").innerHTML = `<div class="card"><p class="warn">${escapeHtml(e.message)}</p></div>`;
    return;
  }
  if (!stillCurrent(gen)) return;

  const allCourses = courses.items || [];
  const allTeachers = teachersList.items || [];
  // 名单接口无课表；用 /api/accred/teachers 的 courses，再补上 roster 的密码提示
  const rosterById = Object.fromEntries(
    (roster.teachers || []).map((t) => [t.user_id, t])
  );
  const teachers = allTeachers.map((t) => ({
    ...t,
    password_hint: (rosterById[t.user_id] || {}).password_hint || t.password_hint || "（已设置，导入时可重置）",
    teacher_no: t.teacher_no || t.org_code || (rosterById[t.user_id] || {}).teacher_no || "",
  }));
  const students = roster.students || [];
  const tpl = roster.import_template || {};
  let courseFilter = "all";

  const subtab = (id, label) =>
    `<button type="button" class="btn tip users-subtab ${view === id ? "active" : ""}" data-users-view="${id}">${label}</button>`;

  const statusBadge = (st) => {
    const stopped = (st || "active") === "stopped";
    return `<span class="accred-offering-badge ${stopped ? "is-stopped" : "is-active"}">${
      stopped ? "已停开" : "开课中"
    }</span>`;
  };

  const teaRows = teachers
    .map((t) => {
      const courseBits = (t.courses || [])
        .map((c) => {
          const stopped = (c.offering_status || "active") === "stopped";
          return `${c.name || c.course_id}${stopped ? "（停开）" : ""}`;
        })
        .join("、");
      return `<tr>
      <td>${escapeHtml(t.display_name || "")}</td>
      <td><code>${escapeHtml(t.username || "")}</code></td>
      <td><code>${escapeHtml(t.teacher_no || t.org_code || "—")}</code></td>
      <td class="accred-tea-courses">${
        courseBits
          ? escapeHtml(courseBits)
          : `<span class="muted">未分配课程</span>`
      }</td>
      <td class="muted small">${escapeHtml(t.password_hint || "已设置")}</td>
      <td>${escapeHtml(t.status || "")}</td>
    </tr>`;
    })
    .join("");
  const stuRows = students
    .map(
      (s) => `<tr>
      <td>${escapeHtml(s.display_name || "")}</td>
      <td><code>${escapeHtml(s.username || "")}</code></td>
      <td><code>${escapeHtml(s.student_no || s.org_code || "—")}</code></td>
      <td class="muted small">${escapeHtml(s.password_hint || "已设置")}</td>
      <td class="muted small">${escapeHtml((s.created_at || "").replace("T", " ").slice(0, 19))}</td>
      <td>${escapeHtml(s.status || "")}</td>
    </tr>`
    )
    .join("");

  const peoplePanel = (role) => {
    const isTea = role === "teacher";
    const rows = isTea ? teaRows : stuRows;
    const n = isTea ? teachers.length : students.length;
    const title = isTea ? `教师表（${n}）` : `学生表（${n}）`;
    const codeTh = isTea ? "教师号" : "学号";
    const empty = isTea ? "暂无教师，请导入" : "暂无学生，请导入";
    const headCols = isTea
      ? `<tr><th>姓名</th><th>账号</th><th>${codeTh}</th><th>任课课程</th><th>密码</th><th>状态</th></tr>`
      : `<tr><th>姓名</th><th>账号</th><th>${codeTh}</th><th>密码</th><th>创建时间</th><th>状态</th></tr>`;
    return `
      <div class="card">
        <h3>${title}</h3>
        <p class="muted small">${
          isTea
            ? "请导入教师模板（表头含「教师号」）。「任课课程」来自课程安排里的分配；若为空请到「课程安排」给课勾老师。"
            : "请导入学生模板（表头含「学号」）。若误传教师名单，系统会拒绝并提示换到「教师数据」页。"
        }</p>
        <div class="roster-import-box">
          <label>文件（.csv / .xlsx）
            <input id="rosterFile" type="file" accept=".csv,.xlsx,.xlsm,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" />
          </label>
          <label class="check"><input id="rosterResetPw" type="checkbox" /> 若账号已存在则重置密码</label>
          <button type="button" class="btn primary" id="rosterImportBtn">导入${isTea ? "教师" : "学生"}名单</button>
          <a class="btn tip" href="/api/accred/roster/template?role=${isTea ? "teacher" : "student"}">下载模板</a>
        </div>
        <p class="muted small">表头：${escapeHtml(
          (isTea
            ? tpl.teacher_headers || ["姓名", "账号", "密码", "教师号"]
            : tpl.student_headers || ["姓名", "账号", "密码", "学号"]
          ).join(" / ")
        )}。密码可空则使用系统默认初始密码。</p>
        <p id="rosterMsg" class="muted small"></p>
        <div class="table-wrap roster-table-wrap">
          <table class="data">
            <thead>${headCols}</thead>
            <tbody>${rows || `<tr><td colspan="6" class="muted">${empty}</td></tr>`}</tbody>
          </table>
        </div>
      </div>`;
  };

  const activeN =
    courses.active_count ??
    allCourses.filter((c) => (c.offering_status || "active") !== "stopped").length;
  const stoppedN =
    courses.stopped_count ??
    allCourses.filter((c) => (c.offering_status || "") === "stopped").length;

  const rosterHtml = allTeachers.length
    ? allTeachers
        .map((t) => {
          const list = t.courses || [];
          const aN = Number(t.active_course_count || 0);
          const rows = list.length
            ? `<ul class="accred-roster-courses">${list
                .map(
                  (c) =>
                    `<li>${statusBadge(c.offering_status)} ${escapeHtml(
                      c.name || c.course_id
                    )}</li>`
                )
                .join("")}</ul>`
            : `<p class="muted small">尚未分配课程</p>`;
          return `<article class="card static accred-roster-card">
            <header class="accred-roster-head">
              <strong>${escapeHtml(t.display_name || t.username)}</strong>
              <span class="muted small">@${escapeHtml(t.username)}${
            t.org_code || t.teacher_no
              ? ` · ${escapeHtml(t.org_code || t.teacher_no)}`
              : ""
          } · 开课中 ${aN} / 共 ${list.length} 门</span>
            </header>
            ${rows}
          </article>`;
        })
        .join("")
    : `<p class="muted">暂无教师账号。请先到「教师数据」导入。</p>`;

  let deskStaff = [];
  if (view === "desks") {
    try {
      const deskRes = await api("/api/accred/desks");
      if (!stillCurrent(gen)) return;
      deskStaff = deskRes.items || [];
    } catch (e) {
      deskStaff = [];
    }
  }
  if (!stillCurrent(gen)) return;
  const canAdminDesks = accredDesks().full_office || (state.user && state.user.username === "accred");
  const desksPanel = () => {
    const rows = deskStaff
      .map((u) => {
        const ds = u.desks || {};
        return `<tr>
          <td>${escapeHtml(u.display_name || "")}<div class="muted small"><code>${escapeHtml(u.username || "")}</code></div></td>
          <td><label><input type="checkbox" data-desk-c="${escapeHtml(u.user_id)}" ${
            ds.courses !== false ? "checked" : ""
          } ${canAdminDesks ? "" : "disabled"} /> 课程管理</label></td>
          <td><label><input type="checkbox" data-desk-m="${escapeHtml(u.user_id)}" ${
            ds.materials !== false ? "checked" : ""
          } ${canAdminDesks ? "" : "disabled"} /> 材料负责</label></td>
          <td>${
            canAdminDesks
              ? `<button type="button" class="btn tip small" data-desk-save="${escapeHtml(u.user_id)}">保存</button>`
              : `<span class="muted small">仅办公室负责人可改</span>`
          }</td>
        </tr>`;
      })
      .join("");
    return `<div class="card">
      <h3>认证办权限（同一登录角色，两个抽屉）</h3>
      <p class="muted">不要再做一个端。教务只开「课程管理」，认证办材料岗只开「材料负责」。两个都开的是办公室负责人，才能改别人。</p>
      <div class="table-wrap"><table class="data">
        <thead><tr><th>账号</th><th>课程管理</th><th>材料负责</th><th></th></tr></thead>
        <tbody>${rows || "<tr><td colspan=4>—</td></tr>"}</tbody>
      </table></div>
      ${
        canAdminDesks
          ? `<h3 style="margin-top:16px">新增认证账号</h3>
        <div class="import-form" id="deskCreateForm">
          <label>姓名 <input id="deskNewName" type="text" /></label>
          <label>账号 <input id="deskNewUser" type="text" /></label>
          <label>密码 <input id="deskNewPw" type="text" /></label>
          <label><input id="deskNewC" type="checkbox" checked /> 课程管理</label>
          <label><input id="deskNewM" type="checkbox" checked /> 材料负责</label>
          <button type="button" class="btn primary" id="deskCreateBtn">创建</button>
          <p class="muted small" id="deskCreateMsg"></p>
        </div>`
          : ""
      }
    </div>`;
  };

  let bodyHtml = "";
  if (view === "teachers") {
    bodyHtml = peoplePanel("teacher");
  } else if (view === "students") {
    bodyHtml = peoplePanel("student");
  } else if (view === "desks") {
    bodyHtml = desksPanel();
  } else {
    bodyHtml = `
      <div class="card import-form" id="accredCreateCourse">
        <h3>新建开课</h3>
        <label>课程名称 <span class="req">必填</span>
          <input id="accCourseName" type="text" placeholder="例如：嵌入式系统实验" />
        </label>
        <label>课号（可选）
          <input id="accCourseCode" type="text" placeholder="例如：EE301" />
        </label>
        <label>学年学期（可选）
          <input id="accYearTerm" type="text" placeholder="例如：2024-2025-1" />
        </label>
        <div>
          <div class="muted small" style="margin-bottom:6px">分配任课教师（可多选，支持搜索）</div>
          ${buildTeacherPickerHtml(allTeachers, {
            id: "accTeacherPicks",
            nameAttr: "tid",
            emptyText: "暂无教师账号，请先在「教师数据」导入",
          })}
        </div>
        <div class="import-actions" style="margin:0;padding:0;border:0">
          <button type="button" class="btn primary" id="accCreateBtn">创建并开课</button>
        </div>
        <p class="muted small" id="accCreateMsg">创建后可在「课程入库」补充 ZIP，或等教师传送包。</p>
      </div>
      <div class="accred-course-section">
        <div class="accred-course-section-head">
          <h3>全部课程（开课中 ${activeN} · 已停开 ${stoppedN}）</h3>
          <div class="accred-filter-row" id="accCourseFilter">
            <button type="button" class="btn tip accred-filter active" data-filter="all">全部</button>
            <button type="button" class="btn tip accred-filter" data-filter="active">开课中</button>
            <button type="button" class="btn tip accred-filter" data-filter="stopped">已停开</button>
          </div>
        </div>
        <div class="accred-course-list" id="accCourseList"></div>
      </div>
      <div class="accred-roster-section">
        <h3>教师课表一览</h3>
        <p class="muted small">按老师查看其负责的全部课程（含已停开）。</p>
        <div class="accred-roster-list">${rosterHtml}</div>
      </div>`;
  }

  $("main").innerHTML = `
    <div class="import-panel users-admin-panel">
      <div class="head">
        <h2>课程与用户管理</h2>
        <p class="muted">同一认证端两个抽屉：这里管人课名单；入库/溯源才对材料拍板。办公室负责人可在「认证办权限」里给账号开关抽屉。</p>
      </div>
      <div class="users-subtabs" id="usersSubtabs">
        ${subtab("courses", "课程安排")}
        ${subtab("teachers", `教师数据（${teachers.length}）`)}
        ${subtab("students", `学生数据（${students.length}）`)}
        ${subtab("desks", "认证办权限")}
      </div>
      <div id="usersPanelBody">${bodyHtml}</div>
    </div>`;

  if (!stillCurrent(gen)) return;

  $("usersSubtabs")?.addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-users-view]");
    if (!btn) return;
    state.usersView = btn.getAttribute("data-users-view") || "courses";
    renderUsersAdminHome();
  });

  $("usersPanelBody")?.querySelectorAll("[data-desk-save]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const uid = btn.getAttribute("data-desk-save");
      const c = $("usersPanelBody").querySelector(`[data-desk-c="${uid}"]`);
      const m = $("usersPanelBody").querySelector(`[data-desk-m="${uid}"]`);
      try {
        const r = await fetch("/api/accred/desks", {
          method: "POST",
          credentials: "include",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            action: "update",
            user_id: uid,
            desk_courses: Boolean(c?.checked),
            desk_materials: Boolean(m?.checked),
          }),
        });
        const j = await r.json();
        if (!j.ok) {
          await showAppDialog({ title: "无法保存", message: j.error || "失败", confirmText: "知道了" });
          return;
        }
        if (uid === state.user?.user_id && j.user) {
          state.user = { ...state.user, ...j.user };
          applyAccredNav();
          paintAccredHeader(state.stats);
        }
        await showAppDialog({ title: "已保存", message: "抽屉权限已更新。对方重新登录或刷新后生效。", confirmText: "好" });
        renderUsersAdminHome();
      } catch (err) {
        await showAppDialog({ title: "无法保存", message: err.message, confirmText: "知道了" });
      }
    });
  });
  $("deskCreateBtn")?.addEventListener("click", async () => {
    const msg = $("deskCreateMsg");
    try {
      const r = await fetch("/api/accred/desks", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action: "create",
          display_name: $("deskNewName")?.value || "",
          username: $("deskNewUser")?.value || "",
          password: $("deskNewPw")?.value || "",
          desk_courses: Boolean($("deskNewC")?.checked),
          desk_materials: Boolean($("deskNewM")?.checked),
        }),
      });
      const j = await r.json();
      if (!j.ok) {
        if (msg) msg.textContent = j.error || "创建失败";
        await showAppDialog({ title: "无法创建", message: j.error || "失败", confirmText: "知道了" });
        return;
      }
      renderUsersAdminHome();
    } catch (err) {
      await showAppDialog({ title: "无法创建", message: err.message, confirmText: "知道了" });
    }
  });

  const wireImport = (role) => {
    $("rosterImportBtn")?.addEventListener("click", async () => {
      const msg = $("rosterMsg");
      const file = $("rosterFile")?.files?.[0];
      if (!file) {
        if (msg) {
          msg.className = "warn";
          msg.textContent = "请先选择 CSV 或 Excel 文件。";
        }
        await showAppDialog({
          title: "无法导入",
          tone: "warn",
          message: "请先选择 CSV 或 Excel 文件。",
          confirmText: "知道了",
        });
        return;
      }
      const fd = new FormData();
      fd.append("file", file);
      fd.append("role", role);
      fd.append("reset_password", $("rosterResetPw")?.checked ? "1" : "0");
      if (msg) {
        msg.className = "muted";
        msg.textContent = "正在导入…";
      }
      try {
        const r = await fetch("/api/accred/roster/import", {
          method: "POST",
          body: fd,
          credentials: "include",
        });
        const j = await r.json();
        if (!j.ok) {
          const errText = j.error || "导入失败";
          if (msg) {
            msg.className = "warn";
            msg.textContent = errText;
          }
          await showAppDialog({
            title: j.mismatch ? "名单类型不匹配" : "导入失败",
            tone: "warn",
            bodyHtml: `<p>${escapeHtml(errText)}</p>`,
            confirmText: "知道了",
          });
          return;
        }
        const errN = (j.errors || []).length;
        const summary = j.message || "导入完成";
        const errSample = errN
          ? (j.errors || [])
              .slice(0, 5)
              .map((e) => `第${e.row}行：${e.error}`)
              .join("\n")
          : "";
        if (msg) {
          msg.className = errN ? "warn" : "ok";
          msg.textContent =
            summary +
            (errN
              ? " 错误示例：" +
                (j.errors || [])
                  .slice(0, 3)
                  .map((e) => `第${e.row}行 ${e.error}`)
                  .join("；")
              : "");
        }
        if (errN) {
          await showAppDialog({
            title: "导入完成（含错误）",
            tone: "warn",
            bodyHtml: `<p>${escapeHtml(summary)}</p><p class="muted small">部分行未导入：</p><pre class="roster-err-pre">${escapeHtml(
              errSample
            )}${errN > 5 ? `\n…共 ${errN} 条` : ""}</pre>`,
            confirmText: "知道了",
          });
        }
        setTimeout(() => renderUsersAdminHome(), 600);
      } catch (e) {
        const errText = "请求失败：" + (e.message || "网络错误");
        if (msg) {
          msg.className = "warn";
          msg.textContent = errText;
        }
        await showAppDialog({
          title: "导入失败",
          tone: "warn",
          message: errText,
          confirmText: "知道了",
        });
      }
    });
  };

  if (view === "teachers") {
    wireImport("teacher");
    return;
  }
  if (view === "students") {
    wireImport("student");
    return;
  }

  const paintCourseRows = () => {
    const filtered = allCourses.filter((c) => {
      const st = c.offering_status || "active";
      if (courseFilter === "active") return st !== "stopped";
      if (courseFilter === "stopped") return st === "stopped";
      return true;
    });
    const box = $("accCourseList");
    if (!box) return;
    if (!filtered.length) {
      box.innerHTML = `<p class="muted">当前筛选下暂无课程。</p>`;
      return;
    }
    box.innerHTML = filtered
      .map((c) => {
        const stopped = (c.offering_status || "active") === "stopped";
        const ts = (c.teachers || [])
          .map((t) => escapeHtml(t.display_name || t.username))
          .join("、");
        const selected = (c.teachers || []).map((t) => t.user_id);
        const editPicker = buildTeacherPickerHtml(allTeachers, {
          nameAttr: "edit_tid",
          dataAttr: "data-edit-tid",
          selectedIds: selected,
          emptyText: "暂无教师账号",
        });
        return `<article class="card static accred-course-card ${
          stopped ? "is-stopped" : ""
        }" data-cid="${escapeHtml(c.course_id)}" data-name="${escapeHtml(c.name || "")}">
        <header class="accred-course-head">
          <div>
            <strong>${escapeHtml(c.name || "")}</strong>
            ${statusBadge(c.offering_status)}
            <div class="muted small"><code>${escapeHtml(c.course_id)}</code>
              ${c.semester ? ` · ${escapeHtml(c.semester)}` : ""}
              ${c.course_code ? ` · ${escapeHtml(c.course_code)}` : ""}</div>
            <div class="accred-tea-line ${ts ? "" : "is-empty"}">
              <span class="accred-tea-label">任课老师</span>
              ${
                ts
                  ? (c.teachers || [])
                      .map(
                        (t) =>
                          `<span class="accred-tea-chip">${escapeHtml(
                            t.display_name || t.username
                          )}</span>`
                      )
                      .join("")
                  : `<span class="warn small">未分配 — 教师端看不到本课</span>`
              }
            </div>
          </div>
          <div class="accred-course-actions">
            ${
              stopped
                ? `<button type="button" class="btn tip" data-reopen>重新开课</button>`
                : `<button type="button" class="btn tip" data-stop>停开本课</button>`
            }
            <span class="badge">${c.teacher_count || 0} 名教师</span>
          </div>
        </header>
        <details class="accred-assign-fold">
          <summary>分配 / 调整任课教师</summary>
          ${editPicker}
          <button type="button" class="btn tip" data-save-teachers>保存分配</button>
          <span class="muted small" data-save-msg></span>
        </details>
      </article>`;
      })
      .join("");
    wireTeacherPickers(box);

    box.querySelectorAll("[data-stop]").forEach((btn) => {
      btn.onclick = async () => {
        const card = btn.closest(".accred-course-card");
        const cid = card?.getAttribute("data-cid");
        const cname = card?.getAttribute("data-name") || cid;
        if (!cid) return;
        const ok = await showAppDialog({
          title: "停开课程",
          message: `确认停开「${cname}」？\n\n停开后教师端不再显示该课，进行中作业会关闭；历史图谱与达成数据保留，可随时重新开课。`,
          confirmText: "确认停开",
          cancelText: "取消",
          tone: "warn",
        });
        if (!ok) return;
        btn.disabled = true;
        try {
          const r = await api(`/api/accred/courses/${encodeURIComponent(cid)}/offering`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ offering_status: "stopped", close_assignments: true }),
          });
          if (!r.ok) throw new Error(r.error || "停开失败");
          renderUsersAdminHome();
        } catch (err) {
          await showAppDialog({
            title: "停开失败",
            message: String(err.message || err),
            confirmText: "知道了",
          });
          btn.disabled = false;
        }
      };
    });

    box.querySelectorAll("[data-reopen]").forEach((btn) => {
      btn.onclick = async () => {
        const card = btn.closest(".accred-course-card");
        const cid = card?.getAttribute("data-cid");
        const cname = card?.getAttribute("data-name") || cid;
        if (!cid) return;
        const ok = await showAppDialog({
          title: "重新开课",
          message: `确认重新开放「${cname}」？教师端将再次看到该课并可布置作业。`,
          confirmText: "重新开课",
          cancelText: "取消",
        });
        if (!ok) return;
        btn.disabled = true;
        try {
          const r = await api(`/api/accred/courses/${encodeURIComponent(cid)}/offering`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ offering_status: "active" }),
          });
          if (!r.ok) throw new Error(r.error || "开课失败");
          renderUsersAdminHome();
        } catch (err) {
          await showAppDialog({
            title: "开课失败",
            message: String(err.message || err),
            confirmText: "知道了",
          });
          btn.disabled = false;
        }
      };
    });

    box.querySelectorAll("[data-save-teachers]").forEach((btn) => {
      btn.onclick = async () => {
        const card = btn.closest(".accred-course-card");
        const cid = card?.getAttribute("data-cid");
        const msg = card?.querySelector("[data-save-msg]");
        if (!cid) return;
        const tids = [...card.querySelectorAll("[data-edit-tid]:checked")].map((el) => el.value);
        btn.disabled = true;
        if (msg) msg.textContent = "保存中…";
        try {
          const r = await api(`/api/accred/courses/${encodeURIComponent(cid)}/teachers`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ teacher_ids: tids, replace: true }),
          });
          if (!r.ok) throw new Error(r.error || "保存失败");
          if (msg) msg.textContent = r.message || "已保存";
          setTimeout(() => renderUsersAdminHome(), 400);
        } catch (err) {
          if (msg) msg.textContent = err.message;
          btn.disabled = false;
        }
      };
    });
  };

  paintCourseRows();
  wireTeacherPickers($("accredCreateCourse") || document);

  $("accCourseFilter")?.addEventListener("click", (ev) => {
    const btn = ev.target.closest(".accred-filter");
    if (!btn) return;
    courseFilter = btn.getAttribute("data-filter") || "all";
    $("accCourseFilter")
      .querySelectorAll(".accred-filter")
      .forEach((b) => b.classList.toggle("active", b === btn));
    paintCourseRows();
  });

  $("accCreateBtn").onclick = async () => {
    const msg = $("accCreateMsg");
    const name = $("accCourseName")?.value.trim();
    if (!name) {
      msg.className = "warn";
      msg.textContent = "请填写课程名称";
      return;
    }
    const tids = [...document.querySelectorAll("#accTeacherPicks input[name=tid]:checked")].map(
      (el) => el.value
    );
    msg.className = "muted small";
    msg.textContent = "创建中…";
    $("accCreateBtn").disabled = true;
    try {
      const r = await api("/api/accred/courses", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name,
          course_code: $("accCourseCode")?.value.trim() || "",
          year_term: $("accYearTerm")?.value.trim() || "",
          teacher_ids: tids,
        }),
      });
      if (!r.ok) throw new Error(r.error || "创建失败");
      msg.className = "ok";
      msg.textContent = r.message || "已创建";
      setTimeout(() => renderUsersAdminHome(), 600);
    } catch (err) {
      msg.className = "warn";
      msg.textContent = err.message;
      $("accCreateBtn").disabled = false;
    }
  };
}

async function renderImportHome(opts = {}) {
  const gen = opts.gen;
  $("workspace").classList.add("solo");
  $("side").style.display = "none";

  // 每次进入入库页刷新课程列表，避免下拉仍显示已改名的旧课名
  try {
    const courses = await api("/api/courses");
    if (stillCurrent(gen)) state.courses = courses.items || [];
  } catch (_) {}
  if (!stillCurrent(gen)) return;

  let pendingInfo = null;
  try {
    pendingInfo = await api("/api/import/pending");
  } catch (_) {
    pendingInfo = null;
  }
  if (!stillCurrent(gen)) return;

  // 未审完：从「系统/AI 意见」页恢复，再进终审
  if (pendingInfo?.pending && pendingInfo.preview) {
    state.importPreview = pendingInfo.preview;
    paintImportShell(2);
    paintImportOpinionPage(pendingInfo.preview, {
      resumeHint: `待完成：${pendingInfo.course_name || "未命名课程"}（须先审完才能导入新课）`,
    });
    return;
  }

  let inbox = { items: [], pending_count: 0 };
  try {
    inbox = await api("/api/accred/inbox");
  } catch (_) {}

  state.importPreview = null;
  paintImportShell(1);
  paintImportUploadPage(inbox);
}

function paintImportShell(step) {
  $("main").innerHTML = `
    <div class="import-panel">
      <div class="head">
        <h2>课程 ZIP 入库</h2>
        <p class="muted">一步一页：上传 → 看系统/AI 意见 → 人工终审 → 写入数据库。一次只审一门课。审核中可点步骤 1 核对课程（只读，不可再上传）。</p>
      </div>
      <ol class="imp-steps" id="impSteps">
        <li data-step="1" role="button" tabindex="0">1. 上传 ZIP</li>
        <li data-step="2" role="button" tabindex="0">2. 系统/AI 意见</li>
        <li data-step="3" role="button" tabindex="0">3. 人工终审</li>
        <li data-step="4">4. 写入数据库</li>
      </ol>
      <div id="impStage" class="imp-stage"></div>
    </div>`;
  setImportStep(step);
  bindImportStepNav();
}

function setImportStep(n) {
  state.importStep = n;
  $("impSteps")?.querySelectorAll("li").forEach((li) => {
    const s = Number(li.dataset.step);
    li.classList.toggle("on", s === n);
    li.classList.toggle("done", s < n);
    // 有未完成会话时：步骤 1～3 可互跳（1 为只读核对课程）
    const inFlow = !!state.importPreview && n >= 1 && n <= 3;
    li.classList.toggle("navable", inFlow && s >= 1 && s <= 3 && s !== n);
  });
}

function bindImportStepNav() {
  $("impSteps")?.querySelectorAll("li[data-step]").forEach((li) => {
    const go = () => {
      const s = Number(li.dataset.step);
      const cur = state.importStep || 1;
      const data = state.importPreview;
      if (!data || cur < 1 || cur > 3) return;
      if (s === 1) {
        paintImportUploadPage(null, { locked: true, preview: data });
        api("/api/accred/inbox")
          .then((inbox) => {
            if (state.importStep === 1 && state.importPreview) {
              paintImportUploadPage(inbox, { locked: true, preview: data });
            }
          })
          .catch(() => {});
        return;
      }
      if (s === 2) {
        paintImportOpinionPage(data);
        return;
      }
      if (s === 3) {
        paintImportWorkbench(data);
      }
    };
    li.addEventListener("click", go);
    li.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        go();
      }
    });
  });
}

function importModeLabel(mode) {
  return (
    { create: "新建课程", replace: "全部重新导入（覆盖）", supplement: "补充材料（追加）" }[mode] ||
    mode ||
    "—"
  );
}

function importCourseTargetHtml(data) {
  const meta = data?.meta || {};
  const mode = data?.mode || "create";
  const name = meta.name || data?.course_name_override || "未命名课程";
  const cid = meta.course_id || data?.course_id_override || "";
  return `<div class="imp-course-target">
    <div>
      <span class="muted small">本次入库目标课程</span>
      <strong>${escapeHtml(name)}</strong>
      ${cid ? `<code>${escapeHtml(cid)}</code>` : ""}
    </div>
    <span class="badge">${escapeHtml(importModeLabel(mode))}</span>
  </div>`;
}

function paintImportUploadPage(inbox = null, opts = {}) {
  const locked = !!opts.locked && !!opts.preview;
  const preview = opts.preview || null;
  const courseOpts = (state.courses || [])
    .map(
      (c) =>
        `<option value="${escapeHtml(c.course_id)}">${escapeHtml(courseTeacherLabel(c, { withId: true }))}</option>`
    )
    .join("");
  const pendingInbox = ((inbox && inbox.items) || []).filter((x) => x.status === "pending");
  const stage = $("impStage");
  if (locked) setImportStep(1);

  const lockBanner = locked
    ? `<div class="hint-box imp-lock-banner">
        <strong>审核未完成 · 课程已锁定</strong>
        <p class="muted small" style="margin:6px 0 0">本页仅供核对「导入到哪门课」。完成终审或放弃本次前，不能再上传 ZIP，也不能接收/分析新的教师传送包。</p>
        ${importCourseTargetHtml(preview)}
        <div class="import-actions" style="margin:10px 0 0;padding:0;border:0">
          <button type="button" class="btn primary" id="impResumeOpinion">继续系统/AI 意见</button>
          <button type="button" class="btn tip" id="impResumeReview">进入人工终审</button>
          <button type="button" class="btn" id="impAbandonFromUpload">放弃本次（解锁后可导入新课）</button>
        </div>
      </div>`
    : "";

  const inboxHtml = pendingInbox.length
    ? `<div class="card imp-inbox-card">
        <h3>教师传送包（待接收）</h3>
        <p class="muted small">${
          locked
            ? "当前有未完成终审，接收已禁用。请先审完或放弃后再接收新包。"
            : "教师端「传送给认证端」后出现在此。接收前请确认包内课程；接收后进入意见→终审。"
        }</p>
        <ul class="stu-list imp-inbox-list">${pendingInbox
          .map(
            (p) => `<li class="stu-item static" style="cursor:default">
              <div class="stu-item-top"><div>
                <strong>${escapeHtml((p.course && p.course.name) || "课程")}</strong>
                <div class="muted small">course_id：<code>${escapeHtml(
                  (p.course && p.course.course_id) || "—"
                )}</code></div>
                <div class="muted small">教师 ${escapeHtml(
                  (p.teacher && (p.teacher.display_name || p.teacher.username)) || "—"
                )} · ${escapeHtml(p.filename || "")} · 材料 ${(p.counts && p.counts.materials) || 0} / 布置 ${(p.counts && p.counts.assignments) || 0} / 采信 ${(p.counts && p.counts.accepted_submissions) || 0}</div>
              </div>
              <div class="stu-item-badges">
                <button type="button" class="btn primary" data-accept-pkg="${escapeHtml(
                  p.package_id
                )}" ${locked ? "disabled" : ""}>接收并分析</button>
                <button type="button" class="btn tip" data-dl-pkg="${escapeHtml(
                  p.package_id
                )}" data-name="${escapeHtml(p.filename || "pack.zip")}">下载</button>
                <button type="button" class="btn tip" data-dismiss-pkg="${escapeHtml(
                  p.package_id
                )}" ${locked ? "disabled" : ""}>忽略</button>
              </div></div></li>`
          )
          .join("")}</ul></div>`
    : `<div class="card imp-inbox-card"><h3>教师传送包</h3><p class="muted small">暂无待接收包。教师在「材料与打包」点「传送给认证端」后会出现在这里。</p></div>`;

  const lockMode = locked ? preview.mode || "create" : "create";
  const lockCid = locked
    ? (preview.meta && preview.meta.course_id) || preview.course_id_override || ""
    : "";
  const lockName = locked
    ? (preview.meta && preview.meta.name) || preview.course_name_override || ""
    : "";
  const lockYt = locked ? (preview.meta && preview.meta.year_term) || "" : "";

  stage.innerHTML = `
    ${lockBanner}
    <div class="imp-upload-layout ${locked ? "is-locked" : ""}">
      ${inboxHtml}
      <div class="card import-form" id="impFormCard">
        <h3>${locked ? "上传设置（只读核对）" : "上传 ZIP"}</h3>
        <p class="muted small">${
          locked
            ? "以下为本次会话已锁定的导入参数，不可修改。若课程选错，请放弃本次后重新上传/接收。"
            : "新建课填名称；补充/覆盖请先选对目标课程，再开始分析。"
        }</p>
        <label>导入模式
          <select id="impMode" ${locked ? "disabled" : ""}>
            <option value="create">新建课程</option>
            <option value="replace">全部重新导入（覆盖已有课）</option>
            <option value="supplement">补充材料（向已有课追加）</option>
          </select>
        </label>
        <div id="impCreateFields">
          <label>课程名称 <span class="req">必填</span>
            <input id="impCourseName" type="text" placeholder="例如：数字逻辑与FPGA实验" ${
              locked ? "disabled" : ""
            } />
          </label>
          <label>学年学期（可选）
            <input id="impYearTerm" type="text" placeholder="例如：2024-2025-1" ${
              locked ? "disabled" : ""
            } />
          </label>
        </div>
        <div id="impExistingFields" hidden>
          <label>选择要更新的课程 <span class="req">必选</span>
            <select id="impCourseSelect" ${locked ? "disabled" : ""}>
              <option value="">— 请选择课程 —</option>
              ${courseOpts || "<option value='' disabled>暂无已导入课程</option>"}
            </select>
          </label>
          <label>学年学期（可选）
            <input id="impYearTerm2" type="text" placeholder="例如：2024-2025-1" ${
              locked ? "disabled" : ""
            } />
          </label>
        </div>
        <label class="check">
          <input id="impAi" type="checkbox" ${locked ? "disabled" : "checked"} /> 启用 AI 补充分类意见（规则分析始终开启；开启后约数十秒～2 分钟属正常）
        </label>
        <div id="impTeacherAssign" ${locked ? "hidden" : ""}>
          <div class="muted small" style="margin-bottom:6px">入库后绑定任课教师（可多选、可搜索；补充导入会追加绑定）</div>
          <div id="impTeacherPicks"><span class="muted small">加载教师列表…</span></div>
        </div>
        <label>ZIP 文件 <span class="req">必选</span>
          <input id="impFile" type="file" accept=".zip,application/zip" ${locked ? "disabled" : ""} />
        </label>
        <p class="muted small">支持包内 PDF / Word / Excel / 文本 / 图片（png/jpg 等）。整包建议 ≤120MB，单文件 ≤40MB。人多或包很大时请看进度条，勿重复点。</p>
        <div class="import-actions" style="margin:0;padding:0;border:0">
          <button type="button" class="btn primary" id="impPreview" ${
            locked ? "disabled" : ""
          }>开始分析（不入库）</button>
          <button type="button" class="btn tip" id="dlTplZip">下载空模板</button>
          <a class="btn tip" href="/api/import/spec" target="_blank">入库说明</a>
        </div>
        <p class="muted small" id="impUploadMsg">${
          locked
            ? "审核中：上传与接收已锁定。"
            : "点「开始分析」后进入进度页；确认入库前不会写入数据库。"
        }</p>
        <details class="imp-demo-fold">
          <summary class="muted small">演示样例（可选）</summary>
          <p class="muted small">无教师包时可用数字信号测试 ZIP 走通分析→终审；正式审教师材料不必用。</p>
          <button type="button" class="btn tip" id="dlDspDemoZip">下载数字信号测试包</button>
        </details>
      </div>
    </div>`;

  const syncMode = () => {
    const isCreate = $("impMode").value === "create";
    $("impCreateFields").hidden = !isCreate;
    $("impExistingFields").hidden = isCreate;
  };
  if ($("impMode")) {
    if (locked) {
      $("impMode").value = ["create", "replace", "supplement"].includes(lockMode)
        ? lockMode
        : "create";
      if (lockMode === "create") {
        if ($("impCourseName")) $("impCourseName").value = lockName;
        if ($("impYearTerm")) $("impYearTerm").value = lockYt;
      } else {
        if ($("impCourseSelect") && lockCid) $("impCourseSelect").value = lockCid;
        if ($("impYearTerm2")) $("impYearTerm2").value = lockYt;
      }
      if ($("impAi") && preview.use_ai != null) $("impAi").checked = !!preview.use_ai;
    }
    $("impMode").addEventListener("change", syncMode);
    syncMode();
  }

  if (!locked) {
    api("/api/accred/teachers")
      .then((t) => {
        const box = $("impTeacherPicks");
        if (!box) return;
        const items = t.items || [];
        box.outerHTML = buildTeacherPickerHtml(items, {
          id: "impTeacherPicks",
          nameAttr: "imp_tid",
          emptyText: "暂无教师账号",
        });
        wireTeacherPickers($("impTeacherAssign") || $("main"));
      })
      .catch(() => {
        const box = $("impTeacherPicks");
        if (box) box.innerHTML = `<span class="muted small">教师列表加载失败</span>`;
      });
  }

  if (locked) {
    $("impResumeOpinion") && ($("impResumeOpinion").onclick = () => paintImportOpinionPage(preview));
    $("impResumeReview") && ($("impResumeReview").onclick = () => paintImportWorkbench(preview));
    $("impAbandonFromUpload") &&
      ($("impAbandonFromUpload").onclick = () => abandonImportSession(preview.session_id));
  }

  stage.querySelectorAll("[data-accept-pkg]").forEach((btn) => {
    if (locked || btn.disabled) return;
    btn.onclick = async () => {
      btn.disabled = true;
      btn.textContent = "接收中…";
      try {
        const data = await api(
          `/api/accred/inbox/${encodeURIComponent(btn.dataset.acceptPkg)}/accept`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            // 默认规则分析，避免 AI 超时导致「接收失败」
            body: JSON.stringify({ mode: "supplement", use_ai: false }),
          }
        );
        if (!data.ok) throw Object.assign(new Error(data.error || "接收失败"), { data });
        state.importPreview = data;
        paintImportShell(2);
        paintImportOpinionPage(data, {
          resumeHint: `已接收教师传送包：${data.handoff_filename || ""} · 目标课 ${
            (data.meta && data.meta.name) || data.course_name_override || ""
          }`,
        });
      } catch (err) {
        const d = err.data || {};
        const msg = err.message || d.error || "接收失败";
        if (d.pending || /尚未完成人工终审|放弃本次/.test(msg)) {
          await showAppDialog({
            title: "无法接收新包",
            message: msg,
            confirmText: "知道了",
          });
          renderImportHome();
        } else {
          alert(msg);
        }
        btn.disabled = false;
        btn.textContent = "接收并分析";
      }
    };
  });
  stage.querySelectorAll("[data-dl-pkg]").forEach((btn) => {
    btn.onclick = async () => {
      try {
        await downloadBinary(
          `/api/accred/inbox/${encodeURIComponent(btn.dataset.dlPkg)}/download`,
          btn.dataset.name || "pack.zip"
        );
      } catch (err) {
        alert("下载失败：" + err.message);
      }
    };
  });
  stage.querySelectorAll("[data-dismiss-pkg]").forEach((btn) => {
    if (locked || btn.disabled) return;
    btn.onclick = async () => {
      try {
        await api(
          `/api/accred/inbox/${encodeURIComponent(btn.dataset.dismissPkg)}/dismiss`,
          { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }
        );
        renderImportHome();
      } catch (err) {
        alert(err.message || "操作失败");
      }
    };
  });

  $("dlTplZip") &&
    ($("dlTplZip").onclick = async () => {
      try {
        await downloadBinary("/api/import/template.zip", "course_package_template.zip");
      } catch (err) {
        alert("下载模板失败：" + err.message);
      }
    });
  $("dlDspDemoZip") &&
    ($("dlDspDemoZip").onclick = async () => {
      try {
        await downloadBinary(
          "/api/import/demos/dsp-standard.zip",
          "dsp_standard_materials_test.zip"
        );
      } catch (err) {
        alert("下载失败：" + err.message);
      }
    });

  if ($("impPreview") && !locked) {
    $("impPreview").addEventListener("click", async () => {
      const file = $("impFile").files?.[0];
      const mode = $("impMode").value;
      const msg = $("impUploadMsg");
      if (!file) {
        msg.className = "warn";
        msg.textContent = "请先选择 ZIP 文件。";
        return;
      }
      const fd = new FormData();
      fd.append("file", file);
      fd.append("mode", mode);
      fd.append("use_ai", $("impAi").checked ? "1" : "0");
      const tids = [...document.querySelectorAll("#impTeacherPicks input[name=imp_tid]:checked")].map(
        (el) => el.value
      );
      if (tids.length) fd.append("teacher_ids", tids.join(","));
      if (mode === "create") {
        const name = $("impCourseName").value.trim();
        if (!name) {
          msg.className = "warn";
          msg.textContent = "新建课程请填写「课程名称」。";
          return;
        }
        fd.append("course_name", name);
        const yt = $("impYearTerm").value.trim();
        if (yt) fd.append("year_term", yt);
      } else {
        const cid = $("impCourseSelect").value.trim();
        if (!cid) {
          msg.className = "warn";
          msg.textContent = "请先选择要更新的课程。";
          return;
        }
        fd.append("course_id", cid);
        const yt = $("impYearTerm2").value.trim();
        if (yt) fd.append("year_term", yt);
      }

      paintImportShell(2);
      const useAi = $("impAi")?.checked;
      const expect = useAi
        ? "启用 AI 时通常需数十秒～1～2 分钟（含图片识图可能更久），属正常；请看进度，勿重复点击。"
        : "仅规则+正文/图片启发，通常数秒到半分钟。";
      $("impStage").innerHTML = `<div class="card">
        <p class="muted" id="impJobMsg">已提交分析任务…${escapeHtml(expect)}</p>
        <div class="tea-job-bar" style="margin:12px 0;background:#e8eef4;border-radius:8px;height:10px;overflow:hidden">
          <div id="impJobPct" style="height:100%;width:4%;background:#1a4f7a;transition:width .3s"></div>
        </div>
        <p class="muted small" id="impJobStep">排队中…</p>
        <ol class="muted small" style="margin:10px 0 0;padding-left:1.2em">
          <li>解压 ZIP</li>
          <li>扫描 PDF / Word / Excel / 图片等</li>
          <li>抽正文或识图</li>
          <li>规则归类 +（可选）大模型意见</li>
          <li>人工终审后才入库</li>
        </ol>
      </div>`;
      try {
        const r = await fetch("/api/import/zip/preview", {
          method: "POST",
          body: fd,
          credentials: "include",
        });
        const data = await r.json();
        if (!data.ok) {
          if (data.pending) {
            $("impStage").innerHTML = `<div class="card"><p class="warn">${escapeHtml(
              data.error || "有未完成终审"
            )}</p><p class="muted">正在回到未完成课程…</p></div>`;
            setTimeout(() => renderImportHome(), 500);
            return;
          }
          paintImportShell(1);
          paintImportUploadPage(inbox);
          const m = $("impUploadMsg");
          if (m) {
            m.className = "warn";
            m.textContent = data.error || "预览失败";
          }
          return;
        }
        let result = data;
        if (data.async && data.job_id) {
          const pctEl = $("impJobPct");
          const stepEl = $("impJobStep");
          const msgEl = $("impJobMsg");
          if (msgEl) msgEl.textContent = data.expect || expect;
          result = await pollImportJob(data.job_id, {
            onProgress: (j) => {
              const pct = Math.max(0, Math.min(100, Number(j.pct) || 0));
              if (pctEl) pctEl.style.width = `${pct}%`;
              if (stepEl) stepEl.textContent = `${pct}% · ${j.message || j.step || "分析中…"}`;
              if (msgEl) msgEl.textContent = j.expect || data.expect || expect;
            },
          });
        }
        if (!result?.ok) {
          throw new Error(result?.error || "分析失败");
        }
        state.importPreview = result;
        paintImportOpinionPage(result);
      } catch (err) {
        paintImportShell(1);
        paintImportUploadPage(inbox);
        const m = $("impUploadMsg");
        if (m) {
          m.className = "warn";
          m.textContent = "请求失败：" + err.message;
        }
      }
    });
  }
}

async function pollImportJob(jobId, { onProgress } = {}) {
  const url = `/api/import/jobs/${encodeURIComponent(jobId)}`;
  const started = Date.now();
  const maxMs = 8 * 60 * 1000;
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
  throw new Error("分析超时（超过 8 分钟）。可取消勾选 AI 后重试，或拆小 ZIP / 稍后人少时再试。");
}

function suggestOfFile(f) {
  if (f.suggest) return f.suggest;
  return f.decision === "reject" || f.importable === false ? "reject" : "accept";
}
function labelOfFile(f) {
  if (f.suggest_label) return f.suggest_label;
  const sug = suggestOfFile(f);
  if (sug === "accept") return "建议入库";
  if (sug === "skip") return "建议核对·默认不入库";
  return "建议拒绝";
}
function verdictClassOf(f) {
  const sug = suggestOfFile(f);
  if (sug === "accept") return "ok";
  if (sug === "skip") return "skip";
  return "rej";
}
function whyOfFile(f) {
  return f.why || f.system_reason || f.reject_reason || "请进入终审后查看预览或下载原文件再判断";
}
function systemAnalysisOf(f) {
  return f.system_analysis || f.system_reason || whyOfFile(f);
}
function aiAnalysisOf(f) {
  return f.ai_analysis || f.ai_note || "本轮无单独 AI 说明，请以系统分析与原文为准。";
}

function analysisBlocksHtml(f) {
  return `<div class="imp-analysis">
    <div class="imp-analysis-block sys">
      <strong>系统分析</strong>
      <p>${escapeHtml(systemAnalysisOf(f))}</p>
    </div>
    <div class="imp-analysis-block ai">
      <strong>AI 分析</strong>
      <p>${escapeHtml(aiAnalysisOf(f))}</p>
    </div>
  </div>`;
}

function kindOfFile(f) {
  return f.kind_label || f.file_kind || (f.preview && f.preview.suffix) || "文件";
}

function typePipelineHtml(data) {
  const tp = data.type_pipeline || {};
  const rows = tp.rows || tp.policy || [];
  const body = rows
    .map(
      (r) => `<tr>
        <td><span class="imp-kind-badge">${escapeHtml(r.label || r.kind)}</span>
          ${r.count != null ? `<span class="muted small">×${r.count}</span>` : ""}</td>
        <td>${escapeHtml(r.extract || "")}</td>
        <td>${escapeHtml(r.if_empty || "")}</td>
      </tr>`
    )
    .join("");
  return `<div class="hint-box" style="margin-top:12px">
    <strong>终审怎么核对</strong>
    <p>点开每份材料看预览，不对就下载原文件。系统抽取只是辅助，认不认以你打开的原件为准。</p>
    ${
      rows.length
        ? `<details class="imp-type-details"><summary class="muted small">系统对各类型的抽取方式（可折叠）</summary>
        <div class="table-wrap" style="margin-top:8px">
          <table class="data">
            <thead><tr><th>类型</th><th>系统怎么读</th><th>读不出时</th></tr></thead>
            <tbody>${body}</tbody>
          </table>
        </div></details>`
        : ""
    }
  </div>`;
}

function missingPolicyHtml(data) {
  const gap = data.gap_checklist || {};
  const pol = data.missing_policy || gap.missing_policy || {};
  const clauseRows = (gap.clause_checklist || [])
    .map((r) => {
      const tone = r.status === "缺材料" ? "rej" : r.status === "部分具备" ? "warn" : "";
      return `<tr class="${tone}"><td>${escapeHtml(r.status)}</td><td>${escapeHtml(r.clause)}</td><td>${escapeHtml(r.need)}</td></tr>`;
    })
    .join("");
  return `<div class="card imp-missing-card" style="margin-top:12px">
    <div class="imp-policy-banner">
      <strong>缺失不等于拦入库</strong>
      <p>${escapeHtml(pol.headline || "缺材料可以导入，分数会低；系统建议补充，教师端收到分后再交。")}</p>
      <p class="muted small">${escapeHtml(pol.score_effect || "缺口条款通常停在 E0/E1，无法进入 E2。")}</p>
    </div>
    <h3 style="margin-top:12px">按工程标准对照</h3>
    <p class="muted">${escapeHtml(gap.headline || "")}</p>
    <div class="table-wrap">
      <table class="data">
        <thead><tr><th>状态</th><th>条款</th><th>建议准备的文件</th></tr></thead>
        <tbody>${clauseRows || "<tr><td colspan=3>—</td></tr>"}</tbody>
      </table>
    </div>
  </div>`;
}

function overrideConflict(f, accepted) {
  const sug = suggestOfFile(f);
  return (accepted && (sug === "reject" || sug === "skip")) || (!accepted && sug === "accept");
}

async function downloadEvidencePack(courseId, courseName) {
  await downloadBinary(
    `/api/courses/${encodeURIComponent(courseId)}/evidence-pack.zip`,
    `${courseName || courseId}_专家佐证包.zip`
  );
}

function paintImportOpinionPage(data, opts = {}) {
  setImportStep(2);
  const files = data.files || [];
  const summary = data.summary || {};
  const acceptN = summary.accepted ?? files.filter((f) => suggestOfFile(f) === "accept").length;
  const rejectN =
    summary.rejected ??
    files.filter((f) => {
      const s = suggestOfFile(f);
      return s === "reject";
    }).length;
  const skipN = files.filter((f) => suggestOfFile(f) === "skip").length;
  const steps = data.steps || [];
  const stage = $("impStage");

  const rows = files
    .map((f) => {
      const sug = suggestOfFile(f);
      const vc = verdictClassOf(f);
      return `<tr class="${sug === "accept" ? "" : sug === "skip" ? "skip" : "rej"}">
        <td><span class="imp-verdict ${vc}">${escapeHtml(labelOfFile(f))}</span>
          <div class="muted small" style="margin-top:4px">${escapeHtml(whyOfFile(f))}</div>
        </td>
        <td>${escapeHtml(f.name)}
          <div class="muted small">${escapeHtml(f.path || "")}</div>
          <span class="imp-kind-badge">${escapeHtml(kindOfFile(f))}</span>
        </td>
        <td>${escapeHtml(explainSlot(f.system_slot))}${
        f.clause_id ? `<div class="badge accent" style="margin-top:4px">${escapeHtml(f.clause_id)}</div>` : ""
      }</td>
        <td>${escapeHtml(f.method_label || f.method || "规则")}
          <div class="muted small">${escapeHtml(f.kind_extract || "")}</div>
        </td>
        <td class="imp-td-analysis">${analysisBlocksHtml(f)}</td>
      </tr>`;
    })
    .join("");

  stage.innerHTML = `
    <div class="imp-page imp-page-opinion">
      ${
        opts.resumeHint
          ? `<div class="hint-box" style="margin-bottom:12px"><strong>${escapeHtml(
              opts.resumeHint
            )}</strong></div>`
          : ""
      }
      ${importCourseTargetHtml(data)}
      <div class="card">
        <div class="imp-page-head">
          <div>
            <h3>系统 / AI 分析意见</h3>
            <p class="muted">下面每份材料都给出「建议 + 系统分析 + AI 分析」。看完后进入人工终审拍板；本页不入库。</p>
          </div>
          <div class="imp-page-stats">
            <button type="button" class="btn tip" id="impBackUploadFromOpinion">← 核对课程（上传页）</button>
            <span class="badge">共 ${files.length} 份</span>
            <span class="badge ok-badge">建议入库 ${acceptN}</span>
            ${skipN ? `<span class="badge skip-badge">对照/默认不入库 ${skipN}</span>` : ""}
            <span class="badge rej-badge">建议拒绝 ${rejectN}</span>
          </div>
        </div>
        <p class="muted">${escapeHtml(data.classification_message || "")}</p>
        <ul class="opt-ol" style="margin-top:8px">
          ${steps
            .map(
              (s) =>
                `<li><strong>${escapeHtml(s.title || "")}</strong>
                <span class="muted"> · ${escapeHtml(s.status || "")}${
                  s.detail ? ` — ${escapeHtml(s.detail)}` : ""
                }</span></li>`
            )
            .join("")}
        </ul>
      </div>

      ${typePipelineHtml(data)}
      ${missingPolicyHtml(data)}

      <div class="card" style="margin-top:12px">
        <h3>每份材料的详细意见</h3>
        <div class="table-wrap imp-opinion-table">
          <table class="data">
            <thead>
              <tr><th style="width:16%">建议</th><th style="width:16%">文件 / 类型</th><th style="width:12%">归类</th><th style="width:12%">怎么读的</th><th>系统分析 / AI 分析</th></tr>
            </thead>
            <tbody>${rows || "<tr><td colspan=5>—</td></tr>"}</tbody>
          </table>
        </div>
      </div>

      <div class="import-actions" style="margin-top:14px">
        <button type="button" class="btn primary" id="impGoReview">进入人工终审</button>
        <button type="button" class="btn tip" id="impBackUploadFromOpinion2">← 核对课程</button>
        <button type="button" class="btn" id="impAbandonFromOpinion">放弃本次（不入库）</button>
      </div>
    </div>`;

  const goUploadLocked = () => {
    paintImportUploadPage(null, { locked: true, preview: data });
    api("/api/accred/inbox")
      .then((inbox) => {
        if (state.importStep === 1 && state.importPreview) {
          paintImportUploadPage(inbox, { locked: true, preview: data });
        }
      })
      .catch(() => {});
  };
  $("impGoReview").onclick = () => paintImportWorkbench(data);
  $("impAbandonFromOpinion").onclick = () => abandonImportSession(data.session_id);
  $("impBackUploadFromOpinion") && ($("impBackUploadFromOpinion").onclick = goUploadLocked);
  $("impBackUploadFromOpinion2") && ($("impBackUploadFromOpinion2").onclick = goUploadLocked);
}

async function showAppDialog(opts = {}) {
  return new Promise((resolve) => {
    const existing = document.querySelector(".app-modal-back");
    if (existing) existing.remove();
    const title = opts.title || "提示";
    const body = opts.bodyHtml || `<p>${escapeHtml(opts.message || "")}</p>`;
    const confirmText = opts.confirmText || "确定";
    const cancelText = opts.cancelText || "";
    const needInput = Boolean(opts.inputPlaceholder || opts.requireInput);
    const wrap = document.createElement("div");
    wrap.className = "app-modal-back";
    wrap.setAttribute("role", "dialog");
    wrap.setAttribute("aria-modal", "true");
    wrap.innerHTML = `
      <div class="app-modal ${opts.tone === "warn" ? "is-warn" : ""}">
        <h3>${escapeHtml(title)}</h3>
        <div class="app-modal-body">${body}
          ${
            needInput
              ? `<textarea id="appModalInput" rows="3" placeholder="${escapeHtml(
                  opts.inputPlaceholder || "请填写理由（至少 8 字）"
                )}">${escapeHtml(opts.inputValue || "")}</textarea>
                 <p class="warn small" id="appModalHint" hidden>理由至少 8 个字，说明你为什么不跟系统/AI 建议走。</p>`
              : ""
          }
        </div>
        <div class="app-modal-actions">
          ${
            cancelText
              ? `<button type="button" class="btn tip" data-act="cancel">${escapeHtml(cancelText)}</button>`
              : ""
          }
          <button type="button" class="btn primary" data-act="ok">${escapeHtml(confirmText)}</button>
        </div>
      </div>`;
    const finish = (val) => {
      document.removeEventListener("keydown", onKey);
      wrap.remove();
      resolve(val);
    };
    const onKey = (e) => {
      if (e.key === "Escape") finish(cancelText ? false : true);
      if (e.key === "Enter" && !needInput) finish(true);
    };
    wrap.addEventListener("click", (e) => {
      if (e.target === wrap && cancelText) finish(false);
    });
    wrap.querySelector('[data-act="ok"]').onclick = () => {
      if (!needInput) {
        finish(true);
        return;
      }
      const v = (wrap.querySelector("#appModalInput")?.value || "").trim();
      if (opts.requireInput && v.length < (opts.minLen || 8)) {
        const hint = wrap.querySelector("#appModalHint");
        if (hint) hint.hidden = false;
        wrap.querySelector("#appModalInput")?.focus();
        return;
      }
      finish(v);
    };
    wrap.querySelector('[data-act="cancel"]')?.addEventListener("click", () => finish(false));
    document.addEventListener("keydown", onKey);
    document.body.appendChild(wrap);
    (wrap.querySelector("#appModalInput") || wrap.querySelector('[data-act="ok"]'))?.focus();
  });
}

async function abandonImportSession(sessionId) {
  const ok = await showAppDialog({
    title: "放弃本次入库？",
    tone: "warn",
    bodyHtml: `<p>材料<strong>不会</strong>写入数据库。</p><p class="muted small">放弃后可重新上传 ZIP 或接收教师传送包。</p>`,
    confirmText: "确认放弃",
    cancelText: "继续审核",
  });
  if (!ok) return;
  try {
    const r = await fetch("/api/import/pending/abandon", {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId }),
    });
    const res = await r.json();
    if (!res.ok) {
      await showAppDialog({
        title: "放弃失败",
        message: res.error || "放弃失败",
        confirmText: "知道了",
      });
      return;
    }
    state.importPreview = null;
    renderImportHome();
  } catch (err) {
    await showAppDialog({
      title: "放弃失败",
      message: "放弃失败：" + err.message,
      confirmText: "知道了",
    });
  }
}

function paintImportWorkbench(data) {
  setImportStep(3);
  const stage = $("impStage");
  const files = data.files || [];
  const slots = data.slot_choices || [];
  const summary = data.summary || {};
  const slotOpts = (cur) =>
    slots
      .map(
        (s) =>
          `<option value="${escapeHtml(s)}" ${s === cur ? "selected" : ""}>${escapeHtml(
            explainSlot(s)
          )}</option>`
      )
      .join("");

  stage.innerHTML = `
    <div class="imp-page imp-page-review">
      ${importCourseTargetHtml(data)}
      <div class="imp-page-head">
        <div>
          <h3>人工终审 · 逐份核对</h3>
          <p class="muted">左侧点选文件，右侧预览或下载原件核对。覆盖建议须写理由；所有决定记在你名下，进溯源页。</p>
          <p class="imp-reviewer-chip">本次终审人：<strong>${escapeHtml(
            (state.user && (state.user.display_name || state.user.username)) || "当前认证账号"
          )}</strong> · 入库/拒绝理由都会标明是谁写的</p>
        </div>
        <div class="imp-page-stats">
          <button type="button" class="btn tip" id="impBackUploadTop">← 核对课程</button>
          <button type="button" class="btn tip" id="impBackOpinionTop">← 系统/AI 意见</button>
          <span class="badge">共 ${files.length} 份</span>
          <span class="badge ok-badge">建议入库 ${
            summary.accepted ?? files.filter((f) => suggestOfFile(f) === "accept").length
          }</span>
          <span class="badge rej-badge">建议拒绝 ${
            summary.rejected ?? files.filter((f) => suggestOfFile(f) === "reject").length
          }</span>
        </div>
      </div>

      ${typePipelineHtml(data)}
      ${missingPolicyHtml(data)}
      <div class="hint-box" id="impRiskBox" style="margin-top:12px" hidden></div>

      <div class="imp-review-layout">
        <div class="card imp-file-list">
          <div class="imp-list-head">
            <strong>材料清单</strong>
            <div class="imp-toolbar">
              <button type="button" class="btn tip" id="impAcceptAll">按建议勾选</button>
              <button type="button" class="btn tip" id="impRejectAll">全部拒绝</button>
            </div>
          </div>
          <div id="impFileRows" class="imp-file-rows">
            ${files
              .map((f, idx) => {
                const accept = f.decision !== "reject";
                const sug = suggestOfFile(f);
                const vc = verdictClassOf(f);
                const conflict = overrideConflict(f, accept);
                return `<div class="imp-file-row compact ${accept ? "ok" : sug === "skip" ? "skip" : "rej"}" data-idx="${idx}" role="button" tabindex="0">
                  <div class="imp-row-top">
                    <span class="imp-verdict ${vc}">${escapeHtml(
                      labelOfFile(f)
                    )}</span>
                    <span class="imp-kind-badge">${escapeHtml(kindOfFile(f))}</span>
                    <span class="imp-fname">${escapeHtml(f.name)}</span>
                  </div>
                  <p class="imp-why muted">${escapeHtml(whyOfFile(f))}</p>
                  <div class="imp-meta">
                    <span class="badge">归类：${escapeHtml(explainSlot(f.system_slot))}</span>
                    ${f.clause_id ? `<span class="badge accent">${escapeHtml(f.clause_id)}</span>` : ""}
                  </div>
                  <div class="imp-row-actions" data-stop="1">
                    <label class="imp-decide">
                      <input type="checkbox" data-accept="${idx}" ${accept ? "checked" : ""} />
                      采纳入库
                    </label>
                    <label class="imp-slot">改到
                      <select data-slot="${idx}">${slotOpts(f.human_slot || f.system_slot)}</select>
                    </label>
                    <button type="button" class="btn tip small" data-dl="${idx}">下载</button>
                  </div>
                  <label class="imp-override" data-stop="1" data-override-wrap="${idx}" ${
                    conflict ? "" : "hidden"
                  }>
                    覆盖理由（必填）
                    <textarea data-reason="${idx}" rows="2" placeholder="至少 8 字：为何不跟系统/AI 建议走">${escapeHtml(
                      f.override_reason || ""
                    )}</textarea>
                  </label>
                </div>`;
              })
              .join("")}
          </div>
          <div class="imp-list-foot import-actions">
            <button type="button" class="btn primary" id="impCommit">确认终审，写入数据库</button>
            <button type="button" class="btn" id="impAbandon">放弃本次（不入库）</button>
          </div>
        </div>
        <div class="card imp-preview-pane" id="impPreviewPane">
          <h3>材料预览</h3>
          <p class="muted">请选择左侧文件；系统/AI 分析与正文显示在这里。</p>
        </div>
      </div>
    </div>`;

  const root = stage;
  const syncRowClass = (idx) => {
    const row = root.querySelector(`.imp-file-row[data-idx="${idx}"]`);
    const cb = root.querySelector(`[data-accept="${idx}"]`);
    if (!row || !cb) return;
    row.classList.toggle("ok", cb.checked);
    row.classList.toggle("rej", !cb.checked);
    const wrap = root.querySelector(`[data-override-wrap="${idx}"]`);
    if (wrap) wrap.hidden = !overrideConflict(files[idx], cb.checked);
  };
  const collectConflicts = () =>
    files
      .map((f, i) => {
        const cb = root.querySelector(`[data-accept="${i}"]`);
        const reason = (root.querySelector(`[data-reason="${i}"]`)?.value || "").trim();
        const accepted = Boolean(cb?.checked);
        if (!overrideConflict(f, accepted)) return null;
        return {
          idx: i,
          name: f.name,
          suggest: suggestOfFile(f),
          decision: accepted ? "accept" : "reject",
          reason,
        };
      })
      .filter(Boolean);
  const refreshRiskBox = () => {
    const box = $("impRiskBox");
    if (!box) return;
    const conflicts = collectConflicts();
    if (!conflicts.length) {
      box.hidden = true;
      box.innerHTML = "";
      return;
    }
    const missing = conflicts.filter((c) => c.reason.length < 8);
    box.hidden = false;
    box.innerHTML = `<strong>覆盖系统/AI 建议 ${conflicts.length} 份</strong>
      <p class="muted small">人会勾错。覆盖建议必须写理由，入库后写进溯源，专家佐证包能看见。</p>
      <ul class="opt-ol">${conflicts
        .map(
          (c) =>
            `<li>${escapeHtml(c.name)}：建议 ${c.suggest} → 你决定 ${c.decision}${
              c.reason.length < 8 ? " <span class=\"warn\">（未写够理由）</span>" : ""
            }</li>`
        )
        .join("")}</ul>
      ${missing.length ? `<p class="warn">还有 ${missing.length} 份没写满 8 字，不能确认入库。</p>` : ""}`;
  };
  const markActive = (idx) => {
    root.querySelectorAll(".imp-file-row").forEach((el) => {
      el.classList.toggle("active", Number(el.dataset.idx) === idx);
    });
  };

  async function downloadSessionFile(sessionId, f) {
    try {
      const q = encodeURIComponent(f.path);
      await downloadBinary(
        `/api/import/session/${encodeURIComponent(sessionId)}/download?path=${q}`,
        f.name || "material.bin"
      );
    } catch (err) {
      alert("下载失败：" + err.message);
    }
  }

  const showPreview = async (idx) => {
    const f = files[idx];
    if (!f) return;
    markActive(idx);
    const pane = $("impPreviewPane");
    const sug = suggestOfFile(f);
    const vc = verdictClassOf(f);
    pane.innerHTML = `<p class="muted">加载预览中…</p>`;
    try {
      const q = encodeURIComponent(f.path);
      const d = await api(`/api/import/session/${encodeURIComponent(data.session_id)}/file?path=${q}`);
      const text = d.preview?.text || f.snippet || "";
      const note = d.preview?.note || f.preview?.note || "";
      pane.innerHTML = `
        <div class="imp-preview-head">
          <div>
            <span class="imp-verdict ${vc}">${escapeHtml(labelOfFile(f))}</span>
            <h3>${escapeHtml(f.name)}</h3>
          </div>
          <button type="button" class="btn tip" id="impDlCurrent">下载原文件</button>
        </div>
        <div class="imp-eval-box ${vc}">
          <strong>${escapeHtml(labelOfFile(f))}</strong>
          <p>${escapeHtml(whyOfFile(f))}</p>
        </div>
        <p class="muted small">类型：${escapeHtml(kindOfFile(f))} · ${escapeHtml(f.kind_extract || "")}${
          note ? ` · ${escapeHtml(note)}` : ""
        }</p>
        ${analysisBlocksHtml(f)}
        <p class="muted small">${escapeHtml(f.path)}</p>
        <pre class="imp-preview-text">${escapeHtml(text || "（无文本预览，请下载原文件查看）")}</pre>`;
      $("impDlCurrent").onclick = () => downloadSessionFile(data.session_id, f);
    } catch (err) {
      pane.innerHTML = `<p class="warn">${escapeHtml(err.message)}</p>
        <button type="button" class="btn tip" id="impDlCurrent">下载原文件</button>
        <pre class="imp-preview-text">${escapeHtml(f.snippet || "")}</pre>`;
      $("impDlCurrent").onclick = () => downloadSessionFile(data.session_id, f);
    }
  };

  root.querySelectorAll(".imp-file-row").forEach((row) => {
    row.addEventListener("click", (e) => {
      if (e.target.closest("[data-stop]")) return;
      showPreview(Number(row.dataset.idx));
    });
  });
  root.querySelectorAll("[data-dl]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const f = files[Number(btn.dataset.dl)];
      if (f) downloadSessionFile(data.session_id, f);
    });
  });
  root.querySelectorAll("[data-accept]").forEach((cb) => {
    cb.addEventListener("change", async () => {
      const idx = Number(cb.dataset.accept);
      const f = files[idx];
      syncRowClass(idx);
      if (overrideConflict(f, cb.checked)) {
        const reasonEl = root.querySelector(`[data-reason="${idx}"]`);
        if (reasonEl && reasonEl.value.trim().length < 8) {
          const typed = await showAppDialog({
            title: "你覆盖了系统/AI 建议",
            tone: "warn",
            bodyHtml: `<p>「${escapeHtml(f.name)}」系统建议 <strong>${escapeHtml(
              labelOfFile(f)
            )}</strong>，你改成了 <strong>${cb.checked ? "入库" : "拒绝"}</strong>。</p>
              <p class="muted">人会勾错。请写明依据（打开过原件、对照条款、或教师说明）。至少 8 字。</p>`,
            inputPlaceholder: "例如：已打开原件，确认为实验报告扫描件，文件名虽像广告但正文是学生数据。",
            requireInput: true,
            minLen: 8,
            confirmText: "写下理由并保留",
            cancelText: "撤销这次勾选",
          });
          if (typed === false) {
            cb.checked = !cb.checked;
            syncRowClass(idx);
          } else if (typeof typed === "string" && reasonEl) {
            reasonEl.value = typed;
          }
        }
      }
      refreshRiskBox();
    });
  });
  root.querySelectorAll("[data-reason]").forEach((el) => {
    el.addEventListener("input", refreshRiskBox);
  });
  if (files.length) showPreview(0);
  refreshRiskBox();

  $("impAcceptAll").onclick = () => {
    files.forEach((f, i) => {
      const cb = root.querySelector(`[data-accept="${i}"]`);
      if (!cb) return;
      cb.checked = suggestOfFile(f) === "accept";
      syncRowClass(i);
    });
    refreshRiskBox();
  };
  $("impRejectAll").onclick = () => {
    root.querySelectorAll("[data-accept]").forEach((cb) => {
      cb.checked = false;
      syncRowClass(Number(cb.dataset.accept));
    });
    refreshRiskBox();
  };
  const goUploadLocked = () => {
    paintImportUploadPage(null, { locked: true, preview: data });
    api("/api/accred/inbox")
      .then((inbox) => {
        if (state.importStep === 1 && state.importPreview) {
          paintImportUploadPage(inbox, { locked: true, preview: data });
        }
      })
      .catch(() => {});
  };
  $("impBackOpinionTop") && ($("impBackOpinionTop").onclick = () => paintImportOpinionPage(data));
  $("impBackUploadTop") && ($("impBackUploadTop").onclick = goUploadLocked);
  $("impAbandon").onclick = () => abandonImportSession(data.session_id);

  $("impCommit").onclick = async () => {
    const conflicts = collectConflicts();
    const missing = conflicts.filter((c) => c.reason.length < 8);
    if (missing.length) {
      await showAppDialog({
        title: "还不能入库",
        tone: "warn",
        message: `有 ${missing.length} 份覆盖了系统/AI 建议但没写满理由。请补全后再确认。`,
        confirmText: "回去补理由",
      });
      return;
    }
    if (conflicts.length) {
      const ok = await showAppDialog({
        title: "确认覆盖建议？",
        tone: "warn",
        bodyHtml: `<p>你改了 ${conflicts.length} 份系统/AI 建议，理由会写入溯源并进入专家佐证包。</p>
          <ul class="opt-ol">${conflicts
            .map(
              (c) =>
                `<li>${escapeHtml(c.name)}：${escapeHtml(c.suggest)} → ${escapeHtml(
                  c.decision
                )}（${escapeHtml(c.reason)}）</li>`
            )
            .join("")}</ul>`,
        confirmText: "确认并入库",
        cancelText: "再核对一遍",
      });
      if (!ok) return;
    }
    const decisions = files.map((f, i) => {
      const cb = root.querySelector(`[data-accept="${i}"]`);
      const sel = root.querySelector(`[data-slot="${i}"]`);
      const reason = (root.querySelector(`[data-reason="${i}"]`)?.value || "").trim();
      return {
        path: f.path,
        decision: cb?.checked ? "accept" : "reject",
        human_slot: sel?.value || f.human_slot || f.system_slot,
        override_reason: reason,
      };
    });
    setImportStep(4);
    stage.innerHTML = `<div class="card"><p class="muted">正在按你的终审结果写入 SQLite…</p></div>`;
    try {
      const r = await fetch("/api/import/zip/commit", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: data.session_id, decisions }),
      });
      const result = await r.json();
      if (!result.ok) {
        stage.innerHTML = `<div class="card"><p class="warn">${escapeHtml(
          result.error || "入库失败"
        )}</p>
          <button type="button" class="btn" id="impBackReview">返回终审</button></div>`;
        $("impBackReview").onclick = () => paintImportWorkbench(data);
        return;
      }
      invalidateAnalyzeCache("import");
      try {
        const courses = await api("/api/courses");
        state.courses = courses.items;
        const stats = await api("/api/stats");
        state.stats = stats;
        paintAccredHeader(stats);
      } catch (_) {}
      stage.innerHTML =
        `<div class="card"><p class="ok">终审完成并已落库。</p>
          <button type="button" class="btn primary" id="impAgain">继续入库下一包</button>
          ${
            result.course_id
              ? `<button type="button" class="btn" id="impDlEvidence">下载本课专家佐证包</button>`
              : ""
          }</div>` +
        renderImportResult(result) +
        `<div class="hint-box" style="margin-top:12px">
          <strong>已写入真实数据库</strong><br/>
          库文件：<code>${escapeHtml(result.db_path || "")}</code><br/>
          可用脚本验证：<code>python scripts/verify_db_after_import.py --course-id ${escapeHtml(
            result.course_id || ""
          )}</code>
        </div>`;
      $("impAgain").onclick = () => renderImportHome();
      $("impDlEvidence")?.addEventListener("click", async () => {
        try {
          await downloadEvidencePack(result.course_id, result.course_name || result.course_id);
        } catch (err) {
          await showAppDialog({ title: "专家佐证包下载失败", message: err.message, confirmText: "知道了" });
        }
      });
    } catch (err) {
      stage.innerHTML = `<div class="card"><p class="warn">确认入库失败：${escapeHtml(
        err.message
      )}</p>
        <button type="button" class="btn" id="impBackReview">返回终审</button></div>`;
      $("impBackReview").onclick = () => paintImportWorkbench(data);
    }
  };
}

function renderImportResult(data) {
  const lint = data.structure_lint || {};
  const ai = data.ai_lint || {};
  const cls = data.classification || ai.classification || {};
  const gap = data.gap_checklist || ai.gap_checklist || lint.gap_checklist || {};
  const human = data.human_review || {};
  const summary = human.summary || cls.summary || lint.classify_summary || {};
  const rejected = human.rejected || data.rejected || cls.rejected || ai.rejected || [];
  const acceptedSrc = human.accepted || cls.accepted || [];
  const written = data.ok === true;
  const warns = (lint.warnings || []).map((w) => `<li>${escapeHtml(w)}</li>`).join("");
  const acceptedList = acceptedSrc
    .slice(0, 30)
    .map((it) => {
      const name = String(it.file_name || it.path || "").split(/[/\\\\]/).pop();
      const slot = it.slot || it.human_slot || it.system_slot;
      return `<li>${written ? "✓ 已写入" : "○ 可分类（尚未写入）"} ${escapeHtml(name)} → ${escapeHtml(explainSlot(slot))}</li>`;
    })
    .join("");
  const rejectedList = rejected
    .map((it) => {
      const name = String(it.path || it.file_name || "").split(/[/\\\\]/).pop();
      return `<li class="rej">✗ 未入库 ${escapeHtml(name)} — ${escapeHtml(it.reject_reason || "人工未采纳 / 无法归类")}</li>`;
    })
    .join("");
  const skippedDup = data.skipped_duplicates || [];
  const skippedList = skippedDup
    .slice(0, 20)
    .map(
      (it) =>
        `<li class="warn">⊘ 防重复 ${escapeHtml(it.file || "")} — ${escapeHtml(it.reason || it.kind || "")}</li>`
    )
    .join("");
  const clauseRows = (gap.clause_checklist || [])
    .map((r) => {
      const tone = r.status === "缺材料" ? "rej" : r.status === "部分具备" ? "warn" : "";
      return `<tr class="${tone}"><td>${escapeHtml(r.status)}</td><td>${escapeHtml(r.clause)}</td><td>${escapeHtml(r.need)}</td></tr>`;
    })
    .join("");
  const missRows = (gap.missing_materials || [])
    .map((m) => `<tr><td>${escapeHtml(m.level)}</td><td>${escapeHtml(m.material)}</td><td>${escapeHtml(m.standard)}</td><td>${escapeHtml(m.action)}</td></tr>`)
    .join("");
  const stats = data.stats
    ? Object.entries(data.stats).map(([k, v]) => `<span class="badge">${escapeHtml(k)} ${v}</span>`).join(" ")
    : "";
  const status = data.ok
    ? `<p class="ok">✓ ${escapeHtml(data.message || "入库成功")} · <code>${escapeHtml(data.course_id)}</code></p>`
    : `<p class="warn">✗ ${escapeHtml(data.error || "失败")}</p>`;
  const acceptN = summary.accepted ?? acceptedSrc.length;
  const rejectN = summary.rejected ?? rejected.length;
  const totalN = summary.total_files ?? acceptN + rejectN;
  return `
    ${status}
    ${data.ok ? `<div class="pill-row" style="margin:8px 0">${stats}</div>` : ""}
    ${
      data.ok
        ? `<div class="hint-box" style="margin-bottom:12px">材料影响分析已写入快照。请到「结果分析」→「补充材料影响」查看文件×条款升降与可视化（入库页只确认写入结果）。
        ${data.course_id ? `课程 id：<code>${escapeHtml(data.course_id)}</code>` : ""}</div>`
        : ""
    }
    <div class="card" style="margin-bottom:12px">
      <h3>按工程标准：你还缺什么文件？</h3>
      <div class="imp-policy-banner">
        <strong>缺失不等于拦入库</strong>
        <p>${escapeHtml((gap.missing_policy || {}).headline || "缺材料可以导入，分数会低；系统建议补充，不是禁止提交。")}</p>
      </div>
      <p class="muted">${escapeHtml(gap.headline || "根据本次分类结果对照常用实验教学相关条款。")}</p>
      <div class="table-wrap"><table class="data">
        <thead><tr><th>状态</th><th>条款</th><th>建议准备的文件（人话）</th></tr></thead>
        <tbody>${clauseRows || "<tr><td colspan=3>—</td></tr>"}</tbody>
      </table></div>
      ${missRows ? `<p class="muted" style="margin-top:10px">材料类型缺口</p><div class="table-wrap"><table class="data"><thead><tr><th>优先级</th><th>缺什么</th><th>对应标准</th><th>怎么补</th></tr></thead><tbody>${missRows}</tbody></table></div>` : ""}
      <ul class="opt-ol" style="margin-top:8px">${(gap.plain_tips || []).map((t) => `<li>${escapeHtml(t)}</li>`).join("")}</ul>
    </div>
    <div class="grid cols-2 imp-result-grid">
      <div class="card imp-result-card">
        <h3>本次文件处理（按人工终审）</h3>
        <p class="muted">入库 ${acceptN} · 拒绝 ${rejectN} · 扫描 ${totalN}</p>
        <div class="imp-result-scroll">
          <ul class="opt-ol">${acceptedList || "<li>—</li>"}</ul>
          ${
            rejected.length
              ? `<p class="warn"><strong>拒绝 / 未入库 ${rejected.length}</strong></p><ul class="opt-ol">${rejectedList}</ul>`
              : `<p class="muted">本次无拒绝项（若系统曾建议拒绝但你勾选了入库，会计入上方「已写入」）。</p>`
          }
          ${
            skippedDup.length
              ? `<p class="warn"><strong>防重复跳过 ${skippedDup.length}</strong></p><ul class="opt-ol">${skippedList}</ul>`
              : ""
          }
        </div>
      </div>
      <div class="card imp-result-card">
        <h3>其他警告</h3>
        <div class="imp-result-scroll">
          <ul class="opt-ol">${warns || "<li>无</li>"}</ul>
          <p class="muted" style="margin-top:8px">原则：可分类才入库；缺材料只提醒；充数文件一律不入库（除非你在终审中改类并勾选采纳）。</p>
        </div>
      </div>
    </div>`;
}

function bindImpactPanel(data) {
  const load = async () => {
    const sel = $("impactCourseSel");
    const box = $("impactPanel");
    if (!sel || !box) return;
    const cid = sel.value;
    if (!cid) {
      box.innerHTML = `<p class="muted">请选择课程。</p>`;
      return;
    }
    box.innerHTML = `<p class="muted">加载材料影响…</p>`;
    try {
      const h = await api(`/api/analyze/history?course_id=${encodeURIComponent(cid)}`);
      if (h.latest_diff) {
          box.innerHTML = renderImpactAnalysis(h.latest_diff);
          bindRefAddButtons(box);
        } else
        box.innerHTML = `<p class="muted">该课尚无补充/重导对比。请先在「课程入库」用补充材料导入，再回到本页刷新。</p>
          <p class="muted">已有快照 ${((h.snapshots || []).length)} 条。</p>`;
    } catch (err) {
      box.innerHTML = `<p class="muted">加载失败：${escapeHtml(err.message)}</p>`;
    }
  };
  $("impactReload")?.addEventListener("click", load);
  $("impactCourseSel")?.addEventListener("change", load);
  if ($("impactCourseSel")?.value) load();
}

function renderImpactAnalysis(diff) {
  if (!diff) {
    return `<p class="muted">无对比数据。</p>`;
  }
  const att = diff.attainment || {};
  const delta = att.delta ?? 0;
  const deltaCls = delta > 0.05 ? "up" : delta < -0.05 ? "down" : "flat";
  const deltaTxt = delta > 0 ? `+${delta}` : `${delta}`;

  const legend = diff.legend || {};
  const matrix = diff.impact_matrix || {};
  const cols = matrix.cols || [];
  const rows = matrix.rows || [];
  const cells = matrix.cells || {};

  let matrixHtml = "";
  if (rows.length && cols.length) {
    matrixHtml = `<div class="table-wrap impact-matrix-wrap"><table class="data impact-matrix">
      <thead><tr><th>本批文件 \\ 条款</th>${cols.map((c) => `<th>${escapeHtml(c)}</th>`).join("")}</tr></thead>
      <tbody>${rows
        .map((fn) => {
          return `<tr><th class="rowhead">${escapeHtml(fn)}</th>${cols
            .map((c) => {
              const v = cells[`${fn}||${c}`];
              if (!v) return `<td class="miss">·</td>`;
              const label = v === "up" ? "↑抬分" : v === "down" ? "↓拉分" : "●关联";
              return `<td class="hit-${v}">${label}</td>`;
            })
            .join("")}</tr>`;
        })
        .join("")}</tbody></table></div>
      <p class="muted viz-legend">矩阵：↑抬分 = ${escapeHtml(legend.up || "条款分上升")}；↓拉分 = ${escapeHtml(
      legend.down || "条款分下降"
    )}；●关联 = ${escapeHtml(legend.hit || "已挂条款但分未变")}</p>`;
  }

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
      return `<div class="dual-bar-row ${dCls} refable" data-ref='${jattr({
        ref_id: `dual-${r.clause_id}`,
        ref_type: "dual_bar_clause",
        title: `${r.clause_id} 导入前后`,
        clause_id: r.clause_id,
        payload: { before: r.before, after: r.after, delta: r.delta, why: r.why, related_files: r.related_files, entry: r.entry },
      })}'>
        <button type="button" class="ref-add" data-ref-add>引用</button>
        <div class="dual-label"><strong>${escapeHtml(r.clause_id)}</strong> ${escapeHtml(r.title || "")}
          <span class="muted">${escapeHtml(r.before_level || "—")}→${escapeHtml(r.after_level || "—")}${
        r.entry === "new" ? " ·新纳入" : r.entry === "drop" ? " ·退出评分" : ""
      }</span>
        </div>
        <div class="dual-tracks">
          <div class="dual-track" title="导入前"><i style="width:${r.before == null ? 0 : b}%;background:#a8b5ae"></i><em>前 ${r.before ?? "未纳入"}</em></div>
          <div class="dual-track" title="导入后"><i style="width:${r.after == null ? 0 : a}%;background:${scoreColor(r.after)}"></i><em>后 ${r.after ?? "未纳入"}</em></div>
        </div>
        <div class="dual-delta ${dCls}">${dTxt}</div>
        <p class="muted dual-why">${escapeHtml(r.why || "")}${
        (r.related_files || []).length
          ? " · 相关文件：" + escapeHtml(r.related_files.join("、"))
          : ""
      }</p>
      </div>`;
    })
    .join("");

  const fileCards = (diff.file_impacts || [])
    .map((f) => {
      let ocls = f.overall || "none";
      const nd = Number(f.net_delta);
      // 前端兜底：净影响为负却标成 up 时，纠正为 down（兼容旧逻辑）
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
      return `<div class="file-impact-card ${ocls} refable" data-ref='${jattr({
        ref_id: `file-${f.file}`,
        ref_type: "impact_file_row",
        title: f.file,
        payload: { overall: ocls, hit_clauses: f.hit_clauses, net_delta: f.net_delta, explain: f.explain },
      })}'>
        <button type="button" class="ref-add" data-ref-add>引用</button>
        <div class="fic-top"><strong>${escapeHtml(f.file)}</strong><span class="badge">${escapeHtml(badge)}</span></div>
        <div class="muted">分类 ${escapeHtml(explainSlot(f.slot))} · 命中 ${escapeHtml(hits)}</div>
        <div class="fic-delta dual-delta ${dCls}">净影响 Δ ${deltaTxt}</div>
        <p>${escapeHtml(f.explain || "")}</p>
      </div>`;
    })
    .join("");

  return `<div class="impact-analysis">
    <p>${escapeHtml(diff.summary || "")}</p>
    <div class="hist-att ${deltaCls}">
      <span>加权达成指数</span>
      <strong>${att.before ?? "—"} → ${att.after ?? "—"}</strong>
      <em>${deltaTxt}</em>
    </div>
    <h4 class="impact-h">① 文件 × 工程标准影响矩阵</h4>
    ${matrixHtml || `<p class="muted">本批无新增可映射文件。</p>`}
    <h4 class="impact-h">② 各条款导入前后双条对比</h4>
    <p class="muted viz-legend">${escapeHtml(legend.bar || "浅条=导入前，深条=导入后")}</p>
    <div class="dual-bar-list">${dualBars || `<p class="muted">无条款数据</p>`}</div>
    <h4 class="impact-h">③ 本批文件影响说明</h4>
    <div class="file-impact-grid">${fileCards || `<p class="muted">无</p>`}</div>
  </div>`;
}

function renderHistoryDiffCard(diff) {
  // 兼容旧调用：课程详情里复用同一套可视化
  return `<div class="card hist-diff" style="margin-bottom:12px">
    <h3>补充材料影响（文件 → 工程标准）</h3>
    ${renderImpactAnalysis(diff)}
  </div>`;
}

function explainSlot(slot) {
  return ({
    "03_course": "课程大纲/目标/考核",
    "04_experiments": "实验指导",
    "06_resources": "设备与安全",
    "07_assignments": "学生报告/评价",
    "01_outcomes": "毕业要求说明",
    "02_skills": "技能说明",
    "05_knowledge": "知识点",
    "standards": "标准条款佐证",
  }[slot] || slot || "—");
}

function bindGo(root) {
  root.querySelectorAll("[data-go]").forEach((el) => {
    el.addEventListener("click", () => openNode(JSON.parse(el.dataset.go)));
  });
}

function jattr(obj) {
  return JSON.stringify(obj).replaceAll("&", "&amp;").replaceAll("'", "&#39;");
}
function escapeHtml(s) {
  return String(s ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;");
}

/** 生成可引用外壳：引用按钮 + data-ref（供点选/框选/Alt+点击） */
function withRef(ref, innerHtml, { tag = "div", className = "", extraAttrs = "" } = {}) {
  const r = {
    ref_id: ref.ref_id || `${ref.ref_type || "block"}-${Math.random().toString(36).slice(2, 8)}`,
    ref_type: ref.ref_type || "block",
    title: ref.title || ref.ref_id || "结果块",
    clause_id: ref.clause_id || null,
    course_id: ref.course_id || null,
    payload: ref.payload || {},
  };
  return `<${tag} class="refable ${className}" data-ref='${jattr(r)}' ${extraAttrs}>
    <button type="button" class="ref-add" data-ref-add title="加入对话引用">引用</button>
    ${innerHtml}
  </${tag}>`;
}

function bindAllRefs(root) {
  bindRefAddButtons(root || document);
  paintRefHighlights();
}

boot().catch((err) => {
  $("main").innerHTML = `<p class="muted">加载失败：${escapeHtml(err.message)}</p>`;
});

/* ===== 认证助手：引用托盘 + 框选 + RAG 对话 ===== */
state.agentRefs = state.agentRefs || [];
state.agentBoxing = false;

function bindRefAddButtons(root) {
  if (!root) return;
  root.querySelectorAll("[data-ref-add]").forEach((btn) => {
    btn.onclick = (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      const host = btn.closest("[data-ref]");
      if (!host) return;
      try {
        addAgentRef(JSON.parse(host.dataset.ref));
      } catch (_) {}
    };
  });
  paintRefHighlights();
}

function addAgentRef(ref) {
  if (!ref?.ref_id) return;
  if (state.agentRefs.some((r) => r.ref_id === ref.ref_id)) return;
  state.agentRefs.push(ref);
  renderAgentRefs();
  paintRefHighlights();
  openAgentPanel();
}

function removeAgentRef(id) {
  state.agentRefs = state.agentRefs.filter((r) => r.ref_id !== id);
  renderAgentRefs();
  paintRefHighlights();
}

function renderAgentRefs() {
  const box = $("agentRefs");
  if (!box) return;
  if (!state.agentRefs.length) {
    box.innerHTML = `<span class="muted">未选择引用 — 打开「引用/框选模式」可连续多选；平时不显示引用按钮</span>`;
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
    b.onclick = () => removeAgentRef(b.dataset.rm);
  });
  const input = $("agentInput");
  if (input) input.placeholder = `基于已选 ${state.agentRefs.length} 块结果，请问…`;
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
  const p = $("agentPanel");
  if (!p) return;
  p.classList.add("is-open");
  renderAgentRefs();
  renderAgentQuick();
}

function closeAgentPanel() {
  const p = $("agentPanel");
  if (!p) return;
  p.classList.remove("is-open");
  state.agentBoxing = false;
  document.body.classList.remove("agent-boxing");
  const mq = $("agentMarquee");
  if (mq) mq.classList.remove("is-on");
  const boxBtn = $("agentBoxMode");
  if (boxBtn) boxBtn.textContent = "引用/框选模式";
}

function renderAgentQuick() {
  const q = $("agentQuick");
  if (!q) return;
  const items = state.mode === "handbook"
    ? state.agentRefs.length
      ? ["根据选中章节，下一步怎么操作？", "这里有哪些容易踩坑的地方？", "请用更短步骤复述这段"]
      : ["怎么做课程入库终审？", "补充材料和新建有什么区别？", "系统建议拒绝的文件还能入库吗？"]
    : state.agentRefs.length
    ? ["这些块分别说明什么？", "为什么分数这样？", "要抬分该补什么材料？"]
    : ["和上次补充比哪里变了？", "优先补哪类材料？", "怎么打开使用说明？"];
  q.innerHTML = items.map((t) => `<button type="button" data-q="${escapeHtml(t)}">${escapeHtml(t)}</button>`).join("");
  q.querySelectorAll("[data-q]").forEach((b) => {
    b.onclick = () => {
      $("agentInput").value = b.dataset.q;
      $("agentForm").requestSubmit();
    };
  });
}

function agentContext() {
  return {
    page: state.mode,
    role: "accred",
    course_id: state.analyzeFocus?.courseId || state.analyzeFocus?.pyramidCourse || state.selectedCourseId || null,
    clause_id: state.analyzeFocus?.clauseId || state.selectedClauseId || null,
  };
}

async function sendAgentChat(message) {
  const msgs = $("agentMsgs");
  msgs.insertAdjacentHTML("beforeend", `<div class="agent-bubble user">${escapeHtml(message)}</div>`);
  msgs.insertAdjacentHTML("beforeend", `<div class="agent-bubble bot" id="agentPending">检索中…</div>`);
  msgs.scrollTop = msgs.scrollHeight;
  try {
    const r = await fetch("/api/agent/chat", {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message,
        context: agentContext(),
        selections: state.agentRefs,
      }),
    });
    const data = await r.json();
    const pending = $("agentPending");
    if (pending) pending.remove();
    const bodyMd = data.answer_markdown || data.error || "无回答";
    const citeMd = (data.citations || []).length
      ? "\n\n**引用**\n\n" + (data.citations || []).slice(0, 6).map((c) => `- ${c.type}: ${c.title}`).join("\n")
      : "";
    const actMd = (data.suggested_actions || []).length
      ? "\n\n**建议下一步**\n\n" + (data.suggested_actions || []).map((a) => `- ${a}`).join("\n")
      : "";
    const modeLine = data.mode ? `\n\n> mode=${data.mode}` : "";
    msgs.insertAdjacentHTML(
      "beforeend",
      `<div class="agent-bubble bot md-bubble">${renderMarkdownLite(bodyMd + citeMd + actMd + modeLine)}</div>`
    );
  } catch (err) {
    const pending = $("agentPending");
    if (pending) pending.remove();
    msgs.insertAdjacentHTML("beforeend", `<div class="agent-bubble bot">请求失败：${escapeHtml(err.message)}</div>`);
  }
  msgs.scrollTop = msgs.scrollHeight;
}

function initAgentUi() {
  const fab = $("agentFab");
  const panel = $("agentPanel");
  const closeBtn = $("agentClose");
  if (!fab || !panel || !closeBtn) return;

  closeBtn.addEventListener("click", (ev) => {
    ev.preventDefault();
    ev.stopPropagation();
    closeAgentPanel();
  });

  // 拖动悬浮框（拖标题栏）
  const head = panel.querySelector(".agent-head");
  if (head) {
    let drag = null;
    head.addEventListener("mousedown", (ev) => {
      if (ev.button !== 0) return;
      if (ev.target.closest("button")) return;
      const r = panel.getBoundingClientRect();
      drag = { dx: ev.clientX - r.left, dy: ev.clientY - r.top };
      panel.classList.add("is-dragged");
      ev.preventDefault();
    });
    window.addEventListener("mousemove", (ev) => {
      if (!drag) return;
      const maxX = window.innerWidth - panel.offsetWidth - 8;
      const maxY = window.innerHeight - panel.offsetHeight - 8;
      const x = Math.max(8, Math.min(maxX, ev.clientX - drag.dx));
      const y = Math.max(8, Math.min(maxY, ev.clientY - drag.dy));
      panel.style.left = `${x}px`;
      panel.style.top = `${y}px`;
    });
    window.addEventListener("mouseup", () => {
      drag = null;
    });
  }

  fab.addEventListener("click", (ev) => {
    ev.preventDefault();
    ev.stopPropagation();
    if (panel.classList.contains("is-open")) closeAgentPanel();
    else {
      openAgentPanel();
      const ctx = agentContext();
      $("agentCtxLabel").textContent = ctx.course_id
        ? `上下文课 ${ctx.course_id}${ctx.clause_id ? " · " + ctx.clause_id : ""}`
        : "可框选分析结果再提问";
    }
  });

  $("agentClearRefs").onclick = () => {
    state.agentRefs = [];
    renderAgentRefs();
    paintRefHighlights();
  };
  $("agentForm").onsubmit = async (ev) => {
    ev.preventDefault();
    const msg = $("agentInput").value.trim();
    if (!msg) return;
    $("agentInput").value = "";
    await sendAgentChat(msg);
  };

  let start = null;
  const mq = $("agentMarquee");
  const setBoxingUi = (on) => {
    state.agentBoxing = on;
    document.body.classList.toggle("agent-boxing", on);
    $("agentBoxMode").textContent = on ? "结束引用（可连续框选）" : "引用/框选模式";
    if (!on && mq) mq.classList.remove("is-on");
    const ctx = $("agentCtxLabel");
    if (ctx && on) ctx.textContent = "虚线块可点选或框选；可连续多次，点「结束引用」退出";
  };
  $("agentBoxMode").onclick = () => {
    setBoxingUi(!state.agentBoxing);
  };
  window.addEventListener("mousedown", (ev) => {
    if (!state.agentBoxing) return;
    if (ev.target.closest(".agent-panel") || ev.target.closest(".agent-fab")) return;
    if (ev.target.closest("[data-ref-add]")) return;
    start = { x: ev.clientX, y: ev.clientY };
    if (mq) {
      mq.classList.add("is-on");
      mq.style.left = `${start.x}px`;
      mq.style.top = `${start.y}px`;
      mq.style.width = "0px";
      mq.style.height = "0px";
    }
  });
  window.addEventListener("mousemove", (ev) => {
    if (!state.agentBoxing || !start || !mq) return;
    const x = Math.min(start.x, ev.clientX);
    const y = Math.min(start.y, ev.clientY);
    mq.style.left = `${x}px`;
    mq.style.top = `${y}px`;
    mq.style.width = `${Math.abs(ev.clientX - start.x)}px`;
    mq.style.height = `${Math.abs(ev.clientY - start.y)}px`;
  });
  window.addEventListener("mouseup", (ev) => {
    if (!state.agentBoxing || !start) return;
    const x1 = Math.min(start.x, ev.clientX);
    const y1 = Math.min(start.y, ev.clientY);
    const x2 = Math.max(start.x, ev.clientX);
    const y2 = Math.max(start.y, ev.clientY);
    const dragged = Math.abs(ev.clientX - start.x) > 6 || Math.abs(ev.clientY - start.y) > 6;
    start = null;
    if (mq) mq.classList.remove("is-on");

    let added = 0;
    if (!dragged) {
      // 单击：加入当前块（不退出模式，可继续选）
      const host = ev.target.closest("[data-ref]");
      if (host) {
        try {
          addAgentRef(JSON.parse(host.dataset.ref));
          added = 1;
        } catch (_) {}
      }
    } else {
      document.querySelectorAll("[data-ref]").forEach((el) => {
        const r = el.getBoundingClientRect();
        if (!(r.left < x2 && r.right > x1 && r.top < y2 && r.bottom > y1)) return;
        try {
          addAgentRef(JSON.parse(el.dataset.ref));
          added += 1;
        } catch (_) {}
      });
    }
    // 保持引用模式，便于连续多次框选/点选；用户再点「结束引用」才退出
    const ctx = $("agentCtxLabel");
    if (ctx && added) ctx.textContent = `已选 ${state.agentRefs.length} 块 · 可继续框选或点选，点「结束引用」退出`;
  });

  // Alt+点击任意带 data-ref 的模块 → 加入引用（无需进入框选）
  window.addEventListener(
    "click",
    (ev) => {
      if (!ev.altKey) return;
      if (ev.target.closest(".agent-panel") || ev.target.closest(".agent-fab")) return;
      const host = ev.target.closest("[data-ref]");
      if (!host) return;
      ev.preventDefault();
      ev.stopPropagation();
      try {
        addAgentRef(JSON.parse(host.dataset.ref));
      } catch (_) {}
    },
    true
  );
}

initAgentUi();
