/* Synthesis: UKPP's forecast beside other organisations' forecasts and market forward prices, a divergence test and the
   averaged synthesis. Written by `ukpp outlook`; UKPP's own forecast is never changed. */
App.register({
  id: "outlook",
  async mount(view, params) {
    const { h, fmt, api } = App;
    const d = await api("outlook.latest");
    if (!d.meta) {
      view.append(h("div", { class: "panel" }, App.empty("No comparison yet",
        "Put forecasters' files in data\\inbox\\third_party, then press Update all data " +
        "(or run python -m ukpp outlook and python -m ukpp sync).")));
      return;
    }
    const meta = d.meta, ref = meta.ref_year, thr = meta.threshold || 0.2;
    await App.money.load();
    const MN = App.money;
    d.annual = d.annual.map((r) => ({ ...r, v: MN.annualFromReal(+r.v, r.y, ref) }));
    const COL = { UKPP: "#2f5bea", UKPP_MODEL: "#7d9bff", PESTEL: "#a86b00", ACTUAL: App.cssVar("--ink") || "#333" };
    const PALETTE = ["#0f8b8d", "#b4436c", "#5d8c3a", "#6b4fbb", "#c4561d", "#3d7ea6"];
    const models = d.models.map((m) => ({ ...m, in_synthesis: +m.in_synthesis, stale: +m.stale, latest: +m.latest }));
    let pi = 0;
    for (const m of models) if (!COL[m.code]) COL[m.code] = PALETTE[pi++ % PALETTE.length];
    const short = (m) => m.name.replace(" (this system)", "");
    const head = (m) => ({ UKPP: "UKPP", UKPP_MODEL: "UKPP model only", PESTEL: "PESTEL model" })[m.code] || m.name.split(" (")[0];
    const val = {};                                        // val[code][scenario][year] = real GBP
    for (const r of d.annual) ((val[r.model_code] = val[r.model_code] || {})[r.scenario] = val[r.model_code][r.scenario] || {})[+r.y] = +r.v;
    const centralOf = (code) => (val[code] || {}).central || (val[code] || {}).forward || {};
    const years = d.synthesis.map((r) => +r.year);
    const include = new Set(params.inc ? params.inc.split(",") : meta.included);
    const shown = models.filter((m) => m.latest && m.code !== "ACTUAL");

    // ---- layout
    const banner = h("div", { class: "panel banner" });
    const chartEl = h("div", { class: "chart-box tall" });
    const tableEl = h("div", { class: "table-wrap" });
    const togglesEl = h("div", { class: "chips" });
    view.append(
      h("div", { class: "page-actions" }, MN.toggle(), h("span", { class: "spacer" }), App.snapshotButton()),
      banner,
      h("div", { class: "panel" },
        h("div", { class: "panel-head" }, h("h2", {}, `GB baseload price by model (${MN.perMWh()})`),
          h("span", { class: "muted" }, "Annual averages. Band: range of the models in the synthesis.")),
        h("div", { class: "toolbar" }, h("span", { class: "muted small" }, "In the synthesis:"), togglesEl),
        chartEl,
        h("p", { class: "note" }, `Each organisation's figures are put on one basis (${MN.unit()}) with ONS CPI` +
          (meta.cpi_to ? ` (published to ${fmt.month(meta.cpi_to)})` : "") + `, then ${fmt.num(100 * (meta.future_inflation || 0.02), 0)}% a year. ` +
          "Market forward prices (Smart Energy, Bloomberg, LCCC) are money of the day and appear for whole calendar years. " +
          "PESTEL is not a separate model here: the live, news-weighted PESTEL adjusts UKPP's own forecast (PESTEL page). " +
          "The synthesis is the plain average of the ticked models; the Forecast page is unchanged.")),
      h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, "Year by year"), h("span", { class: "spacer" }),
        h("button", { class: "btn small", onclick: () => download() }, "Download CSV")), tableEl),
      h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, "Sources and editions")), sourcesTable()));

    for (const m of shown) {
      const cb = h("input", { type: "checkbox", checked: include.has(m.code), onchange: (e) => {
        e.target.checked ? include.add(m.code) : include.delete(m.code);
        App.setParams({ inc: [...include].join(",") });
        draw();
      } });
      togglesEl.append(h("label", { class: "chip" + (m.stale ? " stale" : ""), title: m.notes || "" },
        cb, h("span", { class: "swatch", style: { background: COL[m.code] } }), " " + short(m) + (m.stale ? " · old edition" : "")));
    }

    // ---- synthesis, recomputed in the browser when the ticked models change (same rule as the pipeline)
    // forecasts other than UKPP's own that are ticked and have values: with none, the synthesis would just repeat UKPP
    const outsideTicked = () => [...include].filter((c) => !c.startsWith("UKPP") && c !== "ACTUAL" && Object.keys(centralOf(c)).length);
    function synth() {
      const none = outsideTicked().length === 0;
      return years.map((y) => {
        const v = [...include].map((c) => [c, centralOf(c)[y]]).filter(([, x]) => Number.isFinite(x));
        const others = v.filter(([c]) => c !== "UKPP").map(([, x]) => x).sort((a, b) => a - b);
        const med = others.length ? (others.length % 2 ? others[(others.length - 1) / 2]
          : (others[others.length / 2 - 1] + others[others.length / 2]) / 2) : NaN;
        const u = centralOf("UKPP")[y];
        const dev = Number.isFinite(u) && Number.isFinite(med) && include.has("UKPP") ? u / med - 1 : NaN;
        const xs = v.map(([, x]) => x);
        return { year: y, synthesis: xs.length && !none ? xs.reduce((a, b) => a + b, 0) / xs.length : NaN,
                 low: xs.length && !none ? Math.min(...xs) : NaN, high: xs.length && !none ? Math.max(...xs) : NaN, n: xs.length,
                 med, dev, diverges: Number.isFinite(dev) && Math.abs(dev) > thr && others.length >= 2 };
      });
    }

    function drawBanner(rows) {
      banner.innerHTML = "";
      const div = rows.filter((r) => r.diverges);
      const old = shown.filter((m) => m.stale && include.has(m.code));
      if (!outsideTicked().length) {
        banner.className = "panel banner warn";
        banner.append(h("strong", {}, "No outside forecast is in the synthesis, so it is not shown."),
          ` Every outside forecast is more than ${meta.max_age_months || 12} months old, and the synthesis would just repeat UKPP. `
          + "Tick an older model below to compare against it anyway, or save newer Aurora, Cornwall Insight or Bloomberg files in data\\inbox\\third_party and click Update all data.");
        return;
      }
      banner.className = "panel banner " + (div.length ? "warn" : "ok");
      banner.append(h("strong", {}, div.length
        ? `UKPP differs from the other models by more than ${fmt.num(100 * thr, 0)}% in ${div.map((r) => r.year).join(", ")}.`
        : `UKPP is within ${fmt.num(100 * thr, 0)}% of the other models' median in every year shown.`),
        " ", div.length ? "The synthesis below averages all ticked models for a combined view; UKPP's own forecast is unchanged."
                       : "The synthesis is shown for reference.");
      if (old.length) banner.append(h("p", { class: "small" }, `Older editions: ${old.map(short).join(", ")}. ` +
        "Their near-term years were made before recent price moves, so part of any near-term gap is their age, not the models. " +
        "Drop newer files into the third-party folder and press Update all data."));
    }

    function draw() {
      const rows = synth();
      drawBanner(rows);
      const ds = [];
      const act = centralOf("ACTUAL");
      const yrsAll = [...new Set([...Object.keys(act).map(Number).filter((y) => y >= years[0] - 6), ...years])].sort((a, b) => a - b);
      ds.push({ label: "High", data: yrsAll.map((y) => ({ x: String(y), y: rows.find((r) => r.year === y)?.high ?? null })),
                borderColor: "transparent", backgroundColor: "rgba(47,91,234,.10)", fill: "+1", pointRadius: 0 });
      ds.push({ label: "Low", data: yrsAll.map((y) => ({ x: String(y), y: rows.find((r) => r.year === y)?.low ?? null })),
                borderColor: "transparent", pointRadius: 0, fill: false });
      ds.push({ label: "Synthesis", data: yrsAll.map((y) => ({ x: String(y), y: rows.find((r) => r.year === y)?.synthesis ?? null })),
                borderColor: App.cssVar("--ink") || "#222", borderWidth: 3, pointRadius: 3 });
      ds.push({ label: "Actual", data: yrsAll.map((y) => ({ x: String(y), y: act[y] ?? null })), borderColor: "#888",
                backgroundColor: "#888", showLine: false, pointRadius: 4, pointStyle: "rectRot" });
      for (const m of shown) {
        const c = centralOf(m.code);
        ds.push({ label: short(m), data: yrsAll.map((y) => ({ x: String(y), y: c[y] ?? null })), borderColor: COL[m.code],
                  borderWidth: m.code === "UKPP" ? 2.5 : 1.5, borderDash: m.kind === "own" ? [] : m.kind === "pestel" ? [2, 3] : [6, 4],
                  pointRadius: 2, hidden: !include.has(m.code) && m.code !== "UKPP_MODEL", spanGaps: false });
      }
      App.chart(chartEl, { type: "line", data: { labels: yrsAll.map(String), datasets: ds }, ariaLabel: "Annual price by model and synthesis",
        options: { interaction: { mode: "index", intersect: false },
          scales: { y: { title: { display: true, text: MN.perMWh() } } },
          plugins: { legend: { labels: { filter: (i) => !["High", "Low"].includes(i.text) } },
                     tooltip: { filter: (i) => i.raw.y !== null && !['High', 'Low'].includes(i.dataset.label), callbacks: { label: (c) => `${c.dataset.label}: ${fmt.num(c.raw.y, 1)}`,
                       afterBody: (items) => { const y = +items[0].label, r = rows.find((x) => x.year === y);
                         return r && Number.isFinite(r.dev) ? [`UKPP vs median of others: ${fmt.pct(100 * r.dev, 0)}${r.diverges ? "  (diverges)" : ""}`] : []; } } } } } });
      drawTable(rows);
    }

    function drawTable(rows) {
      tableEl.innerHTML = "";
      const cols = shown;
      tableEl.append(h("table", { class: "data" },
        h("thead", {}, h("tr", {}, h("th", {}, "Year"), ...cols.map((m) => h("th", { class: "num" + (include.has(m.code) ? "" : " muted"), title: short(m) }, head(m))),
          h("th", { class: "num" }, "Synthesis"), h("th", { class: "num" }, "Range"), h("th", { class: "num" }, "UKPP vs others"))),
        h("tbody", {}, ...rows.map((r) => h("tr", {}, h("td", {}, String(r.year)),
          ...cols.map((m) => { const v = centralOf(m.code)[r.year];
            return h("td", { class: "num" + (include.has(m.code) ? "" : " muted") }, Number.isFinite(v) ? fmt.num(v, 1) : "–"); }),
          h("td", { class: "num strong" }, fmt.num(r.synthesis, 1)),
          h("td", { class: "num muted" }, Number.isFinite(r.low) ? `${fmt.num(r.low, 0)}–${fmt.num(r.high, 0)}` : "–"),
          h("td", { class: "num" + (r.diverges ? " cell-warn" : "") }, Number.isFinite(r.dev) ? fmt.pct(100 * r.dev, 0) : "–"))))));
    }

    function sourcesTable() {
      const rows = models.filter((m) => m.code !== "ACTUAL");
      return h("div", { class: "table-wrap" }, h("table", { class: "data" },
        h("thead", {}, h("tr", {}, h("th", {}, "Model"), h("th", {}, "Edition"), h("th", {}, "Published in"), h("th", {}, "Notes"))),
        h("tbody", {}, ...rows.map((m) => h("tr", { class: m.latest ? "" : "muted" },
          h("td", {}, short(m), m.stale ? h("span", { class: "pill warn" }, "old") : null, m.latest ? null : h("span", { class: "pill" }, "superseded")),
          h("td", { class: "nowrap" }, m.vintage ? fmt.date(m.vintage) : "–"),
          h("td", { class: "nowrap" }, basisText(m.basis)),
          h("td", { class: "small wrap" }, [m.notes, m.source_file].filter(Boolean).join(" · ")))))));
    }
    function basisText(b) {
      if (!b) return "–";
      if (b === "nominal") return "money of the day";
      const m = b.match(/^real:(FY)?(\d{4})$/);
      return m ? (m[1] ? `real ${m[2]}-${String(+m[2] + 1).slice(2)} money` : `real ${m[2]} money`) : b;
    }

    function download() {
      const rows = synth();
      App.downloadCSV(`ukpp_synthesis_${meta.as_of}.csv`, [["year", ...shown.map((m) => m.code), "synthesis", "low", "high", "ukpp_vs_median_others", "diverges"],
        ...rows.map((r) => [r.year, ...shown.map((m) => centralOf(m.code)[r.year] ?? ""), r.synthesis, r.low, r.high, r.dev, r.diverges ? 1 : 0])]);
    }


    draw();
  },
});
