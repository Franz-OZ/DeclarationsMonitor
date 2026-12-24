// Menus, labels and common categories switch language here. Everything else is plain Georgian
// text in the page, so the browser's own translation can handle it.
(function () {
  const original = new WeakMap();
  const saved = () => { try { return localStorage.getItem("lang"); } catch { return null; } };
  let lang = saved() === "en" ? "en" : "ka";
  function apply(el) {
    if (!original.has(el)) original.set(el, el.textContent);
    const ka = original.get(el), en = window.TERMS[ka];
    if (lang === "en" && en) { el.textContent = en; el.lang = "en"; }
    else { el.textContent = ka; el.removeAttribute("lang"); }
  }
  function applyAll() {
    document.querySelectorAll(".t").forEach(apply);
    document.querySelectorAll("[data-ph]").forEach(el => { el.placeholder = tr(el.dataset.ph); });
    document.querySelectorAll("[data-show]").forEach(el => { el.hidden = el.dataset.show !== lang; });
    document.querySelectorAll("[data-lang]").forEach(b => b.setAttribute("aria-pressed", b.dataset.lang === lang));
  }
  const tr = ka => (lang === "en" && window.TERMS[ka]) || ka;
  window.tr = tr;
  window.term = ka => { const s = document.createElement("span"); s.className = "t"; s.textContent = ka; apply(s); return s; };
  // Georgia's official romanisation, without the apostrophes. Matches latin() in build.py.
  const L = { ა:"a",ბ:"b",გ:"g",დ:"d",ე:"e",ვ:"v",ზ:"z",თ:"t",ი:"i",კ:"k",ლ:"l",მ:"m",ნ:"n",ო:"o",პ:"p",ჟ:"zh",რ:"r",ს:"s",ტ:"t",უ:"u",ფ:"p",ქ:"k",ღ:"gh",ყ:"q",შ:"sh",ჩ:"ch",ც:"ts",ძ:"dz",წ:"ts",ჭ:"ch",ხ:"kh",ჯ:"j",ჰ:"h" };
  window.latin = s => s.replace(/[ა-ჰ]/g, c => L[c]);
  window.latinName = s => latin(s).replace(/(^|[\s\-–])([a-z])/g, (m, a, b) => a + b.toUpperCase());
  document.querySelectorAll("[data-lang]").forEach(b => b.addEventListener("click", () => {
    lang = b.dataset.lang;
    try { localStorage.setItem("lang", lang); } catch {}
    applyAll();
    document.dispatchEvent(new Event("langchange"));
  }));
  applyAll();
})();
