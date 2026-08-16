const state = {
  tab: "pyramid",
  schema: [],
  stats: null,
  courses: [],
  selectedCourseId: null,
  selectedTable: null,
  grs: [],
  relations: [],
  courseDetail: null,
  focus: null, // { layer, id, label }
  openLayer: "experiments", // L2 category
};

const $ = (id) => document.getElementById(id);

async function api(path) {
  const r = await fetch(path);
  if (!r.ok) throw new Error(`${path} -> ${r.status}`);
  return r.json();
}

async function boot() {
  const [stats, schema, courses, grs] = await Promise.all([
    api("/api/stats"),
    api("/api/schema"),
    api("/api/courses"),
    api("/api/graduation-requirements"),
  ]);
  state.stats = stats;
  state.schema = schema.tables;
  state.courses = courses.items;
  state.grs = grs.items;
  state.selectedTable = state.schema[0]?.name || null;
  state.selectedCourseId = state.courses[0]?.course_id || null;

  $("statsBox").innerHTML = `
    <div><strong>${stats.db_name}</strong></div>
    <div>课程 ${stats.courses} · 实验 ${stats.experiments} · 关系 ${stats.relations}</div>
    <div>文件 ${stats.artifacts} · 学生产出 ${stats.student_works} · 资源 ${stats.resources}</div>
  `;

  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.tab = btn.dataset.tab;
      state.focus = null;
      render();
    });
  });

  render();
}

function setWorkspaceMode() {
  const ws = $("workspace");
  ws.classList.toggle("pyramid-mode", state.tab === "pyramid");
}

function render() {
  setWorkspaceMode();
  if (state.tab === "pyramid") return renderPyramid();
  if (state.tab === "schema") return renderSchema();
  if (state.tab === "courses") return renderCourses();
  if (state.tab === "grs") return renderGrs();
  if (state.tab === "relations") return renderRelations();
  if (state.tab === "artifacts") return renderArtifacts();
}

/* ========== 课程金字塔（核心可视化） ========== */
async function renderPyramid() {
  const side = $("side");
  const main = $("main");

  // Ensure third column exists for detail panel
  let panel = document.getElementById("detailPanel");
  if (!panel) {
    panel = document.createElement("aside");
    panel.className = "side";
    panel.id = "detailPanel";
    $("workspace").appendChild(panel);
  }
  panel.style.display = "";

  side.innerHTML = `
    <h2>选择课程（第一级）</h2>
    <input class="search" id="courseSearch" placeholder="筛选课程…" />
    <div id="courseNav"></div>
    <div class="hint-box" style="margin-top:12px">
      <strong>怎么看</strong><br/>
      1. 左选课程<br/>
      2. 中看三层金字塔<br/>
      3. 点第二层看明细，点第三层看支撑关系<br/>
      4. 下方矩阵看「实验×毕业要求」
    </div>
  `;

  const paintNav = (q = "") => {
    const list = state.courses.filter(
      (c) => !q || c.name.includes(q) || (c.course_code || "").includes(q)
    );
    $("courseNav").innerHTML =
      list
        .map(
          (c) => `
      <button class="nav-item ${state.selectedCourseId === c.course_id ? "active" : ""}" data-cid="${c.course_id}">
        ${c.name}
        <span class="sub">${c.course_code || "无代码"} · 实验 ${c.experiment_count}</span>
      </button>`
        )
        .join("") || `<p class="muted">无匹配</p>`;
    $("courseNav").querySelectorAll("[data-cid]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        state.selectedCourseId = btn.dataset.cid;
        state.focus = null;
        state.openLayer = "experiments";
        paintNav($("courseSearch").value.trim());
        await loadAndPaintPyramid();
      });
    });
  };
  $("courseSearch").addEventListener("input", (e) => paintNav(e.target.value.trim()));
  paintNav();
  await loadAndPaintPyramid();
}

async function loadAndPaintPyramid() {
  const main = $("main");
  const panel = $("detailPanel");
  if (!state.selectedCourseId) {
    main.innerHTML = `<p class="muted">请选择课程</p>`;
    panel.innerHTML = "";
    return;
  }
  main.innerHTML = `<p class="muted">加载课程图谱…</p>`;
  const data = await api(`/api/courses/${encodeURIComponent(state.selectedCourseId)}`);
  state.courseDetail = data;
  paintPyramid(data);
}

