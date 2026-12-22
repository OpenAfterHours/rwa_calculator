// Arrow keys explore the worksheet locally. Enter follows the cell's ordinary evidence link.
(() => {
  const narrow = window.matchMedia("(max-width: 960px)");
  // On a narrow window the list of templates would push the sheet off the screen.
  const list = document.getElementById("template-list");
  const fold = () => { list.open = !narrow.matches; };
  narrow.addEventListener("change", fold);
  fold();
  const listed = list.querySelector("[aria-current=true]");
  if (listed && !narrow.matches) {
    list.scrollTop = Math.max(0, listed.offsetTop - list.offsetTop - list.clientHeight / 2);
  }
  const tab = document.querySelector(".sheet-tabs [aria-current=true]");
  if (tab) {
    const tabs = tab.parentElement;
    tabs.scrollLeft = Math.max(0, tab.offsetLeft - tabs.offsetLeft - tabs.clientWidth / 2);
  }

  const grid = document.querySelector(".inspector-sheet table.grid");
  if (!grid) return;
  const flagged = document.querySelector(".inspector-filters [name=flagged]");
  flagged.addEventListener("change", () => flagged.form.requestSubmit());

  const cells = Array.from(grid.querySelectorAll("tbody td:not(.inspector-empty) a"));
  const selected = grid.querySelector(".cell-selected a");
  let active = selected || cells[0];

  function setActive(link) {
    if (active) active.tabIndex = -1;
    active = link;
    active.tabIndex = 0;
  }

  for (const link of cells) link.tabIndex = -1;
  // Keep the focused cell clear of both sticky headers, without moving the page.
  function reveal(link) {
    const area = grid.closest(".grid-wrap");
    const cell = link.getBoundingClientRect();
    const box = area.getBoundingClientRect();
    const left = box.left + grid.querySelector("th.corner").offsetWidth;
    const top = box.top + grid.tHead.offsetHeight;
    if (cell.right > box.right) area.scrollLeft += cell.right - box.right;
    else if (cell.left < left) area.scrollLeft += cell.left - left;
    if (cell.bottom > box.bottom) area.scrollTop += cell.bottom - box.bottom;
    else if (cell.top < top) area.scrollTop += cell.top - top;
  }

  if (active) {
    setActive(active);
    document.getElementById("inspector-keys").hidden = false;
    reveal(active);
    if (location.hash === "#worksheet-cell") selected?.focus({ preventScroll: true });
  }
  // Reviewing a rule widens the panel and narrows the grid: keep the picked cell in view.
  document.querySelector(".inspector-rules")?.addEventListener("toggle", () => {
    if (selected) reveal(selected);
  });
  grid.addEventListener("focusin", event => {
    const link = event.target.closest("td:not(.inspector-empty) a");
    if (link) { setActive(link); reveal(link); }
  });
  grid.addEventListener("keydown", event => {
    if (event.altKey || event.metaKey || event.ctrlKey || event.shiftKey) return;
    const cell = event.target.closest("td:not(.inspector-empty)");
    if (!cell) return;
    if (event.key === "Enter") {
      // The fragment restores keyboard focus after following the normal cell link.
      event.target.closest("a").hash = "worksheet-cell";
      return;
    }
    const row = cell.parentElement;
    // A heading between two sections of rows holds no cell to stop at.
    const beside = (step) => {
      let next = row[step];
      while (next?.classList.contains("row-section")) next = next[step];
      return next?.cells[cell.cellIndex];
    };
    const steps = {
      ArrowLeft: cell.previousElementSibling,
      ArrowRight: cell.nextElementSibling,
      ArrowUp: beside("previousElementSibling"),
      ArrowDown: beside("nextElementSibling"),
      Home: row.cells[1],
      End: row.cells[row.cells.length - 1]
    };
    if (!(event.key in steps)) return;
    event.preventDefault();
    steps[event.key]?.querySelector("a")?.focus({ preventScroll: true });
  });

  grid.addEventListener("click", event => {
    const link = event.target.closest("td:not(.inspector-empty) a");
    if (link && event.detail && narrow.matches) {
      link.hash = "cell-evidence";
    }
  });

  // Keep rule details expanded during a sequence of cell inspections.
  const key = "rwa-filer.open-rules";
  let open;
  try { open = JSON.parse(sessionStorage.getItem(key)); } catch { open = []; }
  if (!Array.isArray(open)) open = [];
  for (const details of document.querySelectorAll("details.mark-more")) {
    if (open.includes(details.dataset.rule)) details.open = true;
    details.addEventListener("toggle", () => {
      open = open.filter(rule => rule !== details.dataset.rule);
      if (details.open) open.push(details.dataset.rule);
      try { sessionStorage.setItem(key, JSON.stringify(open)); } catch { /* Storage is optional. */ }
    });
  }
})();
