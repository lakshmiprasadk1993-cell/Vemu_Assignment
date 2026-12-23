/* Shared offline & cloud helpers for Smart Assignment Submission System */

window.SASS = window.SASS || {};

(function () {
  try {
    const params = new URLSearchParams(window.location.search);
    const apiParam = params.get("api");
    if (apiParam && /^https?:\/\//i.test(apiParam)) {
      localStorage.setItem("sass_server_url", apiParam.replace(/\/+$/, ""));
    }
  } catch {}
})();

SASS.getApiBase = function () {
  const saved = (localStorage.getItem("sass_server_url") || "").trim();
  if (saved) return saved.replace(/\/+$/, "");
  const cfg = (window.SASS_CONFIG && window.SASS_CONFIG.API_BASE) || "";
  if (cfg.trim()) return cfg.trim().replace(/\/+$/, "");
  if (window.location.protocol === "capacitor:" || window.location.protocol === "file:") {
    return "http://127.0.0.1:5000";
  }
  return "";
};

SASS.getToken = function () {
  try {
    return localStorage.getItem("sass_auth_token") || "";
  } catch {
    return "";
  }
};

SASS.setToken = function (token) {
  try {
    if (token) localStorage.setItem("sass_auth_token", token);
    else localStorage.removeItem("sass_auth_token");
    sessionStorage.removeItem("sass_nav_user");
  } catch {}
};

SASS.clearAuth = function () {
  SASS.setToken("");
};

SASS.apiUrl = function (path) {
  return SASS.getApiBase() + path;
};

SASS.authUrl = function (path) {
  const url = SASS.apiUrl(path);
  const tok = SASS.getToken();
  if (!tok) return url;
  const sep = url.includes("?") ? "&" : "?";
  return `${url}${sep}token=${encodeURIComponent(tok)}`;
};

SASS.api = async function (path, options = {}) {
  const headers = { ...(options.headers || {}) };
  const tok = SASS.getToken();
  if (tok && !headers.Authorization) {
    headers.Authorization = `Bearer ${tok}`;
  }
  const opts = {
    credentials: "include",
    ...options,
    headers,
  };
  if (opts.body && !(opts.body instanceof FormData) && typeof opts.body === "object") {
    opts.headers["Content-Type"] = opts.headers["Content-Type"] || "application/json";
    opts.body = JSON.stringify(opts.body);
  }
  const res = await fetch(SASS.apiUrl(path), opts);
  const contentType = res.headers.get("content-type") || "";
  const data = contentType.includes("application/json") ? await res.json() : await res.text();
  if (!res.ok) {
    if (res.status === 401 && path !== "/api/me") {
      // Only clear if token was rejected
      if (tok) SASS.clearAuth();
    }
    const errMsg = (data && data.error) || `Request failed (${res.status})`;
    const err = new Error(errMsg);
    err.status = res.status;
    if (data && typeof data === "object") {
      err.duplicate_detected = Boolean(data.duplicate_detected);
      err.reupload_required = Boolean(data.reupload_required);
    }
    throw err;
  }
  return data;
};

SASS.logout = async function (event) {
  if (event) event.preventDefault();
  try {
    await SASS.api("/api/logout", { method: "POST" });
  } catch {}
  SASS.clearAuth();
  window.location.href = "/";
};

SASS._renderNavbar = function (nav, u) {
  if (!nav) return;
  if (u && u.role === "student") {
    nav.innerHTML = `<a href="/">Home</a><a href="/mobile">Mobile App</a><a href="/student/dashboard">Student Dashboard</a><a href="/logout" onclick="SASS.logout(event)">Logout (${SASS.escapeHtml(u.roll_number)})</a>`;
  } else if (u && u.role === "faculty") {
    nav.innerHTML = `<a href="/">Home</a><a href="/mobile">Mobile App</a><a href="/faculty/dashboard">Faculty Dashboard</a><a href="/logout" onclick="SASS.logout(event)">Logout (${SASS.escapeHtml(u.faculty_code)})</a>`;
  } else {
    nav.innerHTML = `<a href="/">Home</a><a href="/mobile">Mobile App</a><a href="/student/login">Student Portal</a><a href="/faculty/login">Faculty Portal</a>`;
  }
};