function paintPyramid(data) {
  const c = data.course;
  const layers = [
    { key: "info", label: "基本信息", count: 1, standard: "4.4.1" },
    { key: "experiments", label: "实验项目", count: data.experiments.length, standard: "4.4.4 / 4.3.4" },
    { key: "resources", label: "教学资源", count: data.resources.length, standard: "4.6.1 / 4.3.5" },
    { key: "works", label: "学生产出", count: data.student_works.length, standard: "4.1.3 / 4.7.1" },
    { key: "artifacts", label: "佐证文件", count: data.artifacts.length, standard: "证据层" },
  ];

  const l3Items = getLayerItems(data, state.openLayer);
  const hotIds = getHotIds(data, state.focus);

  $("main").innerHTML = `
    <div class="pyramid-wrap">
      <div class="head" style="margin-bottom:8px">
        <div>
          <h2>课程金字塔 · ${escapeHtml(c.name)}</h2>
          <p class="muted" style="margin-top:6px">第一级课程 → 第二级信息类 → 第三级具体对象。支撑关系不画满屏连线，改用「点选高亮 + 支撑矩阵」。</p>
        </div>
        <span class="badge lab">${c.course_code || "无代码"}</span>
      </div>

      <div class="pyramid">
        <div class="pyr-level l1">
          <div class="pyr-node course-node active" data-focus='${jsonAttr({ layer: "course", id: c.course_id, label: c.name })}'>
            <span class="k">第一级 · 课程</span>
            <span class="v">${escapeHtml(c.name)}</span>
          </div>
        </div>
        <div class="pyr-connector"></div>
        <div class="pyr-level l2">
          ${layers
            .map(
              (l) => `
            <div class="pyr-node ${state.openLayer === l.key ? "active" : ""}" data-open="${l.key}">
              <span class="k">第二级 · ${l.standard}</span>
              <span class="v">${l.label}</span>
              <span class="k" style="margin-top:4px">${l.count} 项</span>
            </div>`
            )
            .join("")}
        </div>
        <div class="pyr-connector"></div>
        <div class="pyr-level l3">
          ${
            l3Items.length
              ? l3Items
                  .map((it) => {
                    const focused = state.focus && state.focus.id === it.id;
                    const hot = hotIds.has(it.id);
                    const cls = focused ? "active" : hot ? "hot" : state.focus ? "dim" : "";
                    return `<div class="pyr-node ${cls}" data-focus='${jsonAttr(it)}'>
                      <span class="k">第三级</span>
                      <span class="v">${escapeHtml(it.label)}</span>
                    </div>`;
                  })
                  .join("")
              : `<div class="hint-box">这一层暂时缺失（允许为空，后续可补）</div>`
          }
        </div>
      </div>

      <article class="card">
        <h3>支撑关系怎么看（不画乱线）</h3>
        <p class="muted">认证场景最直观的是<strong>支撑矩阵</strong>：行=实验项目，列=毕业要求条款。有支撑打点，点选实验后右侧显示具体连到谁。</p>
        <div class="legend">
          <span><i style="background:#d9ebe4"></i>有支撑</span>
          <span><i style="background:#cfe6dc"></i>主支撑(primary)</span>
          <span><i style="background:#fff;border:1px solid #cfd8d2"></i>无支撑</span>
          <span>蓝高亮=与当前点选相关</span>
        </div>
        ${renderSupportMatrix(data)}
      </article>

      <article class="card">
        <h3>其他关系类型（按类型折叠看）</h3>
        ${renderRelationTypeSummary(data)}
      </article>
    </div>
  `;

  // bind L2
  $("main").querySelectorAll("[data-open]").forEach((el) => {
    el.addEventListener("click", () => {
      state.openLayer = el.dataset.open;
      state.focus = null;
      paintPyramid(data);
    });
  });
  // bind focus nodes
  $("main").querySelectorAll("[data-focus]").forEach((el) => {
    el.addEventListener("click", (e) => {
      e.stopPropagation();
      state.focus = JSON.parse(el.dataset.focus);
      paintPyramid(data);
    });
  });

  paintDetailPanel(data);
}

