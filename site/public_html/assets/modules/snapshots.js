/* Snapshots: the whole model output saved at a moment (forecast, PESTEL, synthesis, CPI), to reopen, compare
   with today's forecast or download. Saved with the "Save snapshot" button on the Forecast, PESTEL and this page. */
App.register({
  id: "snapshots",
  async mount(view, params) {
    const { h, fmt, api } = App;
    await App.money.load();
    const M = App.money;
    if (params.id) return openOne(view, params.id);

    const listEl = h("div", {});
    view.append(h("div", { class: "page-actions" }, M.toggle(), h("span", { class: "spacer" }), App.snapshotButton(() => load())),
      h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, "Saved snapshots"),
        h("span", { class: "muted" }, "Each holds the forecast (every scenario, daily), the PESTEL analysis, the synthesis and the CPI used")), listEl));
    async function load() {
      App.loading(listEl);
      const d = await api("snapshots.list");
      listEl.innerHTML = "";
      if (d.error) { listEl.append(App.empty("Snapshots are not set up yet", d.error)); return; }
      if (!d.rows.length) { listEl.append(App.empty("No snapshots yet", "Press Save snapshot to keep the model output as it stands today.")); return; }
      listEl.append(h("div", { class: "table-wrap" }, h("table", { class: "data" },
        h("thead", {}, h("tr", {}, h("th", {}, "Snapshot"), h("th", {}, "Saved"), h("th", {}, "Prices to"),
          h("th", {}, `Central annual average (${M.perMWh()})`), h("th", { class: "num" }, "Size"), h("th", {}, ""))),
        h("tbody", {}, ...d.rows.map((r) => {
          const s = JSON.parse(r.summary_json || "{}");
          const ref = s.ref_year;
          const ann = Object.entries(s.central_annual || {}).slice(0, 4).map(([y, v]) => `${y} ${fmt.num(M.annualFromReal(v, y, ref), 0)}`).join(" · ");
          const del = h("button", { class: "btn small" }, "Delete");
          del.addEventListener("click", async () => {
            if (del.dataset.armed !== "1") { del.dataset.armed = "1"; del.textContent = "Confirm delete"; return; }
            await App.apiPost("snapshots.delete", { id: r.id });
            load();
          });
          return h("tr", {}, h("td", {}, h("a", { href: `#/snapshots?id=${r.id}` }, r.label), r.note ? h("div", { class: "muted small" }, r.note) : null),
            h("td", { class: "nowrap" }, `${fmt.date(r.created_at)} ${String(r.created_at).slice(11, 16)}`),
            h("td", { class: "nowrap" }, fmt.date(r.as_of)), h("td", { class: "small" }, ann),
            h("td", { class: "num" }, `${fmt.num((+r.bytes || 0) / 1024, 0)} KB`),
            h("td", { class: "nowrap" }, h("a", { class: "btn small", href: `#/snapshots?id=${r.id}` }, "Open"), " ",
              h("button", { class: "btn small", onclick: () => downloadJson(r.id, r.label) }, "Download"), " ", del));
        })))));
    }
    await load();

    async function downloadJson(id, label) {
      const d = await api("snapshots.get", { id });
      const a = h("a", { href: URL.createObjectURL(new Blob([JSON.stringify(d, null, 1)], { type: "application/json" })),
        download: `ukpp_snapshot_${id}_${String(label).replace(/[^a-z0-9]+/gi, "_").slice(0, 40)}.json` });
      document.body.appendChild(a); a.click(); a.remove();
    }

    async function openOne(view, id) {
      const d = await api("snapshots.get", { id });
      const s = d.snapshot, P = d.parts, sum = JSON.parse(s.summary_json || "{}");
      const ref = sum.ref_year;
      const F = P.forecast;
      const unit = M.perMWh();
      const st = { compare: params.compare === "1" };
      const chartEl = h("div", { class: "chart-box tall" });
      const cmp = h("input", { type: "checkbox", checked: st.compare, onchange: (e) => { App.setParams({ id, compare: e.target.checked ? "1" : "" }); App.route(); } });
      view.append(h("div", { class: "page-actions" }, h("a", { class: "btn small", href: "#/snapshots" }, "← All snapshots"), M.toggle(),
          h("span", { class: "spacer" }), h("button", { class: "btn small", onclick: () => downloadJson(id, s.label) }, "Download JSON")),
        h("div", { class: "panel" }, h("h2", {}, s.label), s.note ? h("p", {}, s.note) : null,
          h("p", { class: "muted small" }, `Saved ${fmt.date(s.created_at)} ${String(s.created_at).slice(11, 16)} UTC · prices to ${fmt.date(s.as_of)} · forecast run ${s.forecast_run}`),
          F && F.run && F.run.summary ? h("p", { class: "note" }, F.run.summary) : null,
          sum.pestel ? h("p", { class: "note" }, sum.pestel) : null,
          sum.synthesis_status ? h("p", { class: "note" }, sum.synthesis_status) : null),
        h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, `Forecast as saved (${M.perMWh()})`), h("span", { class: "spacer" }),
          h("label", { class: "field check" }, cmp, " Compare with today's forecast")), chartEl));

      // forecast chart (centred 7-day average after 90 days, as on the Forecast page)
      const t0 = Date.parse(s.as_of + "T00:00:00Z");
      const smooth = (rows) => rows.map((r, i) => {
        if ((Date.parse(r[0] + "T00:00:00Z") - t0) / 864e5 <= 90 || rows.length < 7) return r;
        let lo = Math.max(0, i - 3); const hi = Math.min(rows.length, lo + 7); lo = hi - 7;
        const w = rows.slice(lo, hi);
        return [r[0], ...[1, 2, 3].map((j) => w.reduce((a, x) => a + x[j], 0) / 7), r[4]];
      });
      const pts = smooth((F.points || {}).central || []);
      const mo = smooth((F.points || {}).model_only || []);
      const ds = [
        { label: "Actual", data: (F.history || []).map(([t, v]) => ({ x: t, y: M.fromNominal(v, t) })), borderColor: App.cssVar("--ink") || "#222", borderWidth: 1, pointRadius: 0 },
        { label: "90%", data: pts.map(([t, a, b, c]) => ({ x: t, y: M.fromReal(c, t, ref) })), borderColor: "transparent", backgroundColor: "rgba(47,91,234,.12)", fill: "+1", pointRadius: 0 },
        { label: "10%", data: pts.map(([t, a]) => ({ x: t, y: M.fromReal(a, t, ref) })), borderColor: "transparent", pointRadius: 0, fill: false },
        { label: "Central (saved)", data: pts.map(([t, a, b]) => ({ x: t, y: M.fromReal(b, t, ref) })), borderColor: "#2f5bea", borderWidth: 2, pointRadius: 0 }];
      if (mo.length) ds.push({ label: "Model only (saved)", data: mo.map(([t, a, b]) => ({ x: t, y: M.fromReal(b, t, ref) })), borderColor: "#7d9bff", borderDash: [6, 4], pointRadius: 0 });
      if (st.compare && pts.length) {
        try {
          const now = await api("forecast.series", { scenario: "central", to: pts[pts.length - 1][0] });
          ds.push({ label: "Today's central forecast", data: now.forecast.map(([t, a, b]) => ({ x: t, y: M.fromReal(b, t) })), borderColor: "#c4561d", borderWidth: 2, pointRadius: 0 });
        } catch (e) { /* no current forecast */ }
      }
      App.chart(chartEl, { type: "line", data: { datasets: ds }, ariaLabel: "Saved forecast",
        options: { interaction: { mode: "nearest", axis: "x", intersect: false }, parsing: true,
          scales: { x: App.timeScale(), y: { title: { display: true, text: unit } } },
          plugins: { legend: { labels: { filter: (i) => !["90%", "10%"].includes(i.text) } },
            tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${fmt.num(c.raw.y, 1)}` } } } } });

      // annual averages by scenario
      const ann = {};
      for (const [sc, rows] of Object.entries(F.points || {})) {
        const by = {};
        for (const [t, , b] of rows) (by[t.slice(0, 4)] = by[t.slice(0, 4)] || []).push(M.fromReal(b, t, ref));
        ann[sc] = Object.fromEntries(Object.entries(by).filter(([, v]) => v.length >= 300).map(([y, v]) => [y, v.reduce((a, b) => a + b, 0) / v.length]));
      }
      const ys = Object.keys(ann.central || {});
      view.append(h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, `Annual average by scenario (${unit})`)),
        h("div", { class: "table-wrap" }, h("table", { class: "data" },
          h("thead", {}, h("tr", {}, h("th", {}, "Scenario"), ...ys.map((y) => h("th", { class: "num" }, y)))),
          h("tbody", {}, ...Object.keys(ann).map((sc) => h("tr", {}, h("td", {}, sc.replace("_", " ")), ...ys.map((y) => h("td", { class: "num" }, ann[sc][y] !== undefined ? fmt.num(ann[sc][y], 0) : "–")))))))));

      // PESTEL as saved
      if (P.pestel && P.pestel.totals && P.pestel.totals.length) {
        const pr = +String(P.pestel.run.as_of).slice(0, 4);
        const t = P.pestel.totals;
        const cats = ["Political", "Economic", "Social", "Technological", "Environmental", "Legal"];
        const cyv = (c, y) => { const r = P.pestel.cat_year.find((x) => x.category === c && +x.year === +y); return r ? M.annualFromReal(+r.likely, y, pr) : 0; };
        view.append(h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, `PESTEL adjustment as saved (${unit})`),
          h("span", { class: "muted" }, P.pestel.run.summary || "")),
          h("div", { class: "table-wrap" }, h("table", { class: "data" },
            h("thead", {}, h("tr", {}, h("th", {}, "Category"), ...t.map((r) => h("th", { class: "num" }, String(r.year))))),
            h("tbody", {}, ...cats.map((c) => h("tr", {}, h("td", {}, c), ...t.map((r) => h("td", { class: "num" }, fmt.num(cyv(c, r.year), 1))))),
              h("tr", {}, h("td", { class: "strong" }, "Total"), ...t.map((r) => h("td", { class: "num strong" }, fmt.num(M.annualFromReal(+r.adj, r.year, pr), 1)))))))));
      }

      // synthesis as saved
      if (P.outlook && P.outlook.synthesis && P.outlook.synthesis.length) {
        const or = P.outlook.meta.ref_year;
        const models = P.outlook.models.filter((m) => +m.latest && m.code !== "ACTUAL");
        const val = (code, y) => { const r = P.outlook.annual.find((a) => a.model_code === code && +a.y === +y && (a.scenario === "central" || a.scenario === "forward")); return r ? M.annualFromReal(+r.v, y, or) : null; };
        view.append(h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, `Synthesis as saved (${unit})`),
          h("span", { class: "muted" }, P.outlook.meta.status || "")),
          h("div", { class: "table-wrap" }, h("table", { class: "data" },
            h("thead", {}, h("tr", {}, h("th", {}, "Year"), ...models.map((m) => h("th", { class: "num" }, m.name.split(" (")[0])), h("th", { class: "num" }, "Synthesis"))),
            h("tbody", {}, ...P.outlook.synthesis.map((r) => h("tr", {}, h("td", {}, String(r.year)),
              ...models.map((m) => { const v = val(m.code, r.year); return h("td", { class: "num" }, v === null ? "–" : fmt.num(v, 1)); }),
              h("td", { class: "num strong" }, fmt.num(M.annualFromReal(+r.synthesis, r.year, or), 1)))))))));
      }
    }
  },
});
