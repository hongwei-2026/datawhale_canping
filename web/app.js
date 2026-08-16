const state = {
  tab: "clauses",
  data: {},
  chapter: null,
};

async function loadAll() {
  const [clauses, terms, evidence, rules, weights] = await Promise.all([
    fetch("/data/standards/clauses.json").then((r) => r.json()),
    fetch("/data/standards/terms.json").then((r) => r.json()),
    fetch("/data/standards/evidence_types.json").then((r) => r.json()),
    fetch("/data/standards/judgment_rules.json").then((r) => r.json()),
    fetch("/data/standards/weight_profiles.json").then((r) => r.json()),
  ]);
  state.data = { clauses, terms, evidence, rules, weights };
  const meta = document.getElementById("topMeta");
  meta.innerHTML = `
    <div><strong>${clauses.version}</strong> · ${clauses.clauses.length} 条条款</div>
    <div>${clauses.source}</div>
    <div><a href="${clauses.source_url}" target="_blank" rel="noopener">官方标准 PDF</a></div>
  `;
  const chapters = [...new Set(clauses.clauses.filter((c) => c.level === 1).map((c) => c.chapter))];
  state.chapter = chapters[0];
  bindTabs();
  render();
}

function bindTabs() {
  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.tab = btn.dataset.tab;
      render();
    });
  });
}

function render() {
  const side = document.getElementById("sideNav");
  const main = document.getElementById("mainView");
  if (state.tab === "clauses") renderClauses(side, main);
  if (state.tab === "terms") renderTerms(side, main);
  if (state.tab === "evidence") renderEvidence(side, main);
  if (state.tab === "rules") renderRules(side, main);
  if (state.tab === "weights") renderWeights(side, main);
}

function renderClauses(side, main) {
  const all = state.data.clauses.clauses;
  const chapters = all.filter((c) => c.level === 1);
  side.innerHTML = `<h2>七大标准项</h2>` + chapters.map((c) => `
    <button class="nav-item ${state.chapter === c.chapter ? "active" : ""}" data-chapter="${c.chapter}">
      <span class="id">${c.clause_id}</span>
      ${c.chapter}
    </button>
  `).join("");

  side.querySelectorAll("[data-chapter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.chapter = btn.dataset.chapter;
      renderClauses(side, main);
    });
  });

  const parent = chapters.find((c) => c.chapter === state.chapter);
  const children = all.filter((c) => c.chapter === state.chapter && c.level === 2);
  const labCount = children.filter((c) => c.focus_lab).length;

  main.innerHTML = `
    <div class="section-head">
      <div>
        <h2>${parent.clause_id} ${parent.chapter}</h2>
        <p class="meta-line">${parent.text}</p>
      </div>
      <div class="badge-row">
        <span class="badge">${children.length} 个二级指标</span>
        ${labCount ? `<span class="badge lab">实验相关 ${labCount}</span>` : ""}
      </div>
    </div>
    <input class="search" id="clauseSearch" placeholder="筛选条款编号或关键词…" />
    <div class="clause-list" id="clauseList">
      ${children.map(clauseCard).join("")}
    </div>
  `;

  const input = main.querySelector("#clauseSearch");
  input.addEventListener("input", () => {
    const q = input.value.trim().toLowerCase();
    const filtered = children.filter((c) =>
      !q ||
      c.clause_id.toLowerCase().includes(q) ||
      c.title.toLowerCase().includes(q) ||
      c.text.toLowerCase().includes(q)
    );
    main.querySelector("#clauseList").innerHTML = filtered.map(clauseCard).join("") || `<p class="empty">无匹配条款</p>`;
  });
}

function clauseCard(c) {
  return `
    <article class="card" id="${c.clause_id}">
      <div class="card-top">
        <span class="clause-id">${c.clause_id}</span>
        ${c.focus_lab ? `<span class="badge focus">实验教学高相关</span>` : `<span class="badge">通用</span>`}
      </div>
      <h3>${c.title}</h3>
      <p>${c.text}</p>
    </article>
  `;
}

