/* Overview: latest prices, the last two years of GB power against its main drivers, and top predictors. */
App.register({
  id: "overview",
  async mount(view) {
    const { h, fmt, api } = App;
    const kpiRow = h("div", { class: "kpis" }, h("div", { class: "loading" }, "Loading latest prices…"));
    const mainChart = h("div", { class: "chart-box tall" });
    const drivers = h("div", {});
    const counts = h("div", { class: "note" });
    view.append(
      h("div", { class: "page-actions" },
        h("a", { class: "btn small", href: "#/report", title: "A printable report: market, models, statistics, drivers, projects, PESTEL and the 1-10 year forecast" }, "Produce report")),
      App.remindersBox(),
      kpiRow,
      h("div", { class: "grid cols-main-side" },
        h("div", { class: "panel" },
          h("div", { class: "panel-head" }, h("h2", {}, "GB power and its drivers, last two years"),
            h("span", { class: "muted" }, "Ctrl+scroll to zoom, drag to pan.")),
          h("p", { class: "chart-note" }, h("strong", {}, "Weekly averages, Monday to Sunday."), " Each point is plotted on the Monday that starts its week, so the last point covers the latest full or part week."),
          mainChart),
        h("div", { class: "panel" },
          h("div", { class: "panel-head" }, h("h2", {}, "Forecasting drivers"),
            h("span", { class: "spacer" }), h("a", { href: "#/drivers", class: "btn small" }, "All drivers")),
          drivers, counts)));

    const [kpis, meta] = await Promise.all([api("overview.kpis"), App.meta()]);
    kpiRow.innerHTML = "";
    if (!kpis.length) {
      kpiRow.appendChild(App.empty("No prices loaded yet", "Run the pipeline (python -m ukpp fetch, then sync) to fill the database."));
    }
    kpis.forEach((k) => {
      const delta = k.chg30_pct;
      const spark = h("div", { "aria-hidden": "true", style: { height: "34px", marginTop: "6px" } });
      const tile = h("div", { class: "panel kpi", tabindex: "0", role: "link", "aria-label": `${k.name}: open in Explorer`,
        onclick: () => App.go("explorer", { ids: k.id }),
        onkeydown: (e) => { if (e.key === "Enter") App.go("explorer", { ids: k.id }); } },
        h("div", { class: "name", "data-help-key": k.code }, k.name),
        h("div", { class: "value" }, fmt.auto(k.last), h("small", {}, k.unit)),
        h("div", { class: "delta muted" },
          h("span", { class: delta > 0 ? "up" : "down" }, fmt.pct(delta)), " 30-day avg vs prior 30 · ", fmt.date(k.last_date)),
        spark);
      kpiRow.appendChild(tile);
      App.chart(spark, { type: "line", data: { datasets: [{ data: k.spark.map(([d, v]) => ({ x: d, y: v })),
        borderColor: App.cssVar("--accent"), borderWidth: 1.4, pointRadius: 0, tension: 0.2 }] },
        options: { responsive: true, plugins: { legend: { display: false }, tooltip: { enabled: false } },
                   scales: { x: { type: "time", display: false }, y: { display: false } } } });
    });
    counts.textContent = `${fmt.big(meta.counts.series)} series · ${fmt.big(meta.counts.observations)} daily observations · ${fmt.big(meta.counts.projects)} projects`;

    // main chart: power, gas (GBP/MWh) and wind index, weekly, last 2 years
    const want = ["UK.POWER.MID.BASE", "UK.GAS.SAP.GBPMWH", "UK.WX.WINDPOWER"];
    const found = await Promise.all(want.map((c) => api("explorer.search", { q: c, limit: 5 }).then((r) => r.find((x) => x.code === c))));
    const ids = found.filter(Boolean).map((r) => r.id);
    if (ids.length) {
      const from = new Date(Date.now() - 730 * 864e5).toISOString().slice(0, 10);
      const data = await api("explorer.data", { ids, from, freq: "W" });
      // leave out series with no data in the window, and say which are missing
      const missing = want.filter((c) => !data.series.some((s) => s.code === c && s.points.length))
        .map((c) => ({ "UK.GAS.SAP.GBPMWH": "GB gas price (SAP): not loaded yet, see Data sources", "UK.WX.WINDPOWER": "Wind index: no data yet" })[c])
        .filter(Boolean);
      const colour = { "UK.POWER.MID.BASE": App.cssVar("--accent"), "UK.GAS.SAP.GBPMWH": "#c4561d", "UK.WX.WINDPOWER": "#0f8b8d" };
      const ds = data.series.filter((s) => s.points.length).map((s) => ({
        label: s.name, data: s.points.map(([d, v]) => ({ x: d, y: v })), yAxisID: s.code === "UK.WX.WINDPOWER" ? "y2" : "y",
        borderColor: colour[s.code] || "#888", borderWidth: s.code === "UK.POWER.MID.BASE" ? 2.2 : 1.4,
        pointRadius: 0, tension: 0.15, borderDash: s.code === "UK.WX.WINDPOWER" ? [4, 3] : undefined }));
      App.chart(mainChart, { type: "line", data: { datasets: ds }, ariaLabel: "GB power price, gas and wind",
        options: { interaction: { mode: "index", intersect: false },
          scales: { x: App.timeScale("month"), y: { title: { display: true, text: "GBP/MWh" } },
                    y2: { position: "right", grid: { display: false }, title: { display: true, text: "Wind index" }, min: 0 } },
          plugins: { zoom: App.zoomOpts,
            // the hover box names the whole week, not just its Monday
            tooltip: { callbacks: { title: (items) => { if (!items.length) return "";
              const start = new Date(items[0].parsed.x), end = new Date(start); end.setDate(start.getDate() + 6);
              const dmy = (d) => `${String(d.getDate()).padStart(2, "0")}-${String(d.getMonth() + 1).padStart(2, "0")}-${d.getFullYear()}`;
              return `Week of ${dmy(start)} to ${dmy(end)} (average)`; } } },
            subtitle: { display: missing.length > 0, text: missing.join(" · "), align: "start", color: App.cssVar("--muted") || "#888" } } } });
    } else {
      mainChart.appendChild(App.empty("Waiting for data", "GB power, gas and weather series appear here after the first sync."));
    }

    // drivers
    const d = await api("overview.drivers");
    if (!d.run) {
      drivers.appendChild(App.empty("No correlation run yet", "Run python -m ukpp correlate, then sync."));
      return;
    }
    const tested = Object.values(d.counts || {}).reduce((a, b) => a + Number(b), 0);
    if (!tested) {
      drivers.appendChild(App.empty("No forecasting tests in this run", "Run python -m ukpp correlate with the current version, then sync."));
      return;
    }
    const VERDICT = { "predictive": ["ok", "Predictive"], "short history": ["", "Short history"], "in-sample only": ["warn", "In-sample only"] };
    if (!d.rows.length) {
      drivers.appendChild(App.empty("No series passes yet", `${tested} series tested; none improves the price forecast.`));
    } else {
      const tbl = h("table", { class: "data", style: { tableLayout: "fixed" } }, h("thead", {}, h("tr", {}, h("th", {}, "Series"),
        h("th", { class: "num", style: { width: "108px" }, title: "Share of the squared one-step forecast error removed on the most recent 30% of the data" }, "Error removed"))));
      const tb = h("tbody");
      d.rows.forEach((r) => {
        const [cls, txt] = VERDICT[r.verdict] || ["", r.verdict];
        tb.appendChild(h("tr", { class: "clickable", onclick: () => App.go("drivers", { feature: r.feature_series_id }) },
          h("td", { class: "ellipsis", title: r.name }, r.name,
            h("div", { class: "tiny muted" }, `${r.coef_sum == null ? "" : r.coef_sum > 0 ? "↑ raises price · " : "↓ lowers price · "}` +
              `${r.freq === "M" ? "monthly" : "daily"}, ${r.best_lag} ${r.freq === "M" ? "mo" : "d"} of lags`)),
          h("td", { class: "num nowrap" }, r.oos_r2 == null ? "–" : (100 * r.oos_r2).toFixed(1) + "%",
            h("div", {}, h("span", { class: "pill " + cls }, txt)))));
      });
      tbl.appendChild(tb);
      drivers.appendChild(h("div", { class: "table-wrap" }, tbl));
    }
    const c = d.counts || {};
    drivers.appendChild(h("p", { class: "note" },
      `Series whose past improves a forecast of the next price beyond the price's own history, confirmed on the most recent 30% of the data (Granger test with out-of-sample check). ${c["predictive"] || 0} of ${tested} series pass. Run of `,
      fmt.date(d.run.started_at), "."));
  },
});
