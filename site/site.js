// In-page navigation that never puts "#..." in the address bar. Links marked
// data-scroll="<id>" scroll smoothly to that section; from another page, the home
// page is loaded and scrolls there once its content is ready (see directory.js).
document.addEventListener("click", (event) => {
  const link = event.target.closest("a[data-scroll]");
  if (!link || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const target = document.getElementById(link.dataset.scroll);
  if (!target) {
    try { sessionStorage.setItem("scrollTo", link.dataset.scroll); } catch { /* storage unavailable */ }
    return;
  }
  event.preventDefault();
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  target.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" });
  if (link.classList.contains("skip")) target.focus({ preventScroll: true });
});
