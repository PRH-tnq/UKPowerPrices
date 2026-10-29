/* Data sources: provenance, licences, freshness of each pipeline job, and the full series catalogue. */
App.register({
  id: "sources",
  async mount(view) {
    const { h, fmt, api } = App;
    const d = await api("sources.list");
    const jobs = h("table", { class: "data" }, h("thead", {}, h("tr", {}, ["Job", "Result", "Rows", "Finished", "Message"].map((t) => h("th", {}, t)))),
      h("tbody", {}, d.jobs.map((j) => h("tr", {},
        h("td", { class: "nowrap" }, j.job),
        h("td", {}, h("span", { class: "pill " + (j.status === "ok" ? "ok" : j.status === "warn" ? "warn" : "err") }, j.status)),
        h("td", { class: "num" }, fmt.big(+j.rows_written)),
        h("td", { class: "nowrap" }, fmt.date(j.finished_at)),
        h("td", { class: "ellipsis small muted", title: j.message || "" }, j.message || "")))));
    const srcs = h("table", { class: "data" }, h("thead", {}, h("tr", {}, ["Source", "Licence", "Series", "Projects", "Data to", "Attribution"].map((t) => h("th", {}, t)))),
      h("tbody", {}, d.sources.map((s) => h("tr", {},
        h("td", {}, s.url ? h("a", { href: s.url, target: "_blank", rel: "noopener" }, s.name) : s.name, h("div", { class: "tiny muted" }, s.code + " · " + s.access_kind)),
        h("td", { class: "small" }, s.licence || "–"),
        h("td", { class: "num" }, fmt.big(+s.n_series)), h("td", { class: "num" }, fmt.big(+s.n_projects)),
        h("td", { class: "nowrap" }, fmt.date(s.last_date)),
        h("td", { class: "small muted" }, s.attribution || "")))));
    const cats = h("table", { class: "data" }, h("thead", {}, h("tr", {}, ["Category", "Series", "From", "To", "Observations"].map((t) => h("th", {}, t)))),
      h("tbody", {}, d.categories.map((c) => h("tr", { class: "clickable", onclick: () => App.go("explorer", {}) },
        h("td", {}, fmt.label(c.category)), h("td", { class: "num" }, c.n), h("td", {}, fmt.date(c.first_date)), h("td", {}, fmt.date(c.last_date)), h("td", { class: "num" }, fmt.big(+c.obs))))));
    view.append(
      h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, "Latest pipeline jobs")),
        d.jobs.length ? h("div", { class: "table-wrap" }, jobs) : App.empty("No jobs logged yet", "Jobs appear after the first sync from your PC.")),
      h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, "Coverage by category")), h("div", { class: "table-wrap" }, cats)),
      h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", {}, "Sources and licences"),
        h("span", { class: "muted" }, "Attribution text must accompany any chart or table you publish from this data.")), h("div", { class: "table-wrap" }, srcs)));
  },
});
