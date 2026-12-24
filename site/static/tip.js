// The box that explains a red flag on hover, keyboard focus or tap. Used by both tables and the person pages.
(function () {
  const tip = document.createElement("div");
  tip.id = "tip"; tip.setAttribute("role", "tooltip"); tip.hidden = true;
  document.body.append(tip);
  const hide = () => { tip.hidden = true; };
  // content() gives { title, lines, total } when the box opens, so it is always in the current language.
  // years, newest first, is given when the flag was looked for in several declarations; the lines are from the newest.
  window.hideTip = hide;
  window.explain = function (b, content) {
    b.setAttribute("aria-describedby", "tip");
    const show = () => {
      const { title, lines, total, years = [] } = content(), head = document.createElement("b");
      head.append(title);
      const row = (...kids) => { const p = document.createElement("p"); p.append(...kids); return p; };
      const rows = lines.map(l => row(...l));
      if (total > lines.length) rows.push(row(term("და კიდევ"), ` ${total - lines.length}`));
      if (years.length) rows.unshift(row(term("დეკლარაციის წელი"), `: ${years[0]}`));
      if (years.length > 1) rows.push(row(term("აგრეთვე"), `: ${years.slice(1).join(", ")}`));
      tip.replaceChildren(head, ...rows);
      tip.hidden = false;
      const at = b.getBoundingClientRect(), w = tip.offsetWidth, h = tip.offsetHeight;
      tip.style.left = Math.max(8, Math.min(at.left + at.width / 2 - w / 2, document.documentElement.clientWidth - w - 8)) + "px";
      tip.style.top = (at.top - h - 6 > 8 ? at.top - h - 6 : at.bottom + 6) + "px";
    };
    for (const e of ["mouseenter", "focus", "click"]) b.addEventListener(e, show);
    for (const e of ["mouseleave", "blur"]) b.addEventListener(e, hide);
  };
  // One icon per flag, copied from the one in the note under the table.
  window.flagMark = function (title, [, evidence, total, years]) {
    const b = document.createElement("button"); b.type = "button"; b.className = "mark";
    b.setAttribute("aria-label", tr(title));
    b.append(document.querySelector("svg.flag").cloneNode(true));
    explain(b, () => ({ title: term(title), lines: evidence.map(([label, value]) => [term(label), ": ", term(value)]), total, years }));
    return b;
  };
  addEventListener("scroll", hide, true);
  addEventListener("keydown", e => { if (e.key === "Escape") hide(); });
})();