function renderTerms(side, main) {
  const terms = state.data.terms.terms;
  side.innerHTML = `<h2>术语</h2>` + terms.map((t) => `
    <button class="nav-item" data-jump="${t.term_id}">
      <span class="id">${t.term_id}</span>${t.name}
    </button>
  `).join("");
  side.querySelectorAll("[data-jump]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.getElementById(btn.dataset.jump)?.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  });
  main.innerHTML = `
    <div class="section-head"><h2>术语定义</h2><span class="badge">${terms.length} 项</span></div>
    <div class="clause-list">
      ${terms.map((t) => `
        <article class="card" id="${t.term_id}">
          <div class="card-top">
            <span class="clause-id">${t.term_id}</span>
            <span class="badge">${t.name_en || ""}</span>
          </div>
          <h3>${t.name}</h3>
          <p>${t.definition}</p>
        </article>
      `).join("")}
    </div>
  `;
}

function renderEvidence(side, main) {
  const items = state.data.evidence.evidence_types;
  const levels = [...new Set(items.map((e) => e.required_level))];
  side.innerHTML = `<h2>必备级别</h2>` + levels.map((lv) => `
    <button class="nav-item" data-level="${lv}"><span class="id">${items.filter((i) => i.required_level === lv).length} 项</span>${lv}</button>
  `).join("");

  const renderList = (level = null) => {
    const list = level ? items.filter((i) => i.required_level === level) : items;
    main.innerHTML = `
      <div class="section-head">
        <h2>证据类型</h2>
        <span class="badge">${list.length} / ${items.length}</span>
      </div>
      <div class="clause-list">
        ${list.map((e) => `
          <article class="card" id="${e.evidence_code}">
            <div class="card-top">
              <span class="clause-id">${e.evidence_code}</span>
              <span class="badge">${e.required_level}</span>
            </div>
            <h3>${e.name}</h3>
            <div class="meta-line">绑定条款</div>
            <div class="pill-list">${e.bind_clauses.map((c) => `<span class="pill">${c}</span>`).join("")}</div>
          </article>
        `).join("")}
      </div>
    `;
  };

  side.querySelectorAll("[data-level]").forEach((btn) => {
    btn.addEventListener("click", () => {
      side.querySelectorAll(".nav-item").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      renderList(btn.dataset.level);
    });
  });
  renderList();
}

function renderRules(side, main) {
  const rules = state.data.rules.rules;
  side.innerHTML = `<h2>EXP 规则</h2>` + rules.map((r) => `
    <button class="nav-item" data-jump="${r.rule_id}">
      <span class="id">${r.rule_id} · ${r.rule_type}</span>${r.title}
    </button>
  `).join("");
  side.querySelectorAll("[data-jump]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.getElementById(btn.dataset.jump)?.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  });
  main.innerHTML = `
    <div class="section-head"><h2>判定规则（实验教学）</h2><span class="badge">${rules.length} 条</span></div>
    <div class="clause-list">
      ${rules.map((r) => `
        <article class="card" id="${r.rule_id}">
          <div class="card-top">
            <span class="clause-id">${r.rule_id}</span>
            <span class="badge">${r.severity}</span>
          </div>
          <h3>${r.title}</h3>
          <dl class="kv">
            <dt>规则类型</dt><dd>${r.rule_type}</dd>
            <dt>表达式</dt><dd><code>${r.expression}</code></dd>
            <dt>绑定条款</dt><dd><div class="pill-list">${r.bind_clauses.map((c) => `<span class="pill">${c}</span>`).join("")}</div></dd>
            <dt>改进建议</dt><dd>${r.suggestion}</dd>
          </dl>
        </article>
      `).join("")}
    </div>
  `;
}

function renderWeights(side, main) {
  const profiles = state.data.weights.profiles;
  if (!state.profileId) state.profileId = profiles[0].profile_id;
  side.innerHTML = `<h2>权重方案</h2>` + profiles.map((p) => `
    <button class="nav-item ${state.profileId === p.profile_id ? "active" : ""}" data-profile="${p.profile_id}">
      <span class="id">${p.profile_id}</span>${p.scene}
    </button>
  `).join("");
  side.querySelectorAll("[data-profile]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.profileId = btn.dataset.profile;
      renderWeights(side, main);
    });
  });
  const p = profiles.find((x) => x.profile_id === state.profileId);
  const entries = Object.entries(p.weights);
  main.innerHTML = `
    <div class="section-head">
      <div>
        <h2>${p.scene}</h2>
        <p class="meta-line">${p.description || ""} · 版本 ${p.version}</p>
      </div>
      <span class="badge">${p.profile_id}</span>
    </div>
    <div class="profile-grid">
      ${entries.map(([k, v]) => `
        <article class="card">
          <div class="card-top">
            <h3 style="margin:0">${k}</h3>
            <span class="clause-id">${(v * 100).toFixed(0)}%</span>
          </div>
          <div class="weight-bar"><span style="width:${v * 100}%"></span></div>
          <div class="meta-line">覆盖条款：${(p.clause_group_map[k] || ["（其他）"]).join(", ")}</div>
        </article>
      `).join("")}
    </div>
  `;
}

loadAll().catch((err) => {
  document.getElementById("mainView").innerHTML =
    `<p class="empty">加载失败：${err.message}<br/>请确认已运行 <code>python -m accreditation_agent serve</code></p>`;
});
