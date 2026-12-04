/* Builds navigation from the module manifest, wires theme + menu, starts routing. */
(function () {
  "use strict";
  const { BOOT, h, $, icon, fmt } = App;

  // theme: system by default, toggle persists per browser
  const root = document.documentElement;
  try { const t = localStorage.getItem("ukpp-theme"); if (t) root.dataset.theme = t; } catch (e) { /* storage blocked */ }
  App.chartDefaults();
  $("#themeToggle").addEventListener("click", () => {
    const dark = root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
    root.dataset.theme = dark ? "light" : "dark";
    try { localStorage.setItem("ukpp-theme", root.dataset.theme); } catch (e) { /* ignore */ }
    App.chartDefaults();
    App.route();
  });
  $("#menuBtn").addEventListener("click", () => $("#sidebar").classList.toggle("open"));

  const nav = $("#nav");
  BOOT.modules.filter((m) => m.nav && App.modules[m.id]).forEach((m) => {
    const a = h("a", { href: "#/" + m.id, "data-id": m.id });
    a.innerHTML = icon(m.icon);
    a.appendChild(document.createTextNode(m.title));
    nav.appendChild(a);
  });

  // "Update all data" in the top bar, on every page
  $("#topbarActions").appendChild(App.refreshButton());

  // data freshness in the top bar
  App.meta().then((m) => {
    const f = m.freshness || {};
    const el = $("#freshness");
    el.innerHTML = "";
    if (f.target_last_date) el.appendChild(h("span", {}, "Power prices to " + fmt.date(f.target_last_date)));
    if (f.recent_errors > 0) el.appendChild(h("span", { class: "pill err" }, f.recent_errors + " ingest errors (48h)"));
  }).catch(() => {});

  window.addEventListener("hashchange", App.route);
  App.route();
})();
