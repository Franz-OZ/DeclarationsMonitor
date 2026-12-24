// The donations dashboard. Like officials.js, filters work on the data, never on the text shown.
// A donor is one personal or company number at the source; here it is only an id, so namesakes stay apart.
(async function () {
  const $ = id => document.getElementById(id);
  const [DATE, DONOR, PARTY, KIND, AMOUNT, FLAGS] = [0, 1, 2, 3, 4, 5];
  const data = await fetch("data/donations.json", { cache: "no-cache" }).then(r => { if (!r.ok) throw Error(r.status); return r.json(); });
  const { parties, kinds, donors, flags, rows } = data;
  for (const id in donors) donors[id].find = latin(donors[id].join(" ")).toLowerCase();
  const fmt = n => Math.round(n).toLocaleString("en-US");
  const exact = n => n.toLocaleString("en-US", { minimumFractionDigits: n % 1 ? 2 : 0, maximumFractionDigits: 2 });
  const EDGES = [100, 1000, 10000, 30000, 60000];
  const facets = {
    month: r => r[DATE].slice(0, 7), party: r => String(r[PARTY]), donor: r => String(r[DONOR]),
    size: r => String(EDGES.filter(e => r[AMOUNT] >= e).length), kind: r => String(r[KIND]),
    flag: r => r[FLAGS].map(f => f[0]),  // a donation can have several flags, so this one gives a list
  };

  // ---- state, kept in the address so a filtered view can be shared
  const start = new URLSearchParams(location.hash.slice(1));
  const state = { q: start.get("q") || "", year: start.get("year") || "all", sort: start.get("sort") || "date", up: start.get("up") === "1", shown: 50, allParties: false, picked: {} };
  for (const f in facets) state.picked[f] = new Set((start.get(f) || "").split(",").filter(Boolean));
  $("year").value = state.year;
  if (!$("year").value) $("year").value = state.year = "all";
  $("q").value = state.q;
  function remember() {
    const p = new URLSearchParams();
    if (state.q) p.set("q", state.q);
    if (state.year !== "all") p.set("year", state.year);
    if (state.sort !== "date") p.set("sort", state.sort);
    if (state.up) p.set("up", "1");
    for (const f in facets) if (state.picked[f].size) p.set(f, [...state.picked[f]].join(","));
    history.replaceState(null, "", p.size ? "#" + p : location.pathname);
  }
  const toggle = (f, key) => { const s = state.picked[f]; s.has(key) ? s.delete(key) : s.add(key); update(); };

  // ---- controls
  $("q").addEventListener("input", e => { state.q = e.target.value; update(); });
  $("year").addEventListener("change", e => { state.year = e.target.value; state.picked.month.clear(); update(); });
  $("clear").addEventListener("click", () => {
    state.q = $("q").value = ""; state.year = $("year").value = "all";
    for (const f in facets) state.picked[f].clear();
    update();
  });
  $("more").addEventListener("click", () => { state.shown += 50; table(); });
  $("parties").addEventListener("click", () => { state.allParties = !state.allParties; update(); });
  document.querySelectorAll("th button").forEach(b => b.addEventListener("click", () => {
    state.up = state.sort === b.dataset.sort ? !state.up : b.dataset.sort === "name";
    state.sort = b.dataset.sort; update();
  }));

  // ---- bar charts: a button per category, made when first needed
  const made = {};
  function bar(f, key, label) {
    return (made[f] ??= {})[key] ??= (() => {
      const b = document.createElement("button"); b.type = "button"; b.className = "bar";
      const l = document.createElement("span"), track = document.createElement("span"), fill = document.createElement("i"), n = document.createElement("b");
      l.append(...label()); track.className = "track"; track.append(fill); b.append(l, track, n);
      b.addEventListener("click", () => toggle(f, key));
      return { b, fill, n };
    })();
  }
  const labels = {
    party: key => [term(parties[key])],
    donor: key => { const s = document.createElement("span"); s.translate = false; s.append(donors[key][0], small(latinName(donors[key][0]))); return [s]; },
    size: key => [["100-ზე ნაკლები", "100–999", "1,000–9,999", "10,000–29,999", "30,000–59,999", "60,000+"][key]].map(term),
    kind: key => [term(kinds[key])],
    flag: key => [term(flags[key])],
  };
  function draw(f, keys, sums, total) {
    const max = Math.max(1, ...sums.values()), picked = state.picked[f], focus = document.activeElement;
    $(f).replaceChildren(...keys.map(key => {
      const { b, fill, n } = bar(f, key, () => labels[f](key)), v = sums.get(key) || 0, on = picked.has(key);
      fill.style.width = v ? Math.max(0.8, v / max * 100) + "%" : "0";
      n.textContent = fmt(v);
      b.title = total ? (v / total * 100).toFixed(1) + "%" : "";
      b.setAttribute("aria-pressed", on); b.classList.toggle("off", picked.size > 0 && !on);
      return b;
    }));
    if ($(f).contains(focus)) focus.focus();
  }

  // ---- amount by month
  const months = {}, all = [];
  const oldest = rows.reduce((a, r) => r[DATE] < a ? r[DATE] : a, "9"), newest = rows.reduce((a, r) => r[DATE] > a ? r[DATE] : a, "");
  for (let y = +oldest.slice(0, 4), m = 1; ; m === 12 ? (y++, m = 1) : m++) {
    const key = `${y}-${String(m).padStart(2, "0")}`;
    if (key > newest.slice(0, 7)) break;
    all.push(key);
    const b = document.createElement("button"), fill = document.createElement("i"); b.type = "button"; b.append(fill);
    months[key] = { b, fill, sum: 0, count: 0 };
    explain(b, () => ({ title: key.slice(5) + "." + key.slice(0, 4), lines: [[exact(months[key].sum) + " ₾"], [term("შემოწირულებები"), ": " + fmt(months[key].count)]] }));
    b.addEventListener("click", () => toggle("month", key));
  }
  function drawMonths(pool) {
    const shown = all.filter(k => state.year === "all" || k.startsWith(state.year)), picked = state.picked.month, focus = document.activeElement;
    for (const k of all) months[k].sum = months[k].count = 0;
    for (const r of pool) { const m = months[facets.month(r)]; m.sum += r[AMOUNT]; m.count++; }
    const max = Math.max(1, ...shown.map(k => months[k].sum)), step = 10 ** Math.floor(Math.log10(max));
    const top = [1, 2, 4, 5, 10].map(n => n * step).find(n => n >= max);
    $("top").textContent = fmt(top); $("half").textContent = top >= 2 ? fmt(top / 2) : "";
    $("month").replaceChildren(...shown.map(k => {
      const { b, fill, sum } = months[k], on = picked.has(k), first = k.endsWith("-01");
      fill.style.height = sum ? Math.max(0.6, sum / top * 100) + "%" : "0";
      b.dataset.label = state.year === "all" ? (first ? k.slice(0, 4) : "") : k.slice(5);
      b.setAttribute("aria-label", `${k.slice(5)}.${k.slice(0, 4)}: ${fmt(sum)} ₾`);
      b.setAttribute("aria-pressed", on); b.classList.toggle("off", picked.size > 0 && !on);
      return b;
    }));
    if ($("month").contains(focus)) focus.focus();
  }

  let found = [];
  const sumBy = (pool, f, value) => { const m = new Map(); for (const r of pool) { const k = facets[f](r); m.set(k, (m.get(k) || 0) + value(r)); } return m; };
  const largest = m => [...m.keys()].sort((a, b) => m.get(b) - m.get(a));
  function update() {
    state.shown = 50;
    const words = latin(state.q).toLowerCase().replace(/['’`]/g, "").split(/\s+/).filter(Boolean);
    const base = rows.filter(r => (state.year === "all" || r[DATE].startsWith(state.year)) && words.every(w => donors[r[DONOR]].find.includes(w)));
    // Each chart ignores its own selection, so the bars you did not pick stay visible.
    const but = skip => base.filter(r => Object.keys(facets).every(f => f === skip || !state.picked[f].size || [facets[f](r)].flat().some(v => state.picked[f].has(v))));
    const money = r => r[AMOUNT], one = () => 1, total = pool => pool.reduce((a, r) => a + r[AMOUNT], 0);
    drawMonths(but("month"));
    for (const f of ["party", "donor"]) {
      const pool = but(f), sums = sumBy(pool, f, money), order = largest(sums);
      const keys = f === "party" && state.allParties ? order : order.slice(0, 10);
      for (const k of state.picked[f]) if (!keys.includes(k) && (parties[k] || donors[k])) keys.push(k);
      draw(f, keys, sums, total(pool));
      if (f === "party") {
        $("parties").hidden = order.length <= 10;
        $("parties").replaceChildren(term(state.allParties ? "ნაკლების ჩვენება" : "ყველა პარტიის ჩვენება"));
      }
    }
    for (const [f, n] of [["size", EDGES.length + 1], ["kind", kinds.length]]) {
      const pool = but(f);
      draw(f, Array.from({ length: n }, (_, i) => String(i)), sumBy(pool, f, one), pool.length);
    }
    // Flags are about people, so this chart counts donors.
    const pool = but("flag"), people = new Map();
    for (const r of pool) for (const k of facets.flag(r)) people.set(k, (people.get(k) || new Set()).add(r[DONOR]));
    draw("flag", Object.keys(flags), new Map([...people].map(([k, s]) => [k, s.size])), new Set(pool.map(r => r[DONOR])).size);
    found = but();
    const size = { amount: money, flags: r => r[FLAGS].length }[state.sort], name = r => donors[r[DONOR]][0];
    found.sort((a, b) => (state.sort === "name" ? name(a).localeCompare(name(b), "ka") : size ? size(a) - size(b) : a[DATE] < b[DATE] ? -1 : a[DATE] > b[DATE] ? 1 : 0)
      * (state.up ? 1 : -1) || (a[DATE] < b[DATE] ? 1 : a[DATE] > b[DATE] ? -1 : 0) || name(a).localeCompare(name(b), "ka"));
    document.querySelectorAll("th button").forEach(b => b.closest("th").setAttribute("aria-sort",
      b.dataset.sort === state.sort ? (state.up ? "ascending" : "descending") : "none"));
    $("sum").textContent = fmt(total(found)) + " ₾";
    $("count").textContent = fmt(found.length);
    $("people").textContent = fmt(new Set(found.map(r => r[DONOR])).size);
    // The chosen donors, next to the table, each with a way back.
    $("chosen").replaceChildren(...[...state.picked.donor].filter(k => donors[k]).map(k => {
      const b = document.createElement("button"), s = document.createElement("span"); b.type = "button"; b.className = "plain";
      s.translate = false; s.append(donors[k][0]); b.append(s, " ✕"); b.setAttribute("aria-label", `${donors[k][0]} ✕`);
      b.addEventListener("click", () => toggle("donor", k));
      return b;
    }));
    remember(); table();
  }

  function small(text) { const s = document.createElement("small"); s.append(text); return s; }
  function cell(tr, cls, ...kids) { const td = document.createElement("td"); if (cls) td.className = cls; td.append(...kids); tr.append(td); }
  function table() {
    hideTip();
    const body = document.createDocumentFragment();
    for (const r of found.slice(0, state.shown)) {
      const tr = document.createElement("tr"), b = document.createElement("button"), la = small(latinName(donors[r[DONOR]][0])), key = String(r[DONOR]);
      b.type = "button"; b.className = "link"; b.textContent = donors[key][0]; b.translate = la.translate = false; la.lang = "ka-Latn";
      b.addEventListener("click", () => { state.picked.donor = new Set([key]); update(); $("chosen").scrollIntoView({ block: "center" }); });
      cell(tr, "d", r[DATE].split("-").reverse().join("."));
      cell(tr, "", b, la);
      cell(tr, "marks", ...r[FLAGS].map(f => flagMark(flags[f[0]], f)));
      cell(tr, "w", term(parties[r[PARTY]]));
      cell(tr, "", term(kinds[r[KIND]]));
      cell(tr, "n", exact(r[AMOUNT]));
      body.append(tr);
    }
    $("rows").replaceChildren(body);
    $("none").hidden = found.length > 0;
    $("more").hidden = found.length <= state.shown;
  }
  update();
  document.body.classList.add("ready");
})();
