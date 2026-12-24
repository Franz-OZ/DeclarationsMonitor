// A link to a part of this page, from the menu here or from another page, opens that part.
(function () {
  function show(hash) {
    const part = hash.length > 1 && document.getElementById(hash.slice(1));
    if (!part) return;
    if (part.tagName === "DETAILS") part.open = true;
    part.scrollIntoView();
  }
  // On click too: the address does not change when the same link is used twice.
  document.querySelector(".about aside").addEventListener("click", e => { if (e.target.closest("a")) show(e.target.closest("a").hash); });
  addEventListener("hashchange", () => show(location.hash));
  show(location.hash);
})();
