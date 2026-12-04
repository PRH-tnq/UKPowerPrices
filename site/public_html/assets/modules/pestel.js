/* PESTEL: the live, news-weighted PESTEL analysis and its effect on UKPP's forecast (docs/PESTEL.md). */
App.register({
  id: "pestel",
  async mount(view, params) {
    const { h, fmt, api } = App;
    await App.money.load();
    const M = App.money;
    const d = params.run ? await api("pestel.run", { id: params.run }) : await api("pestel.latest");
    const actions = h("div", { class: "page-actions" }, M.toggle(), h("span", { class: "spacer" }), App.refreshButton(), App.snapshotButton());
    if (!d.run) {
      view.append(actions, h("div", { class: "panel" }, App.empty("No PESTEL analysis yet",
        d.error || "Press Update all data (or run python -m ukpp pestel, then python -m ukpp forecast and python -m ukpp sync).")));
      return;
    }
    const CATS = ["Political", "Economic", "Social", "Technological", "Environmental", "Legal"];
    const CC = { Political: "#b4436c", Economic: "#2f5bea", Social: "#5d8c3a", Technological: "#6b4fbb", Environmental: "#0f8b8d", Legal: "#a86b00" };
    const run = d.run, meta = run.meta || {};
    const ref = +String(meta.as_of || run.as_of).slice(0, 4);
    const conv = (v, y) => M.annualFromReal(+v, y, ref);
    const years = [...new Set(d.totals.map((r) => +r.year))];
    const items = d.items.map((i) => ({ ...i, selected: +i.selected, weight: +i.weight, credibility: +i.credibility, n_articles: +i.n_articles }));
    const scores = {};
    for (const s of d.scores) (scores[s.item_key] = scores[s.item_key] || {})[+s.year] = { lo: conv(s.lower, s.year), li: conv(s.likely, s.year), up: conv(s.upper, s.year) };
    const catYear = {};
    for (const r of d.cat_year) (catYear[r.category] = catYear[r.category] || {})[+r.year] = { lo: conv(r.lower, r.year), li: conv(r.likely, r.year), up: conv(r.upper, r.year) };
    const tot = Object.fromEntries(d.totals.map((r) => [+r.year, { adj: conv(r.adj, r.year), up: conv(r.band_up, r.year), dn: conv(r.band_down, r.year) }]));
    const shares = meta.shares || {};
    const unit = M.perMWh();
    const nSel = (c) => items.filter((i) => i.category === c && i.selected).length;
    const sign = (v) => (v > 0 ? "+" : v < 0 ? "−" : "") + fmt.num(Math.abs(v), 1);
    // hover text for the factor tables
    const rng = (lo, up) => `${sign(lo) || "0"} to ${sign(up) || "0"}`;
    const effText = (i, s, withRange) => !s ? "–" : i.kind === "risk" ? `±${fmt.num(Math.max(s.up, -s.lo), 0)}`
      : withRange ? `${sign(s.li) || "0.0"} (${rng(s.lo, s.up)})` : (sign(s.li) || "0.0");
    const effTip = (i, y, s) => {
      if (!s) return "Not scored for this year.";
      const cred = `In the forecast it counts at ${fmt.num(100 * i.credibility, 0)}% (its credibility, from its weight in the category).`;
      if (i.kind === "risk") return `${y}: a risk factor. It does not move the central price; it could push the annual average `
        + `between ${sign(s.lo) || "0"} and ${sign(s.up) || "0"} ${unit} (lower and upper scores), which widens the forecast's range. ${cred}`;
      return `${y}: most likely ${sign(s.li) || "0.0"} ${unit} on the annual average baseload price, compared with UKPP's own model. `
        + `The bracket is the plausible range: lower ${sign(s.lo) || "0"}, upper ${sign(s.up) || "0"}. ${cred}`;
    };
    const TIP = {
      weight: "Weight within the category: 60% how loudly the factor features in recent news, 40% its importance in your 2025 workbook. Adds to 100% per category.",
      news: "News articles linked to this factor (last 400 days). Recent and strong articles count most towards its weight.",
      effect: (y) => `Effect on the ${y} annual average GB baseload price, as a change from UKPP's own model, in ${unit}. `
        + "Most likely value, with the plausible range (lower to upper) in brackets. Risk factors show ± their range: they widen the band but do not move the centre.",
      risk: "Risk factor: adds uncertainty (shocks, volatility, weather) rather than shifting the central price. Its range widens the forecast's 10-90% band.",
      newFactor: "Added because the news kept naming a driver that was not in the catalogue.",
    };
    const scoredBy = (m) => (m && m !== "rules" ? "scored by the UKPP model (AI-assisted)" : "scored by rules (no Anthropic key)");

    // ---- header
    const runSel = d.runs.length > 1 ? App.select(d.runs.map((r) => [String(r.id), `${fmt.date(r.created_at)} ${r.created_at.slice(11, 16)}${r.id === d.runs[0].id ? " (latest)" : ""}`]),
      String(run.id), (v) => App.go("pestel", v === String(d.runs[0].id) ? {} : { run: v })) : null;
    const y1 = years[0], y5 = years[Math.min(3, years.length - 1)], yN = years[years.length - 1];
    view.append(actions,
      h("div", { class: "panel" },
        h("div", { class: "toolbar" }, h("strong", {}, `PESTEL analysis of ${fmt.date(run.as_of)}`),
          h("span", { class: "muted small" }, `${meta.n_selected} factors chosen from ${meta.n_catalogue} · ${fmt.num(meta.n_articles, 0)} news articles weighed · ${scoredBy(meta.method)}`
            + (meta.rescored && meta.rescored.length ? ` · rescored today: ${meta.rescored.join(", ")}` : " · scores carried forward (no material new news)")),
          h("span", { class: "spacer" }), runSel ? h("label", { class: "field" }, "Run", runSel) : null),
        h("p", {}, `PESTEL factors not in UKPP's own model change its forecast by `,
          h("strong", {}, `${sign(tot[y1].adj)} ${unit} in ${y1}`), `, ${sign(tot[y5].adj)} in ${y5} and ${sign(tot[yN].adj)} in ${yN}. `,
          `They also widen the 10–90% range by up to ±${fmt.num(Math.max(...years.map((y) => Math.max(tot[y].up, tot[y].dn))), 0)}.`),
        (meta.messages || []).length ? h("ul", { class: "news-list" }, ...meta.messages.map((m) => h("li", {}, m))) : null,
        h("details", { class: "note" }, h("summary", {}, "How this works"),
          h("p", {}, "Each Update maps new energy news to PESTEL factors. A factor's weight is the news about it, discounted by age " +
            `(half-life ${meta.half_life_days || 120} days) and scaled by relevance, strength and confidence. Each category gets factors in proportion to its share ` +
            "of the news (2 to 12; 36 in all), the loudest first. Bill-only factors (price caps, levies, retail rules) are shown but never used: they change bills, not the wholesale price."),
          h("p", {}, "The UKPP model (AI-assisted news scoring: an AI language model reads the news) scores each chosen factor's effect on the annual GB baseload price as a change from UKPP's own model, " +
            "which already covers gas prices, the wind/solar/nuclear build-out and demand growth. A category is rescored when it has new strong news, " +
            "a newly chosen factor, or scores more than 3 days old. Risk factors widen the range instead of moving the centre."),
          h("p", {}, "The forecast adds the credibility-weighted sum to its long-term model (fading in from day 45 to day 90), capped at 35% of the price, " +
            "and widens its band. Forecast page: scenario 'Model only' shows UKPP without it."))));

    // ---- synthesis chart: stacked category effects + total + band, UKPP with and without
    const synthEl = h("div", { class: "chart-box tall" });
    const ukppEl = h("div", { class: "chart-box" });
    const shareEl = h("div", {});
    view.append(h("div", { class: "panel" },
      h("div", { class: "panel-head" }, h("h2", {}, "PESTEL impact on the UKPP forecast"),
        h("span", { class: "muted" }, `Change from UKPP's model by category, ${M.perMWh()}. Line: total. Band: likely range.`)),
      synthEl, shareEl),
      h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, "UKPP annual average with and without PESTEL"),
        h("span", { class: "muted" }, `${M.perMWh()}`)), ukppEl));
    const cy = (c, y) => (catYear[c] || {})[y] || { lo: 0, li: 0, up: 0 };
    App.chart(synthEl, { type: "bar", ariaLabel: "PESTEL impact by category and year",
      data: { labels: years.map(String), datasets: [
        { type: "line", label: "High", data: years.map((y) => tot[y].adj + tot[y].up), borderColor: "transparent", backgroundColor: "rgba(120,120,120,.12)", fill: "+1", pointRadius: 0, order: 0, stack: "hi" },
        { type: "line", label: "Low", data: years.map((y) => tot[y].adj - tot[y].dn), borderColor: "transparent", pointRadius: 0, fill: false, order: 0, stack: "lo" },
        { type: "line", label: "Total adjustment", data: years.map((y) => tot[y].adj), borderColor: App.cssVar("--ink") || "#222", borderWidth: 2.5, pointRadius: 3, order: 1, stack: "tot" },
        ...CATS.map((c) => ({ label: c, data: years.map((y) => cy(c, y).li), backgroundColor: CC[c], stack: "s", order: 2 }))] },
      options: { interaction: { mode: "index", intersect: false },
        scales: { x: { stacked: true }, y: { stacked: true, title: { display: true, text: unit } } },
        plugins: { legend: { labels: { filter: (i) => !["High", "Low"].includes(i.text) } },
          tooltip: { filter: (i) => !["High", "Low"].includes(i.dataset.label), callbacks: { label: (c) => `${c.dataset.label}: ${sign(c.raw)}` },
            footer: (it) => { const y = +it[0].label; return `Range ${sign(tot[y].adj - tot[y].dn)} to ${sign(tot[y].adj + tot[y].up)}`; } } } } });
    shareEl.append(h("div", { class: "muted small" }, "Share of the news and factors chosen, by category"),
      h("div", { class: "share-bar" }, ...CATS.filter((c) => shares[c]).map((c) => h("span", { style: { background: CC[c], width: `${100 * shares[c].share}%` },
        title: `${c}: ${fmt.num(100 * shares[c].share, 0)}% of the news, ${nSel(c)} factors chosen` },
        shares[c].share > 0.06 ? `${c.slice(0, 4)} ${fmt.num(100 * shares[c].share, 0)}% · ${nSel(c)}` : ""))));
    const ua = {};
    for (const r of (d.ukpp.annual || [])) (ua[r.scenario] = ua[r.scenario] || {})[+r.y] = M.annualFromReal(+r.p50, r.y, +String(d.ukpp.as_of || run.as_of).slice(0, 4));
    const uy = Object.keys(ua.central || {}).map(Number).filter((y) => y >= years[0] - 1);
    if (uy.length && ua.model_only) {
      App.chart(ukppEl, { type: "line", ariaLabel: "UKPP with and without PESTEL", data: { labels: uy.map(String), datasets: [
        { label: "UKPP central (with PESTEL)", data: uy.map((y) => ua.central[y]), borderColor: "#2f5bea", borderWidth: 2.5 },
        { label: "Model only", data: uy.map((y) => ua.model_only[y]), borderColor: "#7d9bff", borderDash: [6, 4] }] },
        options: { interaction: { mode: "index", intersect: false }, scales: { y: { title: { display: true, text: unit } } },
          plugins: { tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${fmt.num(c.raw, 1)}`,
            footer: (it) => { const y = +it[0].label; return `PESTEL: ${sign(ua.central[y] - ua.model_only[y])}`; } } } } } });
    } else {
      ukppEl.append(App.empty("The forecast has not used this analysis yet", "It is applied on the next forecast (Update all data does both)."));
    }

    // ---- one card per category, like the workbook's category graphs
    const grid = h("div", { class: "cat-grid" });
    view.append(h("h2", { class: "section-title" }, "By category"), grid);
    for (const c of CATS) {
      const sel = items.filter((i) => i.category === c && i.selected);
      const rest = items.filter((i) => i.category === c && !i.selected);
      const sh = shares[c] || { share: 0, n_items: 0 };
      const chartEl = h("div", { class: "chart-box" });
      const body = h("tbody", {});
      const card = h("div", { class: "panel cat-card" },
        h("div", { class: "panel-head" }, h("h2", { style: { color: CC[c] } }, c),
          h("span", { class: "muted" }, `${sel.length} factors · ${fmt.num(100 * sh.share, 0)}% of the news`)),
        chartEl,
        h("div", { class: "table-wrap" }, h("table", { class: "data" },
          h("thead", {}, h("tr", {}, h("th", {}, "Factor"),
            h("th", { class: "num tip", title: TIP.weight }, "Weight"),
            h("th", { class: "num tip", title: TIP.news }, "News"),
            h("th", { class: "num tip", title: TIP.effect(y1) }, `${y1} effect`),
            h("th", { class: "num tip", title: TIP.effect(yN) }, `${yN}`))), body)),
        rest.length ? h("details", { class: "note" }, h("summary", {}, `${rest.length} other factors not chosen this time`),
          h("ul", { class: "news-list" }, ...rest.map((i) => h("li", {}, i.name, " ", h("span", { class: "kind " + i.kind }, i.kind === "bill" ? "bill only" : i.kind),
            i.n_articles ? ` · ${i.n_articles} articles` : "")))) : null);
      grid.append(card);
      const ys = years;
      App.chart(chartEl, { type: "line", ariaLabel: `${c}: upper, likely and lower effect by year`,
        data: { labels: ys.map(String), datasets: [
          { label: "Upper", data: ys.map((y) => cy(c, y).up), borderColor: CC[c], borderDash: [5, 4], pointRadius: 0, fill: false },
          { label: "Likely", data: ys.map((y) => cy(c, y).li), borderColor: CC[c], borderWidth: 2.5, pointRadius: 2 },
          { label: "Lower", data: ys.map((y) => cy(c, y).lo), borderColor: CC[c], borderDash: [2, 3], pointRadius: 0, fill: false }] },
        options: { interaction: { mode: "index", intersect: false }, scales: { y: { title: { display: true, text: unit } } },
          plugins: { tooltip: { callbacks: { label: (x) => `${x.dataset.label}: ${sign(x.raw)}` } } } } });
      for (const i of sel) {
        const s1 = (scores[i.item_key] || {})[y1], sN = (scores[i.item_key] || {})[yN];
        const detail = h("tr", { class: "detail", hidden: true }, h("td", { colspan: 5 },
          i.rationale ? h("p", { class: "small" }, i.rationale) : null,
          h("p", { class: "muted small" }, [`kind: ${i.kind}`, i.covers ? `UKPP already covers: ${i.covers}` : null, i.origin ? `from: ${i.origin}` : null,
            `credibility ${fmt.num(i.credibility, 2)}`, i.scored_by ? `scored by ${i.scored_by}` : null].filter(Boolean).join(" · ")),
          i.top_news.length ? h("ul", { class: "news-list" }, ...i.top_news.map((n) => h("li", {}, `${n.d} · `,
            n.u ? h("a", { href: n.u, target: "_blank", rel: "noopener" }, n.t) : n.t, ` (${n.s}, ${n.e > 0 ? "up" : n.e < 0 ? "down" : "neutral"})`))) : null));
        const row = h("tr", { class: "clickable", title: "Show the reasoning and the news behind it", onclick: () => { detail.hidden = !detail.hidden; } },
          h("td", {}, i.name, " ", i.kind === "risk" ? h("span", { class: "kind risk tip", title: TIP.risk }, "risk") : null,
            i.origin === "news" ? h("span", { class: "kind tip", title: TIP.newFactor }, "new") : null),
          h("td", { class: "num tip", title: `${fmt.num(i.weight, 0)}% of the ${c} weight: 60% from how loudly it features in recent news, 40% from its importance in your 2025 workbook.` }, fmt.num(i.weight, 0) + "%"),
          h("td", { class: "num tip", title: `${fmt.num(i.n_articles, 0)} news articles linked to this factor in the last ${meta.window_days || 400} days; recent, strong ones count most towards its weight.` }, fmt.num(i.n_articles, 0)),
          h("td", { class: "num nowrap tip", title: effTip(i, y1, s1) }, effText(i, s1, true)),
          h("td", { class: "num nowrap tip", title: effTip(i, yN, sN) }, effText(i, sN, false)));
        body.append(row, detail);
      }
    }

    // ---- how the adjustment has moved between runs
    if (d.runs.length > 1) {
      const histEl = h("div", { class: "chart-box" });
      view.append(h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, "How the adjustment has moved"),
        h("span", { class: "muted" }, `Total PESTEL change to UKPP for the next three years, at each run (${unit})`)), histEl));
      const runs = [...new Set(d.history.map((r) => r.id))];
      const at = (id) => d.history.filter((r) => r.id === id);
      const first = (id) => at(id)[0];
      const yrsH = [0, 1, 2];
      App.chart(histEl, { type: "line", ariaLabel: "PESTEL adjustment by run",
        data: { labels: runs.map((id) => `${fmt.date(first(id).created_at)} ${String(first(id).created_at).slice(11, 16)}`), datasets: yrsH.map((k, j) => ({
          label: `Year ${k + 1} ahead`, data: runs.map((id) => { const r = at(id)[k]; return r ? M.annualFromReal(+r.adj, r.year, +r.created_at.slice(0, 4)) : null; }),
          borderColor: ["#2f5bea", "#0f8b8d", "#a86b00"][j] })) },
        options: { scales: { y: { title: { display: true, text: unit } } } } });
    }
  },
});
