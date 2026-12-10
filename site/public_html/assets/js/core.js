/* UK Power Prices — front-end core.
 * Provides: App.register(module), App.api(), routing (#/module?params),
 * DOM + formatting helpers, chart helpers and shared UI components.
 * A feature module is one file in assets/modules/<id>.js calling App.register.
 */
(function () {
  "use strict";
  const BOOT = JSON.parse(document.getElementById("boot").textContent);

  // ------------------------------------------------------------------ DOM helpers
  function h(tag, attrs, ...children) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") el.className = v;
      else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
      else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
      else if (k === "html") el.innerHTML = v;
      else el.setAttribute(k, v === true ? "" : v);
    }
    for (const c of children.flat(Infinity)) {
      if (c === null || c === undefined || c === false) continue;
      el.appendChild(c instanceof Node ? c : document.createTextNode(String(c)));
    }
    return el;
  }
  const $ = (sel, root) => (root || document).querySelector(sel);
  const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };

  // ------------------------------------------------------------------ formatting
  const nf = (d) => new Intl.NumberFormat("en-GB", { maximumFractionDigits: d, minimumFractionDigits: d });
  const fmt = {
    num(v, d = 2) { return v === null || v === undefined || Number.isNaN(v) ? "–" : nf(d).format(v); },
    auto(v) {
      if (v === null || v === undefined) return "–";
      const a = Math.abs(v);
      return fmt.num(v, a >= 1000 ? 0 : a >= 100 ? 1 : a >= 1 ? 2 : 3);
    },
    big(v) {
      if (v === null || v === undefined) return "–";
      const a = Math.abs(v);
      if (a >= 1e6) return fmt.num(v / 1e6, 2) + "m";
      if (a >= 1e3) return fmt.num(v / 1e3, 1) + "k";
      return fmt.num(v, a >= 10 ? 0 : 1);
    },
    mw(v) {
      if (v === null || v === undefined || v === "") return "–";
      v = Number(v);
      return v >= 1000 ? fmt.num(v / 1000, 2) + " GW" : fmt.num(v, v >= 10 ? 0 : 1) + " MW";
    },
    pct(v, d = 1) { return v === null || v === undefined ? "–" : (v > 0 ? "+" : "") + fmt.num(v, d) + "%"; },
    r(v) { return v === null || v === undefined ? "–" : (v > 0 ? "+" : "") + v.toFixed(2); },
    q(v) {
      if (v === null || v === undefined) return "–";
      if (v < 1e-4) return "<0.0001";
      return v < 0.01 ? v.toExponential(1) : v.toFixed(3);
    },
    // every date in the portal is shown as dd-mm-yyyy (UK order); accepts "yyyy-mm-dd", "yyyy-mm-dd hh:mm:ss" or ISO
    date(s) {
      if (!s) return "–";
      const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(s));
      if (m) return `${m[3]}-${m[2]}-${m[1]}`;
      const d = new Date(s);
      if (isNaN(d)) return String(s);
      const p2 = (n) => String(n).padStart(2, "0");
      return `${p2(d.getUTCDate())}-${p2(d.getUTCMonth() + 1)}-${d.getUTCFullYear()}`;
    },
    // month-only values (CPI months, editions) as "Oct 2026"
    month(s) {
      if (!s) return "–";
      const d = new Date(String(s).slice(0, 7) + "-01T00:00:00Z");
      return isNaN(d) ? String(s) : d.toLocaleDateString("en-GB", { month: "short", year: "numeric", timeZone: "UTC" });
    },
    label(s) { return (s || "").replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase()); },
  };

  // ------------------------------------------------------------------ busy indicator
  // A thin moving bar across the top and a "Loading data" badge while any request is in flight. Shown only after
  // 250 ms, so quick requests do not flicker it.
  let busyCount = 0, busyTimer = null, busyEl = null;
  function busyNode() {
    if (!busyEl) {
      busyEl = h("div", { class: "busy", role: "status", "aria-live": "polite" },
        h("div", { class: "busy-bar" }), h("div", { class: "busy-badge" }, h("span", { class: "busy-spin" }), "Loading data…"));
      document.body.appendChild(busyEl);
    }
    return busyEl;
  }
  function busyStart() {
    busyCount += 1;
    if (busyCount === 1 && !busyTimer) busyTimer = setTimeout(() => { busyTimer = null; if (busyCount > 0) busyNode().classList.add("on"); }, 250);
  }
  function busyEnd() {
    busyCount = Math.max(0, busyCount - 1);
    if (busyCount === 0) {
      if (busyTimer) { clearTimeout(busyTimer); busyTimer = null; }
      if (busyEl) busyEl.classList.remove("on");
    }
  }
  async function tracked(promise) {
    busyStart();
    try { return await promise; } finally { busyEnd(); }
  }

  // ------------------------------------------------------------------ API
  async function api(route, params) { return tracked(apiGet(route, params)); }
  async function apiGet(route, params) {
    const qs = new URLSearchParams({ r: route });
    for (const [k, v] of Object.entries(params || {})) {
      if (v !== null && v !== undefined && v !== "") qs.set(k, Array.isArray(v) ? v.join(",") : v);
    }
    const res = await fetch("api.php?" + qs.toString(), { credentials: "same-origin", headers: { Accept: "application/json" } });
    if (res.status === 401) { location.reload(); throw new Error("Signed out"); }
    let js;
    try { js = await res.json(); } catch (e) { throw new Error(`Server returned ${res.status} without JSON`); }
    if (!js.ok) throw new Error(js.error || "Request failed");
    return js.data;
  }

  // ------------------------------------------------------------------ theme + charts
  function cssVar(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }
  // Ordered categorical palette (checked for separation in light and dark).
  const PALETTE = ["#2f5bea", "#0f8b8d", "#d08a00", "#b4436c", "#6b4fbb", "#3a8d3f", "#c4561d", "#5b6b7a", "#1f9bd1", "#8a6d3b", "#d44d8c", "#2d4a5e"];
  const TECH_COLORS = {
    SOLAR: "#d9a400", WIND_ON: "#1f9bd1", WIND_OFF: "#2f5bea", HYDRO: "#0f8b8d", BIO: "#5d8c3a", GEO: "#a0522d",
    MARINE: "#3d7ea6", STORAGE_BATT: "#6b4fbb", STORAGE_PHS: "#8f7bd1", STORAGE_OTHER: "#b6a7e6",
    GAS_POWER: "#c4561d", OIL_POWER: "#7a4a2e", COAL_POWER: "#4d4d4d", NUCLEAR: "#b4436c", OTHER: "#9aa7b4",
    LNG_EXPORT: "#c4561d", LNG_IMPORT: "#e09a6b", FIELDS: "#7a4a2e", HYDROGEN: "#4fb3a9",
  };
  function chartDefaults() {
    if (!window.Chart) return;
    Chart.defaults.font.family = cssVar("--font") || "system-ui";
    Chart.defaults.font.size = 12;
    Chart.defaults.color = cssVar("--muted");
    Chart.defaults.borderColor = cssVar("--line");
    Chart.defaults.animation = false;
    Chart.defaults.plugins.legend.labels.boxWidth = 10;
    Chart.defaults.plugins.legend.labels.boxHeight = 10;
    Chart.defaults.plugins.tooltip.backgroundColor = cssVar("--ink");
    Chart.defaults.plugins.tooltip.titleColor = cssVar("--surface");
    Chart.defaults.plugins.tooltip.bodyColor = cssVar("--surface");
    Chart.defaults.maintainAspectRatio = false;
  }

  const charts = new Set();
  /** Create a chart inside container; destroyed automatically on route change. */
  /** Hover details in a panel below a chart instead of a pop-up over it, so the lines stay visible. Turns off the
   *  chart's own tooltip and writes the same content (title, each series' label line with its colour, footer) into
   *  `panel` (a new one when not given). Charts that set their own `external` handler or turn the tooltip off are
   *  left as they are. Returns the panel, or null when nothing was changed. */
  function readout(config, panel) {
    const o = config.options = config.options || {};
    const pl = o.plugins = o.plugins || {};
    const t = pl.tooltip = pl.tooltip || {};
    if (t.external || t.enabled === false) return null;
    panel = panel || h("div", { class: "chart-readout", "aria-live": "polite" });
    if (!panel.childNodes.length) panel.appendChild(h("span", { class: "muted" }, "Hover over the chart for the values."));
    t.enabled = false;
    t.external = (ctx) => {
      const tt = ctx.tooltip;
      if (!tt || tt.opacity === 0 || !(tt.body || []).length) return;      // keep the last values shown
      panel.innerHTML = "";
      const title = (tt.title || []).join(" ");
      if (title) panel.appendChild(h("div", { class: "title" }, title));
      const items = tt.body.map((b, i) => {
        const c = (tt.labelColors || [])[i] || {};
        const line = [...(b.before || []), ...(b.lines || []), ...(b.after || [])].join(" ");
        return h("span", { class: "item" }, h("span", { class: "sw", style: { background: c.backgroundColor || "transparent",
          borderColor: c.borderColor || "currentColor" } }), line);
      }).filter((x) => x.textContent.trim());
      panel.appendChild(h("div", { class: "items" }, ...items));
      const extra = [...(tt.beforeBody || []), ...(tt.afterBody || []), ...(tt.footer || [])].filter((x) => String(x).trim());
      if (extra.length) panel.appendChild(h("div", { class: "why" }, extra.join(" ")));
    };
    return panel;
  }

  function chart(container, config) {
    container.innerHTML = "";
    const canvas = h("canvas", { role: "img", "aria-label": config.ariaLabel || "chart" });
    container.appendChild(canvas);
    // one hover panel per chart container, placed just after it and reused when the chart is redrawn
    const keep = container._readout && container._readout.isConnected ? container._readout : null;
    const panel = readout(config, keep);
    if (panel && !keep) {
      container._readout = panel;
      const place = () => container.parentNode && container.after(panel);
      container.parentNode ? place() : requestAnimationFrame(place);
    }
    const c = new Chart(canvas, config);
    charts.add(c);
    return c;
  }
  function destroyCharts() { charts.forEach((c) => c.destroy()); charts.clear(); }

  /** Smooth a step series (capacity, reserves) for display: a centred moving average over `win` points, the window
   *  narrowing symmetrically at the ends so the first and last values stay exact. Tooltips show the actual values. */
  function smoothSteps(vals, win) {
    const k = Math.floor((win || 1) / 2), n = vals.length;
    if (k < 1) return vals.slice();
    return vals.map((v, i) => {
      if (v == null) return v;
      const r = Math.min(k, i, n - 1 - i);
      let sum = 0, cnt = 0;
      for (let j = i - r; j <= i + r; j++) if (vals[j] != null) { sum += vals[j]; cnt++; }
      return cnt ? sum / cnt : v;
    });
  }
  /** Points per year for a resolution code, used as the smoothing window (one year). */
  const SMOOTH_WIN = { D: 91, W: 13, M: 12, Q: 4, A: 1 };
  const smoothLine = { stepped: false, tension: 0.4, cubicInterpolationMode: "monotone" };

  /** Standard time axis options. */
  function timeScale(unit) {
    return { type: "time", time: { unit: unit || undefined, tooltipFormat: "dd-MM-yyyy",
                                     displayFormats: { day: "dd-MM-yyyy", week: "dd-MM-yyyy" } },
             grid: { display: false }, ticks: { maxRotation: 0, autoSkipPadding: 18 } };
  }
  const zoomOpts = { zoom: { wheel: { enabled: true, modifierKey: "ctrl" }, drag: { enabled: true, modifierKey: "shift" },
                             pinch: { enabled: true }, mode: "x" }, pan: { enabled: true, mode: "x" } };

  // ------------------------------------------------------------------ components
  /** Series search box. onPick(seriesRow). */
  function seriesPicker({ placeholder, onPick, category, exclude }) {
    const input = h("input", { type: "search", placeholder: placeholder || "Search series — e.g. gas, wind, brent", "aria-label": "Search series", autocomplete: "off" });
    const list = h("div", { class: "picker-list", hidden: true, role: "listbox" });
    const wrap = h("div", { class: "picker field grow" }, input, list);
    let lastQ = null;
    const run = debounce(async () => {
      const q = input.value.trim();
      if (q === lastQ) return;
      lastQ = q;
      try {
        const rows = await api("explorer.search", { q, category: typeof category === "function" ? category() : category, limit: 40 });
        list.innerHTML = "";
        const ex = new Set((exclude && exclude()) || []);
        rows.filter((r) => !ex.has(r.id)).forEach((r) => {
          list.appendChild(h("button", { type: "button", role: "option", onclick: () => { onPick(r); list.hidden = true; input.value = ""; lastQ = null; } },
            h("span", {}, r.name), h("span", { class: "code" }, r.code),
            h("span", { class: "meta" }, r.unit, h("br"), (r.first_date || "").slice(0, 4) + "–" + (r.last_date || "").slice(0, 4))));
        });
        if (!rows.length) list.appendChild(h("div", { class: "empty small" }, "No series match. Try a broader word."));
        list.hidden = false;
      } catch (e) { list.innerHTML = ""; list.appendChild(h("div", { class: "error-box" }, e.message)); list.hidden = false; }
    }, 220);
    input.addEventListener("input", run);
    input.addEventListener("focus", run);
    document.addEventListener("click", (e) => { if (!wrap.contains(e.target)) list.hidden = true; });
    input.addEventListener("keydown", (e) => { if (e.key === "Escape") list.hidden = true; if (e.key === "ArrowDown") { const b = list.querySelector("button"); if (b) b.focus(); } });
    return wrap;
  }

  /** Segmented control. */
  function seg(options, value, onChange) {
    const el = h("div", { class: "seg", role: "group" });
    options.forEach(([v, label]) => {
      el.appendChild(h("button", { type: "button", "aria-pressed": String(v === value), onclick: () => {
        el.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", "false"));
        el.querySelector(`[data-v="${CSS.escape(String(v))}"]`).setAttribute("aria-pressed", "true");
        onChange(v);
      }, "data-v": v }, label));
    });
    return el;
  }

  function select(options, value, onChange, attrs) {
    const s = h("select", attrs || {});
    options.forEach(([v, label]) => s.appendChild(h("option", { value: v, selected: String(v) === String(value) }, label)));
    s.addEventListener("change", () => onChange(s.value));
    return s;
  }

  function rbar(r) {
    const w = Math.min(1, Math.abs(r || 0)) * 100;
    return h("span", { class: "rbar", "aria-hidden": "true" },
      h("span", { class: "n", style: { width: r < 0 ? w + "%" : "0" } }),
      h("span", { class: "p", style: { width: r > 0 ? w + "%" : "0" } }));
  }
  function rval(r) { return h("span", { class: "rval " + (r > 0 ? "pos" : "neg") }, fmt.r(r)); }

  function drawer(content, onClose) {
    const back = h("div", { class: "drawer-backdrop" });
    const panel = h("div", { class: "drawer", role: "dialog", "aria-modal": "true", tabindex: "-1" });
    const close = () => { back.remove(); panel.remove(); document.removeEventListener("keydown", esc); onClose && onClose(); };
    const esc = (e) => { if (e.key === "Escape") close(); };
    back.addEventListener("click", close);
    document.addEventListener("keydown", esc);
    panel.appendChild(content(close));
    document.body.append(back, panel);
    panel.focus();
    return { close, panel };
  }

  function loading(el, text) { el.innerHTML = ""; el.appendChild(h("div", { class: "loading" }, h("span", { class: "busy-spin" }), text || "Loading…")); }
  function errorBox(el, err) { el.innerHTML = ""; el.appendChild(h("div", { class: "error-box", role: "alert" }, err.message || String(err))); }
  function empty(title, text) { return h("div", { class: "empty" }, h("strong", {}, title), text || ""); }

  function downloadCSV(name, rows) {
    const csv = rows.map((r) => r.map((v) => (v === null || v === undefined ? "" : /[",\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : v)).join(",")).join("\n");
    const a = h("a", { href: URL.createObjectURL(new Blob([csv], { type: "text/csv" })), download: name });
    document.body.appendChild(a); a.click(); a.remove();
  }

  // ------------------------------------------------------------------ routing
  const modules = {};
  let current = null;
  function register(mod) { modules[mod.id] = mod; }
  function parseHash() {
    const raw = location.hash.replace(/^#\/?/, "");
    const [id, qs] = raw.split("?");
    return { id: id || "overview", params: Object.fromEntries(new URLSearchParams(qs || "")) };
  }
  /** Update URL params without re-rendering (keeps views linkable). */
  function setParams(params) {
    const { id } = parseHash();
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) if (v !== null && v !== undefined && v !== "") qs.set(k, v);
    history.replaceState(null, "", "#/" + id + (qs.toString() ? "?" + qs : ""));
  }
  function go(id, params) {
    const qs = new URLSearchParams(params || {}).toString();
    location.hash = "#/" + id + (qs ? "?" + qs : "");
  }
  async function route() {
    const { id, params } = parseHash();
    const mod = modules[id] || modules.overview;
    if (current && current.unmount) current.unmount();
    destroyCharts();
    current = mod;
    const meta = BOOT.modules.find((m) => m.id === mod.id);
    $("#pageTitle").textContent = (meta && meta.title) || mod.title || mod.id;
    document.title = ((meta && meta.title) || mod.id) + " · " + BOOT.title;
    document.querySelectorAll("#nav a").forEach((a) => { if (a.dataset.id === mod.id) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
    const view = $("#view");
    view.innerHTML = "";
    $("#sidebar").classList.remove("open");
    try { await mod.mount(view, params); } catch (e) { errorBox(view, e); console.error(e); }
  }

  const ICONS = {
    home: '<path d="M3 11l9-7 9 7v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
    chart: '<path d="M3 20h18M5 16l4-5 4 3 6-8"/>',
    link: '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
    grid: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
    layers: '<path d="M12 3l9 5-9 5-9-5zM3 13l9 5 9-5"/>',
    database: '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
    trend: '<path d="M3 17l6-6 4 4 8-8M15 7h6v6"/>',
    dot: '<circle cx="12" cy="12" r="4"/>',
    file: '<path d="M6 3h8l4 4v14H6zM14 3v4h4M9 12h6M9 16h6"/>',
  };
  function icon(name) {
    return '<svg viewBox="0 0 24 24" fill="none" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + (ICONS[name] || ICONS.dot) + "</svg>";
  }

  // ------------------------------------------------------------------ reminders (things only the user can do)
  // A box listing what the last Update found needs doing: the World Bank outlook each April / October, stale
  // consultant editions, missing keys. Empty when there is nothing to do. Dismissing hides it for a day.
  // A command to run on the PC, with a button that copies it.
  function commandLine(cmd) {
    const copy = h("button", { class: "btn small", type: "button", title: "Copy the command" }, "Copy");
    copy.addEventListener("click", () => {
      const done = (t) => { copy.textContent = t; setTimeout(() => { copy.textContent = "Copy"; }, 1500); };
      (navigator.clipboard ? navigator.clipboard.writeText(cmd) : Promise.reject())
        .then(() => done("Copied"), () => done("Select and copy"));
    });
    return h("div", { class: "cmd-line" }, h("code", {}, cmd), copy);
  }

  function remindersBox() {
    const box = h("div", { class: "reminders", hidden: true, role: "region", "aria-label": "Reminders" });
    let hideUntil = 0;
    try { hideUntil = +localStorage.getItem("ukpp.remindersHidden") || 0; } catch (e) { /* storage blocked */ }
    if (Date.now() < hideUntil) return box;
    api("overview.reminders").then((list) => {
      if (!list || !list.length) return;
      const act = list.filter((r) => r.level === "action"), info = list.filter((r) => r.level !== "action");
      const item = (r) => h("li", { class: r.level === "action" ? "act" : "" }, h("strong", {}, r.title + ": "), r.message,
        r.link ? h("span", {}, " ", h("a", { href: r.link, target: "_blank", rel: "noopener" }, "Open")) : null,
        r.command ? commandLine(r.command) : null);
      box.append(h("div", { class: "rem-head" }, h("strong", {}, act.length ? `To do (${list.length})` : `Notes (${list.length})`),
          h("button", { class: "btn small", type: "button", onclick: () => {
            box.hidden = true;
            try { localStorage.setItem("ukpp.remindersHidden", String(Date.now() + 864e5)); } catch (e) { /* ignore */ }
          } }, "Hide for a day")),
        h("ul", {}, ...act.map(item), ...info.map(item)));
      box.hidden = false;
    }).catch(() => {});
    return box;
  }

  // ------------------------------------------------------------------ "Update all data" button
  // Starts `python -m ukpp refresh` on this PC and shows its progress. One update runs at a time; every
  // button on every page shows the same run.
  const ago = (ts) => { const m = Math.round((Date.now() / 1000 - ts) / 60);
    return m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : fmt.date(new Date(ts * 1000).toISOString()); };
  function refreshButton() {
    const btn = h("button", { class: "btn small primary", type: "button" }, "Update all data");
    const msg = h("span", { class: "muted tiny refresh-msg", role: "status", "aria-live": "polite" });
    const box = h("div", { class: "refresh-box" }, btn, msg);
    let timer = null;
    function show(s) {
      const steps = s.steps || [];
      const i = steps.findIndex((x) => x.status === "running");
      if (s.state === "disabled") { box.hidden = true; return false; }
      if (s.state === "starting" || s.state === "running") {
        btn.disabled = true;
        btn.textContent = "Updating…";
        msg.textContent = i >= 0 ? `Step ${i + 1} of ${steps.length}: ${steps[i].label}` : (s.message || "Starting…");
        return true;
      }
      btn.disabled = false;
      btn.textContent = "Update all data";
      if (s.state === "ok") {
        const warn = steps.filter((x) => x.status === "warn");
        msg.textContent = `Last updated ${ago(s.finished_ts)}` + (warn.length ? ` (some jobs failed: ${warn.map((x) => x.label).join("; ")})` : "");
        msg.title = warn.map((x) => `${x.name}: ${x.error}`).join("\n");
      }
      else if (s.state === "error") {
        const bad = steps.filter((x) => x.status === "error").map((x) => x.label);
        msg.textContent = (bad.length ? `Last update had problems: ${bad.join("; ")}. ` : "") + (s.message || "");
        msg.title = steps.filter((x) => x.error).map((x) => `${x.name}: ${x.error}`).join("\n");
      } else msg.textContent = "";
      return false;
    }
    async function poll(wasRunning) {
      try {
        const s = await api("refresh.status");
        const running = show(s);
        if (running) { timer = setTimeout(() => poll(true), 4000); return; }
        if (wasRunning && s.state === "ok") { msg.textContent = "Updated. Reloading…"; setTimeout(() => location.reload(), 1200); }
      } catch (e) { msg.textContent = e.message; btn.disabled = false; }
    }
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      msg.textContent = "Starting…";
      try { show(await apiPost("refresh.start")); poll(true); }
      catch (e) { msg.textContent = e.message; btn.disabled = false; }
    });
    poll(false);
    // stop polling when the page is left
    const obs = new MutationObserver(() => { if (!document.body.contains(box)) { clearTimeout(timer); obs.disconnect(); } });
    obs.observe(document.body, { childList: true, subtree: true });
    return box;
  }

  // ------------------------------------------------------------------ "Save snapshot" button
  // Saves the whole model output as it stands (forecast, PESTEL, synthesis, CPI) under a label; see Snapshots page.
  function snapshotButton(onSaved) {
    const btn = h("button", { class: "btn small", type: "button", title: "Save the whole model output as it stands now, to reopen later on the Snapshots page" }, "Save snapshot");
    const msg = h("span", { class: "muted tiny", role: "status", "aria-live": "polite" });
    const input = h("input", { type: "text", placeholder: "Label (optional)", maxlength: 120, class: "snap-label" });
    const save = h("button", { class: "btn small primary", type: "button" }, "Save");
    const cancel = h("button", { class: "btn small", type: "button" }, "Cancel");
    const form = h("span", { class: "snap-form", hidden: true }, input, save, cancel);
    btn.addEventListener("click", () => { form.hidden = false; btn.hidden = true; input.focus(); });
    cancel.addEventListener("click", () => { form.hidden = true; btn.hidden = false; });
    const go_ = async () => {
      save.disabled = true;
      msg.textContent = "Saving…";
      try {
        const r = await apiPost("snapshots.save", { label: input.value });
        msg.textContent = `Saved "${r.label}" (${fmt.num(r.bytes / 1024, 0)} KB).`;
        form.hidden = true; btn.hidden = false; input.value = "";
        if (onSaved) onSaved(r);
      } catch (e) { msg.textContent = e.message; }
      save.disabled = false;
    };
    save.addEventListener("click", go_);
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") go_(); });
    return h("span", { class: "snap-box" }, btn, form, msg);
  }

  async function apiPost(route, body) { return tracked(apiPostRaw(route, body)); }
  async function apiPostRaw(route, body) {
    const res = await fetch("api.php?r=" + encodeURIComponent(route), { method: "POST", credentials: "same-origin",
      headers: { Accept: "application/json", "Content-Type": "application/json", "X-UKPP-Action": route.split(".")[0] },
      body: JSON.stringify(body || {}) });
    let js;
    try { js = await res.json(); } catch (e) { throw new Error(`Server returned ${res.status} without JSON`); }
    if (!js.ok) throw new Error(js.error || "Request failed");
    return js.data;
  }

  // ------------------------------------------------------------------ real / nominal money
  // The models work in real GBP of one year (ref_year, the year of the latest forecast). Nominal = money of the day:
  // real x CPI(month) / CPI average(ref_year). Actual prices are nominal; in real mode they are deflated to ref_year.
  // CPI is ONS D7BT by month, extended at the assumed rate (outlook.future_inflation, 2%) after the last month.
  // The choice is remembered in this browser and applies on every page.
  const money = (() => {
    const KEY = "ukpp.money";
    let mode = "real";
    try { mode = localStorage.getItem(KEY) === "nominal" ? "nominal" : "real"; } catch (e) { /* storage blocked */ }
    let data = null, promise = null;
    const idx = new Map();
    function load() {
      if (!promise) promise = api("forecast.cpi").then((d) => { data = d; for (const [m, v] of d.cpi) idx.set(m, v); return d; })
        .catch(() => { data = { ref_year: new Date().getUTCFullYear(), future_inflation: 0.02, cpi: [] }; return data; });
      return promise;
    }
    const ym = (d) => String(d).slice(0, 7);
    function level(month) {                                   // CPI of "YYYY-MM"
      if (idx.has(month)) return idx.get(month);
      const g = (data && data.future_inflation) || 0.02;
      const keys = [...idx.keys()];
      const [y, m] = month.split("-").map(Number);
      if (!keys.length) return Math.pow(1 + g, (y - 2025) + (m - 1) / 12);
      const ref = month > keys[keys.length - 1] ? keys[keys.length - 1] : keys[0];
      const [ry, rm] = ref.split("-").map(Number);
      return idx.get(ref) * Math.pow(1 + g, ((y - ry) * 12 + (m - rm)) / 12);
    }
    const yearLevel = (y) => { let t = 0; for (let m = 1; m <= 12; m++) t += level(`${y}-${String(m).padStart(2, "0")}`); return t / 12; };
    const refYear = () => (data ? data.ref_year : new Date().getUTCFullYear());
    return {
      load, level, yearLevel, refYear,
      get mode() { return mode; },
      set(m) { mode = m === "nominal" ? "nominal" : "real"; try { localStorage.setItem(KEY, mode); } catch (e) { /* ignore */ } },
      /** a model value (real, ref-year money) dated `date` -> the chosen basis */
      fromReal(v, date, ref) {
        if (v === null || v === undefined || mode === "real" && !ref) return v;
        const r = ref || refYear();
        return mode === "real" ? +v * yearLevel(refYear()) / yearLevel(r) : +v * level(ym(date)) / yearLevel(r);
      },
      /** an actual (nominal) price dated `date` -> the chosen basis */
      fromNominal(v, date) {
        if (v === null || v === undefined || mode === "nominal") return v;
        return +v * yearLevel(refYear()) / level(ym(date));
      },
      /** an annual model value for calendar `year` */
      annualFromReal(v, year, ref) {
        if (v === null || v === undefined) return v;
        const r = ref || refYear();
        return mode === "real" ? +v * yearLevel(refYear()) / yearLevel(r) : +v * yearLevel(+year) / yearLevel(r);
      },
      unit() { return mode === "real" ? `real £, ${refYear()} money` : "nominal £, money of the day"; },
      short() { return mode === "real" ? `£ (${refYear()} money)` : "£ (nominal)"; },
      perMWh() { return mode === "real" ? `£/MWh (${refYear()} money)` : "£/MWh (nominal)"; },
      /** the switch: re-renders the current page on change */
      toggle() {
        const el = seg([["real", `Real (${refYear()} £)`], ["nominal", "Nominal"]], mode, (v) => { money.set(v); route(); });
        el.title = "Real: everything in today's money (CPI-adjusted). Nominal: money of the day, with ONS CPI and " +
                   "2% a year after the last published month.";
        return h("div", { class: "field" }, h("span", { class: "muted small" }, "Prices"), el);
      },
    };
  })();

  // ------------------------------------------------------------------ explanations on card titles
  // Hovering (or focusing) a card or panel title shows what it is. Overview tiles are keyed by series code; other
  // cards and panels by their title (exact text, or a pattern for titles that carry a date or unit).
  const HELP_SERIES = {
    "UK.POWER.MID.BASE": "GB day-ahead baseload power price: the average price for electricity delivered across all 24 hours of the next day, from Elexon's Market Index Data, £/MWh. This is the price the forecast targets.",
    "UK.POWER.MID.PEAK": "GB day-ahead peak power price: electricity delivered 07:00–19:00 on weekdays, from the same Elexon Market Index Data, £/MWh. Usually above baseload because demand is highest then.",
    "UK.GAS.SAP": "System Average Price of gas on the GB network (National Gas), pence per therm: the day's average traded gas price. Gas plants set the power price in most hours, so this is the main driver.",
    "OIL.BRENT": "Brent crude oil spot price, US$ per barrel (US EIA). An indirect influence: some gas contracts and market sentiment follow oil.",
    "UK.WX.WINDPOWER": "Wind power index: how much GB wind output today's weather allows, from Open-Meteo wind speeds at wind-farm locations run through a turbine power curve. Windy days push power prices down.",
    "UK.GEN.SHARE.WIND": "Share of GB electricity generated by wind on the day, from Elexon's generation by fuel type (transmission-connected wind).",
    "EU.CARBON.EUA": "EU emissions allowance price, € per tonne of CO2. It sets the carbon cost of European gas plants and, through interconnectors, affects GB prices.",
    "UK.CARBON.UKA": "UK emissions allowance price, £ per tonne of CO2. GB gas plants pay it, plus £18/t Carbon Price Support, for every tonne they emit.",
    "UK.POWER.SPARK.CLEAN": "Clean spark spread: the power price minus the gas and carbon cost of producing it in a typical gas plant, £/MWh. Positive means gas plants earn money by running.",
  };
  const TILE_NOTE = " The large figure is the latest daily value; the percentage compares the last 30 days' average with the 30 days before. Click to open it in Explorer.";
  const HELP_TITLES = [
    [/^Last price$/, "The most recent day-ahead baseload price in the database, £/MWh, and the day it settled."],
    [/^In 1 month$/, "The central forecast's median for the day 30 days after the last price, with its 10–90% range: a 1-in-10 chance of a lower price and a 1-in-10 chance of a higher one."],
    [/^In 1 year$/, "The central forecast's median a year after the last price (a 7-day average, as daily values that far out vary by weekday), with its 10–90% range."],
    [/^On /, "The central forecast at the end of the date range you have chosen (a 7-day average beyond 90 days), with its 10–90% range."],
    [/^GB power and its drivers/, "Weekly averages over two years: the GB baseload power price, the gas price in £/MWh and the wind index (right axis), to show how power follows gas and falls on windy weeks."],
    [/^Forecasting drivers$/, "Series whose past values improve a forecast of the power price when tested out of sample (Granger tests with an out-of-sample R²). 'Predictive' passed both the in-sample and the out-of-sample test."],
    [/^GB baseload price \(/, "History and the forecast: the line is the median, the band the 10–90% range. Beyond 90 days the line is a 7-day average. Tick 'Compare scenarios' or 'Other forecasts' to add them."],
    [/^What drives this forecast$/, "A plain-language account of what moves the central forecast over the chosen range: gas, the wind and solar build-out, nuclear closures and openings, the seasons and the main risks."],
    [/^How accurate has it been\?$/, "Past forecasts scored against the prices that followed: average error by horizon against a no-change benchmark, and how often prices fell inside the 10–90% band (it should be about 80%)."],
    [/^Monthly detail$/, "Month-by-month forecast with the assumptions behind it: gas price, the share of demand met by wind, solar and nuclear, and installed wind, solar and nuclear capacity."],
    [/^Annual average by scenario/, "Each scenario's yearly average price: central, low and high gas, slow and fast build-out, and the model without the PESTEL adjustment."],
    [/^Gas price assumption$/, "The gas price path the forecast uses: current market forwards where available, otherwise forecasters' published paths, then a return to the long-run average."],
    [/^GB low-carbon capacity$/, "Installed wind, solar and nuclear in Great Britain in the central forecast: today's fleet plus what the project pipeline is likely to deliver, at historical completion rates and recent build pace."],
    [/^Recent news affecting GB power$/, "News labelled for its likely effect on the GB wholesale power price (AI-assisted), most relevant first."],
    [/^PESTEL impact on the UKPP forecast$/, "How political, economic, social, technological, environmental and legal factors outside the quantitative model shift the forecast, by category and year. Risk factors widen the range instead."],
    [/^How the adjustment has moved$/, "The PESTEL adjustment at each past run, to show how the news has moved it."],
    [/^UKPP annual average with and without PESTEL$/, "The forecast's yearly averages with the PESTEL adjustment (published) and without it (model only)."],
    [/^GB baseload price by model/, "UKPP's forecast beside other organisations' forecasts and market forward prices, all converted to one price basis with ONS CPI, with their synthesis (average)."],
    [/^Year by year$/, "The models' annual averages side by side, their synthesis and range, and where UKPP differs from the others' median by more than the threshold."],
    [/^Sources and editions$/, "Which edition of each outside forecast is loaded, its money basis and how old it is (older editions count less in the synthesis)."],
    [/^Net change per year$/, "Capacity added minus capacity closed each year, from the project database, for the series selected above."],
    [/^Project pipeline today$/, "Capacity by project status (operating, under construction, consented, planned), using the preferred source in each country."],
    [/^Capacity by status$/, "Capacity of the projects matching your filters, by status."],
    [/^Lifecycle events per year$/, "MW reaching each milestone (consent, construction start, commissioning, closure) each year, for the projects matching your filters."],
    [/projects$/, "Projects matching your filters; each source's records for one project are merged into one."],
    [/^Latest pipeline jobs$/, "The last run of each download and processing job: when it ran, rows written and any error."],
    [/^Coverage by category$/, "How many series of each kind are loaded, and how far back their data go."],
    [/^Sources and licences$/, "Every data source used, its licence and the attribution it requires."],
    [/^Saved snapshots$/, "Saved copies of the whole model output (forecast, PESTEL, synthesis) to reopen and compare later."],
    [/as saved/, "This part of the snapshot as it was when saved, unchanged by later updates."],
  ];
  function helpFor(text) {
    const t = String(text || "").trim();
    if (HELP_SERIES[t]) return HELP_SERIES[t] + TILE_NOTE;
    const hit = HELP_TITLES.find(([re]) => re.test(t));
    return hit ? hit[1] : null;
  }
  const helpTip = h("div", { class: "help-tip", role: "tooltip", hidden: true });
  document.body.appendChild(helpTip);
  function showHelp(el) {
    const text = el.dataset.help;
    if (!text) return;
    helpTip.textContent = text;
    helpTip.hidden = false;
    const r = el.getBoundingClientRect(), w = Math.min(360, window.innerWidth - 24);
    helpTip.style.maxWidth = w + "px";
    const left = Math.max(12, Math.min(r.left, window.innerWidth - w - 12));
    const below = r.bottom + 8 + helpTip.offsetHeight < window.innerHeight;
    helpTip.style.left = left + "px";
    helpTip.style.top = (below ? r.bottom + 8 : Math.max(8, r.top - helpTip.offsetHeight - 8)) + window.scrollY + "px";
  }
  const hideHelp = () => { helpTip.hidden = true; };
  document.addEventListener("mouseover", (e) => { const el = e.target.closest && e.target.closest("[data-help]"); if (el) showHelp(el); });
  document.addEventListener("mouseout", (e) => { const el = e.target.closest && e.target.closest("[data-help]"); if (el && !el.contains(e.relatedTarget)) hideHelp(); });
  document.addEventListener("focusin", (e) => { const el = e.target.closest && e.target.closest("[data-help]"); if (el) showHelp(el); });
  document.addEventListener("focusout", hideHelp);
  document.addEventListener("scroll", hideHelp, true);
  // label card and panel titles as they appear
  function labelTitles(root) {
    root.querySelectorAll(".kpi .name:not([data-help]), .panel-head h2:not([data-help])").forEach((el) => {
      const text = el.dataset.helpKey ? helpFor(el.dataset.helpKey) : helpFor(el.textContent);
      if (text) { el.dataset.help = text; el.classList.add("has-help"); if (!el.closest("[tabindex]")) el.tabIndex = 0; }
    });
  }
  new MutationObserver((ms) => { for (const m of ms) for (const n of m.addedNodes) if (n.nodeType === 1) labelTitles(n.parentNode || n); })
    .observe(document.body, { childList: true, subtree: true });

  // ------------------------------------------------------------------ shared metadata
  let metaPromise = null;
  function meta() { if (!metaPromise) metaPromise = api("meta.info"); return metaPromise; }

  // evidence ids ("(e1,e4,e5)", "see e3") left in an AI-written rationale mean nothing to a reader
  const ID = String.raw`(?:e\d+|recent news)`;     // "recent news": older runs saved "(recent news-recent news)"
  const IDS = ID + String.raw`(?:\s*(?:,|;|&|\/|and|or|to|-|\u2013|\u2014)\s*` + ID + String.raw`)*`;     // e1, e4 and e5 / e7-e9 / e3 to e6
  const cleanText = (t) => typeof t !== "string" ? t : t
    .replace(new RegExp(String.raw`\s*\((?:see\s+)?` + IDS + String.raw`\)`, "gi"), "")
    .replace(new RegExp(String.raw`\b` + IDS + String.raw`\b`, "gi"), (m) => m[0] === m[0].toUpperCase() ? "Recent news" : "recent news")
    .replace(/\s+([,.;:)])/g, "$1").replace(/\s{2,}/g, " ").trim();

  // ------------------------------------------------------------------ dates shown as dd-mm-yyyy everywhere
  // fmt.date covers the portal's own code. Text written by the pipeline (run summaries, model notes, older runs)
  // can still carry ISO dates, so any yyyy-mm-dd in displayed text is rewritten as dd-mm-yyyy. Commands, code,
  // inputs and links' addresses are left alone.
  const ISO_DATE = /\b(\d{4})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b/g;
  const KEEP_ISO = "code, pre, script, style, textarea, input, [contenteditable], .keep-iso";
  function ukDates(root) {
    if (root.nodeType === 3) { fixText(root); return; }
    if (root.nodeType !== 1 || root.closest(KEEP_ISO)) return;
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let n = w.nextNode(); n; n = w.nextNode()) fixText(n);
  }
  function fixText(n) {
    const v = n.nodeValue;
    if (!v || v.length < 10 || !/\d{4}-\d{2}-\d{2}/.test(v)) return;
    const p = n.parentElement;
    if (p && p.closest(KEEP_ISO)) return;
    const out = v.replace(ISO_DATE, "$3-$2-$1");
    if (out !== v) n.nodeValue = out;
  }
  if (typeof MutationObserver !== "undefined") {
    const start = () => {
      ukDates(document.body);
      new MutationObserver((muts) => {
        for (const m of muts) {
          if (m.type === "characterData") fixText(m.target);
          else m.addedNodes.forEach(ukDates);
        }
      }).observe(document.body, { childList: true, subtree: true, characterData: true });
    };
    if (document.body) start(); else document.addEventListener("DOMContentLoaded", start);
  }

  window.App = { BOOT, cleanText, h, $, debounce, fmt, api, chart, timeScale, readout, smoothSteps, SMOOTH_WIN, smoothLine, zoomOpts, PALETTE, TECH_COLORS, cssVar, chartDefaults,
                 seriesPicker, seg, select, rbar, rval, drawer, loading, errorBox, empty, downloadCSV,
                 register, route, go, setParams, parseHash, icon, meta, modules, refreshButton, remindersBox, commandLine, apiPost, money, snapshotButton,
                 helpFor };
})();
