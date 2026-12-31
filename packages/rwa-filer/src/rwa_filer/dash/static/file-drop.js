// Lets a file be dropped anywhere on a page that has a form to open a return. The file goes into
// the form's own file field, so it is sent exactly as if it had been chosen by clicking, and
// without this script the field works as it always has.
(() => {
  const form = document.querySelector(".open-form");
  if (!form) return;
  const input = form.querySelector('input[type="file"]');
  const refused = form.querySelector("[data-drop-refused]");
  const title = form.querySelector("[data-drop-title]");
  const invitation = title.textContent;
  const kinds = input.accept.split(",");

  const carriesFiles = event => event.dataTransfer.types.includes("Files");

  function over(dropping) {
    form.classList.toggle("dropping", dropping);
    title.textContent = dropping ? "Let go to open it" : invitation;
  }

  function refuse(why) {
    refused.textContent = why;
    refused.hidden = !why;
  }

  function take(files) {
    if (files.length !== 1) {
      refuse("Drop one file at a time.");
    } else if (!kinds.some(kind => files[0].name.toLowerCase().endsWith(kind))) {
      refuse(`${files[0].name} cannot be opened as a return. Drop an XBRL, zip, Excel, CSV or Parquet file.`);
    } else {
      input.files = files;
      // The browser reports a file chosen by hand, and not one put in the field here.
      input.dispatchEvent(new Event("change", { bubbles: true }));
    }
  }

  document.addEventListener("dragover", event => {
    if (!carriesFiles(event)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
    over(true);
  });
  document.addEventListener("dragleave", event => {
    if (!event.relatedTarget) over(false);
  });
  document.addEventListener("drop", event => {
    if (!carriesFiles(event)) return;
    event.preventDefault();
    over(false);
    take(event.dataTransfer.files);
  });
  input.addEventListener("change", () => refuse(""));
})();
