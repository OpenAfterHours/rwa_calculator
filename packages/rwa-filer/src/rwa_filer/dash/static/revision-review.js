// Anchors also work without JavaScript. Follow deep links to individual findings,
// and keep the browser's Back button and copied URLs on the same evidence.
(() => {
  const tabs = [...document.querySelectorAll(".revision-tabs a")];
  const panels = [...document.querySelectorAll("[data-revision-panel]")];
  const themeReturn = document.querySelector('.theme-switch input[name="next"]');
  const reviewForm = document.querySelector("#review-filters form");
  const reviewAction = reviewForm && new URL(reviewForm.action);
  function selectEvidence(scroll) {
    if (themeReturn) themeReturn.value = location.pathname + location.search + location.hash;
    const anchor = document.getElementById(location.hash.slice(1));
    const selected = anchor?.closest("[data-revision-panel]") || document.getElementById("revision-cells");
    if (reviewAction) {
      // The browser carries the form fragment through the POST redirect. A finding
      // can disappear after filtering, so retain its evidence section.
      reviewAction.hash = location.hash ? selected.id : "";
      reviewForm.action = reviewAction.href;
    }
    for (const panel of panels) panel.hidden = panel !== selected;
    for (const tab of tabs) {
      if (tab.hash === "#" + selected.id) tab.setAttribute("aria-current", "location");
      else tab.removeAttribute("aria-current");
    }
    if (scroll && anchor?.closest("[data-revision-panel]")) anchor.scrollIntoView({block: "start"});
  }
  for (const tab of tabs) {
    tab.addEventListener("click", event => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || event.button !== 0) return;
      event.preventDefault();
      if (location.hash !== tab.hash) history.pushState(null, "", tab.hash);
      selectEvidence(false);
    });
  }
  selectEvidence(Boolean(location.hash));
  window.addEventListener("hashchange", () => selectEvidence(true));
})();
