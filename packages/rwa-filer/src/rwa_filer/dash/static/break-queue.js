// All filters and drill-downs are ordinary GETs. Enhance them using the same
// server-rendered results so searches include rules beyond the displayed page.
(() => {
  if (!window.fetch || !window.AbortController) return;
  const main = document.getElementById("main");
  const announce = document.createElement("span");
  announce.className = "visually-hidden";
  announce.setAttribute("role", "status");
  document.body.append(announce);
  document.documentElement.classList.add("bq-enhanced");
  let pending;
  let timer;

  function cancel() {
    clearTimeout(timer);
    pending?.abort();
    main.removeAttribute("aria-busy");
  }

  function restoreFocus(focus, input, selection, url) {
    let target = document.getElementById(focus || input.id);
    if (focus === "results") {
      target = document.getElementById(url.hash.slice(1)) || document.getElementById("q");
    } else if (focus === "first" || focus === "last") {
      target = [...main.querySelectorAll("[data-rule]")].at(focus === "first" ? 0 : -1);
    }
    target?.focus({ preventScroll: true });
    if (selection && target?.id === "q") target.setSelectionRange(...selection);
    if (focus && focus !== "q") target?.scrollIntoView({ block: "nearest" });
  }

  async function refreshQueue(url, signal, { replace = false, focus = "" } = {}) {
    const response = await fetch(url, { signal });
    if (!response.ok || response.redirected) throw new Error("Use ordinary navigation");
    const markup = await response.text();
    if (signal.aborted) return;
    const next = new DOMParser().parseFromString(markup, "text/html");
    const content = next.getElementById("main");
    const header = next.querySelector(".topbar");
    const sections = next.getElementById("sections");
    if (!content?.querySelector("#break-queue") || !header || !sections) {
      throw new Error("Use ordinary navigation");
    }
    const input = document.activeElement;
    const selection = input.id === "q" ? [input.selectionStart, input.selectionEnd] : null;
    for (const id of ["review-filter-menu", "queue-filters", "bq-coverage"]) {
      const previous = document.getElementById(id);
      const refreshed = next.getElementById(id);
      if (previous && refreshed) refreshed.open = previous.open;
    }
    main.replaceChildren(...content.childNodes);
    // Another tab can change the working return. Take its verdict, override
    // and navigation counts from the same rendering as the queue evidence.
    document.querySelector(".topbar").replaceWith(header);
    document.getElementById("sections").replaceChildren(...sections.childNodes);
    for (const theme of ["t-dark", "t-light"]) {
      document.documentElement.classList.toggle(theme, next.documentElement.classList.contains(theme));
    }
    if (url.href !== location.href) {
      history[replace ? "replaceState" : "pushState"](null, "", url);
    }
    document.title = next.title;
    restoreFocus(focus, input, selection, url);
    const result = main.querySelector("#queue-count")?.textContent || "";
    const rule = main.querySelector(".bq-rule-meta .mono")?.textContent || "";
    const occurrence = main.querySelector("[data-occurrence]")?.dataset.occurrence;
    announce.textContent = [result, rule, occurrence && "Break " + occurrence].filter(Boolean).join(". ");
  }

  function navigate(url, options) {
    cancel();
    pending = new AbortController();
    const { signal } = pending;
    main.setAttribute("aria-busy", "true");
    refreshQueue(url, signal, options).finally(() => {
      if (!signal.aborted) main.removeAttribute("aria-busy");
    }).catch(() => {
      // Failed fetches or an unexpected page can still use the same server-rendered URL.
      if (!signal.aborted) location.assign(url);
    });
  }

  function submit(form, options) {
    const url = new URL(form.action);
    for (const [key, value] of new FormData(form)) {
      if (value !== "") url.searchParams.set(key, value);
    }
    navigate(url, options);
  }

  main.addEventListener("input", (event) => {
    if (event.target.id !== "q") return;
    cancel();
    if (event.isComposing) return;
    timer = setTimeout(() => submit(event.target.form, { replace: true }), 200);
  });

  main.addEventListener("change", (event) => {
    if (event.target.matches("[data-queue-form] select")) submit(event.target.form);
  });

  main.addEventListener("submit", (event) => {
    if (!event.target.matches("[data-queue-form]")) return;
    event.preventDefault();
    submit(event.target, { focus: event.target.id === "queue-search" ? "q" : "occurrence" });
  });

  main.addEventListener("click", (event) => {
    const link = event.target.closest("a[data-queue-link]");
    if (!link || event.button !== 0 || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
    event.preventDefault();
    let focus = "first";
    if (link.id === "back-to-results") focus = "results";
    else if (link.dataset.rule || link.dataset.step) focus = "rule-detail";
    navigate(new URL(link.href), { focus });
  });

  function focusSearch() {
    const search = document.getElementById("q");
    if (search) {
      search.focus();
      return;
    }
    const url = new URL(document.getElementById("back-to-results").href);
    url.hash = "";
    navigate(url, { focus: "q" });
  }

  function moveRule(event) {
    const forward = event.key === "j";
    const step = forward ? "next" : "previous";
    const detail = document.getElementById("rule-detail");
    if (detail) {
      const link = detail.querySelector('[data-step="' + step + '"]');
      if (link) {
        event.preventDefault();
        link.click();
      }
      return;
    }
    const rows = [...main.querySelectorAll("[data-rule]")];
    if (!rows.length) return;
    event.preventDefault();
    const position = rows.indexOf(document.activeElement);
    const offset = forward ? 1 : -1;
    const target = rows[position === -1 ? 0 : position + offset];
    if (target) {
      target.focus();
      return;
    }
    const page = main.querySelector('[data-page="' + step + '"]');
    if (page) navigate(new URL(page.href), { focus: forward ? "first" : "last" });
  }

  document.addEventListener("keydown", (event) => {
    if (event.defaultPrevented || event.isComposing || event.ctrlKey || event.metaKey || event.altKey ||
        event.target.matches("input, select, textarea, [contenteditable]") ||
        (event.target !== document.body && !event.target.closest("#break-queue"))) return;
    if (event.key === "/") {
      event.preventDefault();
      focusSearch();
    } else if (event.key === "j" || event.key === "k") {
      moveRule(event);
    }
  });

  window.addEventListener("popstate", () => { location.reload(); });
})();