function getLayerItems(data, layer) {
  if (layer === "info") {
    const c = data.course;
    return [
      { layer: "info", id: "code", label: `代码 ${c.course_code || "缺失"}` },
      { layer: "info", id: "syllabus", label: c.has_syllabus ? "已有教学大纲" : "大纲缺失" },
      { layer: "info", id: "credits", label: `学分 ${c.credits ?? "缺失"}` },
      { layer: "info", id: "type", label: `类型 ${c.course_type}` },
    ];
  }
  if (layer === "experiments") {
    return data.experiments.map((e) => ({
      layer: "experiment",
      id: e.experiment_id,
      label: `${e.code || ""} ${e.name}`.trim(),
    }));
  }
  if (layer === "resources") {
    return data.resources.map((r) => ({
      layer: "resource",
      id: r.resource_id,
      label: `${r.name}（${r.resource_type}）`,
    }));
  }
  if (layer === "works") {
    return data.student_works.slice(0, 24).map((w) => ({
      layer: "student_work",
      id: w.work_id,
      label: `${w.student_label || "anon"} · ${(w.title || "").slice(0, 18)}`,
    }));
  }
  if (layer === "artifacts") {
    return data.artifacts.slice(0, 24).map((a, i) => ({
      layer: "artifact",
      id: `${a.role}-${i}-${a.file_name}`,
      label: `[${a.role}] ${a.file_name}`.slice(0, 28),
      file_name: a.file_name,
      role: a.role,
    }));
  }
  return [];
}

function getHotIds(data, focus) {
  const hot = new Set();
  if (!focus) return hot;
  const rels = data.relations || [];
  for (const r of rels) {
    if (r.from_id === focus.id) hot.add(r.to_id);
    if (r.to_id === focus.id) hot.add(r.from_id);
  }
  // if focusing experiment, also hot its resources via EXP_USES_RESOURCE already in rels
  return hot;
}

function renderSupportMatrix(data) {
  const exps = data.experiments || [];
  // columns: unique bind_clause from EXP/COURSE supports to indicators, prefer GR clauses 4.3.x
  const clauseSet = new Set();
  for (const r of data.relations || []) {
    if (
      (r.relation_type === "EXP_SUPPORTS_INDICATOR" ||
        r.relation_type === "COURSE_SUPPORTS_INDICATOR") &&
      r.bind_clause
    ) {
      clauseSet.add(r.bind_clause);
    }
  }
  // ensure common lab clauses visible
  ["4.3.4", "4.3.5"].forEach((c) => clauseSet.add(c));
  const clauses = [...clauseSet].sort();

  if (!exps.length) {
    return `<p class="muted">无实验项目，矩阵为空（可后补指导书后重导）</p>`;
  }

  // map experiment_id + clause => strength
  const cell = {};
  for (const r of data.relations || []) {
    if (r.relation_type !== "EXP_SUPPORTS_INDICATOR") continue;
    const key = `${r.from_id}||${r.bind_clause || ""}`;
    cell[key] = r.strength || "secondary";
  }

  const focusExp = state.focus && state.focus.layer === "experiment" ? state.focus.id : null;

  return `<div class="matrix-wrap"><table class="matrix">
    <thead>
      <tr>
        <th class="rowhead">实验项目 \\ 毕业要求条款</th>
        ${clauses.map((c) => `<th>${c}</th>`).join("")}
      </tr>
    </thead>
    <tbody>
      ${exps
        .map((e) => {
          const rowHot = focusExp && focusExp === e.experiment_id;
          return `<tr style="${rowHot ? "outline:2px solid #1f4b7a" : ""}">
            <td class="rowhead">${escapeHtml(`${e.code || ""} ${e.name}`)}</td>
            ${clauses
              .map((cl) => {
                const s = cell[`${e.experiment_id}||${cl}`];
                if (!s) return `<td class="miss">·</td>`;
                const cls = s === "primary" ? "hit primary" : "hit";
                return `<td class="${cls}" title="${s}">●</td>`;
              })
              .join("")}
          </tr>`;
        })
        .join("")}
    </tbody>
  </table></div>`;
}

