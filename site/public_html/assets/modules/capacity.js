/* Capacity & reserves: daily capacity built from project milestones, by technology and region. */
App.register({
  id: "capacity",
  async mount(view, params) {
    const { h, fmt, api } = App;
    const opts = await api("capacity.options");
    if (!opts.regions.length) {
      view.appendChild(h("div", { class: "panel" }, App.empty("No capacity series yet",
        "Load project files (python -m ukpp load-projects), build the rollups (python -m ukpp rollup), then sync.")));
      return;
    }
    const st = { metric: params.metric || "CAP.OPER", region: params.region || "GLOBAL", freq: params.freq || "M", view: params.view || "stack" };
    const METRIC_LABEL = { "CAP.OPER": "Operating capacity (MW)", "CAP.CONS": "Under construction (MW)", "CAP.FID": "Cumulative FID'd (MW)",
      "CAP.PIPE": "Announced pipeline (MW)", "CAPE.OPER": "Operating storage energy (MWh)", "CAPE.CONS": "Storage under construction (MWh)",
      "CAPE.FID": "Storage FID'd (MWh)", "CAPE.PIPE": "Storage pipeline (MWh)", "RES.OP": "Reserves in producing fields", "RES.FID": "Reserves FID'd",
      "RES.PROVED": "Proved reserves (country totals)" };
    const metrics = opts.metrics.filter((m) => METRIC_LABEL[m]).sort((a, b) => Object.keys(METRIC_LABEL).indexOf(a) - Object.keys(METRIC_LABEL).indexOf(b));
    const regionOpts = opts.regions.map((r) => [r.seg, (r.level === "subregion" ? "  " : r.level === "country" ? "    " : "") + r.name]);
    const chartEl = h("div", { class: "chart-box tall" });
    const addEl = h("div", { class: "chart-box" });
    const pipeEl = h("div", { class: "chart-box" });
    const noteEl = h("p", { class: "note" });
    view.append(
      h("div", { class: "panel" }, h("div", { class: "toolbar" },
        h("label", { class: "field" }, "Measure", App.select(metrics.map((m) => [m, METRIC_LABEL[m]]), st.metric, (v) => { st.metric = v; load(); })),
        h("label", { class: "field" }, "Region", App.select(regionOpts, st.region, (v) => { st.region = v; load(); })),
        h("div", { class: "field" }, "Resolution", App.seg([["M", "Monthly"], ["Q", "Quarterly"], ["A", "Annual"]], st.freq, (v) => { st.freq = v; load(); })),
        h("div", { class: "field" }, "Chart", App.seg([["stack", "Stacked"], ["lines", "Lines"]], st.view, (v) => { st.view = v; load(); })))),
      h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", { id: "capTitle" }, "")), chartEl, noteEl),
      h("div", { class: "grid cols-2" },
        h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, "Net change per year"), h("span", { class: "muted" }, "From the series above")), addEl),
        h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, "Project pipeline today"), h("span", { class: "muted" }, "MW by status, preferred source per country")), pipeEl)));

    async function load() {
      App.setParams(st);
      const [stream, metric] = st.metric.split(".");
      const regionName = (opts.regions.find((r) => r.seg === st.region) || {}).name || st.region;
      document.getElementById("capTitle").textContent = `${METRIC_LABEL[st.metric]} — ${regionName}`;
      App.loading(chartEl);
      try {
        let series;
        if (stream === "RES" && metric === "PROVED") {
          const d = await api("explorer.search", { q: `RES.PROVED .${st.region}`, category: "reserves", limit: 10 });
          const hits = d.filter((s) => s.code.endsWith("." + st.region));
          const data = hits.length ? await api("explorer.data", { ids: hits.map((s) => s.id), freq: st.freq }) : { series: [] };
          series = data.series.map((s) => ({ tech: s.code.split(".")[2], label: s.name, unit: s.unit, points: s.points }));
        } else {
          const d = await api("capacity.stack", { stream, metric, region: st.region, freq: st.freq });
          series = d.series;
          noteEl.textContent = series[0] ? series[0].description : "";
        }
        if (!series.length) { chartEl.innerHTML = ""; chartEl.appendChild(App.empty("No data for this combination", "Try another region or measure.")); addEl.innerHTML = ""; return; }
        const labels = [...new Set(series.flatMap((s) => s.points.map((p) => p[0])))].sort();
        const stacked = st.view === "stack" && stream !== "RES";
        const ds = series.map((s, i) => { const m = new Map(s.points);
          let last = 0; const raw = labels.map((d) => { if (m.has(d)) last = m.get(d); return last; });
          const col = App.TECH_COLORS[s.tech] || App.PALETTE[i % App.PALETTE.length];
          // drawn as smooth lines (one-year centred average); tooltips and the yearly changes use the actual values
          return { label: s.label, data: App.smoothSteps(raw, App.SMOOTH_WIN[st.freq] || 1), raw, borderColor: col,
                   backgroundColor: stacked ? col + "cc" : col, fill: stacked, pointRadius: 0, borderWidth: stacked ? 0.5 : 1.8, ...App.smoothLine }; });
        const unit = series[0].unit;
        App.chart(chartEl, { type: "line", data: { labels, datasets: ds }, ariaLabel: "Capacity over time",
          options: { interaction: { mode: "index", intersect: false },
            scales: { x: App.timeScale(st.freq === "A" ? "year" : undefined), y: { stacked, title: { display: true, text: unit }, ticks: { callback: (v) => unit === "MW" ? fmt.mw(v) : fmt.big(v) } } },
            plugins: { zoom: App.zoomOpts, tooltip: { callbacks: { label: (c) => { const v = c.dataset.raw[c.dataIndex]; return `${c.dataset.label}: ${unit === "MW" ? fmt.mw(v) : fmt.big(v) + " " + unit}`; } } } } } });
        // annual net additions
        const yearEnd = new Map();
        labels.forEach((d, idx) => yearEnd.set(d.slice(0, 4), idx));
        const years = [...yearEnd.keys()];
        const addDs = ds.map((d) => ({ label: d.label, backgroundColor: d.borderColor,
          data: years.map((y, i) => (i === 0 ? 0 : d.raw[yearEnd.get(y)] - d.raw[yearEnd.get(years[i - 1])])) }));
        App.chart(addEl, { type: "bar", data: { labels: years, datasets: addDs }, ariaLabel: "Net change per year",
          options: { plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${fmt.big(c.raw)} ${unit}` } } },
                     scales: { x: { stacked: true, grid: { display: false } }, y: { stacked: true, ticks: { callback: (v) => fmt.big(v) } } } } });
      } catch (e) { App.errorBox(chartEl, e); }
      // live pipeline
      try {
        const region = (opts.regions.find((r) => r.seg === st.region) || {}).region_code || "GLOBAL";
        const p = await api("capacity.pipeline", { region });
        const statuses = ["announced", "pre_permit", "permitted", "fid", "construction", "operating"];
        const techs = [...new Set(p.rows.map((r) => r.tech))];
        App.chart(pipeEl, { type: "bar", ariaLabel: "Pipeline by status",
          data: { labels: statuses.map(fmt.label), datasets: techs.map((t, i) => ({ label: (p.rows.find((r) => r.tech === t) || {}).label || t,
            backgroundColor: App.TECH_COLORS[t] || App.PALETTE[i % App.PALETTE.length],
            data: statuses.map((s) => (p.rows.find((r) => r.tech === t && r.status === s) || {}).mw || 0) })) },
          options: { plugins: { tooltip: { callbacks: {
                       label: (c) => { const tot = statusTotal(c.chart, c.dataIndex);
                         return `${c.dataset.label}: ${fmt.mw(c.raw)}` + (tot > 0 ? ` (${fmt.num(100 * c.raw / tot, 1)}% of the total)` : ""); },
                       footer: (items) => items.length ? `Total, all sources shown: ${fmt.mw(statusTotal(items[0].chart, items[0].dataIndex))}` : "" } } },
                     scales: { x: { stacked: true, grid: { display: false } }, y: { stacked: true, ticks: { callback: (v) => fmt.mw(v) } } } } });
      } catch (e) { App.errorBox(pipeEl, e); }
      // MW of every energy source in one status column; sources switched off in the legend are left out
      function statusTotal(ch, i) {
        return ch.data.datasets.reduce((a, d, k) => a + (ch.isDatasetVisible(k) ? +d.data[i] || 0 : 0), 0);
      }
    }
    load();
  },
});
