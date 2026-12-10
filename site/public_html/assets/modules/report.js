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
      const lg = o.plugins.legend || {};
      o.plugins.legend = Object.assign({}, lg, { labels: Object.assign({ color: INK, boxWidth: 10, boxHeight: 10, font: { size: 10 } }, lg.labels || {}) });
      for (const ax of Object.values(o.scales || {})) {
        ax.ticks = Object.assign({ color: MUTED, font: { size: 10 } }, ax.ticks || {});
        ax.grid = Object.assign({ color: LINE }, ax.grid || {});
        if (ax.title) ax.title = Object.assign({ color: MUTED, font: { size: 10 } }, ax.title);
      }
      const panel = App.readout(cfg);                     // hover details below the chart (hidden when printed)
      requestAnimationFrame(() => charts.push(new Chart(cv, cfg)));
      return panel ? h("div", {}, box, panel) : box;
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

    // Conclusions cards: per horizon, the synthesis of all models in large type, then how far UKPP's own forecast
    // (central, with PESTEL) suggests the annual average could go. rows: [{k, label, syn, p50}] in one money basis.
    const concCards = (rows) => h("div", { class: "rkeys rconc" }, ...rows.map((x) => {
      const both = Number.isFinite(x.syn) && Number.isFinite(x.p50);
      const same = both && gbp(x.p50) === gbp(x.syn);       // equal to the pound: "as high/low as" would read oddly
      const up = both ? x.p50 > x.syn : null;
      return h("div", {},
        h("div", { class: "k" }, `${x.k} year${x.k > 1 ? "s" : ""}: ${x.label}`),
        h("div", { class: "v" }, Number.isFinite(x.syn) ? gbp(x.syn) : "–", h("small", {}, " /MWh")),
        h("div", { class: "s" }, Number.isFinite(x.syn) ? "Synthesis of all models" : "No synthesis for this period"),
        h("div", { class: "s" }, same ? "UKPP's own forecast agrees with the synthesis:"
          : `UKPP suggests a significant chance that this annual average could go as ${up === false ? "low" : "high"} as:`),
        h("div", { class: "u" }, Number.isFinite(x.p50) ? gbp(x.p50) : "–", h("small", {}, " /MWh (UKPP with PESTEL)")));
    }));

    // ------------------------------------------------------------------ header page
    const h1 = HZ[0], h5 = HZ[3], h10 = HZ[4];
    const longDate = (ds) => fmt.date(ds);              // dd-mm-yyyy, like every date in the portal
    paper.append(h("section", { class: "rcover" },
      h("div", { class: "rbrand" }, "UK Power Prices (UKPP)"),
      h("h1", {}, "Synthesis report on the possible future of UK Power Pricing"),
      h("p", { class: "rsub" }, `A review of the Great Britain wholesale power market, how the UKPP model works, and its forecast of the day-ahead baseload price to ${mon(addM(firstM, 119))}`),
      h("table", { class: "rmeta" }, h("tbody", {},
        ...[["Author", "Prof Phil Hart"], ["Date", longDate(d.generated_at.slice(0, 10))], ["Prices up to", longDate(asOf)]]
          .map(([k, v]) => h("tr", {}, h("th", {}, k), h("td", {}, v))))),
      h("p", { class: "rdisc" }, "Prepared with the UKPP model from public and licensed data. A forecast is a range of possible outcomes, not a promise. The section on risks and limitations explains what the model cannot see.")));

    // ------------------------------------------------------------------ summary of results, in real and in nominal money
    // the cards and criteria table are drawn twice, once in each money basis; the rest of the report follows the
    // basis chosen on screen
    const modeNow = M.mode;
    const summaryFor = (md) => {
      M.set(md);
      const cenM = d.forecast.monthly.filter((r) => r.scenario === "central")
        .map((r) => ({ m: r.m, n: +r.n, p10: M.fromReal(+r.p10, r.m + "-15"), p50: M.fromReal(+r.p50, r.m + "-15"), p90: M.fromReal(+r.p90, r.m + "-15") }));
      const lastD = d.market.daily.length ? d.market.daily[d.market.daily.length - 1] : null;
      const last = lastD ? M.fromNominal(+lastD.v, lastD.d) : NaN;
      const w = (k) => { const a = addM(firstM, 12 * (k - 1)), b = addM(a, 11);
        return { label: `${mon(a)} to ${mon(b)}`, p10: windowAvg(cenM, a, b, "p10"), p50: windowAvg(cenM, a, b, "p50"), p90: windowAvg(cenM, a, b, "p90") }; };
      const synM = Object.fromEntries((outlook && synOutside ? outlook.synthesis : [])
        .map((r) => [+r.year, M.annualFromReal(+r.synthesis, r.year, outlook.meta.ref_year)]));
      const conc = [1, 2, 3, 5, 10].map((k) => { const a = addM(firstM, 12 * (k - 1)), b = addM(a, 11), cy = +addM(a, 6).slice(0, 4);
        return { k, label: `${mon(a)} – ${mon(b)}`, p50: windowAvg(cenM, a, b, "p50"), syn: synM[cy] }; });
      return { md, last, y1: w(1), y5: w(5), y10: w(10), conc, unit: M.perMWh(), refYear: M.refYear ? M.refYear() : ref,
        money: md === "real" ? `Real £ of ${M.refYear ? M.refYear() : ref}, adjusted for inflation with the Office for National Statistics (ONS) Consumer Prices Index (CPI)`
          : "Nominal £, the money of each day, using the ONS Consumer Prices Index (CPI) to date and then 2% inflation a year" };
    };
    const SUM = [summaryFor("real"), summaryFor("nominal")];
    M.set(modeNow);
    const sumBlock = (s) => [
      h("h3", {}, s.md === "real" ? `UKPP forecasts in real terms (${s.refYear} money, adjusted for inflation)` : "UKPP forecasts in nominal terms (money of the day)"),
      h("div", { class: "rkeys" },
        ...[["Last price (actual)", gbp(s.last), fmt.date(asOf)], ["UKPP forecast, next 12 months", gbp(s.y1.p50), `range ${gbp(s.y1.p10)} to ${gbp(s.y1.p90)}`],
            ["UKPP forecast, year 5", gbp(s.y5.p50), s.y5.label], ["UKPP forecast, year 10", gbp(s.y10.p50), s.y10.label]]
          .map(([k, v, sub]) => h("div", {}, h("div", { class: "k" }, k), h("div", { class: "v" }, v, h("small", {}, " /MWh")), h("div", { class: "s" }, sub)))),
      h("p", { class: "rnote" }, s.money + ".")];
    paper.append(h("section", { class: "rsec rsumsec" }, h("h2", {}, "Summary of results"),
      p(h("strong", {}, "The forecasts on this page come from the UKPP model. "),
        "Each is UKPP's central forecast, including its PESTEL review, of the average GB day-ahead baseload price over the period, in pounds per megawatt-hour (£/MWh); only the last price is an actual outcome. "
        + "The range is the central 80% band, between the 10th and 90th percentiles."),
      ...sumBlock(SUM[0]), ...sumBlock(SUM[1]),
      h("h3", {}, "Conclusions: UKPP against the synthesis of all models"),
      h("p", { class: "rnote" }, h("strong", {}, `Shown in real ${SUM[0].refYear} £ (adjusted for inflation). `),
        "For each period the large figure is the synthesis of all the models compared in this report; below it is how far UKPP's own forecast suggests the annual average could go."),
      concCards(SUM[0].conc),
      h("table", { class: "rmeta rsummeta" }, h("tbody", {},
        ...[["Prices up to", fmt.date(asOf)],
            ["Forecast run", `${fmt.date(d.forecast.run.started_at.slice(0, 10))} (run ${d.forecast.run.id})`],
            ["Prepared", `${fmt.date(d.generated_at.slice(0, 10))} (${d.generated_at.slice(11)} UTC)`],
            ["Data", `${fmt.big(d.counts.series)} data series, ${fmt.big(d.counts.observations)} observations and ${fmt.big(d.counts.projects)} projects`]]
          .map(([k, v]) => h("tr", {}, h("th", {}, k), h("td", {}, v))))),
      h("p", { class: "rnote" }, h("strong", {}, `The rest of this report is in ${modeNow === "real" ? `real terms (${ref} money)` : "nominal terms (money of the day)"}, as selected when it was produced. `),
        "Switch between real and nominal at the top of the report page and produce it again for the other basis.")));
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
    const what = hasServed ? "the share of demand met by wind, solar and nuclear power" : "the low-carbon share of generation";
    const lcMove = !(Number.isFinite(lc1) && Number.isFinite(lc10)) ? "" : Math.abs(lc10 - lc1) < 0.01
      ? `${what}, which stays near ${n0(100 * lc1)}%`
      : `${what}, which ${lc10 > lc1 ? "rises" : "falls"} from about ${n0(100 * lc1)}% in ${y1} to ${n0(100 * lc10)}% in ${yLC}`
        + (lc10 > lc1 ? " as more wind, solar and new nuclear are built" : " as demand grows faster than low-carbon supply")
        + (hasServed && Number.isFinite(sur10) && sur10 >= 0.01 ? `. By then there is more low-carbon output than demand in ${n0(100 * sur10)}% of half-hours, and that surplus is exported, stored or switched off rather than counted` : "")
        + (!hasServed && lc10 >= lcCeil - 0.005 ? `. This is the most the model allows, because beyond it extra wind and solar mostly produce surplus hours` : "");
    const yP = pestel ? Math.min(y1 + 4, Math.max(...pestel.totals.map((r) => +r.year))) : null;
    const gas1 = M.annualFromReal(drYear(y1, "gas_p50"), y1), yL = Math.min(+h10.a.slice(0, 4), Math.max(...dr.map((r) => +r.m.slice(0, 4))));
    const gasL = M.annualFromReal(drYear(yL, "gas_p50"), yL);
    const synStatus = outlook ? outlook.meta.status : null;
    const chg = h1.p50 / lastPrice - 1;
    paper.append(section("Executive summary",
      p(`The Great Britain (GB) day-ahead baseload power price last settled at ${gbp(lastPrice)} per megawatt-hour (MWh) on ${fmt.date(asOf)}. Over the last 30 days it averaged ${gbp(last30)}`
        + (Number.isFinite(yearAgo) ? `, compared with ${gbp(yearAgo)} a year earlier, a change of ${pct(last30 / yearAgo - 1)}.` : ".")
        + (topPestel ? ` Much of the recent energy news has been about "${topPestel.name}", with ${n0(topPestel.n_articles)} articles in the last ${pestel.run.meta?.window_days || 400} days. That matters for power because gas-fired power stations set the GB price in most hours.` : "")),
      p(`The central forecast is an average of ${gbp(h1.p50)}/MWh over the next 12 months, ${chg >= 0 ? "up" : "down"} ${pct(Math.abs(chg))} on the last price. It then moves to ${gbp(HZ[2].p50)} in year 3, ${gbp(h5.p50)} in year 5 and ${gbp(h10.p50)} in year 10. `
        + `Gas is the main influence. The model expects the gas price to move from about ${gbp(gas1)} to ${gbp(gasL)} per MWh of gas${(P.gas_anchor || {}).months ? ", following market and forecasters' prices at first and then returning towards its long-run level" : " as it returns towards its long-run level"}.`
        + (lcMove ? ` The other main influence is ${lcMove}.` : "")),
      p(pestel ? `Some influences cannot be captured by the numbers alone. We assess these through a PESTEL review (political, economic, social, technological, environmental and legal factors). It adds ${sgn(pestelAdj(y1))}/MWh in ${y1} and ${sgn(pestelAdj(yP))}/MWh by ${yP}. ` : "",
        synStatus ? `Compared with other forecasters, ${synStatus.charAt(0).toLowerCase()}${synStatus.slice(1)}` : ""),
      p(`The uncertainty is wide. For the next 12 months the central 80% range (between the 10th and 90th percentiles) is ${gbp(h1.p10)} to ${gbp(h1.p90)}/MWh, and in year 10 it is ${gbp(h10.p10)} to ${gbp(h10.p90)}. Gas is the main source of that uncertainty. In year 5 the low-gas and high-gas scenarios give ${gbp(h5.low)} and ${gbp(h5.high)}.`),
      T(`Forecast summary (${unit})`, tbl(["Horizon", "Period", "Central", "10–90% range", "Synthesis of all models"],
        HZ.map((x) => [`${x.k} year${x.k > 1 ? "s" : ""}`, x.label, gbp(x.p50), `${gbp(x.p10)} to ${gbp(x.p90)}`, Number.isFinite(x.syn) ? h("strong", {}, `${gbp(x.syn)} (${x.cy})`) : "–"]))),
      F(`GB baseload price, actual monthly average and forecast (central, with the 10–90% range), ${unit}`, chart(260, {
        type: "line", data: { labels: [...hist.filter((r) => r.m >= addM(firstM, -48)).map((r) => r.m), ...cen.filter((r) => r.m >= firstM).map((r) => r.m)].map(mon),
          datasets: (() => { const hm = hist.filter((r) => r.m >= addM(firstM, -48)); const pad = hm.map(() => null); const fc = cen.filter((r) => r.m >= firstM);
            return [{ label: "Actual", data: [...hm.map((r) => r.mean), ...fc.map(() => null)], borderColor: INK, borderWidth: 1.6, pointRadius: 0 },
              { label: "90%", data: [...pad, ...fc.map((r) => r.p90)], borderColor: "transparent", backgroundColor: C.band, fill: "+1", pointRadius: 0 },
              { label: "10%", data: [...pad, ...fc.map((r) => r.p10)], borderColor: "transparent", pointRadius: 0 },
              { label: "Central forecast", data: [...pad, ...fc.map((r) => r.p50)], borderColor: C.blue, borderWidth: 2, pointRadius: 0 }]; })() },
        options: { plugins: { legend: { labels: { color: INK, filter: (i) => !["90%", "10%"].includes(i.text) } } }, scales: { x: { ticks: { maxTicksLimit: 14 } }, y: { title: { display: true, text: unit } } } } }))));

    // ------------------------------------------------------------------ 2 recent history and current situation
    const histFrom = addM(asOf.slice(0, 7), -59);                    // the last five years, by month
    const dly5 = daily.filter((x) => x.d.slice(0, 7) >= histFrom);
    const hm5 = hist.filter((r) => r.m >= histFrom);
    const years = [...new Set(dly5.map((x) => x.d.slice(0, 4)))];
    const SPIKE = 150;                                                // a shock-regime day, £/MWh in the chosen money
    const ystats = years.map((y) => { const v = dly5.filter((x) => x.d.startsWith(y)).map((x) => x.v); const mu = avg(v);
      return { y, part: y === years[0] || y === asOf.slice(0, 4), mean: mu, sd: Math.sqrt(avg(v.map((x) => (x - mu) ** 2))), p10: quant(v, 0.1), p90: quant(v, 0.9),
        mn: Math.min(...v), mx: Math.max(...v), spikes: v.filter((x) => x > SPIKE).length, n: v.length }; });
    const pairs = hm5.filter((r) => gasM[r.m] !== undefined).map((r) => [gasM[r.m], r.mean]);
    const corrPG = (() => { const xs = pairs.map((x) => x[0]), ys = pairs.map((x) => x[1]), mx = avg(xs), my = avg(ys);
      const sxy = xs.reduce((s, x, i) => s + (x - mx) * (ys[i] - my), 0); return sxy / Math.sqrt(xs.reduce((s, x) => s + (x - mx) ** 2, 0) * ys.reduce((s, y) => s + (y - my) ** 2, 0)); })();
    const ws = Object.entries(windShare).filter(([m]) => m >= addM(firstM, -12)).map(([, v]) => v);
    // volatility: the spread of daily prices within each month
    const vol5 = hm5.map((r) => { const v = dly5.filter((x) => x.d.startsWith(r.m)).map((x) => x.v); const mu = avg(v); return { m: r.m, sd: v.length > 10 ? Math.sqrt(avg(v.map((x) => (x - mu) ** 2))) : null }; });
    const peak = hm5.reduce((a, r) => (r.mean > (a ? a.mean : -Infinity) ? r : a), null);
    const low = hm5.reduce((a, r) => (r.mean < (a ? a.mean : Infinity) ? r : a), null);
    const volOf = (a, b) => avg(vol5.filter((r) => r.sd !== null && r.m >= a && r.m <= b).map((r) => r.sd));
    const volCrisis = volOf("2021-07", "2022-12"), volNow = volOf(addM(asOf.slice(0, 7), -11), asOf.slice(0, 7));
    const ym = (y) => ystats.find((s) => s.y === String(y));
    const has = (y) => !!ym(y);
    const story = [];
    if (has(2021)) story.push(`In 2021 gas supplies tightened as economies reopened after the COVID-19 pandemic and European gas storage went into the winter low. The GB power price averaged ${gbp(ym(2021).mean)}/MWh that year.`);
    if (has(2022)) story.push(`Russia's invasion of Ukraine in February 2022 cut pipeline gas to Europe and turned a tight market into a crisis. GB power averaged ${gbp(ym(2022).mean)}/MWh in 2022${peak ? `, with the highest monthly average of the period, ${gbp(peak.mean)}, in ${mon(peak.m)}` : ""}.`);
    if (has(2023) && has(2024)) story.push(`During 2023 and 2024 more liquefied natural gas (LNG) arrived by sea, Europe used less gas and storage was refilled. Prices fell back to ${gbp(ym(2023).mean)} and ${gbp(ym(2024).mean)}/MWh, still well above their level before 2021.`);
    const recent = ystats.filter((s) => +s.y >= 2025);
    if (recent.length) story.push(`Since then the price has averaged ${recent.map((s) => `${gbp(s.mean)}/MWh in ${s.y}${s.y === asOf.slice(0, 4) ? " so far" : ""}`).join(" and ")}, and the last 30 days averaged ${gbp(last30)}.`
      + (topPestel ? ` The energy news over the last year has been dominated by "${topPestel.name}", which acts mainly through the price of gas.` : ""));
    paper.append(section("Recent history and current situation",
      p(`This section looks back over the last five years, from ${mon(histFrom)} to ${mon(asOf.slice(0, 7))}. Prices are shown in ${M.unit()}. Over this period the GB market has moved from a calm, gas-led market into a regime of shocks, and it has not fully returned.`),
      ...story.map((t) => p(t)),
      h("h3", {}, "What drives the price"),
      p(`Gas is the main driver. Over these five years the monthly power price and the monthly gas price (the System Average Price, or SAP) have moved together with a correlation of ${n0(corrPG, 2)}, where 1 would be a perfect match. When a gas-fired power station sets the price, the power price is roughly the gas price divided by the plant's efficiency of about 50%, plus the cost of its carbon emissions.`
        + (ws.length ? ` Wind is the second driver. It supplied ${n0(avg(ws), 0)}% of generation over the last 12 months, and windy weeks pull the price well below the level that gas would set.` : "")
        + " Demand, imports over the interconnectors to Europe and the availability of nuclear stations make up most of the rest."),
      h("h3", {}, "Volatility and shocks"),
      p(`Prices have become far more volatile. In the gas crisis of 2021 and 2022 daily prices typically varied by ${gbp(volCrisis)}/MWh around their monthly average, compared with ${gbp(volNow)}/MWh over the last 12 months. `
        + `The number of days above ${gbp(SPIKE)}/MWh shows the same pattern: ${ystats.map((s) => `${n0(s.spikes)} in ${s.y}${s.part ? " (part year)" : ""}`).join(", ")}.`
        + (low ? ` The lowest monthly average of the period was ${gbp(low.mean)} in ${mon(low.m)}.` : "")),
      F(`Monthly average baseload price with the range of daily prices in each month, and the gas price (SAP), last five years (${unit})`, chart(240, {
        type: "line", data: { labels: hm5.map((r) => mon(r.m)), datasets: [
          { label: "Monthly max", data: hm5.map((r) => r.mx), borderColor: "transparent", backgroundColor: "rgba(29,36,51,.08)", fill: "+1", pointRadius: 0 },
          { label: "Monthly min", data: hm5.map((r) => r.mn), borderColor: "transparent", pointRadius: 0 },
          { label: "Power (monthly average)", data: hm5.map((r) => r.mean), borderColor: INK, borderWidth: 1.6, pointRadius: 0 },
          { label: "Gas price, SAP (£ per MWh of gas)", data: hm5.map((r) => gasM[r.m] ?? null), borderColor: C.orange, borderWidth: 1.4, pointRadius: 0, yAxisID: "y" }] },
        options: { plugins: { legend: { labels: { color: INK, filter: (i) => !i.text.startsWith("Monthly m") } } }, scales: { x: { ticks: { maxTicksLimit: 12 } }, y: { title: { display: true, text: unit } } } } })),
      F(`Volatility: how far daily prices varied around their monthly average (standard deviation, ${unit})`, chart(180, {
        type: "bar", data: { labels: vol5.map((r) => mon(r.m)), datasets: [{ label: "Standard deviation of daily prices", data: vol5.map((r) => r.sd),
          backgroundColor: vol5.map((r) => (r.m >= "2021-07" && r.m <= "2022-12" ? C.orange : C.teal)) }] },
        options: { plugins: { legend: { display: false } }, scales: { x: { ticks: { maxTicksLimit: 12 } }, y: { title: { display: true, text: unit } } } } }),
        "Orange: the 2021 to 2022 gas crisis."),
      T(`Daily GB baseload price by year, last five years (${unit})`, tbl(["Year", "Average", "Spread (std dev)", "10th percentile", "90th percentile", "Lowest", "Highest", `Days above ${gbp(SPIKE)}`, "Days"],
        ystats.map((s) => [s.y + (s.part ? " (part)" : ""), gbp(s.mean), n0(s.sd), gbp(s.p10), gbp(s.p90), gbp(s.mn), gbp(s.mx), n0(s.spikes), n0(s.n)])))));

    // ------------------------------------------------------------------ 3 methodology
    const fu = P.fundamentals || {}, prm = fu.params || {};
    const sk = d.forecast.skill.filter((r) => r.model === "short" || r.model === "long")
      .map((r) => ({ ...r, h: +r.horizon_days, skill: +r.skill, cov: +r.coverage80 }));
    const sks = sk.filter((r) => r.model === "short" && Number.isFinite(r.skill)), skl = sk.filter((r) => r.model === "long" && Number.isFinite(r.skill));
    const skillRange = sks.length ? [Math.min(...sks.map((r) => r.skill)), Math.max(...sks.map((r) => r.skill))] : null;
    const sk24 = skl.find((r) => r.h >= 700 && r.h <= 760);
    const hr = P.hourly || {};
    paper.append(section("Methodology",
      p("UKPP uses two forecasting models joined together, a review of the factors that the numbers cannot capture, and a comparison with other organisations' forecasts. Every input is dated by when it was published, so the model is only ever tested with information that was available at the time."),
      h("h3", {}, "The next three months"),
      p("For the first 90 days a set of statistical models, one for each forecast horizon, learns from the last ten years how today's price, gas, wind, demand, flows over the interconnectors to Europe, gas storage and the news tend to move the price. Their range of uncertainty comes from how far wrong they have been in the past, scaled up when the market is volatile."),
      h("h3", {}, "Months to ten years ahead"),
      p(`Beyond 90 days the forecast is built from the fundamentals of supply and demand. ${P.long_model === "hourly"
        ? `For every half-hour the model works out how much demand is left after wind, solar and nuclear output (the residual demand), and how the market has priced that residual demand at different gas and carbon prices. It was fitted on ${fmt.big(hr.n_halfhours || 0)} half-hours since ${String((hr.sample || ["2019"])[0]).slice(0, 4)} and explains ${n0(100 * (hr.r2_month || 0), 0)}% of the movement in monthly prices.`
        : `A monthly model links the price to the cost of gas${fu.carbon ? " and carbon" : ""} and the share of power from wind, solar and nuclear. It explains ${n0(100 * (fu.r2 || 0), 0)}% of the movement in monthly prices over ${fu.n || "–"} months.`}`),
      p(`Future capacity comes from the project database. Each project counts only at the rate at which similar projects have actually been built in the past, so the forecast does not assume that every plan goes ahead. Demand ${(P.demand || {}).index_end ? `follows the National Energy System Operator's (NESO) Future Energy Scenarios and is ${n0(100 * ((P.demand || {}).index_end - 1), 0)}% higher by the end of the forecast` : `grows ${n0(100 * (P.demand_growth || 0.01), 1)}% a year`}. `
        + `Gas follows ${(P.gas_anchor || {}).months ? "market prices or other forecasters' views at first, then" : ""} returns gradually towards its long-run level of about ${gbp(fu.gas_long_run)} per MWh of gas. ${(P.carbon || {}).included ? `Carbon is costed at the UK Emissions Trading Scheme (ETS) price plus the Carbon Price Support, about £${n0((P.carbon || {}).gbp_per_t || (P.carbon || {}).gbp_per_t_now, 0)} a tonne. ` : ""}`
        + "The model runs 2,000 possible futures and reports the middle one and the 10th and 90th percentiles. Between 45 and 90 days the forecast moves gradually from the short-term to the long-term model."),
      h("h3", {}, "Outside factors and other forecasts"),
      p("Each update reads the latest energy news and links it to political, economic, social, technological, environmental and legal (PESTEL) factors. The UKPP model, which is AI-assisted, scores how each factor would change the price compared with the numbers alone. The total is added to the long-term forecast and is capped at 35% of the price. Separately, other organisations' forecasts are converted to the same money basis and averaged with ours to give a synthesis."),
      h("h3", {}, "How we know it works"),
      p(`Each model is tested on past periods using only the data that was available at the time. ${skillRange ? `Over the last ten years the short-term models were between ${pct(skillRange[0]).replace("+", "")} and ${pct(skillRange[1]).replace("+", "")} more accurate than simply assuming no change in price. ` : ""}`
        + `${sk24 ? `At two years ahead the long-term model was ${pct(sk24.skill).replace("+", "")} more accurate than the recent average price. ` : ""}`
        + `The correlation and forecasting tests of the drivers allow for the many comparisons made, so chance results are not reported as findings.`),
      T("Key model parameters", tbl(["Parameter", "Value"], [
        ["Long-term model in use", P.long_model === "hourly" ? "Half-hourly residual demand model" : "Monthly regression"],
        ["Share of monthly price movement explained (R²)", P.long_model === "hourly" ? `${n0(hr.r2_month, 2)} (half-hourly ${n0(hr.r2_halfhour, 2)})` : `${n0(fu.r2, 2)} on ${fu.n || "–"} months`],
        ["Gas long-run level and last month", `${gbp(fu.gas_long_run)} and ${gbp(fu.last_gas)} per MWh of gas`],
        ["Gas persistence (monthly) and shock size", `${n0(fu.phi_g, 3)} and ${n0(fu.sd_g, 3)} (log)`],
        ["Leftover error persistence and size", `${n0(fu.phi_e, 2)} and ${gbp(fu.sd_e, 1)}/MWh`],
        ["Move from short-term to long-term model", `between day ${(P.blend_days || [45, 90]).join(" and day ")}`],
        ["Demand", (P.demand || {}).source || `${n0(100 * (P.demand_growth || 0), 1)}% a year`],
        ["Gas path at first", (P.gas_anchor || {}).source || "none"],
        ["PESTEL review in the forecast", P.pestel && P.pestel.included ? `yes (run of ${fmt.date(P.pestel.as_of)})` : "no"]].map((r) => [r[0], r[1]])))));
    const gc = d.drivers.granger_counts || {};
    // ------------------------------------------------------------------ 5 key drivers
    const corr = d.drivers.correlations, gr = d.drivers.granger;
    const tfName = { diff: "daily change", anom: "seasonal anomaly", yoy: "year-on-year", level: "level" };
    paper.append(section("Key drivers",
      p(corr.length ? `The strongest relationships with the GB price (Table ${tabN + 1}) are with ${corr.slice(0, 3).map((r) => `${r.name} (r = ${n0(r.pearson_r, 2)})`).join(", ")}. Here r is the correlation, which runs from −1 to 1, and a positive value means the price tends to rise with the driver. `
        + `A correlation shows that two things move together, not that one causes the other. Table ${tabN + 2} lists the drivers that also help to forecast the price, tested with Granger tests, which ask whether a driver's past improves a forecast of the price.` : "The correlation scan has not been run yet."),
      corr.length ? T("Strongest significant correlations with the GB baseload price (full sample)", tbl(["Driver", "Measured as", "Lead (days)", "r", "Effective sample", "q-value"],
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
        "The plan figures are the Table 1 ranges for Great Britain in the government's Clean Power 2030 Action Plan (Department for Energy Security and Net Zero, DESNZ, December 2024). Wind is onshore and offshore together (27–29 plus 43–50 GW). "
        + "The forecast builds what the project pipeline is likely to deliver, not what the plan needs. "
        + `A consented project is counted at the share of recent consents that were built, which since 2014 is ${n0(100 * (on.p_build_consented || 0))}% for onshore wind, ${n0(100 * (off.p_build_consented || 0))}% for offshore wind and ${n0(100 * (so.p_build_consented || 0))}% for solar, allowing for projects still pending. `
        + "Consented and planned projects together are not built faster than the best year of the last ten, although projects already under construction always go ahead. "
        + "New nuclear follows the operators' schedules, with Hinkley Point C from 2030 and Sizewell C in the late 2030s. Small modular reactors count at 40% and only once they have a site and a contract.");
    }
    const ca = P.capacity_assumptions || {};
    // plain-English note under Figure 4: where each technology's projects come from, the record build year that caps
    // the pace, and what is already under construction
    function buildNote() {
      const SRC = { 6: "the Renewable Energy Planning Database (REPD)", 16: "Global Energy Monitor's Global Nuclear Power Tracker" };
      const NAME = { wind: "wind", solar: "solar", nuclear: "nuclear", storage: "battery storage" };
      const list = (xs) => (xs.length > 1 ? `${xs.slice(0, -1).join(", ")} and ${xs[xs.length - 1]}` : xs[0] || "");
      const rows = Object.entries(ca).filter(([k, v]) => NAME[k] && v && typeof v === "object").map(([k, v]) => ({ k, name: NAME[k], v }));
      if (!rows.length) return "";
      const out = [`How Figure ${figN} is built.`];
      const bySrc = {};
      rows.forEach((r) => { const s2 = SRC[+r.v.source_id]; if (s2) (bySrc[s2] = bySrc[s2] || []).push(r.name); });
      const srcText = Object.entries(bySrc).map(([s2, names], i) => `${i ? list(names) : list(names).charAt(0).toUpperCase() + list(names).slice(1)} projects come from ${s2}`);
      if (srcText.length) out.push(`${srcText.join(", and ")}.`);
      const uc = rows.filter((r) => +r.v.under_construction_mw_expected > 0).map((r) => `${n0(r.v.under_construction_mw_expected)} MW of ${r.name}`);
      if (uc.length) out.push(`Projects already under construction are expected to add about ${list(uc)}.`);
      const pace = rows.filter((r) => +r.v.pace_limit_mw_per_year > 0).map((r) => `${n0(r.v.pace_limit_mw_per_year)} MW a year for ${r.name}`);
      if (pace.length) out.push(`Consented and planned projects are added no faster than the most built in any single year of the last ten, which is ${list(pace)}.`);
      if (rows.some((r) => r.k === "nuclear")) out.push("New nuclear stations follow their operators' published schedules instead.");
      const left = rows.filter((r) => +r.v.pipeline_mw_not_delivered_by_end > 0).map((r) => `${n0(r.v.pipeline_mw_not_delivered_by_end)} MW of ${r.name}`);
      if (left.length) out.push(`Because of that limit, ${list(left)} is still waiting to be built at the end of the forecast.`);
      return out.join(" ");
    }

    paper.append(section("Projects and capacity",
      p(`The project database holds ${fmt.big(d.counts.projects)} projects worldwide, and Table ${tabN + 1} summarises those in GB. The forecast turns the GB pipeline into a path of future capacity (Figure ${figN + 1}). Wind rises from about ${n0(drYear(y1, "wind_gw"))} GW in ${y1} to ${n0(drYear(+h10.a.slice(0, 4), "wind_gw"))} GW in ${h10.a.slice(0, 4)}, solar from ${n0(drYear(y1, "solar_gw"))} to ${n0(drYear(+h10.a.slice(0, 4), "solar_gw"))} GW, and nuclear moves from ${n0(drYear(y1, "nuclear_gw"), 1)} to ${n0(drYear(+h10.a.slice(0, 4), "nuclear_gw"), 1)} GW as the older advanced gas-cooled reactor (AGR) stations close and Hinkley Point C starts. `
        + "The chance that each project is built, and how long it takes, come from the history of consented projects by technology and size."),
      Object.keys(pj).length ? T(`${area} capacity by technology (MW)`, tbl(["Technology", "Operational", "Under construction", "Consented", "Planned", "Projects"],
        Object.entries(pj).sort((a, b) => b[1].op - a[1].op).map(([t, v]) => [t, n0(v.op), n0(v.cons), n0(v.cons_ok), n0(v.plan), n0(v.n)])),
        (area === "GB" ? "Great Britain only. Northern Ireland is left out because it is part of the all-island Irish market. " : "The whole UK, including Northern Ireland. ")
        + "Renewables and batteries come from the government's Renewable Energy Planning Database (REPD), and gas and nuclear from Global Energy Monitor, merged so that each project counts once. "
        + "Nuclear is shown at net capacity, as reported by the International Atomic Energy Agency (IAEA) and the World Nuclear Association. "
        + (Number.isFinite(solarAll) ? `REPD lists solar sites over 150 kW, and the small-scale solar row is the DESNZ total for GB (${n0(solarAll / 1000, 1)} GW on ${fmt.date(d.solar_all.d)}) less those sites. ` : "REPD lists solar sites over 150 kW only, so rooftops are not included. ")
        + "REPD records for batteries lag behind commissioning, so the operational figure is low, and Table " + (tabN + 2) + " gives the DESNZ count. "
        + "Gas and oil are the power stations in the Digest of UK Energy Statistics (DUKES) Table 5.11, plus industrial combined heat and power (CHP) and small engines from Global Energy Monitor. Planned means applications awaiting a decision and announced projects. Retired, cancelled and shelved projects are not counted.") : null,
      auditRows.length && area === "GB" ? T(`Check against official statistics: GB operating capacity (MW)`,
        tbl(["Technology", "This database", `DUKES (${offDate})`, "Difference", "Why"], auditRows, "rtable-audit"),
        "DUKES Table 5.12 gives installed capacity for all generators in Great Britain at the end of the year, and Table 5.16 gives grid-scale batteries for the UK. "
        + "This database is as of the latest update, so additions since the year end show as a positive difference. ⚑ marks figures more than 10% apart. "
        + (chp ? `Combined heat and power from all fuels is ${n0(chp.v)} MW in the UK (DUKES 5.15) and is counted within the rows above.` : "")) : null,
      benchmarkTable(),
      F(`GB low-carbon capacity in the central forecast (GW, end of year) and ${hasServed ? "the share of demand it meets (December)" : "low-carbon share of generation"}`, chart(220, { type: "bar",
        data: { labels: caps.map((r) => r.m.slice(0, 4)), datasets: [
          { label: "Wind", order: 1, data: caps.map((r) => +r.wind_gw), backgroundColor: C.teal, stack: "c" },
          { label: "Solar", order: 1, data: caps.map((r) => +r.solar_gw), backgroundColor: C.gold, stack: "c" },
          { label: "Nuclear", order: 1, data: caps.map((r) => +r.nuclear_gw), backgroundColor: C.purple, stack: "c" },
          { type: "line", label: hasServed ? "Share of demand met by low-carbon output (%, right)" : "Low-carbon share (%, right)", data: caps.map((r) => 100 * (hasServed ? +r.lowcarbon_served : +r.lowcarbon)), borderColor: INK, backgroundColor: INK, yAxisID: "y2", pointRadius: 2, order: 0 }] },   // order 0: drawn last, in front of the bars
        options: { plugins: { legend: { labels: { sort: (a, b) => a.datasetIndex - b.datasetIndex } } },   // legend in dataset order, not drawing order
          scales: { x: { stacked: true }, y: { stacked: true, title: { display: true, text: "GW" } },
          y2: { position: "right", min: 0, max: 100, grid: { display: false }, title: { display: true, text: "%" } } } } })),
      buildNote() ? h("p", { class: "rnote" }, buildNote()) : null));

    // ------------------------------------------------------------------ 7 PESTEL
    if (pestel) {
      const CATS = ["Political", "Economic", "Social", "Technological", "Environmental", "Legal"];
      const pr = +String(pestel.run.as_of).slice(0, 4);
      const pys = pestel.totals.map((r) => +r.year);
      const cyv = (c, y) => { const r = pestel.cat_year.find((x) => x.category === c && +x.year === y); return r ? M.annualFromReal(+r.likely, y, pr) : 0; };
      const sh = pestel.run.meta?.shares || {};
      const score = (k, y) => { const s = pestel.scores.find((x) => x.item_key === k && +x.year === y); return s ? M.annualFromReal(+s.likely, y, pr) : NaN; };
      const top = CATS.map((c) => [c, pestel.items.filter((i) => i.category === c).slice(0, 2)]);
      // The section's opening, in plain words from the run's figures (the pipeline's one-line summary is a log line,
      // with shortened category names, and is not printed).
      function pestelIntro() {
        const meta = pestel.run.meta || {};
        const nSel = meta.n_selected || pestel.items.length, nCat = meta.n_catalogue;
        const byShare = CATS.filter((c) => sh[c]).sort((a, b) => sh[b].share - sh[a].share);
        const nOf = (c) => pestel.items.filter((i) => i.category === c).length;
        const fx = (c) => { const n = nOf(c); return `${n} factor${n === 1 ? "" : "s"}`; };
        const lead = byShare[0];
        const rest = byShare.slice(1).map((c) => `${c.toLowerCase()} ${n0(100 * sh[c].share)}% (${fx(c)})`);
        const yrs = [pys[0], pys.find((y) => y === pys[0] + 3) || pys[Math.min(3, pys.length - 1)], pys[pys.length - 1]]
          .filter((y, i, a) => a.indexOf(y) === i);
        const eff = (y) => { const v = pestelAdj(y);
          return !Number.isFinite(v) || Math.abs(v) < 0.5 ? `make little difference in ${y}` : v > 0 ? `add about ${gbp(v)} in ${y}` : `take about ${gbp(-v)} off in ${y}`; };
        const nRisk = pestel.items.filter((i) => i.kind === "risk").length;
        return [
          p("PESTEL stands for political, economic, social, technological, environmental and legal. These are the kinds of change that "
            + "the model's numbers cannot capture on their own, such as a new government policy, a shift in how people use energy or "
            + "a change in the law. UKPP reviews them from the energy news, then estimates how much each one is likely to move the price."),
          p(`The latest review, on ${fmt.date(pestel.run.as_of)}, read ${meta.n_articles ? `${n0(meta.n_articles)} news articles from the last ${meta.window_days || 400} days` : "the recent energy news"} `
            + `and picked out the ${nSel} factors most likely to affect GB power prices${nCat ? `, from ${nCat} that it considered` : ""}. `
            + (lead ? `Most of the news was ${lead.toLowerCase()}: ${n0(100 * sh[lead].share)}% of it, giving ${fx(lead)}. ` : "")
            + (rest.length ? `The rest was ${rest.slice(0, -1).join(", ")}${rest.length > 1 ? " and " : ""}${rest[rest.length - 1]}.` : "")),
          p(`Taken together, these factors ${yrs.map(eff).join(", ").replace(/, ([^,]*)$/, " and $1")} compared with the model on its own, in ${unit}. `
            + `Figure ${figN + 1} shows how each category contributes year by year: bars above zero push the price up, bars below zero pull it down, and the black line is the overall effect. `
            + (nRisk ? `Of the ${nSel} factors, ${nRisk} are risks rather than expected changes. They make a higher or lower price more likely, so they widen the range around the forecast, but they do not move the central figure and are not in the bars.` : ""))];
      }
      // stored explanations written before 10-12-2026 could be cut off mid-sentence: end them at the last full sentence
      const fullSentences = (t) => { t = App.cleanText(t || "").trim(); if (!t || /[.!?)]$/.test(t)) return t;
        const end = Math.max(t.lastIndexOf(". "), t.lastIndexOf("! "), t.lastIndexOf("? ")); return end > 0 ? t.slice(0, end + 1) : t + "."; };
      paper.append(section("PESTEL analysis",
        ...pestelIntro(),
        F("PESTEL effect on the UKPP forecast by category and year", chart(230, { type: "bar",
          data: { labels: pys.map(String), datasets: [
            // the total is drawn last and on top (lowest order), thick and with marked points, so it stays visible over the bars
            { type: "line", label: "Total effect", data: pys.map((y) => pestelAdj(y)), borderColor: INK, backgroundColor: INK, borderWidth: 3.5,
              pointRadius: 4, pointBackgroundColor: "#fff", pointBorderColor: INK, pointBorderWidth: 2, stack: "t", order: 0 },
            ...CATS.map((c) => ({ label: c, data: pys.map((y) => cyv(c, y)), backgroundColor: CATC[c], stack: "p", order: 1 }))] },
          options: { scales: { x: { stacked: true }, y: { stacked: true, title: { display: true, text: unit } } } } })),
        T(`Leading factors in each category (effect in ${pys[0]}, ${unit})`, tbl(["Category", "Factor", "Weight", "News", `${pys[0]} effect`, "Why"],
          top.flatMap(([c, its]) => its.map((i, k) => [k ? "" : c, i.name, `${n0(i.weight)}%`, n0(i.n_articles), i.kind === "risk" ? "risk (range only)" : sgn(score(i.item_key, pys[0])), h("span", { class: "small" }, fullSentences(i.rationale))])), "rtable-pestel"),
          "Weight is how much a factor counts within its category. It comes 60% from how much it is in the news and 40% from how important the 2025 PESTEL workbook judged it. "
          + "News is the number of articles about it. A risk widens the range of the forecast but does not change the central figure.")));
    }

    // ------------------------------------------------------------------ 8 scenarios
    const SC = { central: ["Central", C.blue], model_only: ["Model only (before PESTEL)", C.light], low_gas: ["Low gas", C.green], high_gas: ["High gas", C.orange], slow_build: ["Slow build-out", C.red], fast_build: ["Fast build-out", C.teal] };
    const annual = (rows) => { const by = {}; for (const r of rows) { const y = r.m.slice(0, 4); (by[y] = by[y] || { s: 0, n: 0 }); by[y].s += r.p50 * r.n; by[y].n += r.n; }
      return Object.fromEntries(Object.entries(by).filter(([, v]) => v.n >= 300).map(([y, v]) => [y, v.s / v.n])); };
    const AN = Object.fromEntries(Object.keys(SC).filter((k) => FM[k]).map((k) => [k, annual(FM[k])]));
    const ays = Object.keys(AN.central || {}).filter((y) => +y >= y1);
    paper.append(section("UKPP scenarios",
      p("These are the UKPP model's own scenarios, not those of other forecasters, which are compared in the next section. Each scenario changes one assumption and keeps everything else as in the central forecast. Low gas and high gas set the long-run gas price at 0.7 and 1.5 times its central level, or use the forecasters' own low and high gas cases where they are available. Slow and fast build-out scale the expected new capacity by a half and by a quarter more. Model only shows the forecast without the PESTEL adjustment."),
      p(`Gas matters most. By ${ays[4] || ays[ays.length - 1]} the high-gas case is ${gbp((AN.high_gas || {})[ays[4]] - (AN.central || {})[ays[4]])} above the central case and the low-gas case is ${gbp((AN.central || {})[ays[4]] - (AN.low_gas || {})[ays[4]])} below it. The pace of the build-out matters more slowly, through the number of hours in which wind and solar rather than gas set the price.`),
      F(`Annual average price by UKPP scenario (${unit})`, chart(220, { type: "line", data: { labels: ays, datasets: Object.keys(AN).map((k) => ({
        label: SC[k][0], data: ays.map((y) => AN[k][y]), borderColor: SC[k][1], borderWidth: k === "central" ? 2.5 : 1.5, borderDash: k === "model_only" ? [6, 4] : [], pointRadius: 2 })) },
        options: { scales: { y: { title: { display: true, text: unit } } } } })),
      T(`Annual average by UKPP scenario (${unit})`, tbl(["Scenario", ...ays], Object.keys(AN).map((k) => [SC[k][0], ...ays.map((y) => gbp(AN[k][y]))])), "Model only is the forecast without the PESTEL adjustment.")));

    // ------------------------------------------------------------------ world context (IEA World Energy Outlook)
    const iea = d.iea || [];
    let ieaNodes = [];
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
      ieaNodes = [h("h3", {}, "World context from the International Energy Agency"),
        p(`The International Energy Agency's (IEA) World Energy Outlook ${ed} sets out three paths for the world energy system. In the two based on policy, Stated Policies (STEPS) and Current Policies (CPS), world gas demand is still ${chg("STEPS") >= 0 ? "higher" : "lower"} in 2035 than in ${yNow}, by ${pct(chg("STEPS"))} and ${pct(chg("CPS"))}. Europe therefore keeps competing with Asia for cargoes of liquefied natural gas (LNG). Only the Net Zero path (NZE) has gas demand falling sharply, by ${pct(chg("NZE"))}. Solar and wind capacity more than doubles by 2035 in every path, and battery storage grows six to elevenfold.`),
        T(`World energy indicators, ${yNow} and by scenario (IEA WEO ${ed})`, tbl(["", String(yNow), ...cols.map(([sc, y]) => `${y} ${sc}`)],
          rows.map(([label, f]) => [label, f("STEPS", yNow), ...cols.map(([sc, y]) => f(sc, y))])),
          "World totals for context. They are not an input to the UKPP price model, because the free dataset has no prices or GB detail. Source: IEA, World Energy Outlook.")];
    }

    // ------------------------------------------------------------------ 9 other forecasts
    if (outlook && outlook.synthesis.length) {
      const or = outlook.meta.ref_year;
      const models = outlook.models.filter((m) => +m.latest && !["ACTUAL"].includes(m.code));
      const val = (code, y) => { const r = outlook.annual.find((a) => a.model_code === code && +a.y === y && (a.scenario === "central" || a.scenario === "forward")); return r ? M.annualFromReal(+r.v, y, or) : null; };
      const sy = outlook.synthesis.map((r) => +r.year);
      const short = (m) => m.name.replace(" (this system)", "").split(" (")[0];
      const OC = [C.blue, C.light, C.gold, C.teal, C.red, C.green, C.purple, C.orange];
      paper.append(section("Comparison with other forecasts",
        synOutside ? null : p(`No outside forecast is less than ${outlook.meta.max_age_months || 12} months old, so the synthesis would only repeat UKPP's own forecast and is not shown. The older editions below are for reference.`),
        synOutside ? p(`${outlook.meta.status} The synthesis is the simple average of the ${(outlook.meta.included || []).length} models included, shown in bold. All figures are converted to ${M.mode === "real" ? `${ref} money` : "money of the day"} with the ONS Consumer Prices Index (CPI).`) : null,
        F(`Annual GB baseload price by model and the synthesis (${unit})`, chart(230, { type: "line", data: { labels: sy.map(String), datasets: [
          ...models.map((m, i) => ({ label: short(m), data: sy.map((y) => val(m.code, y)), borderColor: OC[i % OC.length], borderWidth: m.code === "UKPP" ? 2.5 : 1.4, borderDash: m.kind === "own" ? [] : [5, 4], pointRadius: 1.5 })),
          ...(synOutside ? [{ label: "Synthesis", data: sy.map((y) => synYear[y]), borderColor: INK, borderWidth: 3.5, pointRadius: 3, order: 0 }] : [])] },
          options: { scales: { y: { title: { display: true, text: unit } } } } })),
        T(`Annual averages by model (${unit})`, tbl(["Year", ...models.map(short), "Synthesis", "UKPP vs others"],
          outlook.synthesis.map((r) => [String(r.year), ...models.map((m) => gbp(val(m.code, +r.year))), Number.isFinite(synYear[+r.year]) ? h("strong", {}, gbp(synYear[+r.year])) : "–", `${pct(+r.deviation)}${+r.diverges ? " ⚑" : ""}`])),
          "⚑ UKPP differs from the other models' median by more than the 20% threshold. Older editions are flagged on the Synthesis page."),
        ...ieaNodes));
    } else if (ieaNodes.length) {
      paper.append(section("Global context", ...ieaNodes.slice(1)));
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
        Number.isFinite(x.low) ? `The low-gas and high-gas scenarios give ${gbp(x.low)} and ${gbp(x.high)}. ` : "",
        Number.isFinite(x.syn) ? h("span", {}, `The synthesis of all models for ${x.cy} is `, h("strong", {}, gbp(x.syn)), ".") : "");
    });
    paper.append(section("The forecast: 1, 2, 3, 5 and 10 years",
      p(`Table ${tabN + 1} gives the average price expected over each 12-month period, in ${M.unit()}. The range is the average of the daily 10–90% bands, so it describes the typical spread within the period. The average for a whole year is less uncertain than the price on any single day.`),
      short10.length ? h("p", { class: "rnote" }, `The ${short10.join(" and ")} figures need a forecast that reaches ${mon(HZ[HZ.length - 1].b)}; the current forecast run ends ${mon(cen.length ? cen[cen.length - 1].m : firstM)}. Press Update all data to rerun it.`) : null,
      T(`GB baseload forecast by horizon (${unit})`, tbl(["Horizon", "Period", "Central", "10–90% range", "Model only", "Low gas", "High gas", "Synthesis"],
        HZ.map((x) => [`${x.k} yr`, x.label, h("strong", {}, gbp(x.p50)), `${gbp(x.p10)} to ${gbp(x.p90)}`, gbp(x.model), gbp(x.low), gbp(x.high), Number.isFinite(x.syn) ? h("strong", {}, gbp(x.syn)) : "–"]))),
      F(`Monthly forecast to ${mon(cen.length ? cen[cen.length - 1].m : firstM)} with the 12-month horizon averages`, hzChart),
      h("ul", { class: "rlist" }, ...hzText),
      h("h3", {}, "Conclusions"),
      h("p", { class: "rnote" }, "For each period: the synthesis of all models in large type, then how far UKPP's own forecast (with PESTEL) suggests the annual average could go."),
      concCards(HZ)));

    // ------------------------------------------------------------------ risks and limitations
    paper.append(section("Risks and limitations",
      h("ul", { class: "rlist" },
        h("li", {}, "Gas is the dominant uncertainty. A renewed supply shock, such as disruption in the Strait of Hormuz, outages at LNG plants or a cold European winter, would push prices towards the top of the range. A faster surplus of LNG would push them towards the bottom."),
        h("li", {}, "Beyond the period covered by market prices, the long-term model assumes that gas returns towards its recent average in real terms and that projects are built at their historical rates. Neither is guaranteed."),
        h("li", {}, "PESTEL scores are informed judgement drawn from the news, not estimates fitted to data, and they cannot be tested against the past. The model-only figures show the forecast without them."),
        h("li", {}, "Carbon prices, forward curves and policy changes that are not in the project database are not modelled directly."))));

    // ------------------------------------------------------------------ appendix
    paper.append(section("Appendix: data sources and glossary",
      T("Data sources", tbl(["Source", "Publisher", "Series", "Latest data", "Licence"],
        [...d.sources.map((s) => [s.name, s.publisher || "", n0(s.n_series), s.last_date ? fmt.date(s.last_date) : "–", h("span", { class: "small" }, s.licence || "")]),
         ...((d.iea || []).length ? [["IEA World Energy Outlook, Annex A (World)", "International Energy Agency", "table",
           `${Math.max(...d.iea.map((x) => +x.edition))} edition`, h("span", { class: "small" }, "IEA free dataset; attribution required")]] : [])])),
      T("Glossary", tbl(["Term", "Meaning"], [
        ["Baseload price", "The average day-ahead price for delivery across all 24 hours (GB, £/MWh)."],
        ["GB", "Great Britain: England, Scotland and Wales. Northern Ireland is part of the all-island Irish market."],
        ["MWh", "Megawatt-hour, a unit of energy. Power prices are quoted in pounds per MWh of electricity, gas prices per MWh of gas."],
        ["LNG", "Liquefied natural gas, shipped by sea."],
        ["CPI, ONS", "The Consumer Prices Index, published by the Office for National Statistics."],
        ["PESTEL", "Political, economic, social, technological, environmental and legal factors."],
        ["NESO, FES", "The National Energy System Operator and its Future Energy Scenarios."],
        ["REPD", "The Renewable Energy Planning Database, the government's list of renewable and storage projects."],
        ["DUKES, DESNZ", "The Digest of UK Energy Statistics, published by the Department for Energy Security and Net Zero."],
        ["ETS", "Emissions Trading Scheme, the carbon allowance market."],
        ["Residual demand", "Demand left after wind, solar and nuclear output, which gas, imports and storage must meet."],
        ["SAP", "System Average Price of gas on the National Gas system, in £ per MWh of gas."],
        ["Low-carbon share", "Wind, solar and nuclear generation as a share of total generation."],
        ["10–90% range", "The model expects the outcome to fall inside this range 80% of the time."],
        ["Skill", "Reduction in average forecast error compared with a naive forecast, out of sample."],
        ["q-value", "A p-value adjusted for testing many drivers at once (false discovery rate)."],
        ["Real and nominal", "Real prices are in today's money, adjusted for inflation with the ONS CPI. Nominal prices are in the money of each day."],
        ["Synthesis", "The average of UKPP's forecast and other organisations' forecasts and market prices."]], "rtable-text")),
      h("p", { class: "rdisc" }, "Third-party forecasts are licensed to the owner of this system and are shown for internal use only. This report is for information and is not investment advice.")));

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
            const nCol = c.children.length || 4;
            const cells = [...c.children].map((k) => new D.TableCell({ width: { size: Math.round(PAGE_W / nCol), type: D.WidthType.DXA },
              margins: { top: 80, bottom: 80, left: 100, right: 100 },
              borders: { top: { style: D.BorderStyle.SINGLE, size: 18, color: ACCENT }, left: { style: D.BorderStyle.SINGLE, size: 4, color: LINEW },
                         right: { style: D.BorderStyle.SINGLE, size: 4, color: LINEW }, bottom: { style: D.BorderStyle.SINGLE, size: 4, color: LINEW } },
              children: [...k.children].map((x) => new D.Paragraph({ spacing: { after: 40 }, children: runs(x, x.classList.contains("v") ? { b: true, size: 36 }
                : x.classList.contains("u") ? { b: true, size: 26 } : { size: 17, color: MUTEDW }) })) }));
            out.push(new D.Table({ width: { size: PAGE_W, type: D.WidthType.DXA }, columnWidths: cells.map(() => Math.round(PAGE_W / nCol)),
              rows: [new D.TableRow({ children: cells })] }), textPara(""));
          }
          else walk(c);                                     // sections and other containers
        });
      };
      walk(paper);
      return new D.Document({
        creator: "UKPP", title: `Synthesis report on the possible future of UK Power Pricing, ${asOf}`, description: "UKPP report (editable copy)",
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
            children: [new D.TextRun({ text: `UKPP · Synthesis report on the possible future of UK Power Pricing · ${asOf} · page `, size: 16, color: MUTEDW }),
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
      const html = `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Synthesis report on the possible future of UK Power Pricing, ${asOf}</title><style>body{margin:0;background:#eef0f4;font-family:Inter,system-ui,sans-serif}${css}</style></head><body>${clone.outerHTML}</body></html>`;
      const a = h("a", { href: URL.createObjectURL(new Blob([html], { type: "text/html" })), download: `UKPP_report_${asOf}.html` });
      document.body.appendChild(a); a.click(); a.remove();
    }
  },
});