function renderRelationTypeSummary(data) {
  const map = {};
  for (const r of data.relations || []) {
    (map[r.relation_type] ||= []).push(r);
  }
  const keys = Object.keys(map);
  if (!keys.length) return `<p class="muted">本课程暂无支撑关系</p>`;
  return keys
    .map((k) => {
      const open = state.focus
        ? map[k].filter((r) => r.from_id === state.focus.id || r.to_id === state.focus.id)
        : map[k];
      return `<details style="margin-top:8px" ${state.focus ? "open" : ""}>
        <summary><strong>${k}</strong> · ${map[k].length} 条${state.focus ? `（当前点选相关 ${open.length}）` : ""}</summary>
        <div class="list" style="margin-top:8px">
          ${(state.focus ? open : map[k])
            .slice(0, 12)
            .map(
              (r) => `<div class="row"><div>${escapeHtml(r.from_label)} → ${escapeHtml(r.to_label)}</div>
              <span class="badge">${r.strength || "-"} / ${r.bind_clause || "-"}</span></div>`
            )
            .join("") || `<p class="muted">当前点选无此类关系</p>`}
        </div>
      </details>`;
    })
    .join("");
}

function paintDetailPanel(data) {
  const panel = $("detailPanel");
  if (!state.focus) {
    panel.innerHTML = `
      <div class="detail-panel">
        <h2>点选详情</h2>
        <div class="hint-box">点击第三级节点（或第一级课程），这里显示它连出的支撑关系。<br/><br/>
        支撑关系不画蜘蛛网，是为了保持直观：<br/>
        · 矩阵看覆盖<br/>
        · 这里看清单</div>
      </div>`;
    return;
  }
  const f = state.focus;
  const rels = (data.relations || []).filter((r) => r.from_id === f.id || r.to_id === f.id);
  panel.innerHTML = `
    <div class="detail-panel">
      <h2>当前点选</h2>
      <article class="card" style="margin-top:8px">
        <div class="badge accent">${f.layer}</div>
        <h3 style="margin-top:8px">${escapeHtml(f.label)}</h3>
        <p class="muted" style="margin-top:6px"><code>${escapeHtml(f.id)}</code></p>
      </article>
      <h2 style="margin-top:16px">关联（${rels.length}）</h2>
      ${
        rels.length
          ? rels
              .map(
                (r) => `
        <div class="link-chip">
          <div class="t">${r.relation_type} · ${r.strength || ""} · ${r.bind_clause || ""}</div>
          <div>${escapeHtml(r.from_label)} → ${escapeHtml(r.to_label)}</div>
        </div>`
              )
              .join("")
          : `<div class="hint-box">该节点暂无图谱边（例如基本信息项、部分文件）。实验/资源/产出通常更有关系。</div>`
      }
      <button class="tab" style="margin-top:8px" id="clearFocus">清除点选</button>
    </div>`;
  $("clearFocus")?.addEventListener("click", () => {
    state.focus = null;
    paintPyramid(data);
  });
}

/* ========== 原有页签 ========== */
function renderSchema() {
  hideDetailPanel();
  const side = $("side");
  const main = $("main");
  side.innerHTML =
    `<h2>数据表</h2>` +
    state.schema
      .map(
        (t) => `
    <button class="nav-item ${state.selectedTable === t.name ? "active" : ""}" data-table="${t.name}">
      ${t.name}<span class="sub">${t.standard}</span>
    </button>`
      )
      .join("");
  side.querySelectorAll("[data-table]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.selectedTable = btn.dataset.table;
      renderSchema();
    });
  });
  const t = state.schema.find((x) => x.name === state.selectedTable);
  if (!t) return;
  main.innerHTML = `
    <div class="head"><div><h2>${t.name}</h2><p class="muted" style="margin-top:8px">${t.meaning}</p></div>
    <div class="pill-row"><span class="badge accent">标准 ${t.standard}</span><span class="badge">记录 ${t.row_count}</span></div></div>
    <div class="grid">
      <article class="card"><h3>字段</h3>
        <div class="table-wrap"><table><thead><tr><th>字段</th><th>说明</th></tr></thead>
        <tbody>${t.fields.map((f) => `<tr><td><code>${f.name}</code></td><td>${f.desc}</td></tr>`).join("")}</tbody></table></div>
      </article>
      <article class="card"><h3>样例数据</h3>${renderSampleTable(t.sample_columns, t.sample_rows)}</article>
    </div>`;
}

