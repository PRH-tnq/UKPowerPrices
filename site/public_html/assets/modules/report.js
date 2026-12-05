/* Report: a print-ready GB power price report built from the live model (report.data), with charts and narrative.
   View as PDF opens the browser's print view (A4: Save as PDF, or print); Download Word builds an editable .docx
   in the browser (headings, real tables, charts as pictures) with the docx library (assets/vendor, MIT), loaded on
   first use; Download HTML keeps the charts as images. */
App.register({
  id: "report",
  async mount(view) {
    const { h, fmt, api } = App;
    await App.money.load();
    const M = App.money;
    const bar = h("div", { class: "page-actions no-print" });
    view.append(bar);
    const paper = h("div", { class: "report" });
    view.append(paper);
    App.loading(paper);
    let d;
    try { d = await api("report.data"); } catch (e) { paper.innerHTML = ""; App.errorBox(paper, e); return; }
    paper.innerHTML = "";
    bar.append(M.toggle(), h("span", { class: "spacer" }),
      h("button", { class: "btn primary", title: "Opens the print view: choose Save as PDF to keep a PDF copy", onclick: () => window.print() }, "View as PDF"),
      h("button", { class: "btn", title: "An editable Word document with the same text, tables and charts", onclick: (e) => downloadWord(e.currentTarget) }, "Download Word"),
      h("button", { class: "btn", onclick: () => downloadHtml() }, "Download HTML"), App.snapshotButton());

    // ------------------------------------------------------------------ helpers
    const P = d.forecast.run.params || {};
    const asOf = d.as_of, ref = +asOf.slice(0, 4);
    const unit = M.perMWh();
    const n0 = (v, k = 0) => (v === null || v === undefined || !Number.isFinite(+v) ? "–" : fmt.num(+v, k));
    const gbp = (v, k = 0) => (v === null || v === undefined || !Number.isFinite(+v) ? "–" : "£" + fmt.num(+v, k));
    const pct = (v, k = 0) => (Number.isFinite(v) ? `${v > 0 ? "+" : v < 0 ? "−" : ""}${fmt.num(Math.abs(100 * v), k)}%` : "–");
    const sgn = (v, k = 1) => (Number.isFinite(v) ? `${v > 0 ? "+" : v < 0 ? "−" : ""}£${fmt.num(Math.abs(v), k)}` : "–");
    const mon = (ym) => new Date(ym.slice(0, 7) + "-01T00:00:00Z").toLocaleString("en-GB", { month: "short", year: "numeric", timeZone: "UTC" });
    const avg = (a) => (a.length ? a.reduce((s, x) => s + x, 0) / a.length : NaN);
    const quant = (a, q) => { const s = [...a].sort((x, y) => x - y); const i = (s.length - 1) * q; const lo = Math.floor(i); return s[lo] + (s[Math.ceil(i)] - s[lo]) * (i - lo); };
    const real = (v, ym) => M.fromReal(+v, ym + "-15");       // model value of month ym -> chosen money
    const nominal = (v, ym) => M.fromNominal(+v, ym + "-15"); // actual (nominal) value -> chosen money
    const INK = "#1d2433", MUTED = "#5b6475", LINE = "#e3e6ec";
    const C = { blue: "#2f5bea", light: "#7d9bff", band: "rgba(47,91,234,.13)", orange: "#c4561d", green: "#3a8d3f", teal: "#0f8b8d", red: "#b4436c", purple: "#6b4fbb", gold: "#a86b00", grey: "#8a93a3" };
    const CATC = { Political: C.red, Economic: C.blue, Social: C.green, Technological: C.purple, Environmental: C.teal, Legal: C.gold };
    const charts = [];
    function chart(height, cfg) {                     // fixed light styling, independent of the screen theme
      const box = h("div", { class: "rchart", style: { height: `${height}px` } });
      const cv = h("canvas", {});
      box.append(cv);
      const o = cfg.options = cfg.options || {};
      o.responsive = true; o.maintainAspectRatio = false; o.animation = false; o.devicePixelRatio = 2;
      o.color = MUTED;
      o.plugins = o.plugins || {};
      o.plugins.legend = Object.assign({ labels: { color: INK, boxWidth: 10, boxHeight: 10, font: { size: 10 } } }, o.plugins.legend || {});
      for (const ax of Object.values(o.scales || {})) {
        ax.ticks = Object.assign({ color: MUTED, font: { size: 10 } }, ax.ticks || {});
        ax.grid = Object.assign({ color: LINE }, ax.grid || {});
        if (ax.title) ax.title = Object.assign({ color: MUTED, font: { size: 10 } }, ax.title);
      }
      requestAnimationFrame(() => charts.push(new Chart(cv, cfg)));
      return box;
    }
    const tbl = (head, rows, cls = "") => h("table", { class: "rtable " + cls },
      h("thead", {}, h("tr", {}, ...head.map((x, i) => h("th", { class: i ? "num" : "" }, x)))),
      h("tbody", {}, ...rows.map((r) => h("tr", {}, ...r.map((x, i) => h("td", { class: i ? "num" : "" }, x))))));
    const p = (...t) => h("p", {}, ...t);
    const fig = (n, title, node, note) => h("figure", { class: "rfig" }, node, h("figcaption", {}, h("strong", {}, `Figure ${n}. `), title, note ? h("span", { class: "muted" }, " " + note) : null));
    let figN = 0, tabN = 0;
    const F = (title, node, note) => fig(++figN, title, node, note);
    const T = (title, node, note) => h("div", { class: "rtab" }, h("div", { class: "rcap" }, h("strong", {}, `Table ${++tabN}. `), title), node, note ? h("p", { class: "rnote" }, note) : null);
    const sections = [];
    const section = (title, ...body) => { const id = "s" + (sections.length + 1); sections.push([id, title]);
      return h("section", { class: "rsec", id }, h("h2", {}, `${sections.length}. ${title}`), ...body); };

    // ------------------------------------------------------------------ data shaping
    const FM = {};                                    // scenario -> [{m, p10, p50, p90, n}] in the chosen money
    for (const r of d.forecast.monthly) (FM[r.scenario] = FM[r.scenario] || []).push({ m: r.m, n: +r.n,
      p10: real(r.p10, r.m), p50: real(r.p50, r.m), p90: real(r.p90, r.m) });
    const cen = FM.central || [];
    const dr = d.forecast.drivers.map((r) => ({ ...r, m: String(r.month).slice(0, 7) }));
    const hist = d.market.monthly.map((r) => ({ m: r.m, mean: nominal(r.mean, r.m), mn: nominal(r.mn, r.m), mx: nominal(r.mx, r.m), n: +r.n }));
    const daily = d.market.daily.map((r) => ({ d: r.d, v: M.fromNominal(+r.v, r.d) }));
    const gasM = Object.fromEntries((d.market.series["UK.GAS.SAP.GBPMWH"] || []).map((r) => [r.m, nominal(r.v, r.m)]));
    const windShare = Object.fromEntries((d.market.series["UK.GEN.SHARE.WIND"] || []).map((r) => [r.m, +r.v]));
    const pestel = d.pestel, outlook = d.outlook;
    const lastPrice = daily.length ? daily[daily.length - 1].v : NaN;
    const last30 = avg(daily.slice(-30).map((x) => x.v));
    const yearAgo = avg(daily.filter((x) => x.d > shift(asOf, -395) && x.d <= shift(asOf, -365)).map((x) => x.v));
    function shift(ds, days) { const t = new Date(ds + "T00:00:00Z"); t.setUTCDate(t.getUTCDate() + days); return t.toISOString().slice(0, 10); }

    // horizons: 12-month windows starting the month after the last price
    const firstM = (() => { const t = new Date(asOf.slice(0, 7) + "-01T00:00:00Z"); t.setUTCMonth(t.getUTCMonth() + 1); return t.toISOString().slice(0, 7); })();
    const addM = (ym, k) => { const t = new Date(ym + "-01T00:00:00Z"); t.setUTCMonth(t.getUTCMonth() + k); return t.toISOString().slice(0, 7); };
    const windowAvg = (rows, a, b, key) => { const w = rows.filter((r) => r.m >= a && r.m <= b); const n = w.reduce((s, r) => s + r.n, 0);
      return w.length === 12 && n ? w.reduce((s, r) => s + r[key] * r.n, 0) / n : NaN; };
    // the synthesis is used only when it holds at least one forecast besides UKPP's own
    const synOutside = outlook ? (outlook.meta.included || []).filter((c) => !String(c).startsWith("UKPP")).length : 0;
    const synYear = Object.fromEntries((outlook && synOutside ? outlook.synthesis : []).map((r) => [+r.year, M.annualFromReal(+r.synthesis, r.year, outlook.meta.ref_year)]));
    const HZ = [1, 2, 3, 5, 10].map((k) => {
      const a = addM(firstM, 12 * (k - 1)), b = addM(a, 11);
      const cy = +addM(a, 6).slice(0, 4);
      return { k, a, b, label: `${mon(a)} – ${mon(b)}`, cy,
        p50: windowAvg(cen, a, b, "p50"), p10: windowAvg(cen, a, b, "p10"), p90: windowAvg(cen, a, b, "p90"),
        model: windowAvg(FM.model_only || [], a, b, "p50"), low: windowAvg(FM.low_gas || [], a, b, "p50"),
        high: windowAvg(FM.high_gas || [], a, b, "p50"), syn: synYear[cy] };
    });
    const short10 = HZ.filter((x) => !Number.isFinite(x.p50)).map((x) => `${x.k}-year`);
    const pestelAdj = (y) => { if (!pestel) return NaN; const t = pestel.totals.find((r) => +r.year === y) || pestel.totals[pestel.totals.length - 1];
      return t ? M.annualFromReal(+t.adj, y, +String(pestel.run.as_of).slice(0, 4)) : NaN; };
    const drYear = (y, key) => avg(dr.filter((r) => +r.m.slice(0, 4) === y && r[key] !== null).map((r) => +r[key]));
    const y1 = +firstM.slice(0, 4), y10 = y1 + 9;

    // ------------------------------------------------------------------ cover
    const h1 = HZ[0], h5 = HZ[3], h10 = HZ[4];
    paper.append(h("section", { class: "rcover" },
      h("div", { class: "rbrand" }, "UK Power Prices · UKPP"),
      h("h1", {}, "GB Wholesale Power Price Outlook"),
      h("p", { class: "rsub" }, `Day-ahead baseload price: market review, model description and forecast to ${mon(addM(firstM, 119))}`),
      h("div", { class: "rkeys" },
        ...[["Last price", gbp(lastPrice), fmt.date(asOf)], ["Next 12 months", gbp(h1.p50), `range ${gbp(h1.p10)}–${gbp(h1.p90)}`],
            ["Year 5", gbp(h5.p50), h5.label], ["Year 10", gbp(h10.p50), h10.label]]
          .map(([k, v, s]) => h("div", {}, h("div", { class: "k" }, k), h("div", { class: "v" }, v, h("small", {}, " /MWh")), h("div", { class: "s" }, s)))),
      h("table", { class: "rmeta" }, h("tbody", {},
        ...[["Prepared", `${fmt.date(d.generated_at.slice(0, 10))} (${d.generated_at.slice(11)} UTC)`],
            ["Prices to", fmt.date(asOf)], ["Forecast run", `${fmt.date(d.forecast.run.started_at.slice(0, 10))} (run ${d.forecast.run.id})`],
            ["Money", M.mode === "real" ? `Real £ of ${ref} (ONS CPI)` : "Nominal £ (money of the day; ONS CPI, then 2% a year)"],
            ["Data", `${fmt.big(d.counts.series)} series, ${fmt.big(d.counts.observations)} observations, ${fmt.big(d.counts.projects)} projects`]]
          .map(([k, v]) => h("tr", {}, h("th", {}, k), h("td", {}, v))))),
      h("p", { class: "rdisc" }, "Prepared by the UKPP model from public and licensed data. A forecast is a range of outcomes, not a promise; see Section 10 and the appendix for limitations.")));
    const toc = h("ol", { class: "rtoc" });
    paper.append(h("section", { class: "rsec rtocsec" }, h("h2", {}, "Contents"), toc));

    // ------------------------------------------------------------------ 1 executive summary
    const topPestel = pestel ? [...pestel.items].filter((i) => i.kind !== "bill").sort((a, b) => (+b.n_articles) - (+a.n_articles))[0] : null;
    // the last forecast year, at most year 10 (Math.min over every year would pick the first one)
    const yLC = Math.min(y10, Math.max(...dr.map((r) => +r.m.slice(0, 4))));
    // the share of demand met by wind, solar and nuclear half-hour by half-hour (hourly model; surplus not counted),
    // else the monthly model's output / demand share, which has a ceiling
    const hasServed = dr.some((r) => r.lowcarbon_served !== null && r.lowcarbon_served !== undefined);
    const key = hasServed ? "lowcarbon_served" : "lowcarbon";
    const lc1 = drYear(y1, key), lc10 = drYear(yLC, key), sur10 = drYear(yLC, "surplus_share");
    const lcCeil = P.lowcarbon_ceiling || 0.8;
    const what = hasServed ? "the share of demand met by wind, solar and nuclear" : "the low-carbon share of generation";
    const lcMove = !(Number.isFinite(lc1) && Number.isFinite(lc10)) ? "" : Math.abs(lc10 - lc1) < 0.01
      ? `${what} staying near ${n0(100 * lc1)}%`
      : `${what} ${lc10 > lc1 ? "rising" : "falling"} from about ${n0(100 * lc1)}% in ${y1} to ${n0(100 * lc10)}% in ${yLC}`
        + (lc10 > lc1 ? " as wind, solar and new nuclear are built" : " as demand grows faster than low-carbon supply")
        + (hasServed && Number.isFinite(sur10) && sur10 >= 0.01 ? `, with more low-carbon output than demand in ${n0(100 * sur10)}% of half-hours by then (exported, stored or curtailed, not counted)` : "")
        + (!hasServed && lc10 >= lcCeil - 0.005 ? ` (the most the model uses: beyond it, extra wind and solar show up as surplus hours rather than a higher share)` : "");
    const yP = pestel ? Math.min(y1 + 4, Math.max(...pestel.totals.map((r) => +r.year))) : null;
    const gas1 = M.annualFromReal(drYear(y1, "gas_p50"), y1), yL = Math.min(+h10.a.slice(0, 4), Math.max(...dr.map((r) => +r.m.slice(0, 4))));
    const gasL = M.annualFromReal(drYear(yL, "gas_p50"), yL);
    const synStatus = outlook ? outlook.meta.status : null;
    const chg = h1.p50 / lastPrice - 1;
    paper.append(section("Executive summary",
      p(`GB day-ahead baseload power last settled at ${gbp(lastPrice)}/MWh (${fmt.date(asOf)}); the last 30 days averaged ${gbp(last30)}`
        + (Number.isFinite(yearAgo) ? `, against ${gbp(yearAgo)} a year earlier (${pct(last30 / yearAgo - 1)}).` : ".")
        + (topPestel ? ` The news flow is dominated by "${topPestel.name}" (${n0(topPestel.n_articles)} articles in the last ${pestel.run.meta?.window_days || 400} days), which runs through gas: gas-fired plant sets the GB price in most hours.` : "")),
      p(`The central forecast averages ${gbp(h1.p50)}/MWh over the next 12 months (${pct(chg)} on the last price), ${gbp(HZ[2].p50)} in year 3, ${gbp(h5.p50)} in year 5 and ${gbp(h10.p50)} in year 10. `
        + `The path is set mainly by gas, which the model expects to move from about ${gbp(gas1)} to ${gbp(gasL)}/MWh(th)${(P.gas_anchor || {}).months ? " (following the forward curve, then reverting)" : " as it mean-reverts"}${lcMove ? `, and by ${lcMove}` : ""}.`),
      p(pestel ? `PESTEL factors outside the quantitative model add ${sgn(pestelAdj(y1))}/MWh in ${y1} and ${sgn(pestelAdj(yP))} by ${yP} (Section 7). ` : "",
        synStatus ? `Against other forecasters: ${synStatus}` : ""),
      p(`Uncertainty is wide: the 10–90% range for the next 12 months is ${gbp(h1.p10)}–${gbp(h1.p90)}/MWh and in year 10 ${gbp(h10.p10)}–${gbp(h10.p90)}. Gas prices are the main source; the low- and high-gas scenarios give ${gbp(h5.low)} and ${gbp(h5.high)} in year 5.`),
      T(`Forecast summary (${unit})`, tbl(["Horizon", "Period", "Central", "10–90% range", "Synthesis of all models"],
        HZ.map((x) => [`${x.k} year${x.k > 1 ? "s" : ""}`, x.label, gbp(x.p50), `${gbp(x.p10)}–${gbp(x.p90)}`, Number.isFinite(x.syn) ? `${gbp(x.syn)} (${x.cy})` : "–"]))),
      F(`GB baseload price: actual monthly average and forecast (central, 10–90% range), ${unit}`, chart(260, {
        type: "line", data: { labels: [...hist.filter((r) => r.m >= addM(firstM, -48)).map((r) => r.m), ...cen.filter((r) => r.m >= firstM).map((r) => r.m)].map(mon),
          datasets: (() => { const hm = hist.filter((r) => r.m >= addM(firstM, -48)); const pad = hm.map(() => null); const fc = cen.filter((r) => r.m >= firstM);
            return [{ label: "Actual", data: [...hm.map((r) => r.mean), ...fc.map(() => null)], borderColor: INK, borderWidth: 1.6, pointRadius: 0 },
              { label: "90%", data: [...pad, ...fc.map((r) => r.p90)], borderColor: "transparent", backgroundColor: C.band, fill: "+1", pointRadius: 0 },
              { label: "10%", data: [...pad, ...fc.map((r) => r.p10)], borderColor: "transparent", pointRadius: 0 },
              { label: "Central forecast", data: [...pad, ...fc.map((r) => r.p50)], borderColor: C.blue, borderWidth: 2, pointRadius: 0 }]; })() },
        options: { plugins: { legend: { labels: { color: INK, filter: (i) => !["90%", "10%"].includes(i.text) } } }, scales: { x: { ticks: { maxTicksLimit: 14 } }, y: { title: { display: true, text: unit } } } } }))));

    // ------------------------------------------------------------------ 2 market today
    const years = [...new Set(daily.map((x) => x.d.slice(0, 4)))];
    const ystats = years.map((y) => { const v = daily.filter((x) => x.d.startsWith(y)).map((x) => x.v);
      return [y + (y === asOf.slice(0, 4) ? " (to date)" : ""), gbp(avg(v)), gbp(quant(v, 0.5)), n0(Math.sqrt(avg(v.map((x) => (x - avg(v)) ** 2)))), gbp(quant(v, 0.1)), gbp(quant(v, 0.9)), gbp(Math.min(...v)), gbp(Math.max(...v)), n0(v.length)]; });
    const hm = hist.filter((r) => r.m >= "2016-01");
    const pairs = hm.filter((r) => gasM[r.m] !== undefined).map((r) => [gasM[r.m], r.mean]);
    const corrPG = (() => { const xs = pairs.map((x) => x[0]), ys = pairs.map((x) => x[1]), mx = avg(xs), my = avg(ys);
      const sxy = xs.reduce((s, x, i) => s + (x - mx) * (ys[i] - my), 0); return sxy / Math.sqrt(xs.reduce((s, x) => s + (x - mx) ** 2, 0) * ys.reduce((s, y) => s + (y - my) ** 2, 0)); })();
    const ws = Object.entries(windShare).filter(([m]) => m >= addM(firstM, -12)).map(([, v]) => v);
    paper.append(section("The market today",
      p(`Prices are shown in ${M.unit()}. Table ${tabN + 1} describes the daily price distribution by year. `
        + `Since 2016 the monthly average power price and the monthly gas price (SAP) have moved together with a correlation of ${n0(corrPG, 2)}: when gas is marginal, the power price is roughly the gas price divided by a plant efficiency of about 50%, plus carbon.`
        + (ws.length ? ` Wind supplied ${n0(avg(ws), 0)}% of generation over the last 12 months, and windy weeks pull the price well below the gas-set level.` : "")),
      T(`Daily GB baseload price by year (${unit})`, tbl(["Year", "Mean", "Median", "Std dev", "10th pct", "90th pct", "Min", "Max", "Days"], ystats)),
      F(`Monthly average baseload price with the monthly range of daily prices, and gas (SAP), since 2016`, chart(240, {
        type: "line", data: { labels: hm.map((r) => mon(r.m)), datasets: [
          { label: "Monthly max", data: hm.map((r) => r.mx), borderColor: "transparent", backgroundColor: "rgba(29,36,51,.08)", fill: "+1", pointRadius: 0 },
          { label: "Monthly min", data: hm.map((r) => r.mn), borderColor: "transparent", pointRadius: 0 },
          { label: "Power (monthly average)", data: hm.map((r) => r.mean), borderColor: INK, borderWidth: 1.6, pointRadius: 0 },
          { label: "Gas SAP (£/MWh thermal)", data: hm.map((r) => gasM[r.m] ?? null), borderColor: C.orange, borderWidth: 1.4, pointRadius: 0, yAxisID: "y" }] },
        options: { plugins: { legend: { labels: { color: INK, filter: (i) => !i.text.startsWith("Monthly m") } } }, scales: { x: { ticks: { maxTicksLimit: 12 } }, y: { title: { display: true, text: unit } } } } }))));

    // ------------------------------------------------------------------ 3 how the models work
    const fu = P.fundamentals || {}, prm = fu.params || {};
    paper.append(section("How the models work",
      p("UKPP combines two statistical models, a news-driven PESTEL adjustment and a comparison with other forecasters. Every input is dated by when it was published, so no forecast or test uses information that was not available at the time."),
      h("h3", {}, "Short term (1–45 days)"),
      p("A separate ridge regression for each horizon (1, 2, 3, 5, 7, 10, 14, 21, 30, 45, 60 and 90 days) predicts the change in price from recent prices, gas, wind, demand, interconnector flows, nuclear output, European prices, gas storage, Brent, sterling and news features, plus the target day's weekday, season and holidays. The models are refitted every quarter on an expanding window. The uncertainty band comes from each model's own out-of-sample errors over the last three years, scaled to recent volatility."),
      h("h3", {}, "Long term (beyond 90 days)"),
      ...(P.long_model === "hourly" ? [
        p(`An hourly model sets the price half-hour by half-hour from residual demand R (demand less wind, solar and nuclear output): `,
          h("span", { class: "rmath" }, `price = a(R) + b(R)·${fu.carbon ? "(gas + carbon)" : "gas"}`),
          `, with a and b piecewise-linear in R. Fitted on ${fmt.big((P.hourly || {}).n_halfhours || 0)} half-hours (${((P.hourly || {}).sample || []).join(" to ")}), it explains ${n0(100 * ((P.hourly || {}).r2_halfhour || 0), 0)}% of half-hourly and ${n0(100 * ((P.hourly || {}).r2_month || 0), 0)}% of monthly price variation. Future months re-use the last three years' half-hourly demand and weather patterns at future capacities; new batteries shift demand within each day. Unlike a monthly regression it needs no cap on the low-carbon share: more wind and solar simply create more surplus half-hours.`)] : [
        p(`A monthly model explains the price by ${fu.carbon ? "the fuel cost (gas plus carbon)" : "gas"}, the low-carbon share of generation and their interaction, with a seasonal cycle: `,
          h("span", { class: "rmath" }, "price = a + b·fuel + c·low-carbon + d·fuel·low-carbon + season"),
          `. Fitted on ${fu.n || "–"} months (${(fu.sample || []).join(" to ")}), it explains ${n0(100 * (fu.r2 || 0), 0)}% of the variation in monthly prices. With today's low-carbon share, each £1 on gas moves power by about £${n0((prm.gas || 0) + (prm.gas_x_lc || 0) * lc1, 1)}. The low-carbon share is held at most ${n0(100 * (P.lowcarbon_ceiling || 0.8), 0)}%, above which this model would be extrapolating.`)]),
      p(`Gas ${(P.gas_anchor || {}).months ? `follows ${(P.gas_anchor || {}).source} for ${(P.gas_anchor || {}).months} months, then` : ""} reverts at the speed seen since ${((fu.gas_history || [])[0] || "2005").slice(0, 4)} (monthly persistence ${n0(fu.phi_g, 2)}) towards ${gbp(fu.gas_long_run)}/MWh(th), the real average of the last ${fu.gas_level_years || 10} years. `
        + ((P.carbon || {}).included ? `Carbon (UK ETS + Carbon Price Support) adds about £${n0((P.carbon || {}).gbp_per_t || (P.carbon || {}).gbp_per_t_now, 0)}/tCO2 to gas plants' costs. ` : "")
        + `Two thousand simulations combine gas shocks${P.long_model === "hourly" ? ", weather years" : ", uncertainty in the fitted coefficients"} and the model's leftover error; the 10th, 50th and 90th percentiles form the band. Between 45 and 90 days the forecast blends linearly from the short-term to the long-term model.`),
      p(`Installed capacity follows the project pipeline: the share of consented capacity historically built, the time from consent to operation by project size, and a cap of 1.5 times the largest year of additions on record; rooftop solar grows at its recent pace (DESNZ). Demand ${(P.demand || {}).index_end ? `follows ${(P.demand || {}).source}, ${n0(100 * ((P.demand || {}).index_end - 1), 0)}% higher by the horizon` : `grows ${n0(100 * (P.demand_growth || 0.01), 1)}% a year`}.`),
      h("h3", {}, "PESTEL adjustment"),
      p("Each update links recent energy news to Political, Economic, Social, Technological, Environmental and Legal factors, weights each factor by how loudly it features, and gives each category a number of factors in proportion to its share of the news. The UKPP model (AI-assisted news scoring: an AI language model reads the news) scores each chosen factor's effect as a change from the quantitative model, which already covers gas, the build-out and demand. The weighted sum is added to the long-term model from day 45 (fully from day 90), capped at 35% of the price; risk factors widen the band instead."),
      h("h3", {}, "Scenarios and other forecasts"),
      p("Scenarios change one assumption at a time: gas long-run level ×0.7 or ×1.5, and the build-out at half or 1.25 times the pipeline. Consultants' forecasts (Aurora, Cornwall Insight), market forwards (Bloomberg) and the PESTEL workbook are converted to one price basis with ONS CPI and compared year by year; where UKPP is more than 20% from the others' median, their average (the synthesis) is the recommended view."),
      T("Key model parameters", tbl(["Parameter", "Value"], [
        ["Long-term model fit (R², months)", `${n0(fu.r2, 2)} on ${fu.n || "–"} months`],
        ["Gas long-run level / last month", `${gbp(fu.gas_long_run)} / ${gbp(fu.last_gas)} per MWh(th)`],
        ["Gas persistence (monthly), shock s.d.", `${n0(fu.phi_g, 3)}, ${n0(fu.sd_g, 3)} (log)`],
        ["Residual persistence, s.d.", `${n0(fu.phi_e, 2)}, ${gbp(fu.sd_e, 1)}/MWh`],
        ["Blend short → long term", `${(P.blend_days || [45, 90]).join("–")} days`],
        ["Long-term model in use", P.long_model === "hourly" ? "hourly residual-demand model" : "monthly regression"],
        ["Demand", (P.demand || {}).source || `${n0(100 * (P.demand_growth || 0), 1)}% a year`],
        ["Gas path anchor", (P.gas_anchor || {}).source || "none"],
        ["PESTEL in forecast", P.pestel && P.pestel.included ? `yes (run of ${P.pestel.as_of})` : "no"]].map((r) => [r[0], r[1]])))));

    // ------------------------------------------------------------------ 4 statistics and accuracy
    const sk = d.forecast.skill.filter((r) => r.model === "short" || r.model === "long")
      .map((r) => ({ ...r, h: +r.horizon_days, skill: +r.skill, cov: +r.coverage80 }));
    const sks = sk.filter((r) => r.model === "short"), skl = sk.filter((r) => r.model === "long");
    const gc = d.drivers.granger_counts || {};
    paper.append(section("Statistical tests and model accuracy",
      p(`Accuracy is measured out of sample: each forecast in the test was made with only the data available at the time, then compared with what happened. "Skill" is the reduction in average error against a naive forecast (no change for the short term; the last three months' average for the long term). `
        + (sks.length ? `The short-term model beats no-change by ${pct(Math.max(...sks.filter((r) => r.h <= 45).map((r) => r.skill)))} at best within 45 days and ${pct((sks.find((r) => r.h === 30) || {}).skill)} at 30 days. ` : "")
        + (skl.length ? `The long-term model's skill is ${pct((skl.find((r) => r.h >= 330 && r.h <= 400) || {}).skill)} at 12 months and ${pct((skl.find((r) => r.h >= 700 && r.h <= 760) || {}).skill)} at 24 months. ` : "")
        + `About ${n0(100 * avg(sk.map((r) => r.cov).filter(Number.isFinite)), 0)}% of outcomes fell inside the 10–90% bands, against 80% intended.`),
      T("Out-of-sample accuracy by horizon", tbl(["Model, horizon", "Tests", "Typical error (£/MWh)", "Naive error", "Skill", "Inside 10–90%"],
        sk.map((r) => [`${r.model === "short" ? "Short term" : "Long term"}, ${r.h >= 60 && r.model === "long" ? Math.round(r.h / 30.4) + " months" : r.h + " days"}`,
          n0(r.n), n0(r.mae, 1), n0(r.mae_naive, 1), pct(r.skill), pct(r.cov).replace("+", "")]))),
      F("Forecast skill against the naive benchmark, by horizon", chart(200, { type: "bar",
        data: { labels: sk.map((r) => r.model === "short" ? `${r.h}d` : `${Math.round(r.h / 30.4)}m`),
          datasets: [{ label: "Skill (%)", data: sk.map((r) => 100 * r.skill), backgroundColor: sk.map((r) => r.skill >= 0 ? (r.model === "short" ? C.blue : C.teal) : C.orange) }] },
        options: { plugins: { legend: { display: false } }, scales: { y: { title: { display: true, text: "% better than naive" } } } } }),
        "Blue: short-term model; teal: long-term model; orange: worse than naive."),
      p(`The correlation scan tests ${fmt.big(Object.values(gc).reduce((s, x) => s + +x, 0))} candidate drivers. Correlations are computed on changes and seasonal anomalies (levels of trending series correlate spuriously), with an effective sample size corrected for autocorrelation and a false-discovery-rate control across all tests. Forecasting power is tested separately with Granger tests (robust standard errors, bootstrap size correction) and confirmed out of sample (Clark–West): ${n0(gc.predictive || 0)} drivers are predictive out of sample, ${n0(gc["in-sample only"] || 0)} only in sample, and ${n0(gc.none || 0)} show no forecasting power.`)));

    // ------------------------------------------------------------------ 5 key drivers
    const corr = d.drivers.correlations, gr = d.drivers.granger;
    const tfName = { diff: "daily change", anom: "seasonal anomaly", yoy: "year-on-year", level: "level" };
    paper.append(section("Key drivers",
      p(corr.length ? `The strongest relationships with the GB price (Table ${tabN + 1}) are ${corr.slice(0, 3).map((r) => `${r.name} (r = ${n0(r.pearson_r, 2)})`).join(", ")}. A positive r means the price tends to rise with the driver. `
        + `Correlation shows co-movement, not cause; Table ${tabN + 2} lists the drivers that also help forecast the price.` : "The correlation scan has not been run yet."),
      corr.length ? T("Strongest significant correlations with the GB baseload price (full sample)", tbl(["Driver", "Measured as", "Lead (days)", "r", "Effective n", "q-value"],
        corr.slice(0, 12).map((r) => [r.name, tfName[r.transform] || r.transform, n0(r.lag_days), n0(r.pearson_r, 2), n0(r.n_eff), fmt.q ? fmt.q(+r.q_value) : n0(r.q_value, 3)]))) : null,
      gr.length ? T("Drivers with forecasting power (Granger tests)", tbl(["Driver", "Frequency", "Best lag", "Out-of-sample gain (R²)", "Verdict"],
        gr.slice(0, 10).map((r) => [r.name, r.freq === "M" ? "monthly" : "daily", n0(r.best_lag), pct(+r.oos_r2, 1), r.verdict]))) : null));

    // ------------------------------------------------------------------ 6 projects and capacity
    const TECHS = { wind_offshore: "Offshore wind", wind_onshore: "Onshore wind", solar_pv: "Solar (listed sites)", solar_thermal: "Solar (listed sites)",
      nuclear: "Nuclear", gas_power: "Gas", battery: "Batteries", pumped_hydro: "Pumped hydro", storage_other: "Other storage",
      bioenergy: "Biomass and waste", hydro: "Hydro", coal_power: "Coal", oil_power: "Oil" };
    const TECH = (t) => TECHS[String(t || "").toLowerCase()] || "Other";
    // status -> column; retired, cancelled and shelved projects are not counted
    const STAGE = { operating: "op", construction: "cons", permitted: "cons_ok", pre_permit: "plan", announced: "plan" };
    const pj = {};
    for (const r of d.projects) {
      const k = STAGE[String(r.status || "")];
      if (!k) continue;
      const t = TECH(r.technology);
      pj[t] = pj[t] || { op: 0, cons: 0, cons_ok: 0, plan: 0, n: 0 };
      pj[t][k] += +r.mw || 0; pj[t].n += +r.n;
    }
    // rooftop and other small solar that the project lists leave out: DESNZ's total for GB less the listed sites
    const solarAll = d.solar_all ? +d.solar_all.v : NaN;
    if (Number.isFinite(solarAll) && pj["Solar (listed sites)"]) {
      const small = Math.max(0, solarAll - pj["Solar (listed sites)"].op);
      pj["Solar, small-scale (DESNZ, not listed)"] = { op: small, cons: NaN, cons_ok: NaN, plan: NaN, n: NaN };
    }
    const area = d.projects_area === "UK" ? "UK" : "GB";
    // check against official statistics: DUKES 5.12 (GB installed capacity by technology, year end), 5.16 (batteries),
    // 5.15 (CHP)
    const OFF = Object.fromEntries((d.official || []).map((r) => [r.code, { v: +r.v, d: r.d }]));
    const off = (...codes) => { const xs = codes.map((c) => OFF[c]).filter(Boolean); return xs.length ? { v: xs.reduce((a, x) => a + x.v, 0), d: xs[0].d } : null; };
    const gb512 = (...techs) => off(...techs.flatMap((t) => [`UK.DUKES.CAP512.GB.TRANS.${t}`, `UK.DUKES.CAP512.GB.DIST.${t}`]));
    const dbOp = (...names) => names.reduce((a, n) => a + ((pj[n] || {}).op || 0), 0);
    const AUDIT = [
      ["Gas", dbOp("Gas"), gb512("GAS_CCGT", "GAS_OCGT"), "Power stations from DUKES 5.11 with industrial CHP and engines from Global Energy Monitor"],
      ["Oil", dbOp("Oil"), gb512("OIL"), "DUKES 5.11 stations; some small diesel sites listed nowhere"],
      ["Nuclear", dbOp("Nuclear"), gb512("NUCLEAR_PWR", "NUCLEAR_AGR", "NUCLEAR_MAGNOX"), "Net capacity, IAEA / WNA"],
      ["Offshore wind", dbOp("Offshore wind"), gb512("WIND_OFF"), "Database is current; DUKES is at the year end"],
      ["Onshore wind", dbOp("Onshore wind"), gb512("WIND_ON"), "REPD leaves out sites under 150 kW"],
      ["Solar", dbOp("Solar (listed sites)", "Solar, small-scale (DESNZ, not listed)"), gb512("SOLAR"), "Listed sites plus DESNZ's monthly small-scale total"],
      ["Biomass and waste", dbOp("Biomass and waste"), gb512("BIO", "OTHER"), "DUKES 'other fuels' (waste, process gases) included"],
      ["Hydro", dbOp("Hydro"), gb512("HYDRO"), "Older and small schemes missing from REPD and GEM"],
      ["Pumped hydro", dbOp("Pumped hydro"), gb512("PUMPED"), "REPD: Dinorwig 1,728 MW generating; DUKES uses 1,800"],
      ["Batteries", dbOp("Batteries"), off("UK.DUKES.STORAGE.BATTERY.CAP"), "UK total (DUKES 5.16); REPD records lag commissioning. The forecast uses DESNZ's figure"],
    ].filter((r) => r[2]);
    const auditRows = AUDIT.map(([t, db, o, why]) => {
      const gap = o.v > 0 ? db / o.v - 1 : NaN;
      return [t, n0(db), n0(o.v), Number.isFinite(gap) ? `${gap >= 0 ? "+" : ""}${n0(100 * gap)}%${Math.abs(gap) > 0.1 ? " ⚑" : ""}` : "–", h("span", { class: "small" }, why)];
    });
    const chp = off("UK.DUKES.CHP.ALL.CHP_GQ", "UK.DUKES.CHP.ALL.CHP_OTHER");
    const offDate = (AUDIT[0] || [])[2] ? fmt.date(AUDIT[0][2].d) : "";
    const caps = dr.filter((r) => r.m.endsWith("-12") || r.m === dr[dr.length - 1].m);
    // the central forecast's capacity at the end of 2030 against the government's Clean Power 2030 Action Plan
    // (DESNZ, Dec 2024, Table 1) and against the pace of recent years
    function benchmarkTable() {
      const dec = (y) => dr.find((r) => r.m === `${y}-12`);
      const r30 = dec(2030), rEnd = dec(Math.min(y10, Math.max(...dr.map((r) => +r.m.slice(0, 4)))));
      if (!r30) return null;
      const now = dr[0];
      const CP = [["Wind", "wind_gw", 70, 79], ["Solar", "solar_gw", 45, 47], ["Batteries", "storage_gw", 23, 27], ["Nuclear", "nuclear_gw", 3, 4]];
      const yrs = 2030 - +now.m.slice(0, 4) + (12 - +now.m.slice(5, 7)) / 12;
      const rows = CP.filter(([, k]) => r30[k] !== null && r30[k] !== undefined).map(([t, k, lo, hi]) => {
        const v = +r30[k], need = ((lo - +now[k]) / yrs), got = ((v - +now[k]) / yrs);
        return [t, n0(+now[k], 1), n0(v, 1), `${lo}–${hi}`, v < lo ? `${n0(100 * (v / lo - 1))}% below` : v > hi ? "above" : "within",
          `${n0(got, 1)} / ${n0(need, 1)}`, rEnd ? n0(+rEnd[k], 1) : "–"];
      });
      const cap = P.capacity_assumptions || {};
      const on = (cap.wind || {}).wind_onshore || {}, off = (cap.wind || {}).wind_offshore || {}, so = (cap.solar || {}).solar_pv || {};
      return T("Central forecast against the Clean Power 2030 plan (GW)",
        tbl(["Technology", `Now (${now.m})`, "End of 2030", "Clean Power 2030", "Forecast vs plan", "GW a year: forecast / plan needs", `End of ${rEnd ? rEnd.m.slice(0, 4) : ""}`], rows),
        "Clean Power 2030 Action Plan (DESNZ, December 2024), Table 1 ranges for Great Britain; wind is onshore and offshore together (27–29 + 43–50 GW). The forecast builds what the project pipeline is likely to deliver, not what the plan needs: "
        + `a consented project is counted at the share of recent consents that were built (since 2014, allowing for those still pending: onshore wind ${n0(100 * (on.p_build_consented || 0))}%, offshore ${n0(100 * (off.p_build_consented || 0))}%, solar ${n0(100 * (so.p_build_consented || 0))}%), `
        + "and consented and planned projects together are not built faster than the best year of the last ten (projects already under construction always proceed). "
        + "New nuclear follows the operators' schedules: Hinkley Point C from 2030, Sizewell C in the late 2030s, small modular reactors only once they have a site and contract, at 40%.");
    }
    const ca = P.capacity_assumptions || {};
    paper.append(section("Projects and capacity",
      p(`The project database holds ${fmt.big(d.counts.projects)} projects worldwide; Table ${tabN + 1} summarises GB. The forecast turns the GB pipeline into a capacity path (Figure ${figN + 1}): wind rises from about ${n0(drYear(y1, "wind_gw"))} GW in ${y1} to ${n0(drYear(+h10.a.slice(0, 4), "wind_gw"))} GW in ${h10.a.slice(0, 4)}, solar from ${n0(drYear(y1, "solar_gw"))} to ${n0(drYear(+h10.a.slice(0, 4), "solar_gw"))} GW, and nuclear moves from ${n0(drYear(y1, "nuclear_gw"), 1)} to ${n0(drYear(+h10.a.slice(0, 4), "nuclear_gw"), 1)} GW as AGR stations close and Hinkley Point C starts. `
        + "Probabilities and lead times come from the history of consented projects, by technology and size, capacity-weighted."),
      Object.keys(pj).length ? T(`${area} capacity by technology (MW)`, tbl(["Technology", "Operational", "Under construction", "Consented", "Planned", "Projects"],
        Object.entries(pj).sort((a, b) => b[1].op - a[1].op).map(([t, v]) => [t, n0(v.op), n0(v.cons), n0(v.cons_ok), n0(v.plan), n0(v.n)])),
        (area === "GB" ? "Great Britain: Northern Ireland is left out (it is in the all-island market). " : "The whole UK, including Northern Ireland. ")
        + "Renewables and batteries from the government's Renewable Energy Planning Database (REPD), gas and nuclear from Global Energy Monitor, merged so each project counts once. "
        + "Nuclear at net capacity (IAEA / World Nuclear Association). "
        + (Number.isFinite(solarAll) ? `Solar: REPD lists sites over 150 kW; the small-scale row is DESNZ's GB total (${n0(solarAll / 1000, 1)} GW, ${fmt.date(d.solar_all.d)}) less those sites. ` : "Solar: REPD lists sites over 150 kW only; rooftops are not included. ")
        + "Batteries: REPD records lag commissioning, so the operational figure is low (Table " + (tabN + 2) + " gives DESNZ's count). "
        + "Gas and oil: the power stations in DUKES Table 5.11, plus industrial CHP and small engines from Global Energy Monitor. Planned: applications awaiting a decision and announced projects. Retired, cancelled and shelved projects are not counted.") : null,
      auditRows.length && area === "GB" ? T(`Check against official statistics: GB operating capacity (MW)`,
        tbl(["Technology", "This database", `DUKES (${offDate})`, "Difference", "Why"], auditRows, "rtable-audit"),
        "DUKES Table 5.12 (installed capacity, all generators, Great Britain, end of year) and 5.16 (grid-scale batteries, UK). "
        + "This database is as of the latest update, so additions since the year end show as a positive difference. ⚑ more than 10% apart. "
        + (chp ? `Combined heat and power, all fuels: ${n0(chp.v)} MW in the UK (DUKES 5.15), counted within the rows above.` : "")) : null,
      benchmarkTable(),
      F(`GB low-carbon capacity in the central forecast (GW, end of year) and ${hasServed ? "the share of demand it meets (December)" : "low-carbon share of generation"}`, chart(220, { type: "bar",
        data: { labels: caps.map((r) => r.m.slice(0, 4)), datasets: [
          { label: "Wind", data: caps.map((r) => +r.wind_gw), backgroundColor: C.teal, stack: "c" },
          { label: "Solar", data: caps.map((r) => +r.solar_gw), backgroundColor: C.gold, stack: "c" },
          { label: "Nuclear", data: caps.map((r) => +r.nuclear_gw), backgroundColor: C.purple, stack: "c" },
          { type: "line", label: hasServed ? "Share of demand met by low-carbon output (%, right)" : "Low-carbon share (%, right)", data: caps.map((r) => 100 * (hasServed ? +r.lowcarbon_served : +r.lowcarbon)), borderColor: INK, yAxisID: "y2", pointRadius: 2 }] },
        options: { scales: { x: { stacked: true }, y: { stacked: true, title: { display: true, text: "GW" } },
          y2: { position: "right", min: 0, max: 100, grid: { display: false }, title: { display: true, text: "%" } } } } })),
      Object.keys(ca).length ? h("p", { class: "rnote" }, "Build assumptions: " + Object.entries(ca).slice(0, 4).map(([k, v]) =>
        `${k.replace("_", " ")}: ${typeof v === "object" ? Object.entries(v).filter(([, x]) => typeof x !== "object").slice(0, 4).map(([a, b]) => `${a.replace(/_/g, " ")} ${typeof b === "number" ? n0(b, 2) : b}`).join(", ") : v}`).join("; ") + ".") : null));

    // ------------------------------------------------------------------ 7 PESTEL
    if (pestel) {
      const CATS = ["Political", "Economic", "Social", "Technological", "Environmental", "Legal"];
      const pr = +String(pestel.run.as_of).slice(0, 4);
      const pys = pestel.totals.map((r) => +r.year);
      const cyv = (c, y) => { const r = pestel.cat_year.find((x) => x.category === c && +x.year === y); return r ? M.annualFromReal(+r.likely, y, pr) : 0; };
      const sh = pestel.run.meta?.shares || {};
      const score = (k, y) => { const s = pestel.scores.find((x) => x.item_key === k && +x.year === y); return s ? M.annualFromReal(+s.likely, y, pr) : NaN; };
      const top = CATS.map((c) => [c, pestel.items.filter((i) => i.category === c).slice(0, 2)]);
      paper.append(section("PESTEL analysis",
        p(`${pestel.run.summary} Category shares of the news: ${CATS.filter((c) => sh[c]).map((c) => `${c} ${n0(100 * sh[c].share)}% (${pestel.items.filter((i) => i.category === c).length} factors)`).join(", ")}. `
          + `The effects below are changes from the quantitative model, in ${unit}; risk factors widen the range and have no central effect.`),
        F("PESTEL effect on the UKPP forecast by category and year", chart(230, { type: "bar",
          data: { labels: pys.map(String), datasets: [
            ...CATS.map((c) => ({ label: c, data: pys.map((y) => cyv(c, y)), backgroundColor: CATC[c], stack: "p" })),
            { type: "line", label: "Total", data: pys.map((y) => pestelAdj(y)), borderColor: INK, borderWidth: 2, pointRadius: 2, stack: "t" }] },
          options: { scales: { x: { stacked: true }, y: { stacked: true, title: { display: true, text: unit } } } } })),
        T(`Leading factors in each category (effect in ${pys[0]}, ${unit})`, tbl(["Category", "Factor", "Weight", "News", `${pys[0]} effect`, "Assessment"],
          top.flatMap(([c, its]) => its.map((i, k) => [k ? "" : c, i.name, `${n0(i.weight)}%`, n0(i.n_articles), i.kind === "risk" ? "risk (range only)" : sgn(score(i.item_key, pys[0])), h("span", { class: "small" }, App.cleanText(i.rationale || ""))])), "rtable-pestel"), "Weight: share within its category (60% news, 40% the 2025 workbook's importance).")));
    }

    // ------------------------------------------------------------------ 8 scenarios
    const SC = { central: ["Central", C.blue], model_only: ["Model only (before PESTEL)", C.light], low_gas: ["Low gas", C.green], high_gas: ["High gas", C.orange], slow_build: ["Slow build-out", C.red], fast_build: ["Fast build-out", C.teal] };
    const annual = (rows) => { const by = {}; for (const r of rows) { const y = r.m.slice(0, 4); (by[y] = by[y] || { s: 0, n: 0 }); by[y].s += r.p50 * r.n; by[y].n += r.n; }
      return Object.fromEntries(Object.entries(by).filter(([, v]) => v.n >= 300).map(([y, v]) => [y, v.s / v.n])); };
    const AN = Object.fromEntries(Object.keys(SC).filter((k) => FM[k]).map((k) => [k, annual(FM[k])]));
    const ays = Object.keys(AN.central || {}).filter((y) => +y >= y1);
    paper.append(section("Scenarios",
      p(`Each scenario changes one assumption. Gas dominates: by ${ays[4] || ays[ays.length - 1]} the high-gas case is ${gbp((AN.high_gas || {})[ays[4]] - (AN.central || {})[ays[4]])} above the central case and the low-gas case ${gbp((AN.central || {})[ays[4]] - (AN.low_gas || {})[ays[4]])} below. The build-out matters more slowly, through the share of hours in which wind and solar rather than gas set the price.`),
      F(`Annual average price by scenario (${unit})`, chart(220, { type: "line", data: { labels: ays, datasets: Object.keys(AN).map((k) => ({
        label: SC[k][0], data: ays.map((y) => AN[k][y]), borderColor: SC[k][1], borderWidth: k === "central" ? 2.5 : 1.5, borderDash: k === "model_only" ? [6, 4] : [], pointRadius: 2 })) },
        options: { scales: { y: { title: { display: true, text: unit } } } } })),
      T(`Annual average by scenario (${unit})`, tbl(["Scenario", ...ays], Object.keys(AN).map((k) => [SC[k][0], ...ays.map((y) => gbp(AN[k][y]))])), "Model only: the forecast without the PESTEL adjustment.")));

    // ------------------------------------------------------------------ 9 other forecasts
    if (outlook && outlook.synthesis.length) {
      const or = outlook.meta.ref_year;
      const models = outlook.models.filter((m) => +m.latest && !["ACTUAL"].includes(m.code));
      const val = (code, y) => { const r = outlook.annual.find((a) => a.model_code === code && +a.y === y && (a.scenario === "central" || a.scenario === "forward")); return r ? M.annualFromReal(+r.v, y, or) : null; };
      const sy = outlook.synthesis.map((r) => +r.year);
      const short = (m) => m.name.replace(" (this system)", "").split(" (")[0];
      const OC = [C.blue, C.light, C.gold, C.teal, C.red, C.green, C.purple, C.orange];
      paper.append(section("Comparison with other forecasts",
        synOutside ? null : p(`No outside forecast is within ${outlook.meta.max_age_months || 12} months old, so the synthesis would only repeat UKPP's own forecast and is not shown. The older editions below are for reference.`),
        synOutside ? p(`${outlook.meta.status} The synthesis is the plain average of the models included (${(outlook.meta.included || []).length}); all figures are converted to ${M.mode === "real" ? `${ref} money` : "money of the day"} with ONS CPI.`) : null,
        F(`Annual GB baseload price by model and the synthesis (${unit})`, chart(230, { type: "line", data: { labels: sy.map(String), datasets: [
          ...models.map((m, i) => ({ label: short(m), data: sy.map((y) => val(m.code, y)), borderColor: OC[i % OC.length], borderWidth: m.code === "UKPP" ? 2.5 : 1.4, borderDash: m.kind === "own" ? [] : [5, 4], pointRadius: 1.5 })),
          ...(synOutside ? [{ label: "Synthesis", data: sy.map((y) => synYear[y]), borderColor: INK, borderWidth: 3, pointRadius: 2 }] : [])] },
          options: { scales: { y: { title: { display: true, text: unit } } } } })),
        T(`Annual averages by model (${unit})`, tbl(["Year", ...models.map(short), "Synthesis", "UKPP vs others"],
          outlook.synthesis.map((r) => [String(r.year), ...models.map((m) => gbp(val(m.code, +r.year))), gbp(synYear[+r.year]), `${pct(+r.deviation)}${+r.diverges ? " ⚑" : ""}`])),
          "⚑ UKPP differs from the other models' median by more than the 20% threshold. Older editions are flagged on the Synthesis page.")));
    }

    // ------------------------------------------------------------------ world context (IEA World Energy Outlook)
    const iea = d.iea || [];
    if (iea.length) {
      const IV = (sc, item, y) => { const r = iea.find((x) => x.scenario === sc && x.item === item && +x.year === y); return r ? +r.value : NaN; };
      const ed = Math.max(...iea.map((x) => +x.edition));
      const yNow = Math.max(...iea.filter((x) => x.scenario === "STEPS" && +x.year <= ed).map((x) => +x.year));
      const share = (sc, item, y) => IV(sc, item, y) / IV(sc, "GEN.TOTAL", y);
      const sw = (sc, y) => IV(sc, "CAP.SOLAR", y) + IV(sc, "CAP.WIND", y);
      const cols = [["STEPS", 2035], ["CPS", 2035], ["NZE", 2035], ["STEPS", 2050]];
      const rows = [
        ["World gas demand (EJ)", (sc, y) => n0(IV(sc, "TES.GAS", y))],
        ["Gas burned for power (EJ)", (sc, y) => n0(IV(sc, "POWER.GAS", y))],
        ["Gas share of electricity", (sc, y) => n0(100 * share(sc, "GEN.GAS", y)) + "%"],
        ["Renewable share of electricity", (sc, y) => n0(100 * share(sc, "GEN.RENEW", y)) + "%"],
        ["Solar and wind capacity (GW)", (sc, y) => n0(sw(sc, y))],
        ["Battery storage (GW)", (sc, y) => n0(IV(sc, "CAP.BATTERY", y))],
        ["CO2 per kWh of electricity (g)", (sc, y) => n0(IV(sc, "CO2.POWER_INTENSITY", y))]];
      const g0 = IV("STEPS", "TES.GAS", yNow), chg = (sc) => IV(sc, "TES.GAS", 2035) / g0 - 1;
      paper.append(section("World context: IEA World Energy Outlook",
        p(`The IEA's World Energy Outlook ${ed} sets out three paths for the world energy system. In the two based on policy (Stated Policies, STEPS, and Current Policies, CPS) world gas demand is still ${chg("STEPS") >= 0 ? "higher" : "lower"} in 2035 than in ${yNow} (${pct(chg("STEPS"))} and ${pct(chg("CPS"))}), so Europe keeps competing with Asia for LNG cargoes; only the Net Zero path (NZE) has it falling sharply (${pct(chg("NZE"))}). Solar and wind capacity more than doubles by 2035 in every path, and battery storage grows six- to elevenfold.`),
        T(`World energy indicators, ${yNow} and by scenario (IEA WEO ${ed})`, tbl(["", String(yNow), ...cols.map(([sc, y]) => `${y} ${sc}`)],
          rows.map(([label, f]) => [label, f("STEPS", yNow), ...cols.map(([sc, y]) => f(sc, y))])),
          "World totals, for context; not an input to the UKPP price model (the free dataset has no prices or GB detail). Source: IEA, World Energy Outlook.")));
    }

    // ------------------------------------------------------------------ 10 the forecast
    const hzChart = chart(260, { type: "line", data: { labels: cen.map((r) => mon(r.m)), datasets: [
      { label: "90%", data: cen.map((r) => r.p90), borderColor: "transparent", backgroundColor: C.band, fill: "+1", pointRadius: 0 },
      { label: "10%", data: cen.map((r) => r.p10), borderColor: "transparent", pointRadius: 0 },
      { label: "Central", data: cen.map((r) => r.p50), borderColor: C.blue, borderWidth: 2, pointRadius: 0 },
      ...(FM.model_only ? [{ label: "Model only", data: (FM.model_only || []).map((r) => r.p50), borderColor: C.light, borderDash: [6, 4], pointRadius: 0 }] : []),
      { label: "Horizon averages", data: cen.map((r) => { const x = HZ.find((z) => r.m >= z.a && r.m <= z.b); return x ? x.p50 : null; }), borderColor: C.orange, borderWidth: 2.5, pointRadius: 0, stepped: true }] },
      options: { plugins: { legend: { labels: { color: INK, filter: (i) => !["90%", "10%"].includes(i.text) } } }, scales: { x: { ticks: { maxTicksLimit: 12 } }, y: { title: { display: true, text: unit } } } } });
    const hzText = HZ.map((x) => {
      const adj = pestelAdj(x.cy);
      return h("li", {}, h("strong", {}, `${x.k} year${x.k > 1 ? "s" : ""} (${x.label}): ${gbp(x.p50)}/MWh`),
        `, range ${gbp(x.p10)}–${gbp(x.p90)}. `,
        x.k === 1 ? `The near term is still shaped by today's gas price and the short-term model's reading of recent prices, wind and interconnector flows. `
          : x.k <= 3 ? `Gas reverts towards its long-run level and the low-carbon share rises to about ${n0(100 * drYear(x.cy, "lowcarbon"))}%. `
          : `This is a structural view: about ${n0(drYear(x.cy, "wind_gw"))} GW of wind, ${n0(drYear(x.cy, "solar_gw"))} GW of solar and ${n0(drYear(x.cy, "nuclear_gw"), 1)} GW of nuclear, with gas near ${gbp(M.annualFromReal(drYear(x.cy, "gas_p50"), x.cy))}/MWh(th). `,
        Number.isFinite(adj) && Math.abs(adj) >= 0.5 ? `PESTEL contributes ${sgn(adj)}. ` : "",
        Number.isFinite(x.low) ? `Low/high gas: ${gbp(x.low)} / ${gbp(x.high)}. ` : "",
        Number.isFinite(x.syn) ? `Synthesis of all models for ${x.cy}: ${gbp(x.syn)}.` : "");
    });
    paper.append(section("The forecast: 1, 2, 3, 5 and 10 years",
      p(`Table ${tabN + 1} gives the average price expected over each 12-month period, in ${M.unit()}. The range is the average of the daily 10–90% bands, so it describes the typical spread within the period; the average for a whole year is less uncertain than any single day.`),
      short10.length ? h("p", { class: "rnote" }, `The ${short10.join(" and ")} figures need a forecast that reaches ${mon(HZ[HZ.length - 1].b)}; the current forecast run ends ${mon(cen.length ? cen[cen.length - 1].m : firstM)}. Press Update all data to rerun it.`) : null,
      T(`GB baseload forecast by horizon (${unit})`, tbl(["Horizon", "Period", "Central", "10–90% range", "Model only", "Low gas", "High gas", "Synthesis"],
        HZ.map((x) => [`${x.k} yr`, x.label, h("strong", {}, gbp(x.p50)), `${gbp(x.p10)}–${gbp(x.p90)}`, gbp(x.model), gbp(x.low), gbp(x.high), Number.isFinite(x.syn) ? gbp(x.syn) : "–"]))),
      F(`Monthly forecast to ${mon(cen.length ? cen[cen.length - 1].m : firstM)} with the 12-month horizon averages`, hzChart),
      h("ul", { class: "rlist" }, ...hzText),
      h("h3", {}, "Risks and limitations"),
      h("ul", { class: "rlist" },
        h("li", {}, "Gas is the dominant uncertainty. A renewed supply shock (the Strait of Hormuz, LNG outages, a cold winter in Europe) would put prices towards the top of the range; a faster LNG surplus towards the bottom."),
        h("li", {}, "Beyond the forward curve the long-term model assumes gas returns towards its recent real average, and the pipeline is built at historical rates; neither is guaranteed."),
        h("li", {}, "PESTEL scores are informed judgement from the news, not fitted estimates, and cannot be back-tested. The model-only figures show the forecast without them."),
        h("li", {}, "Carbon prices, forward curves and policy changes not in the project database are not modelled directly."))));

    // ------------------------------------------------------------------ appendix
    paper.append(section("Appendix: data sources and glossary",
      T("Data sources", tbl(["Source", "Publisher", "Series", "Latest data", "Licence"],
        [...d.sources.map((s) => [s.name, s.publisher || "", n0(s.n_series), s.last_date ? fmt.date(s.last_date) : "–", h("span", { class: "small" }, s.licence || "")]),
         ...((d.iea || []).length ? [["IEA World Energy Outlook, Annex A (World)", "International Energy Agency", "table",
           `${Math.max(...d.iea.map((x) => +x.edition))} edition`, h("span", { class: "small" }, "IEA free dataset; attribution required")]] : [])])),
      T("Glossary", tbl(["Term", "Meaning"], [
        ["Baseload price", "The average day-ahead price for delivery across all 24 hours (GB, £/MWh)."],
        ["SAP", "System Average Price of gas on the National Gas system, £/MWh thermal."],
        ["Low-carbon share", "Wind, solar and nuclear generation as a share of total generation."],
        ["10–90% range", "The model expects the outcome to fall inside this range 80% of the time."],
        ["Skill", "Reduction in average forecast error compared with a naive forecast, out of sample."],
        ["q-value", "A p-value adjusted for testing many drivers at once (false discovery rate)."],
        ["Real / nominal", "Real: today's money, adjusted with ONS CPI. Nominal: money of the day."],
        ["Synthesis", "The average of UKPP, the PESTEL workbook and other organisations' forecasts."]])),
      h("p", { class: "rdisc" }, "Third-party forecasts are licensed to the owner of this system and are shown for internal use only. This report is for information; it is not investment advice.")));

    // contents
    for (const [id, t] of sections) toc.append(h("li", {}, h("a", { href: `#${id}`, onclick: (e) => { e.preventDefault(); paper.querySelector("#" + id).scrollIntoView(); } }, t)));


    // ------------------------------------------------------------------ Word (.docx)
    function loadDocx() {
      if (window.docx) return Promise.resolve(window.docx);
      return new Promise((resolve, reject) => {
        const s = document.createElement("script");
        s.src = "assets/vendor/docx.iife.js?v=" + encodeURIComponent((App.BOOT && App.BOOT.version) || "1");
        s.onload = () => (window.docx ? resolve(window.docx) : reject(new Error("Word library did not load")));
        s.onerror = () => reject(new Error("Could not load assets/vendor/docx.iife.js"));
        document.head.appendChild(s);
      });
    }

    async function downloadWord(btn) {
      const label = btn ? btn.textContent : "";
      if (btn) { btn.disabled = true; btn.textContent = "Building Word file…"; }
      try {
        const D = await loadDocx();
        const blob = await D.Packer.toBlob(buildWord(D));
        const a = h("a", { href: URL.createObjectURL(blob), download: `UKPP_report_${asOf}.docx` });
        document.body.appendChild(a); a.click(); a.remove();
      } catch (e) {
        App.toast ? App.toast("Word export failed: " + e.message, "error") : alert("Word export failed: " + e.message);
      } finally {
        if (btn) { btn.disabled = false; btn.textContent = label; }
      }
    }

    function buildWord(D) {
      const FONT = "Calibri", INKW = "1D2433", MUTEDW = "5B6475", ACCENT = "2F5BEA", LINEW = "D5D9E0";
      const PAGE_W = 9638;                                   // A4 text width at 2 cm margins, twips
      const clean = (t) => (t || "").replace(/\s+/g, " ");
      // inline content -> runs (bold, italic, formula font), keeping the words exactly as on screen
      const runs = (node, st = {}) => {
        const out = [];
        node.childNodes.forEach((c) => {
          if (c.nodeType === 3) { const t = clean(c.textContent); if (t) out.push(new D.TextRun({ text: t, bold: st.b, italics: st.i, size: st.size, color: st.color, font: st.font || FONT })); return; }
          if (c.nodeType !== 1) return;
          const tag = c.tagName.toLowerCase(), cls = c.classList;
          if (tag === "br") { out.push(new D.TextRun({ break: 1 })); return; }
          const s2 = { ...st };
          if (tag === "strong" || tag === "b" || tag === "th") s2.b = true;
          if (tag === "em" || tag === "i") s2.i = true;
          if (cls.contains("rmath")) { s2.i = true; s2.font = "Cambria Math"; }
          if (cls.contains("muted") || cls.contains("small") || tag === "small") { s2.color = MUTEDW; s2.size = 18; }
          out.push(...runs(c, s2));
        });
        return out;
      };
      const para = (node, opt = {}) => new D.Paragraph({ children: runs(node, opt.st || {}), spacing: { after: opt.after ?? 120 }, ...opt.p });
      const textPara = (t, st = {}, p = {}) => new D.Paragraph({ children: [new D.TextRun({ text: t, font: FONT, ...st })], spacing: { after: 120 }, ...p });

      const image = (cv) => {
        const url = cv.toDataURL("image/png");
        const bin = atob(url.split(",")[1]); const bytes = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
        const w = 620, hgt = Math.round(w * (cv.height / Math.max(cv.width, 1)));
        return new D.Paragraph({ children: [new D.ImageRun({ type: "png", data: bytes, transformation: { width: w, height: hgt } })], spacing: { after: 60 } });
      };

      const table = (tb, opt = {}) => {
        const trs = [...tb.querySelectorAll("tr")];
        if (!trs.length) return null;
        // column widths from the layout on screen, so wide narrative columns stay wide
        const first = [...trs[0].children], totalPx = first.reduce((s, c) => s + (c.getBoundingClientRect().width || 1), 0) || 1;
        // at least 1.3 cm a column (years and category names must not wrap mid-word), then rescaled to the page
        const raw = first.map((c) => Math.max(740, PAGE_W * (c.getBoundingClientRect().width || 1) / totalPx));
        const k = PAGE_W / raw.reduce((x, y) => x + y, 0);
        const widths = raw.map((w) => Math.round(w * k));
        const border = { style: D.BorderStyle.SINGLE, size: 4, color: LINEW }, none = { style: D.BorderStyle.NONE, size: 0, color: "FFFFFF" };
        const rows = trs.map((tr) => {
          const head = tr.parentElement.tagName === "THEAD" || [...tr.children].every((c) => c.tagName === "TH") && !opt.meta;
          return new D.TableRow({ tableHeader: head, children: [...tr.children].map((c, j) => new D.TableCell({
            width: { size: widths[j] || widths[widths.length - 1], type: D.WidthType.DXA },
            margins: { top: 40, bottom: 40, left: 80, right: 80 },
            borders: { top: none, left: none, right: none, bottom: head ? { style: D.BorderStyle.SINGLE, size: 10, color: INKW } : border },
            children: [new D.Paragraph({ alignment: c.classList.contains("num") ? D.AlignmentType.RIGHT : D.AlignmentType.LEFT,
              children: runs(c, { size: 18, b: head || c.tagName === "TH" }) })] })) });
        });
        return new D.Table({ width: { size: PAGE_W, type: D.WidthType.DXA }, columnWidths: widths, rows });
      };

      const out = [];
      const walk = (node) => {
        node.childNodes.forEach((c) => {
          if (c.nodeType === 3) { const t = clean(c.textContent).trim(); if (t) out.push(textPara(t)); return; }
          if (c.nodeType !== 1) return;
          const tag = c.tagName.toLowerCase(), cls = c.classList;
          if (cls.contains("no-print")) return;
          if (tag === "h1") out.push(new D.Paragraph({ heading: D.HeadingLevel.TITLE, children: runs(c), spacing: { after: 160 } }));
          else if (tag === "h2") out.push(new D.Paragraph({ heading: D.HeadingLevel.HEADING_1, children: runs(c), pageBreakBefore: out.length > 0, spacing: { after: 160 } }));
          else if (tag === "h3") out.push(new D.Paragraph({ heading: D.HeadingLevel.HEADING_2, children: runs(c) }));
          else if (tag === "p") out.push(para(c, cls.contains("rnote") || cls.contains("rdisc") ? { st: { size: 18, color: MUTEDW } }
            : cls.contains("rsub") ? { st: { size: 26, color: MUTEDW }, after: 280 } : {}));
          else if (tag === "ul" || tag === "ol") {
            [...c.children].forEach((li, k) => out.push(new D.Paragraph({ children: [...(tag === "ol" ? [new D.TextRun({ text: `${k + 1}. `, font: FONT })] : []), ...runs(li)],
              bullet: tag === "ul" ? { level: 0 } : undefined, indent: tag === "ol" ? { left: 360 } : undefined, spacing: { after: 80 } })));
          }
          else if (tag === "table") { const t = table(c, { meta: cls.contains("rmeta") }); if (t) out.push(t, textPara("", {}, { spacing: { after: 60 } })); }
          else if (tag === "figure") {
            c.querySelectorAll("canvas").forEach((cv) => out.push(image(cv)));
            const cap = c.querySelector("figcaption");
            if (cap) out.push(para(cap, { st: { size: 18 }, after: 200 }));
          }
          else if (tag === "canvas") out.push(image(c));
          else if (cls.contains("rcap")) out.push(para(c, { st: { size: 19 }, after: 60, p: { keepNext: true } }));
          else if (cls.contains("rbrand")) out.push(textPara(c.textContent.trim().toUpperCase(), { bold: true, color: ACCENT, size: 20 }));
          else if (cls.contains("rkeys")) {
            const cells = [...c.children].map((k) => new D.TableCell({ width: { size: Math.round(PAGE_W / 4), type: D.WidthType.DXA },
              margins: { top: 80, bottom: 80, left: 100, right: 100 },
              borders: { top: { style: D.BorderStyle.SINGLE, size: 18, color: ACCENT }, left: { style: D.BorderStyle.SINGLE, size: 4, color: LINEW },
                         right: { style: D.BorderStyle.SINGLE, size: 4, color: LINEW }, bottom: { style: D.BorderStyle.SINGLE, size: 4, color: LINEW } },
              children: [...k.children].map((x) => new D.Paragraph({ children: runs(x, x.classList.contains("v") ? { b: true, size: 36 } : { size: 17, color: MUTEDW }) })) }));
            out.push(new D.Table({ width: { size: PAGE_W, type: D.WidthType.DXA }, columnWidths: cells.map(() => Math.round(PAGE_W / 4)),
              rows: [new D.TableRow({ children: cells })] }), textPara(""));
          }
          else walk(c);                                     // sections and other containers
        });
      };
      walk(paper);
      return new D.Document({
        creator: "UKPP", title: `GB Wholesale Power Price Outlook ${asOf}`, description: "UKPP report (editable copy)",
        styles: { default: { document: { run: { font: FONT, size: 21, color: INKW } } },
                  paragraphStyles: [
                    { id: "Title", name: "Title", basedOn: "Normal", next: "Normal", run: { font: FONT, size: 52, bold: true, color: INKW } },
                    { id: "Heading1", name: "Heading 1", basedOn: "Normal", next: "Normal", quickFormat: true,
                      run: { font: FONT, size: 32, bold: true, color: INKW },
                      paragraph: { spacing: { before: 120, after: 160 }, border: { bottom: { style: D.BorderStyle.SINGLE, size: 12, color: ACCENT, space: 4 } } } },
                    { id: "Heading2", name: "Heading 2", basedOn: "Normal", next: "Normal", quickFormat: true,
                      run: { font: FONT, size: 25, bold: true, color: INKW }, paragraph: { spacing: { before: 200, after: 80 } } }] },
        sections: [{
          properties: { page: { size: { width: 11906, height: 16838 }, margin: { top: 1134, bottom: 1134, left: 1134, right: 1134 } } },
          footers: { default: new D.Footer({ children: [new D.Paragraph({ alignment: D.AlignmentType.RIGHT,
            children: [new D.TextRun({ text: `UKPP · GB Wholesale Power Price Outlook · ${asOf} · page `, size: 16, color: MUTEDW }),
                       new D.TextRun({ children: [D.PageNumber.CURRENT], size: 16, color: MUTEDW })] })] }) },
          children: out }],
      });
    }
    // ------------------------------------------------------------------ export
    function downloadHtml() {
      const clone = paper.cloneNode(true);
      const src = paper.querySelectorAll("canvas"), dst = clone.querySelectorAll("canvas");
      src.forEach((c, i) => { const img = document.createElement("img"); img.src = c.toDataURL("image/png"); img.style.width = "100%"; dst[i].replaceWith(img); });
      const css = [...document.styleSheets].map((s) => { try { return [...s.cssRules].map((r) => r.cssText).filter((t) => /\.r[a-z]|\.report|@page/.test(t)).join("\n"); } catch (e) { return ""; } }).join("\n");
      const html = `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>GB Power Price Outlook ${asOf}</title><style>body{margin:0;background:#eef0f4;font-family:Inter,system-ui,sans-serif}${css}</style></head><body>${clone.outerHTML}</body></html>`;
      const a = h("a", { href: URL.createObjectURL(new Blob([html], { type: "text/html" })), download: `UKPP_report_${asOf}.html` });
      document.body.appendChild(a); a.click(); a.remove();
    }
  },
});
