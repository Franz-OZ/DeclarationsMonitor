// Each year in the table opens to the full declaration.
document.querySelectorAll(".toggle").forEach(b => {
  const full = document.getElementById(b.getAttribute("aria-controls"));
  const set = open => {
    b.setAttribute("aria-expanded", open);
    // "until-found" lets the browser's own page search look inside closed years and open them.
    if (open) full.removeAttribute("hidden"); else full.setAttribute("hidden", "until-found");
  };
  b.closest("tr").addEventListener("click", e => {
    if (e.target.closest(".mark") || String(getSelection())) return;
    set(b.getAttribute("aria-expanded") !== "true");
  });
  full.addEventListener("beforematch", () => set(true));
  // A link can point to one declaration: #d170978
  const target = () => { if (location.hash === "#" + full.id) { set(true); b.scrollIntoView(); } };
  addEventListener("hashchange", target); target();
});

// A flag in the table of years explains itself with the text written out under that declaration.
document.querySelectorAll(".mark").forEach(b => explain(b, () => {
  const flag = document.getElementById(b.dataset.flag), lines = [...flag.querySelectorAll("p")];
  const copy = el => [...el.cloneNode(true).childNodes];
  const title = document.createDocumentFragment();
  title.append(...copy(flag.querySelector("b")));
  return { title, lines: lines.slice(0, 3).map(copy), total: lines.length };
}));