function renderSampleTable(cols, rows) {
  if (!cols?.length) return `<p class="muted">暂无样例</p>`;
  if (!rows?.length) return `<p class="muted">表为空</p>`;
  return `<div class="table-wrap"><table>
    <thead><tr>${cols.map((c) => `<th>${c}</th>`).join("")}</tr></thead>
    <tbody>${rows.map((r) => `<tr>${cols.map((c) => `<td>${escapeHtml(formatCell(r[c]))}</td>`).join("")}</tr>`).join("")}</tbody>
  </table></div>`;
}

function renderCourses() {
  hideDetailPanel();
  const side = $("side");
  const main = $("main");
  side.innerHTML = `<h2>课程列表</h2><input class="search" id="courseSearch" placeholder="筛选课程…" /><div id="courseNav"></div>`;
  const paintNav = (q = "") => {
    const list = state.courses.filter(
      (c) => !q || c.name.includes(q) || (c.course_code || "").includes(q)
    );
    $("courseNav").innerHTML = list
      .map(
        (c) => `
      <button class="nav-item ${state.selectedCourseId === c.course_id ? "active" : ""}" data-cid="${c.course_id}">
        ${c.name}<span class="sub">${c.course_code || "无代码"} · 实验 ${c.experiment_count}</span>
      </button>`
      )
      .join("");
    $("courseNav").querySelectorAll("[data-cid]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        state.selectedCourseId = btn.dataset.cid;
        paintNav($("courseSearch").value.trim());
        await paintCourseDetail();
      });
    });
  };
  $("courseSearch").addEventListener("input", (e) => paintNav(e.target.value.trim()));
  paintNav();
  paintCourseDetail();

  async function paintCourseDetail() {
    if (!state.selectedCourseId) {
      main.innerHTML = `<p class="muted">请选择课程</p>`;
      return;
    }
    const data = await api(`/api/courses/${encodeURIComponent(state.selectedCourseId)}`);
    const c = data.course;
    main.innerHTML = `
      <div class="head"><div><h2>${c.name}</h2></div><span class="badge lab">${c.course_code || "无代码"}</span></div>
      <div class="grid">
        <article class="card"><h3>基本信息</h3>
          <dl class="kv">
            <dt>course_id</dt><dd><code>${c.course_id}</code></dd>
            <dt>有大纲</dt><dd>${c.has_syllabus ? "是" : "否"}</dd>
            <dt>学分</dt><dd>${c.credits ?? "（缺失）"}</dd>
            <dt>目录</dt><dd>${escapeHtml(c.source_dir || "-")}</dd>
          </dl>
        </article>
        <article class="card"><h3>实验（${data.experiments.length}）</h3>
          <div class="list">${data.experiments.map((e) => `<div class="row"><div>${e.code || ""} ${escapeHtml(e.name)}</div></div>`).join("") || "<p class='muted'>无</p>"}</div>
        </article>
        <article class="card"><h3>资源（${data.resources.length}）</h3>
          <div class="pill-row">${data.resources.map((r) => `<span class="pill">${escapeHtml(r.name)}</span>`).join("") || "<span class='muted'>无</span>"}</div>
        </article>
        <article class="card"><h3>支撑关系（${data.relations.length}）</h3>${groupRelations(data.relations)}</article>
      </div>`;
  }
}

