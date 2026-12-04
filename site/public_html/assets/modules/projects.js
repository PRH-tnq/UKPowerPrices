/* Projects: search the global project register, see lifecycle dates and every published characteristic. */
App.register({
  id: "projects",
  async mount(view, params) {
    const { h, fmt, api } = App;
    const st = {
      q: params.q || "", sector: params.sector || "", technology: params.technology || "", status: params.status || "",
      region: params.region || "", country: params.country || "", nation: params.nation || "", source: params.source || "", min_mw: params.min_mw || "",
      ms: params.ms || "", ms_from: params.ms_from || "", ms_to: params.ms_to || "", sort: params.sort || "capacity", page: Number(params.page || 1),
    };
    const facets = await api("projects.facets");
    const NATION = { ENG: "England", SCT: "Scotland", WLS: "Wales", NIR: "Northern Ireland" };
    const opt = (rows, labelFn) => [["", "All"], ...rows.map((r) => [r.v, `${labelFn ? labelFn(r) : fmt.label(r.v)} (${fmt.big(r.n)})`])];
    const q = h("input", { type: "search", value: st.q, placeholder: "Name, operator or owner", "aria-label": "Search projects" });
    q.addEventListener("input", App.debounce(() => { st.q = q.value; st.page = 1; load(); }, 350));
    const minMw = h("input", { type: "number", min: 0, value: st.min_mw, style: { width: "100px" }, "aria-label": "Minimum MW" });
    minMw.addEventListener("change", () => { st.min_mw = minMw.value; st.page = 1; load(); });
    const msFrom = h("input", { type: "date", value: st.ms_from, "aria-label": "Milestone from" });
    const msTo = h("input", { type: "date", value: st.ms_to, "aria-label": "Milestone to" });
    msFrom.addEventListener("change", () => { st.ms_from = msFrom.value; st.page = 1; load(); });
    msTo.addEventListener("change", () => { st.ms_to = msTo.value; st.page = 1; load(); });
    const set = (k) => (v) => { st[k] = v; st.page = 1; load(); };
    const milestones = [["", "Any milestone"], ["first_mention", "First public mention"], ["planning_submitted", "Planning submitted"],
      ["planning_approved", "Planning approved"], ["fid", "Final investment decision"], ["construction_start", "Construction start"],
      ["commissioned", "Commissioned"], ["production_start", "Production start"], ["decommissioned", "Decommissioned"]];

    const statusChart = h("div", { class: "chart-box short" });
    const yearChart = h("div", { class: "chart-box short" });
    const tableEl = h("div", {});
    view.append(
      h("div", { class: "panel" }, h("div", { class: "toolbar" },
        h("label", { class: "field grow" }, "Search", q),
        h("label", { class: "field" }, "Sector", App.select(opt(facets.sector), st.sector, set("sector"))),
        h("label", { class: "field" }, "Technology", App.select(opt(facets.technology), st.technology, set("technology"))),
        h("label", { class: "field" }, "Status", App.select(opt(facets.status), st.status, set("status"))),
        h("label", { class: "field" }, "Region", App.select(opt(facets.region), st.region, set("region"))),
        h("label", { class: "field" }, "Country", App.select(opt(facets.country, (r) => r.label || r.v), st.country, set("country"))),
        (facets.nation || []).length ? h("label", { class: "field", title: "Within the UK. Great Britain = England, Scotland and Wales; Northern Ireland is in the all-island market." },
          "UK nation", App.select(opt(facets.nation, (r) => NATION[r.v] || r.v), st.nation, set("nation"))) : null,
        h("label", { class: "field" }, "Source", App.select(opt(facets.source, (r) => r.label), st.source, set("source"))),
        h("label", { class: "field" }, "Min MW", minMw),
        h("label", { class: "field" }, "Milestone", App.select(milestones, st.ms, set("ms"))),
        h("label", { class: "field" }, "between", msFrom), h("label", { class: "field" }, "and", msTo))),
      h("div", { class: "grid cols-2" },
        h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, "Capacity by status"), h("span", { class: "muted" }, "Projects matching the filters")), statusChart),
        h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, "Lifecycle events per year"), h("span", { class: "muted" }, "MW reaching each milestone")), yearChart)),
      h("div", { class: "panel" }, tableEl),
      h("p", { class: "note" }, "Where two sources list the same project (for example REPD and Global Energy Monitor in Great Britain) the records are merged into one, and the project page lists the others under 'also listed as'. UK reactors are at net capacity. Year-only dates are placed at 1 July."));

    const STATUS_ORDER = ["announced", "pre_permit", "permitted", "fid", "construction", "operating", "mothballed", "shelved", "cancelled", "retired", "unknown"];
    async function load() {
      const p = { ...st };
      App.setParams({ ...p, page: st.page > 1 ? st.page : "", sort: st.sort !== "capacity" ? st.sort : "" });
      App.loading(tableEl);
      try {
        const [res, sum] = await Promise.all([api("projects.search", p), api("projects.summary", p)]);
        renderTable(res);
        const bs = [...sum.by_status].sort((a, b) => STATUS_ORDER.indexOf(a.status) - STATUS_ORDER.indexOf(b.status));
        App.chart(statusChart, { type: "bar", ariaLabel: "Capacity by status",
          data: { labels: bs.map((r) => fmt.label(r.status)), datasets: [{ label: "MW", data: bs.map((r) => r.mw || 0), backgroundColor: App.cssVar("--accent") }] },
          options: { indexAxis: "y", plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => `${fmt.mw(c.raw)} · ${fmt.big(bs[c.dataIndex].n)} projects` } } },
                     scales: { x: { ticks: { callback: (v) => fmt.mw(v) } } } } });
        const series = [["first_mention", "First mention", "#9aa7b4"], ["fid", "FID", "#d08a00"], ["construction_start", "Construction start", "#2f5bea"], ["commissioned", "Commissioned", "#0f8b8d"]];
        const years = [...new Set(series.flatMap(([k]) => (sum.by_year[k] || []).map((r) => +r.y)))].filter((y) => y >= 1990).sort();
        App.chart(yearChart, { type: "line", ariaLabel: "Lifecycle events per year",
          data: { labels: years, datasets: series.map(([k, label, col]) => { const m = new Map((sum.by_year[k] || []).map((r) => [+r.y, +r.mw || 0]));
            return { label, data: years.map((y) => m.get(y) || 0), borderColor: col, backgroundColor: col, pointRadius: 0, borderWidth: 1.6, tension: 0.2 }; }) },
          options: { interaction: { mode: "index", intersect: false }, scales: { y: { ticks: { callback: (v) => fmt.mw(v) } } },
                     plugins: { tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${fmt.mw(c.raw)}` } } } } });
      } catch (e) { App.errorBox(tableEl, e); }
    }

    function dateCell(dd, key) {
      const x = dd && dd[key];
      if (!x) return h("td", { class: "muted nowrap" }, "–");
      const txt = x.precision === "year" ? x.date.slice(0, 4) : x.precision === "month" ? x.date.slice(0, 7) : x.date;
      return h("td", { class: "nowrap" + (x.estimate ? " muted" : ""), title: x.estimate ? "Planned / estimated" : x.precision + " precision" }, txt + (x.estimate ? " (est.)" : ""));
    }

    function renderTable(res) {
      tableEl.innerHTML = "";
      const sortSel = App.select([["capacity", "Largest first"], ["name", "Name"], ["country", "Country"], ["reserves", "Oil reserves"], ["updated", "Recently updated"]], st.sort, (v) => { st.sort = v; st.page = 1; load(); });
      tableEl.appendChild(h("div", { class: "panel-head" }, h("h2", {}, `${fmt.num(res.total, 0)} projects`), h("span", { class: "spacer" }), h("label", { class: "field" }, "Sort", sortSel)));
      if (!res.rows.length) { tableEl.appendChild(App.empty("No projects match", "Clear a filter or search for a shorter name.")); return; }
      const tbl = h("table", { class: "data" }, h("thead", {}, h("tr", {},
        ["Project", "Technology", "Status", "Country", "Capacity", "First mention", "FID", "Construction", "Online", "Source"].map((t, i) => h("th", { class: i === 4 ? "num" : "" }, t)))));
      const tb = h("tbody");
      res.rows.forEach((r) => {
        const cap = r.capacity_mw ? fmt.mw(r.capacity_mw) : r.capacity_value ? `${fmt.auto(+r.capacity_value)} ${r.capacity_unit || ""}` :
          r.reserves_oil_mmbbl ? `${fmt.auto(+r.reserves_oil_mmbbl)} mmbbl` : "–";
        const dd = r.dates;
        tb.appendChild(h("tr", { class: "clickable", tabindex: "0", onclick: () => openProject(r.id), onkeydown: (e) => { if (e.key === "Enter") openProject(r.id); } },
          h("td", { class: "ellipsis", title: r.name }, r.name, r.phase_name ? h("div", { class: "tiny muted" }, r.phase_name) : null),
          h("td", { class: "nowrap" }, fmt.label(r.technology)),
          h("td", { class: "nowrap status-" + r.status }, fmt.label(r.status)),
          h("td", {}, r.country_iso3 || "–"),
          h("td", { class: "num nowrap" }, cap),
          dateCell(dd, "first_mention"), dateCell(dd, "fid"), dateCell(dd, "construction_start"),
          dd.commissioned ? dateCell(dd, "commissioned") : dateCell(dd, "production_start"),
          h("td", { class: "muted small nowrap" }, r.source_code)));
      });
      tbl.appendChild(tb);
      const pages = Math.max(1, Math.ceil(res.total / res.per_page));
      tableEl.append(h("div", { class: "table-wrap" }, tbl), h("div", { class: "pager" },
        h("button", { class: "btn small", type: "button", disabled: st.page <= 1, onclick: () => { st.page--; load(); } }, "Previous"),
        `Page ${st.page} of ${fmt.num(pages, 0)}`,
        h("button", { class: "btn small", type: "button", disabled: st.page >= pages, onclick: () => { st.page++; load(); } }, "Next")));
    }

    const MS_LABEL = Object.fromEntries(milestones.filter(([k]) => k));
    async function openProject(id) {
      App.drawer((close) => {
        const body = h("div", { style: { display: "flex", flexDirection: "column", gap: "16px" } }, h("div", { class: "loading" }, "Loading project…"));
        api("projects.get", { id }).then((d) => {
          const p = d.project;
          body.innerHTML = "";
          const fact = (k, v) => (v === null || v === undefined || v === "" ? null : [h("dt", {}, k), h("dd", {}, v)]);
          const map = p.latitude && p.longitude ? h("a", { href: `https://www.openstreetmap.org/?mlat=${p.latitude}&mlon=${p.longitude}#map=11/${p.latitude}/${p.longitude}`, target: "_blank", rel: "noopener" }, `${(+p.latitude).toFixed(4)}, ${(+p.longitude).toFixed(4)}`) : null;
          body.append(
            h("dl", { class: "facts" },
              fact("Status", h("span", { class: "status-" + p.status }, fmt.label(p.status) + (p.status_raw ? ` (${p.status_raw})` : ""))),
              fact("Technology", fmt.label(p.technology) + (p.sub_technology ? ` — ${p.sub_technology}` : "")),
              fact("Capacity", p.capacity_value ? `${fmt.auto(+p.capacity_value)} ${p.capacity_unit || ""}` : null),
              fact("Storage", p.storage_mwh ? `${fmt.auto(+p.storage_mwh)} MWh${p.duration_h ? `, ${fmt.num(+p.duration_h, 1)} h` : ""}` : null),
              fact("Reserves", p.reserves_oil_mmbbl || p.reserves_gas_bcm ? `${p.reserves_oil_mmbbl ? fmt.auto(+p.reserves_oil_mmbbl) + " mmbbl oil" : ""} ${p.reserves_gas_bcm ? fmt.auto(+p.reserves_gas_bcm) + " bcm gas" : ""}` : null),
              fact("Location", [p.location_text, p.admin_area, NATION[p.uk_nation], p.country_iso3].filter(Boolean).join(", ")),
              fact("Coordinates", map), fact("On/offshore", p.onshore_offshore !== "unknown" ? fmt.label(p.onshore_offshore) : null),
              fact("Operator", p.operator), fact("Owners", p.owners), fact("Developer", p.developer), fact("EPC", p.epc_contractor),
              fact("Offtaker", p.offtaker), fact("Revenue model", p.revenue_model), fact("CfD round", p.cfd_round),
              fact("Strike price", p.strike_price ? `${p.strike_price} ${p.strike_price_unit || ""}` : null),
              fact("Capex", p.capex_value ? `${fmt.big(+p.capex_value)} ${p.capex_currency || ""} (${p.capex_year || "?"})` : null),
              fact("Discovered", p.discovery_year),
              fact("Source", h("span", {}, p.source_name, p.source_url ? [" — ", h("a", { href: p.source_url, target: "_blank", rel: "noopener" }, "record")] : null)),
              fact("Licence", p.attribution || p.licence)),
            h("div", {}, h("h3", { style: { marginBottom: "10px" } }, "Lifecycle"),
              d.milestones.length ? h("ol", { class: "timeline" }, d.milestones.map((m) => h("li", { class: m.is_estimate ? "est" : "" },
                h("div", { class: "when" }, m.date_precision === "year" ? m.event_date.slice(0, 4) : m.date_precision === "month" ? m.event_date.slice(0, 7) : fmt.date(m.event_date),
                  m.is_estimate ? h("span", { class: "muted" }, " planned") : null),
                h("div", { class: "what" }, MS_LABEL[m.milestone] || fmt.label(m.milestone), " · ", m.source_code, m.note ? ` · ${m.note}` : ""))))
                : h("p", { class: "muted" }, "No dated milestones published.")),
            d.phases.length > 1 ? h("div", {}, h("h3", {}, "Phases / units"), h("ul", {}, d.phases.map((x) => h("li", {}, `${x.phase_name || x.name} — ${fmt.label(x.status)}, ${fmt.mw(x.capacity_mw)}`)))) : null,
            d.attributes.length ? h("div", {}, h("h3", { style: { marginBottom: "8px" } }, "Other published characteristics"),
              h("dl", { class: "facts" }, d.attributes.map((a) => [h("dt", {}, fmt.label(a.attr_key)), h("dd", {}, a.value_text + (a.unit ? " " + a.unit : ""))]))) : null);
          body.parentNode.querySelector("h2").textContent = p.name + (p.phase_name ? ` — ${p.phase_name}` : "");
        }).catch((e) => App.errorBox(body, e));
        return h("div", { style: { display: "contents" } },
          h("header", {}, h("h2", {}, "Project"), h("span", { class: "spacer" }), h("button", { class: "btn ghost", type: "button", onclick: close }, "Close")), body);
      });
    }

    load();
  },
});
