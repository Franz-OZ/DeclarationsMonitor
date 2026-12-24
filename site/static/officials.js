// The officials dashboard: every filter works on the data, never on the text shown,
// so it keeps working when the browser has translated the page.
(async function () {
  const $ = id => document.getElementById(id);
  const [ID, NAME, ORG, POSITION, DATE, PROPS, FAMILY, CARS, BIZ, INCOME, FLAGS] = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10];
  const start = new URLSearchParams(location.hash.slice(1)), firstYear = "all";  // each official's latest declaration
  $("year").value = start.get("year") || firstYear;
  if (!$("year").value) $("year").value = firstYear;
  // Each year is its own file, read when it is first chosen.
  const files = {};
  const read = year => files[year] ??= fetch(`data/${year}.json`, { cache: "no-cache" }).then(r => { if (!r.ok) throw Error(r.status); return r.json(); }).then(d => {
    d.rows.forEach(r => { r.find = latin(r[NAME]).toLowerCase(); });
    return d;
  }).catch(e => { delete files[year]; throw e; });
  let data = await read($("year").value);
  const fmt = n => Math.round(n).toLocaleString("en-US");
  const day = d => d.split("-").reverse().join(".");
  const facets = {
    type: { value: r => data.orgs[r[ORG]][1], labels: data.types },
    props: { value: r => bin(r[PROPS], [1, 2, 4, 7, 11, 21]), labels: ["არ აქვს", "1", "2–3", "4–6", "7–10", "11–20", "21+"] },
    income: { value: r => r[INCOME] <= 0 ? 0 : 1 + bin(r[INCOME], [20000, 40000, 60000, 100000, 200000]),
      labels: ["არ აქვს", "ნაკლები 20,000", "20,000–40,000", "40,000–60,000", "60,000–100,000", "100,000–200,000", "200,000+"] },
    biz: { value: r => bin(r[BIZ], [1, 2, 3, 6]), labels: ["არ აქვს", "1", "2", "3–5", "6+"] },
  };
  // A person can have several flags, so this one gives a list; the others give a single value.
  const codes = Object.keys(data.flags);
  facets.flag = { value: r => r[FLAGS].map(f => codes.indexOf(f[0])), labels: Object.values(data.flags) };
  const values = (f, r) => [facets[f].value(r)].flat();
  function bin(n, edges) { let i = 0; while (i < edges.length && n >= edges[i]) i++; return i; }

  // ---- state, kept in the address so a filtered view can be shared
  const state = { q: start.get("q") || "", org: start.get("org") || "", year: $("year").value,
    sort: start.get("sort") || "props", up: start.get("up") === "1", shown: 50, picked: {} };
  for (const f in facets) state.picked[f] = new Set((start.get(f) || "").split(",").filter(Boolean).map(Number));

  function remember() {
    const p = new URLSearchParams();
    if (state.q) p.set("q", state.q);
    if (state.org) p.set("org", state.org);
    if (state.year !== firstYear) p.set("year", state.year);
    if (state.sort !== "props") p.set("sort", state.sort);
    if (state.up) p.set("up", "1");
    for (const f in facets) if (state.picked[f].size) p.set(f, [...state.picked[f]].join(","));
    history.replaceState(null, "", p.size ? "#" + p : location.pathname);
  }

  // ---- controls
  let groups = [];
  const nameGroups = () => groups.forEach((g, i) => { g.label = tr(data.types[i]); });
  function listOrgs() {
    const orgs = [...data.orgs].sort((a, b) => a[0].localeCompare(b[0], "ka"));
    groups.forEach(g => g.remove());
    groups = data.types.map((type, i) => {
      const g = document.createElement("optgroup");
      g.append(...orgs.filter(o => o[1] === i).map(([name]) => new Option(name, name)));
      if (g.children.length) $("org").append(g);
      return g;
    });
    nameGroups();
    $("org").value = state.org;
    if ($("org").selectedIndex < 0) $("org").value = state.org = "";  // nobody there filed that year
  }
  document.addEventListener("langchange", nameGroups); listOrgs();
  $("q").value = state.q;
  async function pickYear(year) {
    state.year = $("year").value = year;
    let next;
    try { next = await read(year); } catch { if (state.year === year) $("year").value = state.year = shownYear; return; }
    if (state.year !== year) return;  // another year was chosen while this one loaded
    data = next; shownYear = year; listOrgs(); hideEmpty(); update();
  }
  let shownYear = state.year;
  $("q").addEventListener("input", e => { state.q = e.target.value; update(); });
  $("org").addEventListener("change", e => { state.org = e.target.value; update(); });
  $("year").addEventListener("change", e => pickYear(e.target.value));
  $("clear").addEventListener("click", () => {
    state.q = state.org = $("q").value = $("org").value = "";
    for (const f in facets) state.picked[f].clear();
    pickYear(firstYear);
  });
  $("more").addEventListener("click", () => { state.shown += 50; table(); });
  document.querySelectorAll("th button").forEach(b => b.addEventListener("click", () => {
    state.up = state.sort === b.dataset.sort ? !state.up : b.dataset.sort === "name";
    state.sort = b.dataset.sort; update();
  }));

  // ---- charts: rows are built once, then only their numbers change
  const bars = {};
  for (const f in facets) {
    bars[f] = facets[f].labels.map((label, i) => {
      const b = document.createElement("button"); b.type = "button"; b.className = "bar";
      const l = document.createElement("span"), track = document.createElement("span"), fill = document.createElement("i"), n = document.createElement("b");
      l.append(term(label)); track.className = "track"; track.append(fill); b.append(l, track, n);
      b.addEventListener("click", () => { const s = state.picked[f]; s.has(i) ? s.delete(i) : s.add(i); update(); });
      $(f).append(b);
      return { b, fill, n };
    });
  }

  function hideEmpty() {  // categories nobody falls into that year
    for (const f in facets) {
      const used = new Set(data.rows.flatMap(r => values(f, r)));
      bars[f].forEach(({ b }, i) => { b.hidden = !used.has(i) && !state.picked[f].has(i); });
    }
  }

  let found = [];
  function update() {
    state.shown = 50;
    const words = latin(state.q).toLowerCase().replace(/['’`]/g, "").split(/\s+/).filter(Boolean);
    const base = data.rows.filter(r => (!state.org || data.orgs[r[ORG]][0] === state.org) && words.every(w => r.find.includes(w)));
    const ok = (r, skip) => Object.keys(facets).every(f => f === skip || !state.picked[f].size || values(f, r).some(v => state.picked[f].has(v)));
    for (const f in facets) {
      // Each chart ignores its own selection, so the bars you did not pick stay visible.
      const pool = base.filter(r => ok(r, f)), counts = facets[f].labels.map(() => 0);
      pool.forEach(r => values(f, r).forEach(v => counts[v]++));
      const max = Math.max(1, ...counts), any = state.picked[f].size > 0;
      bars[f].forEach(({ b, fill, n }, i) => {
        const on = state.picked[f].has(i);
        fill.style.width = counts[i] ? Math.max(0.8, counts[i] / max * 100) + "%" : "0";
        n.textContent = fmt(counts[i]);
        b.title = pool.length ? (counts[i] / pool.length * 100).toFixed(1) + "%" : "";
        b.setAttribute("aria-pressed", on); b.classList.toggle("off", any && !on);
      });
    }
    found = base.filter(r => ok(r));
    const size = v => Array.isArray(v) ? v.length : v;
    const key = { flags: FLAGS, name: NAME, date: DATE, props: PROPS, cars: CARS, biz: BIZ, income: INCOME }[state.sort] ?? PROPS;
    found.sort((a, b) => (key === NAME ? a[NAME].localeCompare(b[NAME], "ka") : size(a[key]) < size(b[key]) ? -1 : size(a[key]) > size(b[key]) ? 1 : 0)
      * (state.up ? 1 : -1) || a[NAME].localeCompare(b[NAME], "ka"));
    document.querySelectorAll("th button").forEach(b => b.closest("th").setAttribute("aria-sort",
      b.dataset.sort === state.sort ? (state.up ? "ascending" : "descending") : "none"));
    $("count").textContent = fmt(found.length);
    remember(); table();
  }

  function cell(tr, cls, ...kids) { const td = document.createElement("td"); if (cls) td.className = cls; td.append(...kids); tr.append(td); }
  function small(text) { const s = document.createElement("small"); s.append(text); return s; }
  function table() {
    hideTip();
    const body = document.createDocumentFragment();
    for (const r of found.slice(0, state.shown)) {
      const tr = document.createElement("tr"), a = document.createElement("a"), la = document.createElement("small");
      a.href = "person/" + r[ID] + ".html"; a.textContent = r[NAME]; a.translate = false;
      la.textContent = latinName(r[NAME]); la.translate = false; la.lang = "ka-Latn";
      cell(tr, "", a, la);
      cell(tr, "marks", ...r[FLAGS].map(f => flagMark(data.flags[f[0]], f)));
      cell(tr, "", r[POSITION], small(data.orgs[r[ORG]][0]));
      cell(tr, "d", day(r[DATE]));
      const family = small(""); if (r[FAMILY]) family.append(term("მათ შორის ოჯახის:"), " " + r[FAMILY]);
      cell(tr, "n", fmt(r[PROPS]), family);
      cell(tr, "n", fmt(r[CARS])); cell(tr, "n", fmt(r[BIZ]));
      cell(tr, "n", fmt(r[INCOME]));
      body.append(tr);
    }
    $("rows").replaceChildren(body);
    $("none").hidden = found.length > 0;
    $("more").hidden = found.length <= state.shown;
  }
  hideEmpty(); update();
  document.body.classList.add("ready");
})();