function groupRelations(rels) {
  const map = {};
  for (const r of rels) (map[r.relation_type] ||= []).push(r);
  const keys = Object.keys(map);
  if (!keys.length) return `<p class="muted">暂无关系</p>`;
  return keys
    .map(
      (k) => `
    <div style="margin-top:10px">
      <div class="badge accent" style="margin-bottom:8px">${k} · ${map[k].length}</div>
      <div class="list">
        ${map[k]
          .slice(0, 20)
          .map(
            (r) => `<div class="row"><div>${escapeHtml(r.from_label)} → ${escapeHtml(r.to_label)}</div>
            <span class="badge">${r.strength || "-"} / ${r.bind_clause || "-"}</span></div>`
          )
          .join("")}
      </div>
    </div>`
    )
    .join("");
}

function renderGrs() {
  hideDetailPanel();
  $("side").innerHTML = `<h2>毕业要求</h2><p class="muted" style="padding:0 8px">4.3.1–4.3.11</p>`;
  $("main").innerHTML = `
    <div class="head"><h2>专业毕业要求</h2><span class="badge">${state.grs.length}</span></div>
    <div class="grid">${state.grs
      .map(
        (g) => `<article class="card">
      <div class="pill-row"><span class="badge accent">${g.clause_id}</span><span class="badge">${g.code}</span></div>
      <h3>${g.title}</h3><p>${escapeHtml(g.statement)}</p>
      <div class="muted" style="margin-top:8px">指标点：${escapeHtml(g.indicator_statement || "缺失")}</div>
    </article>`
      )
      .join("")}</div>`;
}

async function renderRelations() {
  hideDetailPanel();
  $("side").innerHTML = `<h2>关系总览</h2>`;
  $("main").innerHTML = `<p class="muted">加载…</p>`;
  const data = await api("/api/relations");
  $("main").innerHTML = `
    <div class="head"><h2>支撑关系全库</h2><span class="badge">${data.total}</span></div>
    <div class="pill-row" style="margin-bottom:12px">${Object.entries(data.by_type || {})
      .map(([k, v]) => `<span class="pill">${k}: ${v}</span>`)
      .join("")}</div>
    <div class="card table-wrap"><table>
      <thead><tr><th>类型</th><th>起点</th><th>终点</th><th>强度</th><th>条款</th></tr></thead>
      <tbody>${data.items
        .slice(0, 100)
        .map(
          (r) => `<tr><td>${r.relation_type}</td><td>${escapeHtml(r.from_label)}</td>
        <td>${escapeHtml(r.to_label)}</td><td>${r.strength || "-"}</td><td>${r.bind_clause || "-"}</td></tr>`
        )
        .join("")}</tbody>
    </table></div>`;
}

async function renderArtifacts() {
  hideDetailPanel();
  $("side").innerHTML = `<h2>佐证文件</h2>`;
  $("main").innerHTML = `<p class="muted">加载…</p>`;
  const data = await api("/api/artifacts");
  $("main").innerHTML = `
    <div class="head"><h2>佐证文件</h2><span class="badge">${data.total}</span></div>
    <div class="card table-wrap"><table>
      <thead><tr><th>证据编码</th><th>文件名</th><th>路径</th></tr></thead>
      <tbody>${data.items
        .slice(0, 120)
        .map(
          (a) => `<tr><td>${a.evidence_code || "-"}</td><td>${escapeHtml(a.file_name)}</td>
        <td class="muted">${escapeHtml(a.storage_path)}</td></tr>`
        )
        .join("")}</tbody>
    </table></div>`;
}

function hideDetailPanel() {
  const panel = $("detailPanel");
  if (panel) panel.style.display = "none";
}

function jsonAttr(obj) {
  // used inside single-quoted HTML attributes
  return JSON.stringify(obj).replaceAll("&", "&amp;").replaceAll("'", "&#39;");
}

function formatCell(v) {
  if (v === null || v === undefined) return "（空）";
  if (typeof v === "object") return JSON.stringify(v);
  const s = String(v);
  return s.length > 80 ? s.slice(0, 80) + "…" : s;
}

function escapeHtml(s) {
  return String(s ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

boot().catch((err) => {
  $("main").innerHTML = `<p class="muted">加载失败：${escapeHtml(err.message)}<br/>
  请先 <code>python -m accreditation_agent import-labs</code>，再 <code>python -m accreditation_agent serve-data</code></p>`;
});
