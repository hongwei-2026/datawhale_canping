/**
 * 登录 / 修改密码：账号由认证端导入；支持账号或教师号/学号登录。
 */
const ROLE_HOME = {
  accred: "/index.html",
  teacher: "/teacher.html",
  student: "/student.html",
};

async function authApi(path, opts = {}) {
  const r = await fetch(path, {
    credentials: "include",
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  let data = {};
  try {
    data = await r.json();
  } catch (_) {
    /* ignore */
  }
  return { ok: r.ok && data.ok !== false, status: r.status, data };
}

function homeFor(user) {
  return ROLE_HOME[user?.role] || "/index.html";
}

function showErr(el, msg) {
  if (!el) return;
  if (!msg) {
    el.hidden = true;
    el.textContent = "";
    return;
  }
  el.hidden = false;
  el.textContent = msg;
}

async function redirectIfLoggedIn() {
  const { data } = await authApi("/api/auth/me");
  if (data.authenticated && data.user) {
    location.replace(homeFor(data.user));
  }
}

function wireTabs() {
  const loginForm = document.getElementById("loginForm");
  const passwordForm = document.getElementById("passwordForm");
  document.querySelectorAll(".auth-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".auth-tab").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      const panel = btn.dataset.panel;
      loginForm.hidden = panel !== "login";
      passwordForm.hidden = panel !== "password";
      showErr(document.getElementById("loginErr"));
      showErr(document.getElementById("passwordErr"));
      const ok = document.getElementById("passwordOk");
      if (ok) {
        ok.hidden = true;
        ok.textContent = "";
      }
    });
  });
}

function wireForms() {
  document.getElementById("loginForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const err = document.getElementById("loginErr");
    showErr(err);
    const btn = e.target.querySelector("[type=submit]");
    btn.disabled = true;
    try {
      const { ok, data } = await authApi("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({
          username: fd.get("username"),
          password: fd.get("password"),
        }),
      });
      if (!ok) {
        showErr(err, data.error || "登录失败");
        return;
      }
      location.replace(homeFor(data.user));
    } catch (ex) {
      showErr(err, String(ex.message || ex));
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("passwordForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const err = document.getElementById("passwordErr");
    const okEl = document.getElementById("passwordOk");
    showErr(err);
    if (okEl) {
      okEl.hidden = true;
      okEl.textContent = "";
    }
    const np = String(fd.get("new_password") || "");
    const np2 = String(fd.get("new_password2") || "");
    if (np !== np2) {
      showErr(err, "两次新密码不一致");
      return;
    }
    const btn = e.target.querySelector("[type=submit]");
    btn.disabled = true;
    try {
      const { ok, data } = await authApi("/api/auth/change-password", {
        method: "POST",
        body: JSON.stringify({
          login_id: fd.get("login_id"),
          old_password: fd.get("old_password"),
          new_password: np,
        }),
      });
      if (!ok) {
        showErr(err, data.error || "修改失败");
        return;
      }
      if (okEl) {
        okEl.hidden = false;
        okEl.textContent = data.message || "密码已更新，请返回登录";
      }
      e.target.reset();
      // 切回登录页提示
      setTimeout(() => {
        document.getElementById("tabLogin")?.click();
        const le = document.getElementById("loginErr");
        if (le) {
          le.className = "ok";
          le.hidden = false;
          le.textContent = "密码已更新，请用新密码登录";
        }
      }, 400);
    } catch (ex) {
      showErr(err, String(ex.message || ex));
    } finally {
      btn.disabled = false;
    }
  });
}

async function logoutAndGoLogin() {
  await authApi("/api/auth/logout", { method: "POST", body: "{}" });
  location.replace("/login.html");
}

/** 端侧骨架页：校验会话与角色 */
async function requireRole(allowedRoles) {
  const { data } = await authApi("/api/auth/me");
  if (!data.authenticated || !data.user) {
    location.replace("/login.html");
    return null;
  }
  if (allowedRoles && !allowedRoles.includes(data.user.role)) {
    location.replace(homeFor(data.user));
    return null;
  }
  return data.user;
}

window.AAAuth = { authApi, homeFor, logoutAndGoLogin, requireRole };

if (document.body.classList.contains("auth-body")) {
  redirectIfLoggedIn().finally(() => {
    wireTabs();
    wireForms();
  });
}
