/* Drivers: ranked correlations with GB power from the latest pipeline run, plus a per-feature deep dive. */
App.register({
  id: "drivers",
  async mount(view, params) {
    const { h, fmt, api } = App;
    const meta = await App.meta();
    const cats = meta.categories.map((c) => [c.category, `${fmt.label(c.category)} (${c.n})`]);
    const state = {
      run: params.run || "", window: params.window || "full", transform: params.tf || "any",
      min_lag: params.min_lag ?? "1", q_max: params.q || "0.05", min_abs_r: params.r || "0.1",
      category: params.cat || "", q: params.search || "", best: "1",
    };
    const runs = await api("drivers.runs");
    if (!runs.length) {
      view.appendChild(h("div", { class: "panel" }, App.empty("No correlation results yet",
        "On your PC run: python -m ukpp correlate, then python -m ukpp sync. Results appear here.")));
      return;
    }
    // the To-do reminder for an out-of-date scan, worked out at each Update (pipeline/ukpp/analysis/staleness.py)
    const dueBox = h("div", { class: "panel banner warn", hidden: true });
    view.appendChild(dueBox);
    api("overview.reminders").then((list) => {
      const r = (list || []).find((x) => x.key === "correlate");
      if (!r) return;
      dueBox.append(h("strong", {}, r.title), h("p", {}, r.message), App.commandLine(r.command));
      dueBox.hidden = false;
    }).catch(() => {});
    const windowSel = h("label", { class: "field" }, "Period");
    const summaryEl = h("p", { class: "note" });
    const tableEl = h("div", {});
    const grangerEl = h("div", {});
    let grangerAll = false;
    const search = h("input", { type: "search", placeholder: "Filter by name", value: state.q, "aria-label": "Filter by name" });
    search.addEventListener("input", App.debounce(() => { state.q = search.value; load(); }, 300));

    const tfOpts = [["any", "Any"], ["diff", "Daily change"], ["anom", "Seasonal anomaly"], ["yoy", "Year-on-year"], ["level", "Level"]];
    view.append(
      h("div", { class: "panel" },
        h("div", { class: "toolbar" },
          h("label", { class: "field" }, "Run", App.select(runs.map((r) => [r.id, fmt.date(r.started_at) + " — " + (r.target_code || "")]), state.run || runs[0].id, (v) => { state.run = v; load(); })),
          windowSel,
          h("label", { class: "field" }, "Transform", App.select(tfOpts, state.transform, (v) => { state.transform = v; load(); })),
          h("label", { class: "field" }, "Minimum lead", App.select([["0", "Same day"], ["1", "1 day"], ["7", "1 week"], ["30", "1 month"], ["90", "3 months"]], state.min_lag, (v) => { state.min_lag = v; load(); })),
          h("label", { class: "field" }, "Significance (q)", App.select([["0.001", "≤ 0.001"], ["0.01", "≤ 0.01"], ["0.05", "≤ 0.05"], ["1", "Show all"]], state.q_max, (v) => { state.q_max = v; load(); })),
          h("label", { class: "field" }, "Minimum |r|", App.select([["0", "0"], ["0.1", "0.1"], ["0.2", "0.2"], ["0.3", "0.3"], ["0.5", "0.5"]], state.min_abs_r, (v) => { state.min_abs_r = v; load(); })),
          h("label", { class: "field" }, "Category", App.select([["", "All"], ...cats], state.category, (v) => { state.category = v; load(); })),
          h("label", { class: "field grow" }, "Search", search)),
        summaryEl),
      h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h3", {}, "Forecasting tests"), h("span", { class: "spacer" }),
        App.seg([["0", "Significant"], ["1", "All tested"]], "0", (v) => { grangerAll = v === "1"; loadGranger(); })), grangerEl),
      h("div", { class: "panel" }, h("h3", {}, "Correlations"), tableEl),
      h("details", { class: "panel note" }, h("summary", {}, "How to read this"),
        h("p", {}, "Each row is a series and the lead time at which it moves most with GB baseload power. A positive lead means the series is measured that many days before the price, so it could help forecasting. Same-day relationships describe, they don't predict."),
        h("p", {}, "Transforms are applied to both sides. Daily change and seasonal anomaly strip out shared trends and seasons, so they are the honest test; level correlations between trending series are often spurious."),
        h("p", {}, "Every series is dated by when it was published: a monthly average counts from 5 days after its month ends, project capacity from 6 months after its commissioning date. So a lead of k days only uses information that existed k days before the price."),
        h("p", {}, "q is the false-discovery-adjusted significance (Benjamini–Yekutieli) after correcting each test's sample size for autocorrelation. A correlation counts only if the ordinary and the rank correlation are both significant."),
        h("p", {}, "Forecasting tests ask whether a series' past improves a forecast of the price beyond the price's own past (Granger), at the series' own frequency, with a volatility-robust test, and then whether that gain holds on the most recent 30% of the data when the model is refitted only on earlier data. Only “predictive” rows pass both. “In-sample only” usually means overfitted or unstable."),
        h("p", {}, "Correlation is not causation. Capacity and reserve series move slowly; treat their correlations as context for long-horizon views.")));

    const VERDICT = { "predictive": ["ok", "Predictive"], "in-sample only": ["warn", "In-sample only"], "short history": ["", "Short history"],
                      "none": ["", "None"], "non-stationary": ["", "Non-stationary"] };
    const verdictOf = (g) => g.verdict || (g.q_value < 0.05 ? "in-sample only" : "none");
    const pill = (g) => { const [cls, txt] = VERDICT[verdictOf(g)] || ["", verdictOf(g)]; return h("span", { class: "pill " + cls }, txt); };
    const lagTxt = (g) => `${g.best_lag} ${g.freq === "M" ? "mo" : "d"}`;

    async function loadGranger() {
      App.loading(grangerEl, "Loading tests…");
      try {
        const d = await api("drivers.granger", { run: state.run, all: grangerAll ? 1 : 0 });
        grangerEl.innerHTML = "";
        const c = d.counts || {};
        grangerEl.appendChild(h("p", { class: "note" }, `${Object.values(c).reduce((a, b) => a + Number(b), 0)} series tested: ` +
          ["predictive", "in-sample only", "short history", "none", "non-stationary"].filter((k) => c[k]).map((k) => `${c[k]} ${VERDICT[k][1].toLowerCase()}`).join(", ") + "."));
        if (!d.rows.length) { grangerEl.appendChild(App.empty("No series passes the in-sample test", "Switch to “All tested” to see every result.")); return; }
        const tb = h("tbody");
        d.rows.forEach((g) => tb.appendChild(h("tr", { class: "clickable", tabindex: "0", onclick: () => openFeature(g.feature_series_id),
            onkeydown: (e) => { if (e.key === "Enter") openFeature(g.feature_series_id); } },
          h("td", { class: "ellipsis", title: g.code }, g.name),
          h("td", { class: "nowrap muted" }, g.freq === "M" ? "Monthly" : g.freq === "D" ? "Daily" : "–"),
          h("td", { class: "num nowrap" }, g.best_lag != null ? lagTxt(g) : "–"),
          h("td", { class: "num" }, fmt.num(g.f_stat, 1)),
          h("td", { class: "num" }, fmt.q(g.q_value)),
          h("td", { class: "num" }, g.oos_r2 == null ? "–" : (100 * g.oos_r2).toFixed(1) + "%"),
          h("td", { class: "num" }, g.oos_p == null ? "–" : fmt.q(g.oos_p)),
          h("td", { class: "nowrap" }, g.coef_sum == null ? "–" : g.coef_sum > 0 ? "↑ raises" : "↓ lowers"),
          h("td", { class: "nowrap" }, pill(g)))));
        grangerEl.appendChild(h("div", { class: "table-wrap", style: { maxHeight: "40vh" } }, h("table", { class: "data" },
          h("thead", {}, h("tr", {}, h("th", {}, "Series"), h("th", {}, "Frequency"), h("th", { class: "num" }, "Lags"), h("th", { class: "num" }, "F"),
            h("th", { class: "num" }, "q"), h("th", { class: "num", title: "Share of the price-only model's squared forecast error removed on the last 30% of the data" }, "Error removed"),
            h("th", { class: "num", title: "Clark–West test" }, "Out-of-sample p"), h("th", {}, "Direction"), h("th", {}, "Verdict"))), tb)));
      } catch (e) { App.errorBox(grangerEl, e); }
    }

    let grangerRun = null;
    async function load() {
      if (grangerRun !== state.run) { grangerRun = state.run; loadGranger(); }
      App.setParams({ run: state.run, window: state.window !== "full" ? state.window : "", tf: state.transform !== "any" ? state.transform : "",
                      min_lag: state.min_lag, q: state.q_max, r: state.min_abs_r, cat: state.category, search: state.q });
      App.loading(tableEl, "Ranking features…");
      try {
        const d = await api("drivers.results", { ...state, limit: 300 });
        windowSel.querySelector("select")?.remove();
        windowSel.appendChild(App.select(d.windows.map((w) => [w, w === "full" ? "Full history" : w]), state.window, (v) => { state.window = v; load(); }));
        summaryEl.textContent = d.run ? d.run.summary : "";
        render(d);
      } catch (e) { App.errorBox(tableEl, e); }
    }

    function render(d) {
      tableEl.innerHTML = "";
      if (!d.rows.length) { tableEl.appendChild(App.empty("No series pass these filters", "Loosen the significance or minimum |r|, or allow same-day relationships.")); return; }
      const tbl = h("table", { class: "data" },
        h("thead", {}, h("tr", {}, h("th", {}, "Series"), h("th", {}, "Category"), h("th", {}, "Transform"), h("th", { class: "num" }, "Lead"),
          h("th", {}, "Correlation r"), h("th", { class: "num" }, "Rank r"), h("th", { class: "num" }, "q"), h("th", { class: "num" }, "Eff. n"), h("th", {}, "Forecasting test"))));
      const tb = h("tbody");
      d.rows.forEach((r) => {
        const g = r.granger;
        tb.appendChild(h("tr", { class: "clickable", tabindex: "0", onclick: () => openFeature(r.feature_series_id),
          onkeydown: (e) => { if (e.key === "Enter") openFeature(r.feature_series_id); } },
          h("td", { class: "ellipsis", title: r.code }, r.name),
          h("td", { class: "nowrap muted" }, fmt.label(r.category)),
          h("td", { class: "nowrap" }, fmt.label(r.transform)),
          h("td", { class: "num nowrap" }, r.lag_days ? r.lag_days + " d" : "same day"),
          h("td", { class: "nowrap" }, App.rval(r.pearson_r), " ", App.rbar(r.pearson_r)),
          h("td", { class: "num" }, fmt.r(r.spearman_r)),
          h("td", { class: "num" }, fmt.q(r.q_value)),
          h("td", { class: "num" }, fmt.num(r.n_eff, 0)),
          h("td", { class: "nowrap" }, g ? pill(g) : h("span", { class: "muted" }, "–"))));
      });
      tbl.appendChild(tb);
      tableEl.append(h("div", { class: "table-wrap", style: { maxHeight: "64vh" } }, tbl),
        h("div", { class: "pager" }, `${d.rows.length} series`, h("button", { class: "btn small", type: "button", onclick: () =>
          App.downloadCSV("drivers.csv", [["code", "name", "category", "transform", "lag_days", "r", "spearman", "q", "n_eff"],
            ...d.rows.map((r) => [r.code, r.name, r.category, r.transform, r.lag_days, r.pearson_r, r.spearman_r, r.q_value, r.n_eff])]) }, "Download CSV")));
    }

    async function openFeature(fid) {
      App.setParams({ ...App.parseHash().params, feature: fid });
      App.drawer((close) => {
        const body = h("div", { style: { display: "flex", flexDirection: "column", gap: "16px" } }, h("div", { class: "loading" }, "Loading…"));
        const wrap = h("div", { style: { display: "contents" } },
          h("header", {}, h("div", {}, h("h2", { id: "fd-title" }, "Feature"), h("div", { class: "muted small", id: "fd-code" })),
            h("span", { class: "spacer" }), h("button", { class: "btn ghost", type: "button", onclick: close }, "Close")),
          body);
        fill(fid, body, wrap);
        return wrap;
      }, () => { const p = App.parseHash().params; delete p.feature; App.setParams(p); });
    }

    async function fill(fid, body, wrap) {
      try {
        const d = await api("drivers.feature", { run: state.run, feature: fid });
        wrap.querySelector("#fd-title").textContent = d.feature.name;
        wrap.querySelector("#fd-code").textContent = `${d.feature.code} · ${d.feature.unit} · ${d.feature.source_name || ""}`;
        body.innerHTML = "";
        const tfs = [...new Set(d.profile.map((p) => p.transform))];
        let tf = tfs.includes("diff") ? "diff" : tfs.includes("anom") ? "anom" : tfs[0];
        const prof = h("div", { class: "chart-box short" });
        const drawProfile = () => {
          const rows = d.profile.filter((p) => p.transform === tf);
          const windows = [...new Set(rows.map((r) => r.window_code))];
          App.chart(prof, { type: "line", ariaLabel: "Correlation by lead time",
            data: { datasets: windows.map((w, i) => ({ label: w === "full" ? "Full history" : w,
              data: rows.filter((r) => r.window_code === w).map((r) => ({ x: r.lag_days, y: r.pearson_r, q: r.q_value })),
              borderColor: w === "full" ? App.cssVar("--ink") : App.PALETTE[i % App.PALETTE.length], borderWidth: w === "full" ? 2.2 : 1.2,
              pointRadius: (c) => (c.raw && c.raw.q < 0.05 ? 3 : 1.5), pointStyle: "circle" })) },
            options: { scales: { x: { type: "linear", title: { display: true, text: "Lead (days before price)" } },
                                 y: { title: { display: true, text: "r" }, suggestedMin: -0.5, suggestedMax: 0.5 } },
                       plugins: { tooltip: { callbacks: { label: (c) => `${c.dataset.label}: r ${fmt.r(c.raw.y)}, q ${fmt.q(c.raw.q)}` } } } } });
        };
        body.append(h("div", {}, h("div", { class: "panel-head" }, h("h3", {}, "Correlation by lead time and period"), h("span", { class: "spacer" }),
          App.seg(tfs.map((t) => [t, fmt.label(t)]), tf, (v) => { tf = v; drawProfile(); })), prof,
          h("p", { class: "note" }, "Larger points are significant (q < 0.05). A curve that holds its sign across periods is a more trustworthy relationship.")));
        drawProfile();

        if (d.rolling.length) {
          const roll = h("div", { class: "chart-box short" });
          body.append(h("div", {}, h("h3", {}, `Rolling one-year correlation (${fmt.label(d.rolling[0].transform)}, lead ${d.rolling[0].lag_days} d)`), roll));
          App.chart(roll, { type: "line", ariaLabel: "Rolling correlation",
            data: { datasets: [{ label: "r", data: d.rolling.map((r) => ({ x: r.obs_date, y: r.pearson_r })), borderColor: App.cssVar("--accent"), pointRadius: 0, borderWidth: 1.6,
              fill: { target: { value: 0 }, above: "rgba(15,139,141,.15)", below: "rgba(180,67,108,.15)" } }] },
            options: { plugins: { legend: { display: false } }, scales: { x: App.timeScale("year"), y: { min: -1, max: 1 } } } });
        }
        if (d.granger) {
          const g = d.granger, v = verdictOf(g);
          const freq = g.freq === "M" ? "monthly changes against the monthly average price" : "daily changes";
          const oos = g.oos_r2 == null ? "Too little data for the out-of-sample check." :
            `On the most recent ${g.oos_n} ${g.freq === "M" ? "months" : "days"}, adding it ${g.oos_r2 > 0 ? "removed" : "added"} ${Math.abs(100 * g.oos_r2).toFixed(1)}% of the squared forecast error (Clark–West p = ${fmt.q(g.oos_p)}).`;
          const meaning = { "predictive": "Its past carries information about the next price that the price's own history does not, and that held up out of sample.",
            "in-sample only": "Significant on the full history but the gain did not hold out of sample: treat it as unproven.",
            "short history": "Significant on the full history, but there is not yet enough data to confirm it out of sample.",
            "none": "No forecasting information beyond the price's own history.",
            "non-stationary": "The inputs failed a stationarity test, so the result can't be interpreted." }[v] || "";
          body.append(h("div", {}, h("h3", {}, "Forecasting test ", pill(g)),
            h("p", { class: "note" }, `Granger test on ${freq}${g.best_lag != null ? `, ${lagTxt(g)} of lags` : ""}: F = ${fmt.num(g.f_stat, 1)}, q = ${fmt.q(g.q_value)}. ${oos} ${meaning}`)));
        }

        // custom-period lag scan computed live on the server
        const fromIn = h("input", { type: "date", "aria-label": "From" }), toIn = h("input", { type: "date", "aria-label": "To" });
        let ptf = "diff";
        const out = h("div", { class: "chart-box short" });
        const runPair = async () => {
          App.loading(out, "Calculating…");
          try {
            const r = await api("drivers.pair", { target: meta.target.id, feature: fid, transform: ptf, from: fromIn.value, to: toIn.value, max_lag: 90 });
            if (!r.rows.length) { out.innerHTML = ""; out.appendChild(App.empty("Not enough overlapping data", "Widen the dates.")); return; }
            App.chart(out, { type: "bar", ariaLabel: "Lag scan",
              data: { labels: r.rows.map((x) => x.lag + "d"), datasets: [{ label: `r (${fmt.date(r.from)} to ${fmt.date(r.to)})`, data: r.rows.map((x) => x.r),
                backgroundColor: r.rows.map((x) => (x.p !== null && x.p < 0.05 ? (x.r > 0 ? App.cssVar("--pos") : App.cssVar("--neg")) : App.cssVar("--line"))) }] },
              options: { plugins: { tooltip: { callbacks: { label: (c) => { const x = r.rows[c.dataIndex]; return `r ${fmt.r(x.r)}, p ${fmt.q(x.p)}, n ${x.n}, eff. n ${x.n_eff}`; } } } },
                         scales: { y: { suggestedMin: -0.5, suggestedMax: 0.5 } } } });
          } catch (e) { App.errorBox(out, e); }
        };
        body.append(h("div", {}, h("h3", {}, "Test a custom period"),
          h("div", { class: "toolbar", style: { margin: "8px 0" } }, h("label", { class: "field" }, "From", fromIn), h("label", { class: "field" }, "To", toIn),
            h("div", { class: "field" }, "Transform", App.seg([["diff", "Daily change"], ["yoy", "Year-on-year"], ["level", "Level"]], ptf, (v) => { ptf = v; })),
            h("button", { class: "btn primary", type: "button", onclick: runPair }, "Run lag scan")),
          out, h("p", { class: "note" }, "Coloured bars are significant at p < 0.05 for that single test (no multiple-testing correction here).")),
          h("div", {}, h("a", { class: "btn", href: `#/explorer?ids=${meta.target.id},${fid}&tf=index100&freq=W` }, "Overlay in Explorer"), " ",
            h("a", { class: "btn", href: `#/explorer?ids=${meta.target.id},${fid}&mode=scatter&x=${fid}&tf=diff` }, "Scatter in Explorer")));
      } catch (e) { App.errorBox(body, e); }
    }

    await load();
    if (params.feature) openFeature(Number(params.feature));
  },
});
