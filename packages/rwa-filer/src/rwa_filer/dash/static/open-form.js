// Has a chosen file read before it is validated: the form then shows what the file says of
// itself, asks only for what it does not say, and keeps the rest behind a button. An uploaded
// file is kept by the dashboard from then on, so validating it does not send it again.
// Without this script every field shows, and nothing is read before the form is sent.
(() => {
  const form = document.querySelector(".open-form");
  if (!form) return;

  const FIELDS = ["module", "entity", "reference_date", "currency", "entity_scheme", "taxonomy",
    "breakdown", "group_code", "line_ref", "on_repeat"];
  const NEEDED = ["module", "entity", "reference_date"];
  const UNLESS_SAID = { currency: "GBP", on_repeat: "stop" };
  const part = name => form.querySelector(`[data-${name}]`);
  const group = name => form.querySelector(`[data-group="${name}"]`);
  const field = name => form.elements.namedItem(name);
  const upload = form.querySelector('input[type="file"]');
  const refused = part("drop-refused");
  const count = number => number.toLocaleString("en-GB");

  let states = {};        // what the file says of itself, by field
  let table = false;      // a CSV or Parquet file, which has columns to choose from
  let columns = [];
  let source = {};        // the fields that name the file: file, kept, path or sample
  let asked = 0;          // the newest question put to the dashboard: older answers are dropped

  // ---- Choosing a file ----------------------------------------------------------------------

  upload.addEventListener("change", () => {
    if (upload.files.length) read({ file: upload.files[0] }, upload.files[0].name);
  });
  part("path-toggle").addEventListener("click", event => {
    const typing = form.querySelector(".dropzone").classList.toggle("typing");
    event.currentTarget.setAttribute("aria-expanded", typing);
    if (typing) field("path").focus();
  });
  part("path-open").addEventListener("click", readPath);
  field("path").addEventListener("keydown", event => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    readPath();
  });
  form.querySelector('button[name="sample"]')?.addEventListener("click", event => {
    event.preventDefault();
    read({ sample: "with-the-form" }, "the sample return");
  });
  part("clear").addEventListener("click", () => {
    asked++;
    name({});
    form.dataset.state = "empty";
    form.querySelector(".pick input").focus();
  });

  function readPath() {
    const path = field("path").value.trim();
    if (path) read({ path }, path.split(/[\\/]/).pop());
  }

  // ---- Reading it ---------------------------------------------------------------------------

  // ``typed`` is what the form already held, when it is shown again after a refusal.
  function read(chosen, called, typed = {}) {
    const mine = ++asked;
    refused.hidden = true;
    part("file-name").textContent = called;
    part("file-kind").textContent = "Reading what it says…";
    form.dataset.state = "reading";
    ask("/open/details", chosen).then(told => {
      if (mine !== asked) return;
      name(told.kept ? { kept: told.kept } : chosen);
      settle(told, typed);
    }).catch(error => {
      if (mine !== asked) return;
      name({});
      form.dataset.state = "empty";
      refused.textContent = error.message;
      refused.hidden = false;
    });
  }

  async function ask(address, fields) {
    const data = new FormData();
    for (const [key, value] of Object.entries(fields)) data.append(key, value);
    let response;
    try {
      response = await fetch(address, { method: "POST", body: data });
    } catch {
      throw new Error("rwa-filer did not answer. Is it still running?");
    }
    let answer;
    try {
      answer = await response.json();
    } catch {
      throw new Error("rwa-filer could not read this file. Reload the page and try again.");
    }
    if (!response.ok) throw new Error(answer.error);
    return answer;
  }

  // The form names its file one way at a time.
  function name(chosen) {
    source = chosen;
    if (!chosen.file) upload.value = "";
    field("kept").value = chosen.kept || "";
    if (!chosen.path && form.dataset.state !== "empty") field("path").value = "";
    form.querySelector('input[type="hidden"][name="sample"]')?.remove();
    if (chosen.sample) {
      const hidden = document.createElement("input");
      hidden.type = "hidden";
      hidden.name = "sample";
      hidden.value = chosen.sample;
      form.prepend(hidden);
    }
  }

  // ---- Showing what it says -----------------------------------------------------------------

  function settle(told, typed) {
    states = told.states;
    table = told.table;
    columns = told.columns;
    for (const key of FIELDS) {
      field(key).value = typed[key] || states[key] || told.fill[key] || UNLESS_SAID[key] || "";
    }
    field("module").options[0].textContent = "Choose a module";
    part("file-name").textContent = told.name;
    part("file-kind").textContent = told.kind;
    if (told.figures !== null) {
      part("file-kind").textContent += `, ${count(told.figures)} ${table ? "rows" : "facts"}`;
    }
    part("file-says").textContent = whatToDo();
    group("units").hidden = !(table && columns.length);
    part("no-units").hidden = table && columns.length > 0;
    form.querySelectorAll("[data-of-table]").forEach(item => { item.hidden = !(table && columns.length); });
    offer("breakdown", [["", "None"], ...columns.map(item => [item, item])], "Several columns…");
    offer("line_ref", [["", "None"], ...columns.map(item => [item, item])]);
    offerCodes(told.codes);
    if (field("breakdown").value !== (told.fill.breakdown || "")) refreshCodes(field("group_code").value);
    more(NEEDED.concat("currency", "entity_scheme", "taxonomy", "line_ref").some(key => typed[key]));
    form.dataset.state = "ready";
    part("file-name").closest(".file-card").scrollIntoView({ block: "nearest" });
  }

  function whatToDo() {
    if (source.sample) return "The details of the sample are filled in. Change them, or validate it as it is.";
    if (table) return "This kind of file does not say what it is. Fill in these details.";
    if (NEEDED.some(key => !states[key])) return "This file does not say all of what it is. Fill in the rest.";
    return "This is what the file says. Change anything that is wrong.";
  }

  // A list in place of the box to type in, wherever the file has the choices. The box stays the
  // field that is sent. ``other`` is a choice that gives it back, for what no list can say.
  function offer(key, choices, other) {
    const box = field(key);
    const list = box.parentElement.querySelector("select") || document.createElement("select");
    list.replaceChildren(...choices.map(([value, label]) => new Option(label, value)));
    if (other && choices.length > 2) {
      const option = new Option(other, "");
      option.dataset.other = "";
      list.append(option);
    }
    const known = choices.some(([value]) => value === box.value);
    list.hidden = !known || choices.length < 2;
    box.hidden = !list.hidden;
    if (known) list.value = box.value;
    if (list.isConnected) return;
    list.setAttribute("aria-label", box.parentElement.firstChild.textContent.trim());
    list.addEventListener("change", () => {
      if ("other" in (list.selectedOptions[0]?.dataset || {})) {
        list.hidden = true;
        box.hidden = false;
        box.value = "";
        box.focus();
      } else {
        box.value = list.value;
      }
      box.dispatchEvent(new Event("change", { bubbles: true }));
    });
    box.before(list);
  }

  function offerCodes(codes) {
    offer("group_code", [["", "All of them, added up"], ...codes.map(code => [code, `Only ${code}`])]);
  }

  function refreshCodes(wanted = "") {
    const column = field("breakdown").value.trim();
    field("group_code").value = wanted;
    const show = codes => { if (column === field("breakdown").value.trim()) offerCodes(codes); };
    if (!column || column.includes(",")) {
      show([]);
      return;
    }
    // With no answer, the box to type a code in is left: the file is refused when it is opened.
    ask("/open/breakdown-options", { ...source, breakdown: column })
      .then(told => show(told.codes))
      .catch(() => show([]));
  }

  function more(shown) {
    const button = part("more");
    const complete = NEEDED.every(key => states[key]);
    group("header").hidden = complete && !shown;
    part("told").hidden = !group("header").hidden;
    group("more").hidden = !shown;
    button.setAttribute("aria-expanded", shown);
    const closed = complete ? "Change options" : "More options";
    button.textContent = shown ? "Fewer options" : closed;
    review();
  }
  part("more").addEventListener("click", () => more(group("more").hidden));

  // What is still needed, and what will be done once it is there.
  function review() {
    const missing = NEEDED.filter(key => !field(key).value.trim());
    for (const key of NEEDED) field(key).closest(".field").classList.toggle("missing", missing.includes(key));
    const module = field("module").selectedOptions[0];
    const release = field("taxonomy").selectedOptions[0];
    part("told").replaceChildren(...[
      ["Module", field("module").value],
      ["Entity", field("entity").value],
      ["Reference date", longDate(field("reference_date").value)],
      ["Currency", field("currency").value],
      ["Checked against", field("taxonomy").value ? release.textContent : module?.dataset.release],
    ].filter(([, value]) => value).map(([term, value]) => {
      const pair = document.createElement("div");
      const dt = document.createElement("dt");
      const dd = document.createElement("dd");
      dt.textContent = term;
      dd.textContent = value;
      pair.append(dt, dd);
      return pair;
    }));
    part("validate").disabled = missing.length > 0;
    const rules = module?.dataset.rules || "the";
    part("note").textContent = missing.length
      ? ["One detail to add", "Two details to add", "Three details to add"][missing.length - 1]
      : `Structure first, then ${rules} published rules.`;
  }

  function longDate(text) {
    const date = new Date(`${text}T12:00:00`);
    return Number.isNaN(date.getTime())
      ? text
      : date.toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric" });
  }

  part("options").addEventListener("input", review);
  part("options").addEventListener("change", event => {
    if (event.target === field("breakdown")) refreshCodes();
    review();
  });

  // ---- Sending it ---------------------------------------------------------------------------

  // What the file says itself is not said again: only a change to it is.
  form.addEventListener("formdata", event => {
    for (const [key, value] of Object.entries(states)) {
      if (event.formData.get(key) === value) event.formData.set(key, "");
    }
  });
  form.addEventListener("submit", event => {
    if (form.dataset.state !== "ready" || part("validate").disabled) event.preventDefault();
  });

  // A form refused is drawn again with what it held: read its file again, and put that back.
  const kept = field("kept").value;
  const path = field("path").value.trim();
  const sample = form.querySelector('input[type="hidden"][name="sample"]')?.value;
  const held = [["sample", sample], ["kept", kept], ["path", path]].find(([, value]) => value);
  if (held) {
    const typed = Object.fromEntries(FIELDS.map(key => [key, field(key).value]));
    read(Object.fromEntries([held]), path.split(/[\\/]/).pop() || "the file", typed);
  }
})();
