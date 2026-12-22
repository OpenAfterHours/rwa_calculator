// Suggests the broken rules and cells that match what is typed. Each suggestion is an
// ordinary link, and without this script the box submits as an ordinary search form.
(() => {
  const form = document.querySelector(".filter-find");
  const input = document.getElementById("find");
  const menu = document.getElementById("find-menu");
  if (!form || !window.fetch) return;
  let pending;
  let timer;
  let picked = -1;

  input.setAttribute("role", "combobox");
  input.setAttribute("aria-controls", menu.id);
  input.setAttribute("aria-autocomplete", "list");
  const options = () => [...menu.querySelectorAll(".opt")];

  function close() {
    clearTimeout(timer);
    pending?.abort();
    menu.hidden = true;
    picked = -1;
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
  }

  function pick(index) {
    const all = options();
    if (!all.length) return;
    all[picked]?.setAttribute("aria-selected", "false");
    picked = (index + all.length) % all.length;
    all[picked].setAttribute("aria-selected", "true");
    all[picked].scrollIntoView({ block: "nearest" });
    input.setAttribute("aria-activedescendant", all[picked].id);
  }

  function element(name, className, text) {
    const made = document.createElement(name);
    if (className) made.className = className;
    if (text) made.textContent = text;
    return made;
  }

  // Everything shown is set as text: names come from the return and the rule book.
  function option(item, id) {
    const made = element("a", "opt");
    made.href = item.href;
    made.id = id;
    made.setAttribute("role", "option");
    made.setAttribute("aria-selected", "false");
    made.tabIndex = -1;
    const what = element("span", "what");
    what.append(element("b", "", item.title), element("small", "", item.detail));
    made.append(element("span", `dot kind-${item.kind}`), what, element("small", "", item.count));
    return made;
  }

  function show(found) {
    menu.replaceChildren();
    picked = -1;
    for (const [name, items] of Object.entries(found)) {
      if (!items.length) continue;
      const caption = element("div", "cap", name);
      caption.setAttribute("role", "presentation");
      menu.append(caption);
      for (const item of items) menu.append(option(item, `find-${menu.children.length}`));
    }
    if (!options().length) menu.append(element("p", "empty", "No broken rule or cell matches."));
    menu.hidden = false;
    menu.scrollTop = 0;
    input.setAttribute("aria-expanded", "true");
    input.removeAttribute("aria-activedescendant");
  }

  async function ask() {
    pending?.abort();
    const asked = pending = new AbortController();
    try {
      const url = new URL(form.dataset.suggestions, location.href);
      url.searchParams.set("q", input.value.trim());
      const response = await fetch(url, { signal: asked.signal });
      if (!response.ok || response.redirected) return;
      const found = await response.json();
      if (!asked.signal.aborted && document.activeElement === input) show(found);
    } catch {
      // The form still submits, so a suggestion that did not arrive needs no message.
    }
  }

  function step(down) {
    if (menu.hidden) void ask();
    else if (down) pick(picked + 1);
    else pick(Math.max(picked, 0) - 1);
  }

  input.addEventListener("focus", ask);
  input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(ask, 120); });
  input.addEventListener("blur", close);
  // Keep the focus in the box while an option is pressed, so the list stays to be clicked.
  menu.addEventListener("mousedown", event => event.preventDefault());
  input.addEventListener("keydown", event => {
    if (event.key === "Escape" && !menu.hidden) {
      event.stopPropagation();
      close();
    } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      step(event.key === "ArrowDown");
    } else if (event.key === "Enter" && picked >= 0) {
      event.preventDefault();
      options()[picked].click();
    }
  });
})();
