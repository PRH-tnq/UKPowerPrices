/* Forecast: GB baseload price to a chosen end date, with an uncertainty band, scenarios, assumptions and news. */
App.register({
  id: "forecast",
  async mount(view, params) {
    const { h, fmt, api } = App;
    const latest = await api("forecast.latest");
    if (!latest.run) {
      view.append(h("div", { class: "page-actions" }, App.refreshButton()), h("div", { class: "panel" }, App.empty("No forecast yet",
        "Press Update all data, or run python -m ukpp forecast and then python -m ukpp sync.")));
      return;
    }
    if (!latest.range || !latest.range.last) {
      view.append(h("div", { class: "page-actions" }, App.refreshButton()), h("div", { class: "panel" }, App.empty("The latest forecast has no data in the database",
        "Run python -m ukpp sync (or press Update all data).")));
      return;
    }
    const run = latest.run;
    const SCEN = { central: "Central", low_gas: "Low gas (0.7x long-run level)", high_gas: "High gas (1.5x long-run level)",
      slow_build: "Slow build-out (half the pipeline)", fast_build: "Fast build-out" };
    const SCOL = { central: "#2f5bea", low_gas: "#3a8d3f", high_gas: "#c4561d", slow_build: "#b4436c", fast_build: "#0f8b8d" };
    const maxDate = latest.range.last;
    const addYears = (n) => { const d = new Date(run.as_of + "T00:00:00Z"); d.setUTCFullYear(d.getUTCFullYear() + n); return d.toISOString().slice(0, 10); };
    const st = { to: params.to || (addYears(2) < maxDate ? addYears(2) : maxDate), scenario: params.scenario || "central",
                 compare: params.compare === "1" };

    const dateIn = h("input", { type: "date", value: st.to, min: latest.range.first, max: maxDate, "aria-label": "Forecast end date",
      onchange: (e) => { if (e.target.value) { st.to = e.target.value > maxDate ? maxDate : e.target.value; load(); } } });
    const quick = App.seg([["1", "1 yr"], ["2", "2 yr"], ["5", "5 yr"], ["max", "To " + maxDate.slice(0, 4)]], "",
      (v) => { st.to = v === "max" ? maxDate : (addYears(+v) < maxDate ? addYears(+v) : maxDate); dateIn.value = st.to; load(); });
    const cmp = h("input", { type: "checkbox", checked: st.compare, onchange: (e) => { st.compare = e.target.checked; load(); } });
    const chartEl = h("div", { class: "chart-box tall" });
    const headline = h("div", { class: "kpis" });
    const annualEl = h("div", {});
    const monthlyEl = h("div", {});
    const gasEl = h("div", { class: "chart-box" });
    const capEl = h("div", { class: "chart-box" });
    const skillEl = h("div", {});
    const newsEl = h("div", {});

    view.append(
      h("div", { class: "panel" },
        h("div", { class: "toolbar" },
          h("label", { class: "field" }, "Forecast to", dateIn),
          h("div", { class: "field" }, "Quick", quick),
          h("label", { class: "field" }, "Scenario", App.select(Object.entries(SCEN), st.scenario, (v) => { st.scenario = v; load(); })),
          h("label", { class: "field check" }, cmp, " Compare scenarios"),
          h("span", { class: "spacer" }),
          h("div", { class: "field" }, "Data", App.refreshButton())),
        h("p", { class: "note" }, `Forecast made ${fmt.date(run.started_at)} from prices to ${fmt.date(run.as_of)}. `, run.summary || "")),
      headline,
      h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, "GB baseload price (GBP/MWh)"),
        h("span", { class: "muted" }, "Line: median. Band: 10–90% range. Ctrl+scroll to zoom.")), chartEl,
        h("p", { class: "note" }, `Up to ${run.blend_days ? run.blend_days[0] : 45} days ahead the forecast comes from the short-term model (recent prices, gas, wind, demand, interconnectors, European prices, news). It blends into the long-term model by day ${run.blend_days ? run.blend_days[1] : 90}, which works from gas prices and the build-out of wind, solar and nuclear in your project database. Beyond a few months it describes a range of outcomes, not a prediction of any one day.`)),
      h("div", { class: "grid cols-2" },
        h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, "Annual average by scenario"), h("span", { class: "spacer" }),
          h("button", { class: "btn small", onclick: () => downloadDaily() }, "Download daily CSV")), annualEl),
        h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, "How accurate has it been?")), skillEl)),
      h("div", { class: "grid cols-2" },
        h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, "Gas price assumption"), h("span", { class: "muted" }, "SAP, GBP/MWh thermal")), gasEl),
        h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, "GB low-carbon capacity"), h("span", { class: "muted" }, "From your project database")), capEl)),
      h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, "Monthly detail")), monthlyEl),
      h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, "Recent news affecting GB power"),
        h("span", { class: "muted" }, "Labelled by Claude; relevance 2–3 of 3")), newsEl),
      assumptions());

    let lastSeries = null;

    function assumptions() {
      const f = run.fundamentals || {};
      const p = f.params || {};
      const cap = run.capacity || {};
      const rows = [];
      const term = (v, d, txt) => `${v < 0 ? "−" : "+"} ${fmt.num(Math.abs(v), d)}${txt}`;
      if (f.r2 !== undefined) rows.push(["Long-term model", `Monthly price = ${fmt.num(p.const, 1)} ${term(p.gas, 2, " x gas")} ${term(p.lowcarbon, 1, " x low-carbon share")} ${term(p.gas_x_lc, 2, " x gas x share")} + season; R² ${fmt.num(f.r2, 2)} on ${f.n} months (${(f.sample || []).join(" to ")})`]);
      if (f.gas_long_run !== undefined) rows.push(["Gas price process", `Starts at ${fmt.num(f.last_gas, 0)} GBP/MWh(th); moves back towards ${fmt.num(f.gas_long_run, 0)} with ${fmt.num(100 * (1 - (f.phi_g || 0)), 1)}% of the gap closed each month; monthly shocks of ±${fmt.num(100 * (f.sd_g || 0), 0)}%`]);
      if (run.lowcarbon_ceiling) rows.push(["Low-carbon share", `Capped at ${fmt.num(100 * run.lowcarbon_ceiling, 0)}% of generation (the most seen plus 15 points) so the model does not extrapolate far beyond its data`]);
      if (run.demand_growth !== undefined) rows.push(["Electricity demand", `Grows ${fmt.num(100 * run.demand_growth, 1)}% a year`]);
      for (const [g, n] of Object.entries(cap)) {
        const techs = Object.entries(n).filter(([k, v]) => v && typeof v === "object" && v.p_build_consented !== undefined);
        const bySize = Object.entries(n.by_size || {}).filter(([k, v]) => v.n_cohort >= 20);
        const floors = Object.entries(n.very_large_min_lag_y || {}).map(([t, y]) => `${fmt.label(t)} 100 MW+: at least ${fmt.num(y, 1)} yrs`);
        const txt = bySize.length
          ? "By project size (capacity-weighted, from your REPD history): " + bySize.map(([k, v]) =>
              `${fmt.label(k)}: ${fmt.num(100 * v.p_build_consented, 0)}% built, ${fmt.num(v.lag_approved_to_online_y, 1)} yrs consent to operation`).join("; ")
            + (floors.length ? `. Floors: ${floors.join("; ")}` : "")
          : techs.map(([t, v]) => v.p_build_consented === null
            ? `${fmt.label(t)}: units open and close on the estimated dates in the project database (e.g. Hinkley Point C, AGR closures); other projects at assumed rates`
            : `${fmt.label(t)}: ${fmt.num(100 * v.p_build_consented, 0)}% of consented capacity built, ${fmt.num(v.lag_approved_to_online_y, 1)} yrs consent to operation`).join("; ");
        rows.push([`${fmt.label(g)} build-out`, (txt ? txt + ". " : "") + (n.pace_limit_mw_per_year ? `At most ${fmt.mw(n.pace_limit_mw_per_year)} a year (1.5x the record year).` : "")]);
      }
      return h("details", { class: "panel note" }, h("summary", {}, "Assumptions and method"),
        h("table", { class: "data" }, h("tbody", {}, ...rows.map(([k, v]) => h("tr", {}, h("th", {}, k), h("td", {}, v))))),
        h("p", {}, "Not included: carbon prices (no free daily source), forward gas and power prices (licensed data), and policy changes not yet in the project database. Scenarios move one assumption at a time."));
    }

    function card(label, value, sub) {
      return h("div", { class: "panel kpi static" }, h("div", { class: "name" }, label), h("div", { class: "value" }, value, h("small", {}, "GBP/MWh")),
        h("div", { class: "muted tiny" }, sub || ""));
    }

    async function load() {
      App.setParams({ to: st.to, scenario: st.scenario, compare: st.compare ? "1" : "" });
      App.loading(chartEl);
      try {
        const [s, m] = await Promise.all([api("forecast.series", { scenario: st.scenario, to: st.to }),
                                          api("forecast.monthly", { scenario: st.scenario, to: st.to })]);
        lastSeries = s;
        drawChart(s);
        drawHeadline(s);
        drawAnnual(m);
        drawMonthly(m);
        drawDrivers(m);
      } catch (e) { App.errorBox(chartEl, e); }
    }

    function drawHeadline(s) {
      headline.innerHTML = "";
      const f = s.forecast;
      const pick = (days) => { const target = new Date(Date.parse(s.as_of + "T00:00:00Z") + days * 864e5).toISOString().slice(0, 10);
        return f.find((r) => r[0] >= target); };
      const last = s.history.length ? s.history[s.history.length - 1] : null;
      headline.append(card("Last price", last ? fmt.num(last[1], 0) : "–", last ? fmt.date(last[0]) : ""));
      for (const [label, days] of [["In 1 month", 30], ["In 1 year", 365]]) {
        const r = pick(days);
        headline.append(card(label, r ? fmt.num(r[2], 0) : "–", r ? `10–90%: ${fmt.num(r[1], 0)}–${fmt.num(r[3], 0)}` : "beyond the chosen date"));
      }
      const end = f[f.length - 1];
      headline.append(card(`On ${fmt.date(s.to)}`, end ? fmt.num(end[2], 0) : "–", end ? `10–90%: ${fmt.num(end[1], 0)}–${fmt.num(end[3], 0)}` : ""));
    }

    function drawChart(s) {
      const long = s.forecast.length > 800;
      // weekly means for long ranges keep the chart readable
      const agg = (rows) => {
        if (!long) return rows;
        const out = new Map();
        for (const r of rows) { const d = new Date(r[0] + "T00:00:00Z"); const k = new Date(d - ((d.getUTCDay() + 6) % 7) * 864e5).toISOString().slice(0, 10);
          const o = out.get(k) || { n: 0, v: r.slice(1).map(() => 0) }; o.n++; r.slice(1).forEach((x, i) => (o.v[i] += x)); out.set(k, o); }
        return [...out.entries()].map(([k, o]) => [k, ...o.v.map((x) => x / o.n)]);
      };
      // Beyond 90 days the daily values are a monthly level x a weekday factor; chart a centred 7-day average there so
      // the weekly cycle doesn't hide the trend (the daily figures are unchanged in the CSV download and tables).
      const SMOOTH_AFTER = 90;
      const smooth = (rows) => {
        const t0 = Date.parse(s.as_of + "T00:00:00Z"), n = rows.length;
        return rows.map((r, i) => {
          if ((Date.parse(r[0] + "T00:00:00Z") - t0) / 864e5 <= SMOOTH_AFTER || n < 7) return r;
          let lo = Math.max(0, i - 3); const hi = Math.min(n, lo + 7); lo = hi - 7;   // always a full week, also at the end
          const w = rows.slice(lo, hi);
          return [r[0], ...r.slice(1).map((_, j) => w.reduce((a, x) => a + x[j + 1], 0) / 7)];
        });
      };
      const hist = agg(s.history), fc = agg(smooth(s.forecast));
      const col = SCOL[st.scenario];
      const ds = [
        { label: "Actual", data: hist.map((r) => ({ x: r[0], y: r[1] })), borderColor: App.cssVar("--ink") || "#333", borderWidth: 1.2, pointRadius: 0 },
        { label: "90%", data: fc.map((r) => ({ x: r[0], y: r[3] })), borderColor: "transparent", backgroundColor: col + "26", fill: "+1", pointRadius: 0 },
        { label: "10%", data: fc.map((r) => ({ x: r[0], y: r[1] })), borderColor: "transparent", pointRadius: 0, fill: false },
        { label: SCEN[st.scenario] + " median (7-day average after 90 days)", data: fc.map((r) => ({ x: r[0], y: r[2] })), borderColor: col, borderWidth: 2, pointRadius: 0 },
      ];
      if (st.compare) {
        const by = {};
        for (const r of s.scenario_months) (by[r.scenario] = by[r.scenario] || []).push({ x: r.m.slice(0, 7) + "-15", y: +r.p50 });
        for (const [sc, pts] of Object.entries(by)) if (sc !== st.scenario)
          ds.push({ label: SCEN[sc].split(" (")[0] + " (monthly median)", data: pts, borderColor: SCOL[sc], borderDash: [5, 4], borderWidth: 1.5, pointRadius: 0 });
      }
      App.chart(chartEl, { type: "line", data: { datasets: ds }, ariaLabel: "Price forecast with uncertainty band",
        options: { interaction: { mode: "index", intersect: false }, parsing: true,
          scales: { x: App.timeScale(), y: { title: { display: true, text: "GBP/MWh" } } },
          plugins: { zoom: App.zoomOpts, legend: { labels: { filter: (i) => !["90%", "10%"].includes(i.text) } },
                     tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${fmt.num(c.raw.y, 1)}` } } } } });
    }

    function drawAnnual(m) {
      const years = [...new Set(m.annual.map((r) => r.y))];
      const by = {};
      for (const r of m.annual) (by[r.scenario] = by[r.scenario] || {})[r.y] = +r.p50;
      annualEl.innerHTML = "";
      annualEl.appendChild(h("div", { class: "table-wrap" }, h("table", { class: "data" },
        h("thead", {}, h("tr", {}, h("th", {}, "Scenario"), ...years.map((y) => h("th", { class: "num" }, String(y))))),
        h("tbody", {}, ...Object.keys(SCEN).filter((k) => by[k]).map((k) => h("tr", { "aria-selected": k === st.scenario ? "true" : "false" },
          h("td", { class: "nowrap" }, SCEN[k].split(" (")[0]), ...years.map((y) => h("td", { class: "num" }, fmt.num(by[k][y], 0)))))))));
      annualEl.appendChild(h("p", { class: "note" }, "Median of each year's daily forecasts, GBP/MWh. Partial years cover only the forecast days."));
    }

    function drawMonthly(m) {
      monthlyEl.innerHTML = "";
      const tb = h("tbody");
      for (const r of m.rows) tb.appendChild(h("tr", {},
        h("td", { class: "nowrap" }, r.month.slice(0, 7)), h("td", { class: "num" }, fmt.num(+r.p10, 0)), h("td", { class: "num" }, fmt.num(+r.p50, 0)),
        h("td", { class: "num" }, fmt.num(+r.p90, 0)), h("td", { class: "num" }, r.gas_p50 === null ? "–" : fmt.num(+r.gas_p50, 0)),
        h("td", { class: "num" }, r.lowcarbon === null ? "–" : fmt.num(100 * r.lowcarbon, 0) + "%"),
        h("td", { class: "num" }, r.wind_gw === null ? "–" : fmt.num(+r.wind_gw, 1)), h("td", { class: "num" }, r.solar_gw === null ? "–" : fmt.num(+r.solar_gw, 1)),
        h("td", { class: "num" }, r.nuclear_gw === null ? "–" : fmt.num(+r.nuclear_gw, 1))));
      monthlyEl.appendChild(h("div", { class: "table-wrap", style: { maxHeight: "50vh" } }, h("table", { class: "data" },
        h("thead", {}, h("tr", {}, h("th", {}, "Month"), h("th", { class: "num" }, "10%"), h("th", { class: "num" }, "Median"), h("th", { class: "num" }, "90%"),
          h("th", { class: "num" }, "Gas (median)"), h("th", { class: "num" }, "Low-carbon share"), h("th", { class: "num" }, "Wind GW"),
          h("th", { class: "num" }, "Solar GW"), h("th", { class: "num" }, "Nuclear GW"))), tb)));
    }

    function drawDrivers(m) {
      const rows = m.rows.filter((r) => r.gas_p50 !== null);
      App.chart(gasEl, { type: "line", ariaLabel: "Gas price assumption",
        data: { datasets: [{ label: "Gas, median path", data: rows.map((r) => ({ x: r.month, y: +r.gas_p50 })), borderColor: "#c4561d", pointRadius: 0, borderWidth: 2 }] },
        options: { scales: { x: App.timeScale("year"), y: { title: { display: true, text: "GBP/MWh(th)" }, beginAtZero: true } }, plugins: { legend: { display: false } } } });
      App.chart(capEl, { type: "line", ariaLabel: "Capacity assumption",
        data: { datasets: [["wind_gw", "Wind", "#0f8b8d"], ["solar_gw", "Solar", "#d08a00"], ["nuclear_gw", "Nuclear", "#6b4fbb"]].map(([k, l, c]) =>
          ({ label: l, data: rows.map((r) => ({ x: r.month, y: +r[k] })), borderColor: c, pointRadius: 0, borderWidth: 2 })) },
        options: { scales: { x: App.timeScale("year"), y: { title: { display: true, text: "GW" }, beginAtZero: true } } } });
    }

    function drawSkill() {
      const rows = latest.skill;
      if (!rows.length) { skillEl.appendChild(App.empty("No accuracy figures", "")); return; }
      const label = (r) => r.model === "short" ? `${r.horizon_days} day${r.horizon_days > 1 ? "s" : ""}` : `${Math.round(r.horizon_days / 30.4)} months`;
      skillEl.appendChild(h("div", { class: "table-wrap", style: { maxHeight: "40vh" } }, h("table", { class: "data" },
        h("thead", {}, h("tr", {}, h("th", {}, "Ahead"), h("th", { class: "num" }, "Typical error"), h("th", { class: "num" }, "No-change error"),
          h("th", { class: "num", title: "1 - error / no-change error" }, "Better than no-change"), h("th", { class: "num", title: "Share of actual prices inside the 10-90% band" }, "Inside band"))),
        h("tbody", {}, ...rows.map((r) => h("tr", {}, h("td", { class: "nowrap" }, label(r)), h("td", { class: "num" }, fmt.num(+r.mae, 1)),
          h("td", { class: "num" }, fmt.num(+r.mae_naive, 1)),
          h("td", { class: "num" }, h("span", { class: "rval " + (r.skill > 0 ? "pos" : "neg") }, fmt.pct(100 * r.skill, 0))),
          h("td", { class: "num" }, r.coverage80 === null ? "–" : fmt.num(100 * r.coverage80, 0) + "%")))))));
      skillEl.appendChild(h("p", { class: "note" }, "Tested out of sample: each forecast was made with only the data available at the time, then compared with what happened. Errors are GBP/MWh (daily prices up to 90 days; monthly averages beyond). The band should contain about 80% of outcomes."));
    }

    async function drawNews() {
      try {
        let days = 30, d = await api("forecast.news", { days });
        if (!d.rows.length) { days = 365; d = await api("forecast.news", { days }); }
        if (!d.rows.length) { newsEl.appendChild(App.empty("No labelled news in the last year", "Run python -m ukpp news (needs your Anthropic key), then sync.")); return; }
        newsEl.appendChild(h("p", { class: "note" }, `Last ${days} days${days > 30 ? " (nothing labelled in the last 30)" : ""}.`));
        const arrow = (x) => x > 0 ? h("span", { class: "rval neg", title: "raises GB power prices" }, "▲ raises") : x < 0 ? h("span", { class: "rval pos", title: "lowers GB power prices" }, "▼ lowers") : h("span", { class: "muted" }, "–");
        newsEl.appendChild(h("div", { class: "table-wrap", style: { maxHeight: "50vh" } }, h("table", { class: "data" },
          h("thead", {}, h("tr", {}, h("th", {}, "Date"), h("th", {}, "Headline"), h("th", {}, "Category"), h("th", {}, "Effect"), h("th", {}, "Why"))),
          h("tbody", {}, ...d.rows.map((r) => h("tr", {}, h("td", { class: "nowrap" }, fmt.date(r.pub_date)),
            h("td", {}, r.url ? h("a", { href: r.url, target: "_blank", rel: "noopener noreferrer" }, r.title) : r.title, h("div", { class: "tiny muted" }, r.source || "")),
            h("td", { class: "nowrap" }, fmt.label(r.category)), h("td", { class: "nowrap" }, arrow(+r.direction)), h("td", { class: "tiny" }, r.reasoning || "")))))));
      } catch (e) { App.errorBox(newsEl, e); }
    }

    function downloadDaily() {
      if (!lastSeries) return;
      App.downloadCSV(`gb-power-forecast-${st.scenario}-to-${st.to}.csv`,
        [["date", "p10", "median", "p90", "short_term_weight"], ...lastSeries.forecast.map((r) => [r[0], r[1], r[2], r[3], r[4]])]);
    }

    drawSkill();
    drawNews();
    load();
  },
});
