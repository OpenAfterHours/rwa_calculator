// Follows long work without loading the page again: asks how far it has got, moves on when it
// ends, and meanwhile draws the return being checked, one square for each of its figures.
// The part of the picture that is lit is the share of the rules evaluated so far, and nothing
// more: which figures a rule read, and which are wrong, is not known until the work ends.
(() => {
  const page = document.getElementById("task");
  if (!page) return;
  const address = page.dataset.address;
  const byId = id => document.getElementById(id);
  const count = number => number.toLocaleString("en-GB");
  let bar = byId("task-progress");
  let failures = 0;
  let step = "";

  // ---- How far it has got ---------------------------------------------------------------------

  async function ask() {
    const response = await fetch(`${address}/progress`);
    if (!response.ok) throw new Error(response.statusText);
    return response.json();
  }

  function follow() {
    ask().then(told => {
      failures = 0;
      if (told.ended) {
        // The task's own address leads to its result, or to what refused it.
        location.replace(address);
        return;
      }
      show(told);
      // The answer is held for as long as it is worth waiting, so the next is asked for at once.
      setTimeout(follow, document.hidden ? 1000 : 0);
    }).catch(() => {
      failures++;
      if (failures === 5) byId("task-says").textContent = "rwa-filer has stopped answering. If it is still running, this page will catch up.";
      setTimeout(follow, 1000);
    });
  }

  function show(told) {
    const items = page.querySelectorAll(".step");
    told.steps.forEach((item, index) => {
      const line = items[index];
      line.className = item.state === "pending" ? "step" : `step ${item.state}`;
      line.dataset.state = item.state;
      line.toggleAttribute("aria-current", false);
      if (item.state === "current") line.setAttribute("aria-current", "step");
      line.querySelector(".num").textContent = item.state === "done" ? "✓" : index + 1;
      line.querySelector(".muted").textContent = item.says;
      if (item.state === "current" && item.phase !== step) {
        step = item.phase;
        byId("task-status").textContent = line.querySelector("strong").textContent;
      }
    });
    byId("task-elapsed").textContent = told.elapsed;
    byId("task-count").hidden = !told.total;
    byId("task-done").textContent = count(told.done);
    byId("task-total").textContent = count(told.total);
    if (told.figures.length) picture.draw(told.figures, told.total ? told.done / told.total : 0);
    showBar(told);
  }

  // A bar for work that has no return to draw: a comparison, or a file being built.
  function showBar(told) {
    if (told.figures.length || !told.total) {
      if (bar) bar.hidden = true;
      return;
    }
    if (!bar) {
      bar = document.createElement("progress");
      byId("task-steps").before(bar);
    }
    bar.hidden = false;
    bar.max = told.total;
    bar.value = told.done;
  }

  // ---- The picture ----------------------------------------------------------------------------

  const picture = (() => {
    const canvas = byId("task-picture");
    const still = matchMedia("(prefers-reduced-motion: reduce)");
    const MOST = 6000;       // squares: more are too small to see, so each then stands for several
    const GAP = 0.9;         // between two templates, in squares
    let groups = [];
    let map = null;          // where every square goes, for the width it was worked out at
    let target = 0;          // the share of the rules evaluated
    let shown = 0;           // the share drawn, which catches up with it and never passes it
    let started = 0;
    let waiting = 0;

    function draw(figures, share) {
      target = share;
      if (!groups.length) {
        groups = figures;
        started = performance.now();
        const all = figures.reduce((sum, [, held]) => sum + held, 0);
        const each = Math.ceil(all / MOST);
        const squares = each === 1
          ? `Each square is one of the ${count(all)} figures in this return`
          : `The squares are the ${count(all)} figures in this return, ${count(each)} to a square`;
        byId("task-says").textContent = `${squares}. They light up as the rules are evaluated, and you can use the other pages meanwhile.`;
        canvas.hidden = false;
      }
      next();
    }

    function next() {
      if (!waiting) waiting = requestAnimationFrame(paint);
    }

    // Each template is a block of columns, filled a row at a time, in the return's own order.
    function lay(width) {
      if (map && map.width === width) return map;
      const all = groups.reduce((sum, [, held]) => sum + held, 0);
      const each = Math.ceil(all / MOST);
      const rows = width < 560 ? 38 : 27;
      const sizes = groups.map(([, held]) => Math.ceil(held / each));
      const wide = sizes.map(size => Math.ceil(size / rows));
      const units = Math.max(wide.reduce((sum, item) => sum + item, 0) + GAP * (groups.length - 1), 40);
      const pitch = width / units;
      const squares = [];
      const names = [];
      const context = canvas.getContext("2d");
      context.font = font();
      let left = 0;
      let free = 0;          // where the next name may start, so that no two overlap
      groups.forEach(([name], index) => {
        for (let at = 0; at < sizes[index]; at++) {
          const across = left + (at % wide[index]);
          // How late this square lights up after the front reaches it: the front is ragged.
          const late = Math.abs(Math.sin((squares.length + 1) * 12.9898) * 43758.5453) % 1;
          squares.push({ x: (across + 0.5) * pitch, y: (Math.floor(at / wide[index]) + 0.5) * pitch, across, late });
        }
        const x = left * pitch;
        const length = context.measureText(name).width;
        if (length < Math.max(wide[index] * pitch, 44) && x >= free) {
          names.push([name, x]);
          free = x + length + 10;
        }
        left += wide[index] + GAP;
      });
      map = { width, squares, names, pitch, units, height: rows * pitch };
      return map;
    }

    const font = () => `500 13px ${getComputedStyle(canvas).fontFamily}`;

    // The canvas as wide and as tall as the picture, at the screen's own sharpness, and empty.
    function clear(width, tall) {
      const dense = devicePixelRatio || 1;
      if (canvas.width !== Math.round(width * dense) || canvas.height !== Math.round(tall * dense)) {
        canvas.width = Math.round(width * dense);
        canvas.height = Math.round(tall * dense);
        canvas.style.height = `${tall}px`;
      }
      const context = canvas.getContext("2d");
      context.setTransform(dense, 0, 0, dense, 0, 0);
      context.clearRect(0, 0, width, tall);
      return context;
    }

    function paint(now) {
      waiting = 0;
      const width = canvas.clientWidth;
      if (!width) return;
      const { squares, names, pitch, units, height } = lay(width);
      const top = names.length ? 26 : 0;
      const style = getComputedStyle(canvas);
      const colour = name => style.getPropertyValue(name).trim();
      const [unlit, lit, hot] = [colour("--unlit"), colour("--lit"), colour("--accent")];
      const context = clear(width, Math.ceil(height + top + 2));
      context.font = font();
      context.fillStyle = colour("--muted");
      context.textBaseline = "top";
      names.forEach(([name, x]) => context.fillText(name, x, 0));

      const calm = still.matches;
      shown = calm ? target : shown + (target - shown) * 0.12;
      const arrived = calm ? 1 : Math.min(1, (now - started) / 600);
      const front = shown * (units + 6);
      const size = pitch * 0.72;
      for (const { x, y, across, late } of squares) {
        if (across + late * 8 > arrived * (units + 8)) continue;
        const age = front - across - late * 5;
        const heat = calm || age <= 0 ? 0 : Math.max(0, 1 - age / 5);
        context.globalAlpha = age > 0 ? 0.95 : 0.5;
        context.fillStyle = age > 0 ? lit : unlit;
        context.fillRect(x - size / 2, y + top - size / 2, size, size);
        if (heat) {
          const grown = size * (1 + heat * 0.3);
          context.globalAlpha = Math.min(1, heat * 2);
          context.fillStyle = hot;
          context.fillRect(x - grown / 2, y + top - grown / 2, grown, grown);
        }
      }
      context.globalAlpha = 1;
      if (arrived < 1 || Math.abs(target - shown) > 0.0005) next();
    }

    addEventListener("resize", () => { if (groups.length) next(); });
    still.addEventListener("change", () => { if (groups.length) next(); });
    return { draw };
  })();

  follow();
})();
