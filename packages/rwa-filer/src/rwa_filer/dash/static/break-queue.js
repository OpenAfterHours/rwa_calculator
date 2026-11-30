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
  let revision = 0;

  function cancel() {
    clearTimeout(timer);
    pending?.abort();
    revision++;
    main.removeAttribute("aria-busy");
  }

  async function navigate(url, { replace = false, focus = "" } = {}) {
    cancel();
    const request = revision;
    const controller = new AbortController();
    pending = controller;
    main.setAttribute("aria-busy", "true");
    try {
      const response = await fetch(url, { signal: controller.signal });
      if (!response.ok || response.redirected) throw Error("Use ordinary navigation");
      const next = new DOMParser().parseFromString(await response.text(), "text/html");
      if (request !== revision) return false;
      const content = next.getElementById("main");
      const header = next.querySelector(".topbar");
      const sections = next.getElementById("sections");
      if (!content?.querySelector("#break-queue") || !header || !sections) {
        throw Error("Use ordinary navigation");
      }
      const input = document.activeElement;
      const editing = input.id === "q";
      const selection = editing ? [input.selectionStart, input.selectionEnd] : null;
      const filterPanel = content.querySelector("#review-filters");
      if (filterPanel) filterPanel.open = main.querySelector("#review-filters")?.open;
      const listTop = main.querySelector(".bq-results")?.scrollTop || 0;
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
      const list = main.querySelector(".bq-results");
      if (list && !editing) list.scrollTop = listTop;
      const target = focus === "rule"
        ? main.querySelector("[data-rule][aria-current]") || document.getElementById("q")
        : editing ? document.getElementById("q") : document.getElementById(focus || input.id);
      target?.focus({ preventScroll: true });
      if (target && editing && target.id === "q") target.setSelectionRange(...selection);
      if (focus === "rule") target?.scrollIntoView({ block: "nearest" });
      const result = main.querySelector("#queue-count")?.textContent || "";
      const rule = main.querySelector(".bq-rule-meta .mono")?.textContent || "";
      const occurrence = main.querySelector("[data-occurrence]")?.dataset.occurrence;
      announce.textContent = [result, rule, occurrence && "Break " + occurrence].filter(Boolean).join(". ");
      return true;
    } catch (error) {
      if (request === revision && !controller.signal.aborted) location.assign(url);
      return false;
    } finally {
      if (request === revision) main.removeAttribute("aria-busy");
    }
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
    const selecting = link.hasAttribute("data-rule");
    const narrow = window.matchMedia("(max-width: 760px)").matches;
    navigate(new URL(link.href), { focus: selecting && narrow ? "rule-detail" : "rule" }).then((updated) => {
      if (updated && selecting && narrow) main.querySelector("#rule-detail")?.scrollIntoView({ block: "start" });
    });
  });

  document.addEventListener("keydown", (event) => {
    if (event.defaultPrevented || event.isComposing || event.ctrlKey || event.metaKey || event.altKey ||
        event.target.matches("input, select, textarea, [contenteditable]") ||
        (event.target !== document.body && !event.target.closest("#break-queue"))) return;
    if (event.key === "/") {
      event.preventDefault();
      document.getElementById("q").focus();
    } else if (event.key === "j" || event.key === "k") {
      const step = event.key === "j" ? "next" : "previous";
      const link = main.querySelector('[data-step="' + step + '"]');
      if (link) {
        event.preventDefault();
        navigate(new URL(link.href), { focus: "rule" });
      }
    }
  });

  window.addEventListener("popstate", () => { location.reload(); });
})();