SASS.syncNavbar = async function () {
  const nav = document.getElementById("main-nav-links");
  if (!nav) return;
  const tok = SASS.getToken();
  // Skip unnecessary /api/me call on public auth/home pages when no token is stored
  const path = window.location.pathname || "/";
  const isDashboard = path.includes("dashboard");
  if (!tok && !isDashboard) {
    try { sessionStorage.removeItem("sass_nav_user"); } catch {}
    return;
  }
  try {
    const cached = sessionStorage.getItem("sass_nav_user");
    if (cached) SASS._renderNavbar(nav, JSON.parse(cached));
  } catch {}
  try {
    const me = await SASS.api("/api/me");
    const u = me && me.authenticated ? me.user : null;
    SASS._renderNavbar(nav, u);
    try {
      if (u) sessionStorage.setItem("sass_nav_user", JSON.stringify(u));
      else sessionStorage.removeItem("sass_nav_user");
    } catch {}
  } catch {}
};

document.addEventListener("DOMContentLoaded", () => {
  SASS.syncNavbar();
});

SASS.toast = function (message, type = "info") {
  let container = document.getElementById("toast-container");
  if (!container) {
    container = document.createElement("div");
    container.id = "toast-container";
    container.className = "toast-container";
    document.body.appendChild(container);
  }
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => {
    el.remove();
  }, 3800);
};

SASS.copyText = async function (text) {
  try {
    await navigator.clipboard.writeText(text);
    SASS.toast("Copied link: " + text, "success");
  } catch {
    const inp = document.createElement("input");
    inp.value = text;
    document.body.appendChild(inp);
    inp.select();
    document.execCommand("copy");
    inp.remove();
    SASS.toast("Copied link!", "success");
  }
};

SASS.wireAcademicSelects = function (catalog, deptEl, branchEl, yearEl, defaults = {}) {
  if (!deptEl || !branchEl || !yearEl || !catalog) return;

  const populateYears = (dept, branch, selectedYear) => {
    const years = (catalog[dept] && catalog[dept][branch]) || [];
    yearEl.innerHTML = "";
    years.forEach((yr) => {
      const opt = document.createElement("option");
      opt.value = yr;
      opt.textContent = yr;
      if (selectedYear && selectedYear === yr) opt.selected = true;
      yearEl.appendChild(opt);
    });
  };

  const populateBranches = (dept, selectedBranch, selectedYear) => {
    const branches = Object.keys(catalog[dept] || {});
    branchEl.innerHTML = "";
    branches.forEach((br) => {
      const opt = document.createElement("option");
      opt.value = br;
      opt.textContent = br;
      if (selectedBranch && selectedBranch === br) opt.selected = true;
      branchEl.appendChild(opt);
    });
    populateYears(dept, branchEl.value, selectedYear);
  };

  deptEl.innerHTML = "";
  Object.keys(catalog).forEach((dept) => {
    const opt = document.createElement("option");
    opt.value = dept;
    opt.textContent = dept;
    if (defaults.department && defaults.department === dept) opt.selected = true;
    deptEl.appendChild(opt);
  });

  populateBranches(deptEl.value, defaults.branch, defaults.academic_year);

  deptEl.addEventListener("change", () => {
    populateBranches(deptEl.value, null, null);
  });
  branchEl.addEventListener("change", () => {
    populateYears(deptEl.value, branchEl.value, null);
  });
};

SASS.escapeHtml = function (str) {
  if (str === null || str === undefined) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
};

// Register PWA Service Worker for offline caching
if ("serviceWorker" in navigator && window.location.protocol.startsWith("http")) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  });
}
