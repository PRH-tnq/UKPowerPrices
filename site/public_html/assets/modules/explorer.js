/* Explorer: overlay any series, transform/resample, and scatter one against GB power with a lead/lag. */
App.register({
  id: "explorer",
  async mount(view, params) {
    const { h, fmt, api } = App;
    const meta = await App.meta();
    const target = meta.target;
    const state = {
      ids: (params.ids || (target ? String(target.id) : "")).split(",").filter(Boolean).map(Number),
      freq: params.freq || "D", transform: params.tf || "level",
      from: params.from || "", to: params.to || "", mode: params.mode || "line", lag: Number(params.lag || 0),
      scatterX: Number(params.x || 0),
    };
    const info = {}; // id -> series row (name, unit)

    const chips = h("div", { class: "chips" });
    const chartEl = h("div", { class: "chart-box tall" });
    const statsEl = h("div", { class: "note" });
    const picker = App.seriesPicker({ onPick: (r) => { info[r.id] = r; if (!state.ids.includes(r.id)) state.ids.push(r.id); if (state.mode === "scatter") state.scatterX = r.id; refresh(); },
                                     exclude: () => state.ids });
    const presets = [["", "All"], ["10y", "10y"], ["5y", "5y"], ["2y", "2y"], ["1y", "1y"], ["90d", "90d"]];
    const presetFrom = (p) => {
      if (!p) return "";
      const n = parseInt(p, 10), unit = p.slice(-1);
      const d = new Date(); d.setUTCDate(d.getUTCDate() - (unit === "y" ? n * 365 : n));
      return d.toISOString().slice(0, 10);
    };
    const fromIn = h("input", { type: "date", value: state.from, "aria-label": "From" });
    const toIn = h("input", { type: "date", value: state.to, "aria-label": "To" });
    fromIn.addEventListener("change", () => { state.from = fromIn.value; refresh(); });
    toIn.addEventListener("change", () => { state.to = toIn.value; refresh(); });
    const lagIn = h("input", { type: "number", min: 0, max: 730, value: state.lag, style: { width: "80px" }, "aria-label": "Lead in days" });
    lagIn.addEventListener("change", () => { state.lag = Math.max(0, Number(lagIn.value) || 0); refresh(); });
    const lagField = h("label", { class: "field" }, "Feature leads by (days)", lagIn);
    const freqField = h("label", { class: "field" }, "Frequency",
      App.select([["D", "Daily"], ["W", "Weekly"], ["M", "Monthly"], ["Q", "Quarterly"], ["A", "Annual"]], state.freq, (v) => { state.freq = v; refresh(); }));
    const tfOptsLine = [["level", "Level"], ["diff", "Change"], ["pct", "% change"], ["yoy", "Year-on-year"], ["yoy_pct", "Year-on-year %"], ["index100", "Rebased to 100"], ["zscore", "Z-score"]];
    const tfOptsScatter = [["level", "Level"], ["diff", "Daily change"], ["yoy", "Year-on-year"]];
    const tfField = h("label", { class: "field" }, "Transform");
    const buildTf = () => {
      tfField.querySelector("select")?.remove();
      const opts = state.mode === "scatter" ? tfOptsScatter : tfOptsLine;
      if (!opts.find(([v]) => v === state.transform)) state.transform = "level";
      tfField.appendChild(App.select(opts, state.transform, (v) => { state.transform = v; refresh(); }));
    };

    view.append(h("div", { class: "panel" },
      h("div", { class: "toolbar" },
        picker,
        h("div", { class: "field" }, "View", App.seg([["line", "Time series"], ["scatter", "Scatter vs target"]], state.mode, (v) => { state.mode = v; buildTf(); refresh(); })),
        tfField, freqField, lagField,
        h("div", { class: "field" }, "Range", App.seg(presets, "", (v) => { state.from = presetFrom(v); state.to = ""; fromIn.value = state.from; toIn.value = ""; refresh(); })),
        h("label", { class: "field" }, "From", fromIn), h("label", { class: "field" }, "To", toIn),
        h("button", { class: "btn", type: "button", onclick: () => exportCsv() }, "Download CSV")),
      h("div", { style: { marginTop: "12px" } }, chips)),
      h("div", { class: "panel" }, chartEl, statsEl),
      h("p", { class: "note" }, "Step series such as capacity and reserves are drawn as smooth lines (a one-year centred average); the tooltip gives the actual value. ",
        "Weekend and holiday gaps in market prices are carried forward for up to five days. Scatter compares the target with the selected series measured the chosen number of days earlier."));
    buildTf();

    let lastData = null;
    async function ensureInfo() {
      const missing = state.ids.filter((id) => !info[id]);
      if (!missing.length) return;
      const d = await api("explorer.data", { ids: missing, from: new Date().toISOString().slice(0, 10) });
      d.series.forEach((s) => (info[s.id] = s));
    }

    function renderChips() {
      chips.innerHTML = "";
      state.ids.forEach((id, i) => {
        const s = info[id] || { name: "#" + id, unit: "" };
        const isX = state.mode === "scatter" && id === state.scatterX;
        chips.appendChild(h("span", { class: "chip", title: s.code || "" },
          h("span", { class: "sw", style: { background: App.PALETTE[i % App.PALETTE.length] } }),
          h("span", { class: "lbl" }, s.name, " ", h("span", { class: "muted" }, "(" + (s.unit || "") + ")"), isX ? " — x axis" : ""),
          state.mode === "scatter" && target && id !== target.id && !isX ? h("button", { type: "button", title: "Use as x axis", onclick: () => { state.scatterX = id; refresh(); } }, "x") : null,
          h("button", { type: "button", "aria-label": "Remove " + s.name, onclick: () => { state.ids = state.ids.filter((x) => x !== id); refresh(); } }, "×")));
      });
      if (!state.ids.length) chips.appendChild(h("span", { class: "muted small" }, "Search above to add series to the chart."));
    }

    async function refresh() {
      lagField.hidden = state.mode !== "scatter";
      freqField.hidden = state.mode === "scatter";
      App.setParams({ ids: state.ids.join(","), freq: state.freq, tf: state.transform, from: state.from, to: state.to,
                      mode: state.mode !== "line" ? state.mode : "", lag: state.lag || "", x: state.scatterX || "" });
      await ensureInfo();
      renderChips();
      statsEl.textContent = "";
      if (!state.ids.length) { chartEl.innerHTML = ""; chartEl.appendChild(App.empty("Nothing to plot", "Add a series with the search box.")); return; }
      App.loading(chartEl);
      try {
        if (state.mode === "scatter") await drawScatter(); else await drawLines();
      } catch (e) { App.errorBox(chartEl, e); }
    }

    async function drawLines() {
      const d = await api("explorer.data", { ids: state.ids, from: state.from, to: state.to, freq: state.freq, transform: state.transform });
      lastData = d;
      const units = [...new Set(d.series.map((s) => (state.transform === "level" ? s.unit : state.transform)))];
      const axisFor = (s) => (units.indexOf(state.transform === "level" ? s.unit : state.transform) === 0 ? "y" : "y2");
      const datasets = d.series.map((s, i) => {
        // step series (capacity, reserves) are drawn as smooth lines: a one-year centred average; tooltips show actuals
        const step = s.fill === "ffill" && state.transform === "level";
        const ys = s.points.map((p) => p[1]);
        const shown = step ? App.smoothSteps(ys, App.SMOOTH_WIN[state.freq] || 12) : ys;
        return {
        // numeric timestamps: the decimation plugin (needed for long daily series) cannot use date strings
        label: s.name, data: s.points.map(([x, y], j) => ({ x: Date.parse(x + "T00:00:00Z"), y: shown[j], actual: y })), yAxisID: axisFor(s),
        borderColor: App.PALETTE[state.ids.indexOf(s.id) % App.PALETTE.length], backgroundColor: App.PALETTE[state.ids.indexOf(s.id) % App.PALETTE.length],
        borderWidth: s.points.length > 3000 ? 1 : 1.6, pointRadius: s.points.length < 60 ? 2 : 0,
        ...(step ? App.smoothLine : { stepped: false }),
      }; });
      App.chart(chartEl, { type: "line", data: { datasets }, ariaLabel: "Selected series over time",
        options: { parsing: false, normalized: true, interaction: { mode: "nearest", axis: "x", intersect: false },
          plugins: { decimation: { enabled: true, algorithm: "lttb", samples: 1500 }, zoom: App.zoomOpts,
                     tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${fmt.auto(c.raw && c.raw.actual != null ? c.raw.actual : c.parsed.y)}` } } },
          scales: { x: App.timeScale(), y: { title: { display: true, text: units[0] || "" } },
                    y2: { display: units.length > 1, position: "right", grid: { display: false }, title: { display: true, text: units.slice(1).join(", ") } } } } });
      const attributions = [...new Set(d.series.map((s) => s.attribution).filter(Boolean))];
      statsEl.textContent = (units.length > 2 ? "More than two units are shown; series after the first share the right axis. " : "") + attributions.join(" · ");
    }

    async function drawScatter() {
      if (!target) throw new Error("No target series configured.");
      if (!state.scatterX || !state.ids.includes(state.scatterX) || state.scatterX === target.id) {
        state.scatterX = state.ids.find((id) => id !== target.id) || 0;
      }
      if (!state.ids.includes(target.id)) state.ids.unshift(target.id);
      renderChips();
      if (!state.scatterX) { chartEl.innerHTML = ""; chartEl.appendChild(App.empty("Choose a series to compare", "Add a second series; it becomes the x axis.")); return; }
      const d = await api("explorer.scatter", { x: state.scatterX, y: target.id, lag: state.lag, transform: state.transform, from: state.from, to: state.to });
      lastData = { scatter: d };
      // colour points by year to expose regime changes
      const years = d.points.map((p) => +p[2].slice(0, 4));
      const y0 = Math.min(...years), y1 = Math.max(...years);
      const color = (y) => { const t = y1 > y0 ? (y - y0) / (y1 - y0) : 1; return `hsla(${220 - 200 * t}, 65%, 45%, 0.45)`; };
      const xs = d.points.map((p) => p[0]);
      const xmin = Math.min(...xs), xmax = Math.max(...xs);
      const datasets = [{ label: "Days (colour = year, blue → orange)", data: d.points.map((p) => ({ x: p[0], y: p[1], d: p[2] })),
        pointRadius: 2, pointBackgroundColor: d.points.map((p) => color(+p[2].slice(0, 4))), borderWidth: 0 }];
      if (d.ols) datasets.push({ type: "line", label: "Least-squares fit", data: [{ x: xmin, y: d.ols.intercept + d.ols.slope * xmin }, { x: xmax, y: d.ols.intercept + d.ols.slope * xmax }],
        borderColor: App.cssVar("--ink"), borderWidth: 1.5, pointRadius: 0 });
      App.chart(chartEl, { type: "scatter", data: { datasets }, ariaLabel: "Scatter of target against feature",
        options: { plugins: { tooltip: { callbacks: { label: (c) => c.raw.d ? `${c.raw.d}: x ${fmt.auto(c.raw.x)}, y ${fmt.auto(c.raw.y)}` : "" } } },
          scales: { x: { title: { display: true, text: `${d.x.name} (${d.x.unit})${d.lag ? `, ${d.lag} days earlier` : ""}` } },
                    y: { title: { display: true, text: `${d.y.name} (${d.y.unit})` } } } } });
      const sig = d.p !== null && d.p < 0.05;
      statsEl.innerHTML = "";
      statsEl.append(`r = ${fmt.r(d.r)} over ${fmt.big(d.n)} days (effective sample ${fmt.num(d.n_eff, 0)} after autocorrelation), p = ${fmt.q(d.p)} — `,
        h("strong", {}, sig ? "statistically distinguishable from zero" : "not distinguishable from zero"),
        d.ols ? `. Slope ${fmt.auto(d.ols.slope)} ${d.y.unit} per ${d.x.unit}.` : ".",
        d.thinned ? " Plot thinned for display; statistics use every day." : "",
        state.transform === "level" ? " Levels of trending series often correlate spuriously — check the daily-change view." : "");
    }

    function exportCsv() {
      if (!lastData) return;
      if (lastData.scatter) {
        App.downloadCSV("scatter.csv", [["date", "x", "y"], ...lastData.scatter.points.map((p) => [p[2], p[0], p[1]])]);
        return;
      }
      const dates = new Set(); const maps = lastData.series.map((s) => { const m = new Map(s.points); m.forEach((_, k) => dates.add(k)); return m; });
      const rows = [["date", ...lastData.series.map((s) => `${s.code} (${s.unit})`)]];
      [...dates].sort().forEach((d) => rows.push([d, ...maps.map((m) => m.get(d) ?? "")]));
      App.downloadCSV(`ukpp-${state.freq}-${state.transform}.csv`, rows);
    }

    refresh();
  },
});
