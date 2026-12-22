// Ties together the cells each break reads. The marks and the links are on the page already;
// this draws the lines between them, which depend on where the window puts each sheet.
(() => {
  const area = document.getElementById("map-area");
  const lines = JSON.parse(document.getElementById("map-lines").textContent);
  const wires = area.querySelector(".map-wires");
  if (!lines.length) return;
  const marks = new Map();
  for (const mark of area.querySelectorAll("[data-key]")) marks.set(mark.dataset.key, mark);

  function draw() {
    const origin = area.getBoundingClientRect();
    const drawn = [];
    for (const [start, end, kind] of lines) {
      const ends = [marks.get(start), marks.get(end)];
      if (!ends[0] || !ends[1]) continue;
      const [a, b] = ends.map(mark => mark.getBoundingClientRect());
      const x = [a, b].map(box => box.left + box.width / 2 - origin.left);
      const y = [a, b].map(box => box.top + box.height / 2 - origin.top);
      const bend = Math.min(60, 16 + Math.hypot(x[1] - x[0], y[1] - y[0]) / 6);
      const wire = document.createElementNS("http://www.w3.org/2000/svg", "path");
      const points = [x[0], y[0], x[0], y[0] - bend, x[1], y[1] - bend, x[1], y[1]]
        .map(value => value.toFixed(1));
      wire.setAttribute("d", `M${points[0]} ${points[1]}C${points.slice(2).join(" ")}`);
      wire.setAttribute("pathLength", "1");
      wire.setAttribute("class", `kind-${kind}`);
      drawn.push(wire);
    }
    wires.replaceChildren(...drawn);
  }

  draw();
  new ResizeObserver(draw).observe(area);
  // The names around the sheets change size when their font arrives. That never fails.
  void document.fonts?.ready.then(draw);
  if (area.closest(".focused")) {
    const first = area.querySelector(".mark.lit");
    const pane = area.closest(".map-sheets");
    const box = first?.getBoundingClientRect();
    const frame = pane.getBoundingClientRect();
    if (box && (box.top > frame.bottom - 80 || box.bottom > window.innerHeight)) {
      pane.scrollTop += box.top - frame.top - 120;
    }
  }
})();
