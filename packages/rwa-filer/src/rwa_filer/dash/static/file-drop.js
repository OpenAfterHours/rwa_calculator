// Lets a file be dropped anywhere on the box that chooses a return. The file goes into the
// box's own file field, so the form sends it exactly as if it had been chosen by clicking,
// and without this script the field works as it always has.
(() => {
  const zone = document.querySelector(".dropzone");
  if (!zone) return;
  const input = zone.querySelector("input");
  const refused = zone.querySelector("[data-drop-refused]");
  const kinds = input.accept.split(",");
  zone.querySelector("[data-drop-hint]").hidden = false;

  const carriesFiles = event => event.dataTransfer.types.includes("Files");

  function refuse(why) {
    refused.textContent = why;
    refused.hidden = !why;
  }

  function take(files) {
    if (files.length !== 1) {
      refuse("Drop one file at a time.");
    } else if (!kinds.some(kind => files[0].name.toLowerCase().endsWith(kind))) {
      refuse(`${files[0].name} cannot be opened as a return. Drop one of the kinds listed above.`);
    } else {
      input.files = files;
      // The browser reports a file chosen by hand, and not one put in the field here.
      input.dispatchEvent(new Event("change", { bubbles: true }));
    }
  }

  zone.addEventListener("dragover", event => {
    if (!carriesFiles(event)) return;
    event.preventDefault();
    event.stopPropagation();
    event.dataTransfer.dropEffect = "copy";
    zone.classList.add("dropping");
  });
  zone.addEventListener("dragleave", event => {
    if (!zone.contains(event.relatedTarget)) zone.classList.remove("dropping");
  });
  zone.addEventListener("drop", event => {
    if (!carriesFiles(event)) return;
    event.preventDefault();
    zone.classList.remove("dropping");
    take(event.dataTransfer.files);
  });
  input.addEventListener("change", () => refuse(""));

  // A file let go beside the box would replace the page, and what was typed on it.
  document.addEventListener("dragover", event => {
    if (!carriesFiles(event)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "none";
  });
})();
