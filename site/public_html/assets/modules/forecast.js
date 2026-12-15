/* Forecast: GB baseload price to a chosen end date, with an uncertainty band, scenarios, assumptions and news. */
App.register({
  id: "forecast",
  async mount(view, params) {
    const { h, fmt, api } = App;
    const latest = await api("forecast.latest");
    if (!latest.run) {
      view.append(h("div", { class: "panel" }, App.empty("No forecast yet",
        "Press Update all data, or run python -m ukpp forecast and then python -m ukpp sync.")));
      return;
    }
    if (!latest.range || !latest.range.last) {
      view.append(h("div", { class: "panel" }, App.empty("The latest forecast has no data in the database",
        "Run python -m ukpp sync (or press Update all data).")));
      return;
    }
    const run = latest.run;
    await App.money.load();
    const M = App.money;
    const SCEN = { central: "Central (with PESTEL)", low_gas: "Low gas (0.7x long-run level)", high_gas: "High gas (1.5x long-run level)",
      slow_build: "Slow build-out (half the pipeline)", fast_build: "Fast build-out", model_only: "Model only (before PESTEL)" };
    if (!run.pestel || !run.pestel.included) { SCEN.central = "Central"; delete SCEN.model_only; }
    const SCOL = { central: "#2f5bea", low_gas: "#3a8d3f", high_gas: "#c4561d", slow_build: "#b4436c", fast_build: "#0f8b8d", model_only: "#7d9bff" };
    // convert prices to the chosen money as they arrive, so every chart, table and sentence below follows the switch
    const convert = (s, m) => {
      s.history = s.history.map(([d, v]) => [d, M.fromNominal(v, d)]);
      s.forecast = s.forecast.map(([d, a, b, c, w]) => [d, M.fromReal(a, d), M.fromReal(b, d), M.fromReal(c, d), w]);
      s.scenario_months = (s.scenario_months || []).map((r) => ({ ...r, p50: M.fromReal(+r.p50, r.m) }));
      m.rows = m.rows.map((r) => ({ ...r, p10: M.fromReal(+r.p10, r.month), p50: M.fromReal(+r.p50, r.month), p90: M.fromReal(+r.p90, r.month),
        gas_p50: r.gas_p50 === null ? null : M.fromReal(+r.gas_p50, r.month), pestel_adj: r.pestel_adj === null || r.pestel_adj === undefined ? null : M.fromReal(+r.pestel_adj, r.month) }));
      m.annual = m.annual.map((r) => ({ ...r, p50: M.annualFromReal(+r.p50, r.y) }));
    };
    const maxDate = latest.range.last;
    const addYears = (n) => { const d = new Date(run.as_of + "T00:00:00Z"); d.setUTCFullYear(d.getUTCFullYear() + n); return d.toISOString().slice(0, 10); };
    const st = { to: params.to || (addYears(2) < maxDate ? addYears(2) : maxDate), scenario: params.scenario || "central",
                 compare: params.compare === "1", others: params.others === "1", past: params.past || "" };
    // past predictions (pipeline forecast/hindcast.py): key -> [model, h, menu label, legend label]
    const PAST = { s1: ["short", 1, "1 day ahead", "1 day"], s7: ["short", 7, "7 days ahead", "7 days"], s30: ["short", 30, "30 days ahead", "30 days"],
                   l12: ["long", 12, "1 year ahead (monthly)", "1 year"], l24: ["long", 24, "2 years ahead (monthly)", "2 years"] };
    if (st.past && !PAST[st.past]) st.past = "";
    let hind = null;                                      // loaded the first time past predictions are switched on
    let overlay = null;                                   // other organisations' annual forecasts (Synthesis page data)
    // hover: for each dataset, the point nearest the cursor's date (index matching breaks when series start on different days)
    if (window.Chart && !Chart.Interaction.modes.ukppDate) {
      Chart.Interaction.modes.ukppDate = (chart, e) => {
        const pos = Chart.helpers.getRelativePosition(e, chart), xs = chart.scales.x, items = [];
        const tol = Math.max(6, Math.abs(xs.getPixelForValue(20 * 864e5) - xs.getPixelForValue(0)));
        chart.data.datasets.forEach((ds, di) => {
          if (!chart.isDatasetVisible(di)) return;
          const pts = chart.getDatasetMeta(di).data;
          let lo = 0, hi = pts.length - 1;
          while (lo < hi) { const mid = (lo + hi) >> 1; if (pts[mid].x < pos.x) lo = mid + 1; else hi = mid; }
          const best = [lo - 1, lo].filter((i) => i >= 0 && i < pts.length && !pts[i].skip)
            .sort((i, j) => Math.abs(pts[i].x - pos.x) - Math.abs(pts[j].x - pos.x))[0];
          if (best !== undefined && Math.abs(pts[best].x - pos.x) <= tol) items.push({ element: pts[best], datasetIndex: di, index: best });
        });
        return items;
      };
    }

    const dateIn = h("input", { type: "date", value: st.to, min: latest.range.first, max: maxDate, "aria-label": "Forecast end date",
      onchange: (e) => { if (e.target.value) { st.to = e.target.value > maxDate ? maxDate : e.target.value; load(); } } });
    // the forecast looks 10 years ahead of its last price, so "10 yr" is the whole horizon
    const quick = App.seg([["1", "1 yr"], ["2", "2 yr"], ["5", "5 yr"], ["10", "10 yr"]], "",
      (v) => { st.to = addYears(+v) < maxDate ? addYears(+v) : maxDate; dateIn.value = st.to; load(); });
    const cmp = h("input", { type: "checkbox", checked: st.compare, onchange: (e) => { st.compare = e.target.checked; load(); } });
    const oth = h("input", { type: "checkbox", checked: st.others, onchange: (e) => { st.others = e.target.checked; load(); } });
    const chartEl = h("div", { class: "chart-box tall" });
    const pastNote = h("p", { class: "chart-note", hidden: true });   // what the past predictions are and how close they came
    // hover details go in this panel below the chart rather than a pop-up over it, so the lines stay visible
    const readEl = h("div", { class: "chart-readout", "aria-live": "polite" }, h("span", { class: "muted" }, "Hover over the chart for the values on each date."));
    const synNote = h("p", { class: "note warn", hidden: true });
    const periodNote = h("p", { class: "chart-note" });   // says how the points are averaged and dated; set in drawChart
    const headline = h("div", { class: "kpis" });
    const annualEl = h("div", {});
    const monthlyEl = h("div", {});
    const gasEl = h("div", { class: "chart-box" });
    const capEl = h("div", { class: "chart-box" });
    const skillEl = h("div", {});
    const storyEl = h("div", { class: "story" });
    const newsEl = h("div", {});

    view.append(App.remindersBox());
    view.append(
      h("div", { class: "panel" },
        h("div", { class: "toolbar" },
          h("label", { class: "field" }, "Forecast to", dateIn),
          h("div", { class: "field" }, "Quick", quick),
          h("label", { class: "field" }, "Scenario", App.select(Object.entries(SCEN), st.scenario, (v) => { st.scenario = v; load(); })),
          h("label", { class: "field check" }, cmp, " Compare scenarios"),
          h("label", { class: "field check", title: "Annual forecasts from consultants, DESNZ and market forwards (Synthesis page)" },
            oth, " Other forecasts"),
          h("label", { class: "field", title: "What the model would have forecast for each recent date, using only the data known at the time" },
            "Past predictions", App.select([["", "Off"], ...Object.entries(PAST).map(([k, v]) => [k, v[2]])], st.past, (v) => { st.past = v; load(); })),
          M.toggle(),
          h("span", { class: "spacer" }),
          h("div", { class: "field" }, "Data", h("div", { class: "btn-row" }, App.snapshotButton(),
            h("a", { class: "btn small", href: "#/report", title: "A printable report: market, models, statistics, drivers, projects, PESTEL and the 1-10 year forecast" }, "Produce report")))),
        h("details", { class: "note run-details" },
          h("summary", {}, `Run details: forecast made ${fmt.date(run.started_at)} from prices to ${fmt.date(run.as_of)}`),
          h("p", {}, run.summary || "No run summary."))),
      headline,
      h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, `GB baseload price (${M.perMWh()})`),
        h("span", { class: "muted" }, "Line: median. Band: 10–90% range. Ctrl+scroll to zoom.")), periodNote, chartEl, readEl, pastNote, synNote,
        h("p", { class: "note" }, `Up to ${run.blend_days ? run.blend_days[0] : 45} days ahead the forecast comes from the short-term model (recent prices, gas, wind, demand, interconnectors, European prices, news). It blends into the long-term model by day ${run.blend_days ? run.blend_days[1] : 90}, which works from gas prices and the build-out of wind, solar and nuclear in your project database. Beyond a few months it describes a range of outcomes, not a prediction of any one day.`)),
      h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, "What drives this forecast"),
        h("span", { class: "muted" }, "Written from the model's own figures for the period and scenario shown")), storyEl),
      h("div", { class: "grid cols-2" },
        h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, "Annual average by scenario"), h("span", { class: "spacer" }),
          h("button", { class: "btn small", onclick: () => downloadDaily() }, "Download daily CSV")), annualEl),
        h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, "How accurate has it been?")), skillEl)),
      h("div", { class: "grid cols-2" },
        h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, "Gas price assumption"), h("span", { class: "muted" }, "SAP, GBP/MWh thermal")), gasEl),
        h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, "GB low-carbon capacity"), h("span", { class: "muted" }, "From your project database")), capEl)),
      h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, "Monthly detail")), monthlyEl),
      h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, "Recent news affecting GB power"),
        h("span", { class: "muted" }, "Labelled by the UKPP model (AI-assisted); relevance 2–3 of 3")), newsEl),
      assumptions());

    let lastSeries = null, lastMonthly = null;

    // Why is month i above/below its neighbours (2 months either side)? Splits the long-term model's price
    // difference into gas, wind, solar, nuclear, demand and season, using the same equation and monthly
    // output profiles the forecast used. Returns short lines for the chart tooltip.
    function explainMonth(key) {
      const rows = (lastMonthly ? lastMonthly.rows : []).filter((r) => r.gas_p50 !== null && r.lowcarbon !== null)
        .map((r) => ({ m: r.month.slice(0, 7), mo: +r.month.slice(5, 7), p50: +r.p50, gas: +r.gas_p50, lc: +r.lowcarbon,
                       wind: 1000 * r.wind_gw, solar: 1000 * r.solar_gw, nuclear: 1000 * r.nuclear_gw,
                       pestel: r.pestel_adj === null || r.pestel_adj === undefined ? 0 : +r.pestel_adj,
                       surplus: r.surplus_share === null || r.surplus_share === undefined ? null : +r.surplus_share }));
      const i = rows.findIndex((r) => r.m === key);
      if (i < 0) return [];
      const nb = rows.slice(Math.max(0, i - 2), i).concat(rows.slice(i + 1, i + 3));
      if (nb.length < 2) return [];
      const r = rows[i], mean = (k) => nb.reduce((t, x) => t + x[k], 0) / nb.length;
      if (run.long_model === "hourly") return explainHourly(key, r, nb, mean, i);
      const f = run.fundamentals || {}, p = f.params || {};
      const sinM = (x) => Math.sin(2 * Math.PI * x.mo / 12), cosM = (x) => Math.cos(2 * Math.PI * x.mo / 12);
      const parts = [];
      const gasC = ((p.gas || 0) + (p.gas_x_lc || 0) * r.lc) * (r.gas - mean("gas"));
      const lcPer = (p.lowcarbon || 0) + (p.gas_x_lc || 0) * r.gas;          // GBP/MWh per unit of low-carbon share
      const dLc = r.lc - mean("lc");
      const seasC = (p.sin || 0) * (sinM(r) - nb.reduce((t, x) => t + sinM(x), 0) / nb.length)
                  + (p.cos || 0) * (cosM(r) - nb.reduce((t, x) => t + cosM(x), 0) / nb.length);
      const pr = run.lc_profiles, ceil = run.lowcarbon_ceiling || 1;
      const monthTxt = new Date(key + "-01T00:00:00Z").toLocaleString("en-GB", { month: "long", timeZone: "UTC" });
      if (pr && pr.demand && pr.wind) {
        // generation of each kind in units of the neighbours' demand, so the four effects add up to the share change
        const t0 = Date.parse((run.lc_profiles_start || rows[0].m + "-01") + "T00:00:00Z"), g = run.demand_growth || 0;
        const dem = (x) => pr.demand[x.mo - 1] * Math.pow(1 + g, (Date.parse(x.m + "-01T00:00:00Z") - t0) / 3.15576e10);
        const gen = (x, k) => (pr[k][x.mo - 1] || 0) * x[k];
        const dNb = nb.reduce((t, x) => t + dem(x), 0) / nb.length;
        const share = (x) => ["wind", "solar", "nuclear"].reduce((t, k) => t + gen(x, k), 0) / dem(x);
        const eff = {};
        for (const k of ["wind", "solar", "nuclear"]) eff[k] = (gen(r, k) - nb.reduce((t, x) => t + gen(x, k), 0) / nb.length) / dNb;
        const dU = share(r) - nb.reduce((t, x) => t + share(x), 0) / nb.length;
        eff.demand = dU - eff.wind - eff.solar - eff.nuclear;
        // the share is held at the ceiling: only the part that gets through moves the price
        const sum = eff.wind + eff.solar + eff.nuclear + eff.demand;
        const scale = Math.abs(sum) > 1e-6 ? dLc / sum : 0;
        const demPct = 100 * (dem(r) / dNb - 1);
        const prev = rows[i - 1];
        const nucStep = prev ? (r.nuclear - prev.nuclear) / 1000 : 0;
        const label = {
          wind: (v) => `${v > 0 ? "Less" : "More"} wind: ${monthTxt} wind output per MW (last 3 yrs) ${v > 0 ? "is low" : "is high"}`,
          solar: (v) => `${v > 0 ? "Less" : "More"} solar than the months around it`,
          nuclear: (v) => Math.abs(nucStep) >= 0.3
            ? (nucStep < 0 ? `Nuclear capacity falls ${fmt.num(prev.nuclear / 1000, 1)} → ${fmt.num(r.nuclear / 1000, 1)} GW (AGR closures)`
                           : `Nuclear capacity rises ${fmt.num(prev.nuclear / 1000, 1)} → ${fmt.num(r.nuclear / 1000, 1)} GW (new units, e.g. Hinkley Point C)`)
            : `${v > 0 ? "Lower" : "Higher"} nuclear output (outage/refuelling pattern)`,
          demand: (v) => `Demand ${demPct >= 0 ? "+" : "−"}${fmt.num(Math.abs(demPct), 0)}% vs months around it`,
        };
        for (const k of ["wind", "solar", "nuclear", "demand"]) {
          const c = lcPer * eff[k] * scale;
          parts.push([label[k](c), c]);
        }
        if (r.lc >= ceil - 1e-3 && nb.some((x) => x.lc >= ceil - 1e-3)) parts.push([`Low-carbon share held at the ${fmt.num(100 * ceil, 0)}% ceiling`, 0]);
      } else {
        parts.push([`Low-carbon share ${fmt.num(100 * r.lc, 0)}% vs ${fmt.num(100 * mean("lc"), 0)}% around it`, lcPer * dLc]);
      }
      parts.push(["Gas price path", gasC], ["Seasonal pattern", seasC], ["PESTEL factors (PESTEL page)", r.pestel - mean("pestel")]);
      const dev = r.p50 - mean("p50");
      const head = Math.abs(dev) < 3 ? `${monthTxt}: in line with the months around it`
        : `${monthTxt}: £${fmt.num(Math.abs(dev), 0)} ${dev > 0 ? "above" : "below"} the months around it`;
      const shown = parts.filter(([t, c]) => Math.abs(c) >= 1 || (c === 0 && t.startsWith("Low-carbon share held")))
        .sort((a, b) => Math.abs(b[1]) - Math.abs(a[1])).slice(0, 4);
      const out = ["", head, ...shown.map(([t, c]) => c === 0 ? `• ${t}` : `• ${t}: ${c > 0 ? "+" : "−"}£${fmt.num(Math.abs(c), 0)}`)];
      if (Math.abs(r.pestel) >= 0.5) out.push(`PESTEL adds ${r.pestel > 0 ? "+" : "−"}£${fmt.num(Math.abs(r.pestel), 1)} to this month's level`);
      return out;
    }

    // the hourly model sets each month from residual demand half-hour by half-hour: describe the drivers it moved
    function explainHourly(key, r, nb, mean) {
      const monthTxt = new Date(key + "-01T00:00:00Z").toLocaleString("en-GB", { month: "long", timeZone: "UTC" });
      const dev = r.p50 - mean("p50");
      const out = ["", Math.abs(dev) < 3 ? `${monthTxt}: in line with the months around it`
        : `${monthTxt}: £${fmt.num(Math.abs(dev), 0)} ${dev > 0 ? "above" : "below"} the months around it`];
      const dg = r.gas - mean("gas");
      if (Math.abs(dg) >= 1) out.push(`• Gas ${fmt.num(r.gas, 0)} vs ${fmt.num(mean("gas"), 0)} GBP/MWh(th) around it`);
      if (r.surplus !== null && nb.every((x) => x.surplus !== null)) {
        const ds = 100 * (r.surplus - mean("surplus"));
        if (Math.abs(ds) >= 1) out.push(`• ${ds > 0 ? "More" : "Fewer"} half-hours with surplus wind, solar and nuclear: ${fmt.num(100 * r.surplus, 0)}% vs ${fmt.num(100 * mean("surplus"), 0)}%`);
      }
      const prev = rows_prev(r);
      if (prev && Math.abs(r.nuclear - prev.nuclear) >= 300) out.push(`• Nuclear capacity ${fmt.num(prev.nuclear / 1000, 1)} → ${fmt.num(r.nuclear / 1000, 1)} GW`);
      if (out.length === 2) out.push("• Seasonal demand and wind / solar output (weather of 1995 onwards on recent half-hourly patterns)");
      if (Math.abs(r.pestel) >= 0.5) out.push(`PESTEL adds ${r.pestel > 0 ? "+" : "−"}£${fmt.num(Math.abs(r.pestel), 1)} to this month's level`);
      return out;
    }
    function rows_prev(r) {
      const all = (lastMonthly ? lastMonthly.rows : []);
      const k = all.findIndex((x) => x.month.slice(0, 7) === r.m);
      return k > 0 ? { nuclear: 1000 * all[k - 1].nuclear_gw } : null;
    }

    function assumptions() {
      const f = run.fundamentals || {};
      const p = f.params || {};
      const cap = run.capacity || {};
      const rows = [];
      const term = (v, d, txt) => `${v < 0 ? "−" : "+"} ${fmt.num(Math.abs(v), d)}${txt}`;
      const hr = run.hourly || {};
      const fuelWord = f.carbon ? "fuel (gas + carbon)" : "gas";
      if (run.long_model === "hourly") rows.push(["Long-term model", `Hourly residual-demand model: each half-hour's price = a(R) + b(R) x ${fuelWord}, R = demand − wind − solar − nuclear; fitted on ${fmt.num(hr.n_halfhours || 0, 0)} half-hours (${(hr.sample || []).join(" to ")}), R² ${fmt.num(hr.r2_halfhour, 2)} half-hourly, ${fmt.num(hr.r2_month, 2)} monthly. ${hr.weather_years && hr.weather_years.n_years ? `Future half-hours use the weather of ${hr.weather_years.n_years} years (${(hr.weather_years.weather_years || []).join(" to ")}, ERA5 reanalysis) on recent half-hourly demand and output patterns, one weather year per simulated year,` : "Future half-hours re-use the last three years' demand and weather patterns"} at future capacities, with new batteries shifting demand within each day.`]);
      else if (f.r2 !== undefined) rows.push(["Long-term model", `Monthly price = ${fmt.num(p.const, 1)} ${term(p.gas, 2, " x " + fuelWord)} ${term(p.lowcarbon, 1, " x low-carbon share")} ${term(p.gas_x_lc, 2, " x " + fuelWord + " x share")} + season; R² ${fmt.num(f.r2, 2)} on ${f.n} months (${(f.sample || []).join(" to ")})` + (hr.note ? `. Hourly model: ${hr.note}` : hr.used === false && hr.backtest ? ". The hourly model tested less accurately at 12-24 months, so it is not used" : "")]);
      const ga = run.gas_anchor || {};
      if (f.gas_long_run !== undefined) rows.push(["Gas price path", (ga.months ? `Follows ${ga.source} for ${ga.months} months (${fmt.num(ga.first, 0)} → ${fmt.num(ga.last, 0)} GBP/MWh(th)), then ` : `Starts at ${fmt.num(f.last_gas, 0)} GBP/MWh(th) and `)
        + `moves towards ${fmt.num(f.gas_long_run, 0)} (the average of the last ${f.gas_level_years || 10} years, real) with ${fmt.num(100 * (1 - (f.phi_g || 0)), 1)}% of the gap closed each month (speed from ${(f.gas_history || []).join(" to ")}); monthly shocks of ±${fmt.num(100 * (f.sd_g || 0), 0)}%` + (ga.note ? `. Forwards: ${ga.note}` : "")]);
      const cb = run.carbon || {};
      rows.push(["Carbon", cb.included ? `UK ETS allowance + Carbon Price Support: about GBP ${fmt.num(cb.gbp_per_t || cb.gbp_per_t_now, 0)}/tCO2 now, ${typeof cb.path === "string" ? cb.path : "path " + JSON.stringify(cb.path)}` : (cb.note || "Not included")]);
      if (run.long_model !== "hourly" && run.lowcarbon_ceiling) rows.push(["Low-carbon share", `Capped at ${fmt.num(100 * run.lowcarbon_ceiling, 0)}% of generation (the most seen plus 15 points) so the model does not extrapolate far beyond its data`]);
      const dm = run.demand || {};
      rows.push(["Electricity demand", dm.index_end ? `${dm.source}: ${fmt.num(100 * (dm.index_end - 1), 0)}% higher at the horizon than today` : `Grows ${fmt.num(100 * (run.demand_growth || 0.01), 1)}% a year${dm.source ? " (" + dm.source + ")" : ""}`]);
      const wx = run.weather_forecast || {};
      rows.push(["Weather forecasts", wx.used ? "The short-term model uses Open-Meteo's forecast of wind, temperature and sun for the target day (up to 7 days ahead), trained on archived forecasts as they were issued" : `Not used yet (${wx.note || "no archived forecasts"})`]);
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
        h("p", {}, "Not included: policy changes not yet in the project database, and market-design changes (PESTEL scores these). Scenarios move one assumption at a time."));
    }

    function card(label, value, sub) {
      return h("div", { class: "panel kpi static" }, h("div", { class: "name" }, label), h("div", { class: "value" }, value, h("small", {}, M.perMWh())),
        h("div", { class: "muted tiny" }, sub || ""));
    }

    async function load() {
      App.setParams({ to: st.to, scenario: st.scenario, compare: st.compare ? "1" : "", others: st.others ? "1" : "", past: st.past });
      if (st.past && hind === null) hind = await api("forecast.hindcast").catch(() => ({ rows: [] }));
      if (st.others && overlay === null) {
        overlay = await api("outlook.overlay").catch(() => ({ meta: null, models: [], rows: [] }));
        const ref = overlay.meta && overlay.meta.ref_year;
        overlay.rows = overlay.rows.map((r) => ({ ...r, v: M.annualFromReal(+r.v, r.y, ref) }));
        overlay.synthesis = (overlay.synthesis || []).map((r) => ({ ...r, v: M.annualFromReal(+r.v, r.y, ref) }));
      }
      App.loading(chartEl);
      try {
        // with past predictions on, five years of actual prices so they have something to sit on
        const [s, m] = await Promise.all([api("forecast.series", { scenario: st.scenario, to: st.to, ...(st.past ? { history_days: 1830 } : {}) }),
                                          api("forecast.monthly", { scenario: st.scenario, to: st.to })]);
        convert(s, m);
        lastSeries = s;
        lastMonthly = m;
        drawChart(s);
        drawHeadline(s);
        drawAnnual(m);
        drawMonthly(m);
        drawDrivers(m);
        drawStory(s, m);
      } catch (e) { App.errorBox(chartEl, e); }
    }

    // ~150-word narrative built from the forecast itself: price path, gas, low-carbon build-out, nuclear, season, risk.
    function drawStory(s, m) {
      storyEl.innerHTML = "";
      const rows = m.rows.map((r) => ({ ...r, p10: +r.p10, p50: +r.p50, p90: +r.p90, gas: r.gas_p50 === null ? null : +r.gas_p50,
        lc: r.lowcarbon === null ? null : +r.lowcarbon, wind: +r.wind_gw, solar: +r.solar_gw, nuc: +r.nuclear_gw,
        served: r.lowcarbon_served === null || r.lowcarbon_served === undefined ? null : +r.lowcarbon_served,
        surplus: r.surplus_share === null || r.surplus_share === undefined ? null : +r.surplus_share }));
      const drv = rows.filter((r) => r.gas !== null && r.lc !== null);
      const gbp = (v) => "£" + fmt.num(v, 0);
      const mon = (d) => new Date(d.slice(0, 10) + "T00:00:00Z").toLocaleString("en-GB", { month: "short", year: "numeric", timeZone: "UTC" });
      const avg = (a, k) => a.reduce((t, r) => t + r[k], 0) / a.length;
      const say = (...parts) => storyEl.append(h("p", {}, parts.filter(Boolean).join(" ")));
      if (rows.length < 3 || drv.length < 2) {
        say(`Over this short period the forecast comes mainly from the short-term model, which follows recent prices, gas, wind, demand,`,
            `interconnector flows and European prices. Choose a later end date to see the longer-term drivers.`);
        return;
      }
      // compare the first and last 12 months when the period allows (removes the season); otherwise first vs last month
      const yr = drv.length >= 24;
      const pack = (w) => ({ month: w[0].month, p50: avg(w, "p50"), gas: avg(w, "gas"), lc: avg(w, "lc"), wind: avg(w, "wind"), solar: avg(w, "solar"),
        served: w.every((r) => r.served !== null) ? avg(w, "served") : null, surplus: w.every((r) => r.surplus !== null) ? avg(w, "surplus") : null });
      const a = yr ? pack(drv.slice(0, 12)) : pack([drv[0]]), b = yr ? pack(drv.slice(-12)) : pack([drv[drv.length - 1]]);
      const endM = mon(drv[drv.length - 1].month);
      const startLabel = yr ? "over the next 12 months" : `in ${mon(drv[0].month)}`, endLabel = yr ? `over the final 12 months (to ${endM})` : `in ${endM}`;
      const chg = b.p50 / a.p50 - 1;
      const dir = Math.abs(chg) < 0.05 ? "broadly flat" : chg < 0 ? `down ${fmt.num(-100 * chg, 0)}%` : `up ${fmt.num(100 * chg, 0)}%`;
      const scen = SCEN[st.scenario].split(" (")[0].toLowerCase();

      // split the modelled change between gas and low-carbon share (interaction term shared at the midpoints)
      const p = (run.fundamentals || {}).params || {};
      const gm = (a.gas + b.gas) / 2, lm = (a.lc + b.lc) / 2;
      const sens = (p.gas || 0) + (p.gas_x_lc || 0) * lm;                 // GBP/MWh power per GBP/MWh gas
      const dGas = sens * (b.gas - a.gas), dLc = ((p.lowcarbon || 0) + (p.gas_x_lc || 0) * gm) * (b.lc - a.lc);
      const tot = Math.abs(dGas) + Math.abs(dLc);
      const share = (x) => tot > 0 ? fmt.num(100 * Math.abs(x) / tot, 0) + "%" : "–";
      const lr = (run.fundamentals || {}).gas_long_run;

      const gasTxt = `Gas is ${Math.abs(dGas) >= Math.abs(dLc) ? "the main" : "the other"} driver (~${share(dGas)} of the change): gas plants`
        + ` set the price in most hours, and gas ${b.gas < a.gas ? "eases" : "rises"} from about ${gbp(a.gas)} to ${gbp(b.gas)}/MWh`
        + (lr && st.scenario !== "low_gas" && st.scenario !== "high_gas" ? ` as it reverts towards its 2018–26 average of ${gbp(lr)}.` : ` under this scenario.`)
        + ` Each £1 on gas moves power by about ${"£" + fmt.num(sens, 1)}.`;
      const lcTxt = `Wind grows from ${fmt.num(a.wind, 0)} to ${fmt.num(b.wind, 0)} GW and solar from ${fmt.num(a.solar, 0)} to ${fmt.num(b.solar, 0)} GW,`
        + (a.served !== null && b.served !== null
          ? ` so the share of demand met by wind, solar and nuclear goes from ${fmt.num(100 * a.served, 0)}% to ${fmt.num(100 * b.served, 0)}%`
            + (b.surplus !== null ? `, with more low-carbon output than demand in ${fmt.num(100 * b.surplus, 0)}% of half-hours by the end` : "")
          : ` lifting the low-carbon share of generation from ${fmt.num(100 * a.lc, 0)}% to ${fmt.num(100 * b.lc, 0)}%`)
        + ` (~${share(dLc)} of the change), so fewer hours are set by gas.`;

      const nucMin = rows.reduce((x, r) => (r.nuc < x.nuc ? r : x), rows[0]), nucEnd = rows[rows.length - 1].nuc, nuc0 = rows[0].nuc;
      let nucTxt = "";
      if (nucMin.nuc < nuc0 - 0.5) nucTxt = `Nuclear capacity falls to ${fmt.num(nucMin.nuc, 1)} GW by ${mon(nucMin.month)} as AGR stations close`
        + (nucEnd > nucMin.nuc + 1 ? `, then recovers to ${fmt.num(nucEnd, 1)} GW with Hinkley Point C.` : ", holding prices up slightly.");
      else if (nucEnd > nuc0 + 1) nucTxt = `New nuclear (Hinkley Point C) adds ${fmt.num(nucEnd - nuc0, 1)} GW.`;

      let seasTxt = "";
      if (rows.length >= 12) {
        const mm = (ms) => rows.filter((r) => ms.includes(+r.month.slice(5, 7)));
        const w = mm([12, 1, 2]), su = mm([6, 7, 8]);
        const gap = w.length && su.length ? avg(w, "p50") - avg(su, "p50") : null;
        if (gap !== null) seasTxt = Math.abs(gap) < 2 ? "Winter and summer prices are about the same."
          : gap > 0 ? `Winters run about ${gbp(gap)} above summers, with higher demand and less solar.`
                    : `Summers run about ${gbp(-gap)} above winters in this forecast.`;
      }
      const last = rows[rows.length - 1];
      const ys = m.annual.map((r) => +r.y), yEnd = Math.max(...ys);
      const ann = (sc) => { const r = m.annual.find((x) => x.scenario === sc && +x.y === yEnd); return r ? +r.p50 : null; };
      const lo = ann("low_gas"), hi = ann("high_gas");
      const riskTxt = `By ${mon(last.month)} the 10–90% range is ${gbp(last.p10)}–${gbp(last.p90)}, mostly from gas price uncertainty`
        + (lo !== null && hi !== null ? `; the low- and high-gas scenarios give ${yEnd} averages of ${gbp(lo)} and ${gbp(hi)}.` : ".");

      const drivers = Math.abs(dGas) >= Math.abs(dLc) ? [gasTxt, lcTxt] : [lcTxt, gasTxt];
      say(`In the ${scen} case the baseload price averages about ${gbp(a.p50)}/MWh ${startLabel} and ${gbp(b.p50)} ${endLabel}, ${dir}.`, ...drivers);
      say(nucTxt, seasTxt, riskTxt);
    }

    // From day 45 the long-term model comes in (fully from day 90), and its daily values carry a weekday factor
    // (weekends are cheaper); the chart and the headline figures use a centred 7-day average from there so the
    // weekly cycle doesn't show as a zigzag across the hand-over. The daily figures are unchanged in the CSV
    // download and tables.
    const SMOOTH_AFTER = 45;
    const smooth = (rows, asOf) => {
      const t0 = Date.parse(asOf + "T00:00:00Z"), n = rows.length;
      return rows.map((r, i) => {
        if ((Date.parse(r[0] + "T00:00:00Z") - t0) / 864e5 <= SMOOTH_AFTER || n < 7) return r;
        let lo = Math.max(0, i - 3); const hi = Math.min(n, lo + 7); lo = hi - 7;   // always a full week, also at the end
        const w = rows.slice(lo, hi);
        return [r[0], ...r.slice(1).map((_, j) => w.reduce((a, x) => a + x[j + 1], 0) / 7)];
      });
    };

    function drawHeadline(s) {
      headline.innerHTML = "";
      const f = smooth(s.forecast, s.as_of);
      const wk = (r) => (Date.parse(r[0] + "T00:00:00Z") - Date.parse(s.as_of + "T00:00:00Z")) / 864e5 > SMOOTH_AFTER ? " (7-day average)" : "";
      const pick = (days) => { const target = new Date(Date.parse(s.as_of + "T00:00:00Z") + days * 864e5).toISOString().slice(0, 10);
        return f.find((r) => r[0] >= target); };
      const last = s.history.length ? s.history[s.history.length - 1] : null;
      headline.append(card("Last price", last ? fmt.num(last[1], 0) : "–", last ? fmt.date(last[0]) : ""));
      for (const [label, days] of [["In 1 month", 30], ["In 1 year", 365]]) {
        const r = pick(days);
        headline.append(card(label, r ? fmt.num(r[2], 0) : "–", r ? `10–90%: ${fmt.num(r[1], 0)}–${fmt.num(r[3], 0)}${wk(r)}` : "beyond the chosen date"));
      }
      const end = f[f.length - 1];
      headline.append(card(`On ${fmt.date(s.to)}`, end ? fmt.num(end[2], 0) : "–", end ? `10–90%: ${fmt.num(end[1], 0)}–${fmt.num(end[3], 0)}${wk(end)}` : ""));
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
      const hist = agg(s.history), fc = agg(smooth(s.forecast, s.as_of));
      // say plainly how each point is averaged and which dates it covers
      periodNote.innerHTML = "";
      periodNote.append(...(long
        ? [h("strong", {}, "Weekly averages, Monday to Sunday."), " Each point is plotted on the Monday that starts its week, so the last actual point covers the latest full or part week. Hover to see the exact week."]
        : [h("strong", {}, "Daily prices."), ` Actual prices and the first ${SMOOTH_AFTER} days of the forecast are single days. After that each point is a 7-day average centred on its date, so weekday and weekend prices don't zigzag.`]),
        st.compare ? " Other scenarios are monthly medians, plotted mid-month." : "",
        st.others ? " Other forecasters and the Synthesis are annual averages, drawn as flat steps across each year." : "");
      const asOfT = Date.parse(s.as_of + "T00:00:00Z");
      const dmy = (t) => { const d = new Date(t); return `${String(d.getUTCDate()).padStart(2, "0")}-${String(d.getUTCMonth() + 1).padStart(2, "0")}-${d.getUTCFullYear()}`; };
      const hoverTitle = (items) => {
        if (!items.length) return "";
        const d = String(items[0].raw.x).slice(0, 10), t = Date.parse(d + "T00:00:00Z");
        if (long) return `Week of ${dmy(t)} to ${dmy(t + 6 * 864e5)} (average)`;
        if ((t - asOfT) / 864e5 > SMOOTH_AFTER) {   // the same window smooth() uses: centred, kept a full week at the end
          const lastT = s.forecast.length ? Date.parse(s.forecast[s.forecast.length - 1][0] + "T00:00:00Z") : t;
          const e = Math.min(t + 3 * 864e5, lastT);
          return `${dmy(t)} (7-day average, ${dmy(e - 6 * 864e5)} to ${dmy(e)})`;
        }
        return dmy(t);
      };
      const col = SCOL[st.scenario];
      const ds = [
        { label: "Actual", data: hist.map((r) => ({ x: r[0], y: r[1] })), borderColor: App.cssVar("--ink") || "#333", borderWidth: 1.2, pointRadius: 0 },
        { label: "90%", data: fc.map((r) => ({ x: r[0], y: r[3] })), borderColor: "transparent", backgroundColor: col + "26", fill: "+1", pointRadius: 0 },
        { label: "10%", data: fc.map((r) => ({ x: r[0], y: r[1] })), borderColor: "transparent", pointRadius: 0, fill: false },
        { label: SCEN[st.scenario] + (long ? " median (weekly average)" : " median (7-day average after 45 days)"), data: fc.map((r) => ({ x: r[0], y: r[2] })), borderColor: col, borderWidth: 2, pointRadius: 0 },
      ];
      if (st.compare) {
        const by = {};
        for (const r of s.scenario_months) (by[r.scenario] = by[r.scenario] || []).push({ x: r.m.slice(0, 7) + "-15", y: +r.p50 });
        for (const [sc, pts] of Object.entries(by)) if (sc !== st.scenario)
          ds.push({ label: SCEN[sc].split(" (")[0] + " (monthly median)", data: pts, borderColor: SCOL[sc], borderDash: [5, 4], borderWidth: 1.5, pointRadius: 0 });
      }
      // the Synthesis is drawn only when it holds at least one forecast besides UKPP's own
      const noOutside = st.others && overlay && overlay.outside === 0;
      synNote.hidden = !noOutside;
      synNote.textContent = noOutside ? `Synthesis not shown: no outside forecast is within ${(overlay.meta || {}).max_age_months || 12} months old, `
        + "so it would just repeat UKPP's own forecast. Older editions are drawn for reference. Save newer Aurora, Cornwall Insight or "
        + "Bloomberg files in your Third Party folder and click Update all data." : "";
      if (st.others && overlay && overlay.rows.length) {
        // annual values drawn as monthly steps inside the chart's range
        const end = s.to, start = s.history.length ? s.history[0][0] : s.as_of;
        const OC = ["#a86b00", "#0f8b8d", "#b4436c", "#5d8c3a", "#6b4fbb", "#7d9bff"];
        const steps = (rows) => rows.flatMap((r) => Array.from({ length: 12 }, (_, i) => ({ x: `${r.y}-${String(i + 1).padStart(2, "0")}-01`, y: +r.v })))
          .filter((p) => p.x >= start.slice(0, 7) + "-01" && p.x <= end);
        const names = Object.fromEntries(overlay.models.map((m) => [m.model_code || m.code, m]));
        let k = 0;
        const by = {};
        for (const r of overlay.rows) (by[r.model_code] = by[r.model_code] || []).push(r);
        for (const [code, rows] of Object.entries(by)) {
          const m = names[code] || { name: code };
          const pts = steps(rows);
          if (pts.length) ds.push({ label: `${m.name} (annual)`, data: pts, stepped: "after",
            borderColor: OC[k++ % OC.length], borderDash: code === "UKPP_MODEL" ? [2, 3] : [6, 4], borderWidth: 1.5, pointRadius: 0 });
        }
        const sp = steps(overlay.synthesis || []);
        if (sp.length) ds.push({ label: "Synthesis of all models (annual)", data: sp, stepped: "after", borderColor: App.cssVar("--ink") || "#222",
          borderWidth: 2.5, pointRadius: 0 });
      }
      drawPast(ds, s, hist, agg, long);
      App.chart(chartEl, { type: "line", data: { datasets: ds }, ariaLabel: "Price forecast with uncertainty band",
        options: { interaction: { mode: "ukppDate", intersect: false }, parsing: true,
          scales: { x: App.timeScale(), y: { title: { display: true, text: M.perMWh() } } },
          plugins: { zoom: App.zoomOpts, legend: { labels: { filter: (i) => !/(^|\s)(90|10)%$/.test(String(i.text)) } },
                     tooltip: { enabled: false, external: (ctx) => readout(ctx.tooltip),
                       callbacks: { title: hoverTitle, label: (c) => `${c.dataset.label}: ${fmt.num(c.raw.y, 1)}`,
                       afterBody: (items) => {
                         const d = items.length ? String(items[0].raw.x).slice(0, 10) : "";
                         if (!d || d <= s.as_of) return [];
                         const days = (Date.parse(d + "T00:00:00Z") - Date.parse(s.as_of + "T00:00:00Z")) / 864e5;
                         const b = run.blend_days || [45, 90];
                         if (days <= b[0]) return ["", "Short-term model: recent prices, gas, wind,", "demand, interconnectors and European prices"];
                         const lines = explainMonth(d.slice(0, 7));
                         if (days < b[1]) lines.push(`(blending from the short-term model until day ${b[1]})`);
                         return lines;
                       } } } } } });
    }

    // Past predictions: what the model would have forecast for each recent date with only the data known then,
    // beside the price that followed, and how close it came over the dates on the chart
    function drawPast(ds, s, hist, agg, long) {
      pastNote.hidden = true;
      pastNote.innerHTML = "";
      if (!st.past) return;
      const [model, hz, , short] = PAST[st.past];
      const ref = hind && hind.as_of ? +String(hind.as_of).slice(0, 4) : undefined;
      const conv = (v, d, money) => v === null ? null : (money === "real" ? M.fromReal(v, d, ref) : M.fromNominal(v, d));
      const first = hist.length ? hist[0][0] : s.as_of;
      // rows: [model, h, date, p10, p50, p90, actual, naive, money]
      const rows = ((hind && hind.rows) || []).filter((r) => r[0] === model && +r[1] === hz && r[2] >= first.slice(0, 7))
        .map((r) => { const d = String(r[2]).slice(0, 10), c = (v) => conv(v, d, r[8]);
          return { d, p10: c(r[3]), p50: c(r[4]), p90: c(r[5]), actual: c(r[6]), naive: c(r[7]) }; });
      pastNote.hidden = false;
      if (!rows.length) {
        pastNote.append(h("strong", {}, "No past predictions yet."), " They are saved by each forecast run from now on: press Update all data, or run python -m ukpp forecast and then python -m ukpp sync.");
        return;
      }
      const PC = "#a86b00";
      const label = `Model's prediction ${short} ahead`;
      if (model === "short") {
        // the same daily or weekly averaging as the actual prices, so the two lines are comparable
        const pts = agg(rows.map((r) => [r.d, r.p10 === null ? r.p50 : r.p10, r.p50, r.p90 === null ? r.p50 : r.p90]));
        ds.push({ label: "Prediction 90%", data: pts.map((r) => ({ x: r[0], y: r[3] })), borderColor: "transparent", backgroundColor: PC + "22", fill: "+1", pointRadius: 0 },
                { label: "Prediction 10%", data: pts.map((r) => ({ x: r[0], y: r[1] })), borderColor: "transparent", pointRadius: 0, fill: false },
                { label: label + (long ? " (weekly average)" : ""), data: pts.map((r) => ({ x: r[0], y: r[2] })), borderColor: PC, borderWidth: 1.4, borderDash: [4, 3], pointRadius: 0 });
      } else {
        // monthly averages, plotted mid-month, with the actual monthly average beside each
        const x = (r) => r.d.slice(0, 7) + "-15";
        ds.push({ label: "Prediction 90%", data: rows.map((r) => ({ x: x(r), y: r.p90 })), borderColor: "transparent", backgroundColor: PC + "22", fill: "+1", pointRadius: 0 },
                { label: "Prediction 10%", data: rows.map((r) => ({ x: x(r), y: r.p10 })), borderColor: "transparent", pointRadius: 0, fill: false },
                { label: label + " (monthly average)", data: rows.map((r) => ({ x: x(r), y: r.p50 })), borderColor: PC, borderWidth: 1.6, borderDash: [4, 3], pointRadius: 3, pointBackgroundColor: PC },
                { label: "Actual monthly average", data: rows.map((r) => ({ x: x(r), y: r.actual })), borderColor: App.cssVar("--ink") || "#333", backgroundColor: App.cssVar("--ink") || "#333", showLine: false, pointRadius: 3 });
      }
      const n = rows.length;
      const miss = rows.reduce((a, r) => a + Math.abs(r.p50 - r.actual), 0) / n;
      const naive = rows.filter((r) => r.naive !== null);
      const missN = naive.length ? naive.reduce((a, r) => a + Math.abs(r.naive - r.actual), 0) / naive.length : null;
      const banded = rows.filter((r) => r.p10 !== null && r.p90 !== null);
      const inside = banded.length ? banded.filter((r) => r.actual >= r.p10 && r.actual <= r.p90).length / banded.length : null;
      const bias = rows.reduce((a, r) => a + (r.p50 - r.actual), 0) / n;
      const gbp = (v) => "£" + fmt.num(v, 1);
      const when = (d) => model === "short" ? fmt.date(d)
        : new Date(d.slice(0, 7) + "-01T00:00:00Z").toLocaleDateString("en-GB", { month: "long", year: "numeric", timeZone: "UTC" });
      const how = model === "short"
        ? `Each point is the price the short-term model would have forecast ${short} before that day. It was refitted every 3 months using only earlier data, so it never saw the prices it was predicting.`
        : `Each point is the monthly average the long-term model would have forecast ${short} before that month, from test dates every 3 months. It was refitted each time using only earlier months, with the build-out of wind, solar and nuclear as it stood then.`;
      pastNote.append(h("strong", {}, `Past predictions, ${PAST[st.past][2]}.`), " " + how + " ",
        `From ${when(rows[0].d)} to ${when(rows[n - 1].d)} it was out by ${gbp(miss)}/MWh on average`
        + (missN !== null ? `, against ${gbp(missN)} for simply assuming the price known at the time would stay the same` : "")
        + `. On average it was ${bias >= 0 ? "too high" : "too low"} by ${gbp(Math.abs(bias))}`
        + (inside !== null ? `, and the actual price was inside its 10–90% band ${fmt.num(100 * inside, 0)}% of the time (80% would be ideal).` : "."));
    }

    // writes the chart's hover details into readEl (Chart.js external tooltip); keeps the last date shown
    function readout(tt) {
      if (!tt || !tt.dataPoints || !tt.dataPoints.length || tt.opacity === 0) return;
      const rows = tt.dataPoints.map((p, i) => {
        const c = (tt.labelColors || [])[i] || {};
        const sw = h("span", { class: "sw", style: { background: c.backgroundColor || "transparent", borderColor: c.borderColor || "currentColor" } });
        return h("span", { class: "item" }, sw, `${p.dataset.label}: `, h("b", {}, fmt.num(p.raw.y, 1)));
      });
      const extra = (tt.afterBody || []).filter((x) => String(x).trim());
      readEl.innerHTML = "";
      readEl.appendChild(h("div", { class: "title" }, (tt.title || [])[0] || ""));
      readEl.appendChild(h("div", { class: "items" }, ...rows));
      if (extra.length) readEl.appendChild(h("div", { class: "why" }, extra.join(" ")));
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
      annualEl.appendChild(h("p", { class: "note" }, `Median of each year's daily forecasts, ${M.perMWh()}. Partial years cover only the forecast days.`));
    }

    function drawMonthly(m) {
      monthlyEl.innerHTML = "";
      const tb = h("tbody");
      for (const r of m.rows) tb.appendChild(h("tr", {},
        h("td", { class: "nowrap" }, r.month.slice(0, 7)), h("td", { class: "num" }, fmt.num(+r.p10, 0)), h("td", { class: "num" }, fmt.num(+r.p50, 0)),
        h("td", { class: "num" }, fmt.num(+r.p90, 0)), h("td", { class: "num" }, r.gas_p50 === null ? "–" : fmt.num(+r.gas_p50, 0)),
        h("td", { class: "num" }, (r.lowcarbon_served ?? r.lowcarbon) === null || (r.lowcarbon_served ?? r.lowcarbon) === undefined ? "–" : fmt.num(100 * (r.lowcarbon_served ?? r.lowcarbon), 0) + "%"),
        h("td", { class: "num" }, r.wind_gw === null ? "–" : fmt.num(+r.wind_gw, 1)), h("td", { class: "num" }, r.solar_gw === null ? "–" : fmt.num(+r.solar_gw, 1)),
        h("td", { class: "num" }, r.nuclear_gw === null ? "–" : fmt.num(+r.nuclear_gw, 1))));
      monthlyEl.appendChild(h("div", { class: "table-wrap", style: { maxHeight: "50vh" } }, h("table", { class: "data" },
        h("thead", {}, h("tr", {}, h("th", {}, "Month"), h("th", { class: "num" }, "10%"), h("th", { class: "num" }, "Median"), h("th", { class: "num" }, "90%"),
          h("th", { class: "num" }, "Gas (median)"), h("th", { class: "num", title: "Share of demand met by wind, solar and nuclear, half-hour by half-hour; output beyond demand is not counted" }, "Low-carbon share of demand"), h("th", { class: "num" }, "Wind GW"),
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
      const alt = { long_monthly: " (monthly model, for comparison)", long_hourly: " (hourly model, for comparison)" };
      const label = (r) => r.model === "short" ? `${r.horizon_days} day${r.horizon_days > 1 ? "s" : ""}`
        : `${Math.round(r.horizon_days / 30.4)} months${alt[r.model] || ""}`;
      skillEl.appendChild(h("div", { class: "table-wrap", style: { maxHeight: "40vh" } }, h("table", { class: "data" },
        h("thead", {}, h("tr", {}, h("th", {}, "Ahead"), h("th", { class: "num" }, "Typical error"), h("th", { class: "num" }, "No-change error"),
          h("th", { class: "num", title: "1 - error / no-change error" }, "Better than no-change"), h("th", { class: "num", title: "Share of actual prices inside the 10-90% band" }, "Inside band"))),
        h("tbody", {}, ...rows.map((r) => h("tr", {}, h("td", { class: "nowrap" }, label(r)), h("td", { class: "num" }, fmt.num(+r.mae, 1)),
          h("td", { class: "num" }, fmt.num(+r.mae_naive, 1)),
          h("td", { class: "num" }, h("span", { class: "rval " + (r.skill > 0 ? "pos" : "neg") }, fmt.pct(100 * r.skill, 0))),
          h("td", { class: "num" }, r.coverage80 === null ? "–" : fmt.num(100 * r.coverage80, 0) + "%")))))));
      skillEl.appendChild(h("p", { class: "note" }, "Tested out of sample: each forecast was made with only the data available at the time, then compared with what happened. Errors are GBP/MWh (daily prices up to 90 days; monthly averages beyond). The band should contain about 80% of outcomes."));
      drawLedger();
      drawHits();
      const dh = latest.run.data_health;
      if (dh && ((dh.missing || []).length || Object.keys(dh.stale_days || {}).length)) {
        const st = Object.entries(dh.stale_days || {}).map(([c, d]) => `${c} (${d} days old)`);
        skillEl.appendChild(h("p", { class: "note warn" }, "Inputs missing or out of date at this forecast: "
          + [...st, ...(dh.missing || []).map((c) => `${c} (no data)`)].join(", ") + ". The short-term model used their averages instead."));
      }
    }

    // Track record: the forecasts this system actually published, scored as the outcomes arrive (forecast ledger)
    function drawLedger() {
      const L = latest.ledger || [];
      skillEl.appendChild(h("h3", {}, "Track record of published forecasts"));
      if (!L.length) {
        skillEl.appendChild(h("p", { class: "note" }, "Every published forecast is scored against actual prices as they arrive. The first scores appear the day after a forecast is made; the longer horizons fill in over months and years."));
        return;
      }
      const by = {};
      L.forEach((r) => { (by[r.bucket] = by[r.bucket] || { order: +r.bucket_order })[r.scenario] = r; });
      const rows = Object.entries(by).sort((a, b) => a[1].order - b[1].order);
      const cell = (r, k, d) => r && r[k] !== null ? fmt.num(+r[k], d) : "–";
      skillEl.appendChild(h("div", { class: "table-wrap" }, h("table", { class: "data" },
        h("thead", {}, h("tr", {}, h("th", {}, "Ahead"), h("th", { class: "num" }, "Forecasts"), h("th", { class: "num" }, "Days scored"),
          h("th", { class: "num", title: "Mean absolute error of the published forecast (with PESTEL)" }, "Error, published"),
          h("th", { class: "num", title: "The same forecasts without the PESTEL adjustment" }, "Error, model only"),
          h("th", { class: "num" }, "No-change error"), h("th", { class: "num", title: "Forecast minus actual, average" }, "Bias"),
          h("th", { class: "num" }, "Inside band"))),
        h("tbody", {}, ...rows.map(([b, x]) => { const c = x.central, m = x.model_only;
          return h("tr", {}, h("td", { class: "nowrap" }, b), h("td", { class: "num" }, c ? c.runs : "–"), h("td", { class: "num" }, c ? c.n : "–"),
            h("td", { class: "num" }, cell(c, "mae", 1)), h("td", { class: "num" }, cell(m, "mae", 1)), h("td", { class: "num" }, cell(c, "mae_naive", 1)),
            h("td", { class: "num" }, c ? (c.bias > 0 ? "+" : "") + fmt.num(+c.bias, 1) : "–"),
            h("td", { class: "num" }, c && c.coverage !== null ? fmt.num(100 * c.coverage, 0) + "%" : "–")); })))));
      skillEl.appendChild(h("p", { class: "note" }, "GBP/MWh in each forecast's own money. 'Model only' is the same forecast without the PESTEL adjustment: if it is consistently lower than 'published', PESTEL is adding accuracy."));
    }

    // Published forecasts against outcomes (1, 7 and 30 days ahead), and a drift check: the live error over the
    // last 30 scored days against the error the out-of-sample test expects for the same horizon
    function drawHits() {
      const H = latest.hits || [];
      const ACC = latest.accuracy || [];                 // outside forecasters' editions scored against outturn
      if (!H.length && !ACC.length) return;
      skillEl.appendChild(h("h3", {}, "Published forecasts against outcomes"));
      const exp = {};
      (latest.skill || []).filter((r) => r.model === "short").forEach((r) => { exp[+r.horizon_days] = +r.mae; });
      const checks = [1, 7, 30].map((hz) => {
        const x = H.filter((r) => +r.h === hz && r.actual !== null).slice(-30);
        if (x.length < 15 || !exp[hz]) return null;
        const live = x.reduce((a, r) => a + Math.abs(r.p50 - r.actual), 0) / x.length;
        const naive = x.reduce((a, r) => a + Math.abs(r.naive - r.actual), 0) / x.length;
        return { hz, n: x.length, live, naive, ratio: live / exp[hz] };
      }).filter(Boolean);
      const bad = checks.filter((c) => c.ratio > 1.3);
      if (checks.length) {
        const txt = checks.map((c) => `${c.hz} day${c.hz > 1 ? "s" : ""} ahead: ${fmt.num(c.live, 1)} over the last ${c.n} days, against ${fmt.num(exp[c.hz], 1)} expected from testing (no-change ${fmt.num(c.naive, 1)})`).join("; ");
        skillEl.appendChild(h("p", { class: "note" + (bad.length ? " warn" : "") },
          (bad.length ? "Drift warning: recent forecasts have been less accurate than testing suggests. " : "Recent accuracy is in line with testing. ") + txt + ". GBP/MWh."));
      }
      const provs = [...new Set(ACC.map((r) => r.provider))];
      const opts = (H.length ? [[1, "1 day ahead"], [7, "7 days"], [30, "30 days"]] : [])
        .concat(provs.map((p) => ["p:" + p, "vs " + p.replace(/ forwards$/, " forwards")]));
      const pick = { hz: opts[0][0] };
      const box = h("div", { class: "chart-box", style: { height: "300px" } });
      const note = h("p", { class: "note" });
      const ink = App.cssVar("--ink") || "#222";
      const mae = (rows, k) => rows.reduce((a, r) => a + Math.abs(r[k] - r.actual), 0) / rows.length;
      const bias = (rows, k) => rows.reduce((a, r) => a + (r[k] - r.actual), 0) / rows.length;
      const draw = () => {
        if (String(pick.hz).startsWith("p:")) return drawProvider(String(pick.hz).slice(2));
        const x = H.filter((r) => +r.h === pick.hz);
        note.textContent = "Each point is the forecast this system published that many days before the date, beside the price that day, in the forecast's own money. Prices are dated by delivery day.";
        App.chart(box, { type: "line", ariaLabel: "Published forecasts against actual prices",
          data: { datasets: [
            { label: "Actual", data: x.map((r) => ({ x: r.target_date, y: r.actual })), borderColor: ink, borderWidth: 1.6, pointRadius: 0 },
            { label: `Forecast ${pick.hz} day${pick.hz > 1 ? "s" : ""} ahead`, data: x.map((r) => ({ x: r.target_date, y: r.p50 })), borderColor: App.PALETTE[0], borderWidth: 1.6, pointRadius: 0 },
            { label: "10-90% band", data: x.map((r) => ({ x: r.target_date, y: r.p90 })), borderColor: "transparent", backgroundColor: App.PALETTE[0] + "22", pointRadius: 0, fill: "+1" },
            { label: "_low", data: x.map((r) => ({ x: r.target_date, y: r.p10 })), borderColor: "transparent", pointRadius: 0, fill: false }] },
          options: { interaction: { mode: "index", intersect: false }, scales: { x: App.timeScale(), y: { title: { display: true, text: "GBP/MWh" } } },
            plugins: { legend: { labels: { filter: (i) => !String(i.text).startsWith("_") } },
                       tooltip: { filter: (i) => !String(i.dataset.label).startsWith("_"), callbacks: { label: (c) => `${c.dataset.label}: ${fmt.num(c.parsed.y, 1)}` } } } } });
      };
      // an outside forecaster: each edition's forecasts for periods that have since finished, beside the actual
      // price and UKPP's model as it would have forecast on the same date (pipeline: outlook/accuracy.py)
      const drawProvider = (prov) => {
        const rows = ACC.filter((r) => r.provider === prov).map((r) => ({ ...r, forecast: +r.forecast, ukpp: r.ukpp === null ? null : +r.ukpp, actual: +r.actual }));
        const eds = [...new Set(rows.map((r) => String(r.vintage).slice(0, 10)))].sort();
        const both = rows.filter((r) => r.ukpp !== null && !isNaN(r.ukpp));
        const ry = rows.length ? rows[0].ref_year : "";
        const dsets = [];
        const actual = new Map();
        rows.forEach((r) => actual.set(String(r.period_start).slice(0, 10), r.actual));
        const xs = [...actual.keys()].sort();
        dsets.push({ label: "Actual", data: xs.map((d) => ({ x: d, y: actual.get(d) })), borderColor: ink, borderWidth: 1.8, pointRadius: 2 });
        eds.forEach((v, i) => {
          const e = rows.filter((r) => String(r.vintage).slice(0, 10) === v).sort((a, b) => String(a.period_start).localeCompare(String(b.period_start)));
          const when = new Date(v + "T00:00:00Z").toLocaleDateString("en-GB", { month: "short", year: "numeric", timeZone: "UTC" });
          dsets.push({ label: `${prov} (${when} edition)`, data: e.map((r) => ({ x: String(r.period_start).slice(0, 10), y: r.forecast })),
            borderColor: App.PALETTE[(1 + i) % App.PALETTE.length], borderWidth: 1.6, pointRadius: 2 });
          dsets.push({ label: `UKPP model on the same date (${when})`, data: e.filter((r) => r.ukpp !== null).map((r) => ({ x: String(r.period_start).slice(0, 10), y: r.ukpp })),
            borderColor: App.PALETTE[0], borderDash: [5, 4], borderWidth: 1.6, pointRadius: 2 });
        });
        note.textContent = rows.length
          ? `${prov}: ${rows.length} forecast period${rows.length > 1 ? "s" : ""} scored so far, from ${eds.length} edition${eds.length > 1 ? "s" : ""}. `
            + `Average miss ${fmt.num(mae(rows, "forecast"), 1)} GBP/MWh (${bias(rows, "forecast") >= 0 ? "too high" : "too low"} by ${fmt.num(Math.abs(bias(rows, "forecast")), 1)} on average)`
            + (both.length ? `; UKPP's model, forecasting on the same dates with only the data known then, ${fmt.num(mae(both, "ukpp"), 1)} (${bias(both, "ukpp") >= 0 ? "too high" : "too low"} by ${fmt.num(Math.abs(bias(both, "ukpp")), 1)}).` : ".")
            + ` Real ${ry} money. A period counts once it has finished, and only if it began after the edition came out; annual forecasts count once the whole year is over. UKPP's model here is its long-term model refitted on the months known at the time, without market prices.`
          : "";
        App.chart(box, { type: "line", ariaLabel: `${prov} forecasts against actual prices`, data: { datasets: dsets },
          options: { interaction: { mode: "index", intersect: false }, scales: { x: App.timeScale(), y: { title: { display: true, text: `GBP/MWh (${ry} money)` } } },
            plugins: { tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${fmt.num(c.parsed.y, 1)}` } } } } });
      };
      skillEl.appendChild(h("div", { class: "field" }, App.seg(opts, pick.hz, (v) => { pick.hz = isNaN(+v) ? v : +v; draw(); })));
      skillEl.appendChild(box);
      skillEl.appendChild(note);
      draw();
    }

    async function drawNews() {
      try {
        let days = 30, d = await api("forecast.news", { days });
        if (!d.rows.length) { days = 365; d = await api("forecast.news", { days }); }
        if (!d.rows.length) { newsEl.appendChild(App.empty("No labelled news in the last year", "Run python -m ukpp news, then sync.")); return; }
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
