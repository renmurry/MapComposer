// The ten layouts and the editor on the sheet: pick a layout, then move, resize, hide, reword or restyle its parts.
// Every change is sent to the server and the map is drawn again by the same code that makes the PDF and PNG,
// so the sheet on screen is the sheet that gets exported.

// ---------------------------------------------------------------- plain arithmetic (tested without a browser)
const Geo = {
  MIN_W: 0.03, MIN_H: 0.015, SNAP: 0.007,
  clamp(b) {                                          // keep a box whole on the page
    const w = Math.min(1, Math.max(Geo.MIN_W, b.w)), h = Math.min(1, Math.max(Geo.MIN_H, b.h));
    return { x: Math.min(1 - w, Math.max(0, b.x)), y: Math.min(1 - h, Math.max(0, b.y)), w, h };
  },
  move(b, dx, dy) { return Geo.clamp({ ...b, x: b.x + dx, y: b.y + dy }); },
  resize(b, edge, dx, dy) {                           // edge: "n", "se"... the opposite side stays where it is
    let { x, y, w, h } = b;
    const r = x + w, d = y + h;
    if (edge.includes("e")) w = Math.min(1 - x, Math.max(Geo.MIN_W, w + dx));
    if (edge.includes("s")) h = Math.min(1 - y, Math.max(Geo.MIN_H, h + dy));
    if (edge.includes("w")) { x = Math.max(0, Math.min(r - Geo.MIN_W, x + dx)); w = r - x; }
    if (edge.includes("n")) { y = Math.max(0, Math.min(d - Geo.MIN_H, y + dy)); h = d - y; }
    return { x, y, w, h };
  },
  // Snap a moved box to the page centre and to the edges and centres of other parts. Returns the box and the lines hit.
  snap(b, others) {
    const out = { ...b, lines: [] };
    for (const [p, s] of [["x", "w"], ["y", "h"]]) {
      const targets = [0.5, ...others.flatMap((o) => [o[p], o[p] + o[s] / 2, o[p] + o[s]])];
      let best = null;
      for (const own of [b[s] / 2, 0, b[s]]) for (const t of targets) {
        const d = t - (b[p] + own);
        if (Math.abs(d) < Geo.SNAP && (!best || Math.abs(d) < Math.abs(best.d) - 1e-9)) best = { d, t };
      }
      if (best && b[p] + best.d >= 0 && b[p] + best.d + b[s] <= 1) { out[p] = b[p] + best.d; out.lines.push({ axis: p, at: best.t }); }
    }
    return out;
  },
};

// Words go with the user from layout to layout; places and looks belong to one layout on one page direction.
const WORDS = ["text", "heading", "labels", "hide"];
const Edits = {
  merged(words, looks) {
    const out = {};
    for (const src of [looks || {}, words || {}]) for (const [el, e] of Object.entries(src)) out[el] = { ...out[el], ...e };
    return out;
  },
  set(st, key, el, changes) {                         // undefined takes a setting away again
    for (const [k, v] of Object.entries(changes)) {
      const home = WORDS.includes(k) ? st.words : (st.looks[key] ||= {});
      home[el] = { ...home[el] };
      if (v === undefined) delete home[el][k]; else home[el][k] = v;
      if (!Object.keys(home[el]).length) delete home[el];
    }
  },
};
if (typeof module !== "undefined") module.exports = { Geo, Edits };

// ---------------------------------------------------------------- the editor
const L = {
  id: null, st: { words: {}, looks: {} }, parts: [], sel: null, undo: [], redo: [], drag: null,
  MM: { A4: [297, 210], A3: [420, 297], A2: [594, 420], A1: [841, 594] },
};

const layoutDef = (id = L.id) => S.opts.layouts.find((l) => l.id === id);
const templateDef = () => S.opts.templates.find((t) => t.id === $("#template").value) || S.opts.templates[0];
const direction = () => $('input[name="orientation"]:checked').value || templateDef().orientation;
const pageKey = () => `${L.id}|${direction()}`;
function pageMM() {
  const [a, b] = L.MM[$("#paper").value || templateDef().paper] || L.MM.A3;
  return direction() === "portrait" ? [b, a] : [a, b];
}
const currentEdits = () => Edits.merged(L.st.words, L.st.looks[pageKey()]);
const part = (id = L.sel) => L.parts.find((p) => p.id === id);

function snapshot() {
  return JSON.stringify({ id: L.id, st: L.st, title: $("#title").value, subtitle: $("#subtitle").value, theme: $("#theme").value });
}
function remember() { L.undo.push(snapshot()); if (L.undo.length > 60) L.undo.shift(); L.redo = []; }
function restore(from, to) {
  if (!from.length) return;
  to.push(snapshot());
  const s = JSON.parse(from.pop());
  L.id = s.id; L.st = s.st;
  $("#title").value = s.title; $("#subtitle").value = s.subtitle; $("#theme").value = s.theme;
  drawGallery(); redraw(0);
}
function redraw(ms = 250) { $("#sheet").classList.add("soft"); buttons(); later(ms); }
function edit(el, changes, ms) { remember(); Edits.set(L.st, pageKey(), el, changes); redraw(ms); }
function buttons() {
  $("#lay-undo").disabled = !L.undo.length;
  $("#lay-redo").disabled = !L.redo.length;
  $("#lay-reset").disabled = !Object.keys(L.st.looks[pageKey()] || {}).length;
}

function layoutInit() {
  L.id = S.opts.default_layout;
  $("#lay-undo").onclick = () => restore(L.undo, L.redo);
  $("#lay-redo").onclick = () => restore(L.redo, L.undo);
  $("#lay-reset").onclick = () => { remember(); delete L.st.looks[pageKey()]; redraw(0); };
  document.addEventListener("keydown", keys);
  for (const id of ["title", "subtitle"]) $("#" + id).addEventListener("change", () => Edits.set(L.st, pageKey(), id, { text: undefined }));
  $("#sheet").addEventListener("pointerdown", (e) => { if (!e.target.closest(".part")) select(null); });
  drawGallery(); buttons();
}
// New data: keep the chosen layout, forget changes that belonged to the old map.
function layoutNewData() { L.st = { words: {}, looks: {} }; L.undo = []; L.redo = []; L.sel = null; L.parts = []; drawGallery(); buttons(); }

// ---------------------------------------------------------------- choosing one of the ten
function thumb(l) {
  const t = l.thumbs[direction()], c = l.colors, [W, H] = direction() === "portrait" ? [42, 59.4] : [59.4, 42];
  const r = ([x, y, w, h], fill, extra = "") => `<rect x="${(x * W).toFixed(1)}" y="${(y * H).toFixed(1)}" width="${(w * W).toFixed(1)}" height="${(h * H).toFixed(1)}" fill="${fill}" ${extra}/>`;
  const dark = t.fills.length > 0;
  let s = r([0, 0, 1, 1], c.page) + t.fills.map((f) => r(f, c.panel)).join("") + r(t.map, c.map, `stroke="${c.line}" stroke-width=".3"`);
  if (t.frame) s += r([0.015, 0.02, 0.97, 0.96], "none", `stroke="${c.line}" stroke-width=".5"`);
  for (const [k, b] of Object.entries(t.boxes)) {
    const onPanel = dark && t.fills.some((f) => b[0] >= f[0] - .01 && b[1] >= f[1] - .01 && b[0] + b[2] <= f[0] + f[2] + .01 && b[1] + b[3] <= f[1] + f[3] + .01);
    const ink = onPanel ? "#ffffff" : c.ink;
    if (k === "title") s += r([b[0] + b[2] * .06, b[1] + b[3] * .25, b[2] * .88, b[3] * .5], ink);
    else if (k === "legend") s += [0, 1, 2].map((i) => r([b[0] + .01, b[1] + b[3] * (.2 + i * .27), .03, b[3] * .15], c.accent) + r([b[0] + .05, b[1] + b[3] * (.24 + i * .27), Math.max(.02, Math.min(b[2] - .06, .12)), b[3] * .07], ink, 'opacity=".6"')).join("");
    else if (k === "stats") s += [0, 1, 2, 3].map((i) => r([b[0] + .01, b[1] + b[3] * (.15 + i * .22), b[2] - .02, b[3] * .08], ink, 'opacity=".45"')).join("");
    else if (k === "scale") s += r([b[0] + b[2] * .2, b[1] + b[3] * .4, b[2] * .6, .012], ink);
    else if (k === "north") s += `<path d="M${((b[0] + b[2] / 2) * W).toFixed(1)} ${((b[1] + b[3] * .15) * H).toFixed(1)}l1.1 3.4h-2.2z" fill="${ink}"/>`;
    else if (k === "locator") s += r(b, "none", `stroke="${ink}" stroke-width=".3"`);
    else s += r([b[0], b[1] + b[3] * .3, b[2] * .8, b[3] * .25], ink, 'opacity=".3"');
  }
  return `<svg viewBox="0 0 ${W} ${H}" aria-hidden="true">${s}</svg>`;
}
function drawGallery() {
  const fit = new Map((S.info?.suggested_layouts || []).map((x) => [x.id, x.why]));
  $("#layouts").className = "layouts " + direction();
  $("#layouts").innerHTML = S.opts.layouts.map((l) => `<button class="lay${l.id === L.id ? " on" : ""}" data-lay="${l.id}" aria-pressed="${l.id === L.id}"
      title="${esc(l.about)}${fit.has(l.id) ? " " + esc(fit.get(l.id)) + "." : ""}">${thumb(l)}<span>${fit.has(l.id) ? "★ " : ""}${esc(l.name)}</span></button>`).join("");
  $("#lay-about").textContent = layoutDef().about + (fit.has(L.id) ? ` ${fit.get(L.id)}.` : "");
  $$("#layouts .lay").forEach((b) => b.onclick = () => {
    if (b.dataset.lay === L.id) return;
    remember(); L.id = b.dataset.lay; drawGallery(); redraw(0);
  });
}

// ---------------------------------------------------------------- the parts on the sheet
function layoutShow(parts, url) {
  if (L.drag) { L.late = [parts, url]; return; }      // not while a part is being dragged; shown when it is let go
  L.late = null;
  L.parts = parts || []; L.url = url;
  $("#sheet").classList.remove("soft");
  const [w, h] = pageMM();
  $("#sheet").style.maxWidth = h > w ? "620px" : "";
  if (L.sel && L.sel !== "page" && !part()) L.sel = null;
  drawBoxes(); drawParts(); drawForm(); buttons();
}
function drawBoxes() {
  const on = L.parts.filter((p) => p.shown);
  $("#parts").innerHTML = on.map((p) => {
    const [x, y, w, h] = p.box;
    return `<div class="part${p.id === L.sel ? " sel" : ""}${p.id === "map" ? " is-map" : ""}" data-part="${p.id}" tabindex="0" role="button"
      aria-label="${esc(p.name)}: drag to move, arrow keys to nudge" style="left:${x * 100}%;top:${y * 100}%;width:${w * 100}%;height:${h * 100}%">
      <b>${esc(p.name)}</b>${["nw", "n", "ne", "e", "se", "s", "sw", "w"].map((d) => `<i class="h-${d}" data-edge="${d}"></i>`).join("")}</div>`;
  }).join("") + `<div class="guide gx" hidden></div><div class="guide gy" hidden></div>`;
  $$("#parts .part").forEach((d) => {
    d.onpointerdown = (e) => startDrag(e, d);
    d.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); select(d.dataset.part); } };
  });
}
function select(id) {
  if (L.sel === id) return;
  L.sel = id;
  $$("#parts .part").forEach((d) => d.classList.toggle("sel", d.dataset.part === id));
  drawParts(); drawForm();
}

const asBox = ([x, y, w, h]) => ({ x, y, w, h });
const place = (d, b) => { d.style.left = b.x * 100 + "%"; d.style.top = b.y * 100 + "%"; d.style.width = b.w * 100 + "%"; d.style.height = b.h * 100 + "%"; };
function startDrag(e, d) {
  if (e.button) return;
  e.preventDefault(); e.stopPropagation();
  const id = d.dataset.part, r = $("#sheet").getBoundingClientRect(), from = asBox(part(id).box);
  const wasSelected = L.sel === id;
  select(id); d.focus({ preventScroll: true });
  if (id === "map" && !wasSelected) return;           // first click on the map only selects it, so it is not dragged by accident
  L.drag = { id, d, r, from, edge: e.target.dataset.edge || "", x: e.clientX, y: e.clientY, box: null };
  d.setPointerCapture?.(e.pointerId);
  d.onpointermove = moveDrag; d.onpointerup = endDrag; d.onpointercancel = cancelDrag;
}
function moveDrag(e) {
  const g = L.drag; if (!g) return;
  const dx = (e.clientX - g.x) / g.r.width, dy = (e.clientY - g.y) / g.r.height;
  if (!g.box && Math.hypot(e.clientX - g.x, e.clientY - g.y) < 4) return;       // a click, not a drag
  if (!g.box && !g.edge && L.url && g.id !== "map") {                           // carry a picture of the part along
    const { x, y, w, h } = g.from;
    g.d.style.backgroundImage = `url("${L.url}")`;
    g.d.style.backgroundSize = `${100 / w}% ${100 / h}%`;
    g.d.style.backgroundPosition = `${w < 1 ? x / (1 - w) * 100 : 0}% ${h < 1 ? y / (1 - h) * 100 : 0}%`;
    g.d.classList.add("moving");
  }
  let b = g.edge ? Geo.resize(g.from, g.edge, dx, dy) : Geo.move(g.from, dx, dy), lines = [];
  if (!g.edge && !e.altKey) { const s = Geo.snap(b, L.parts.filter((p) => p.shown && p.id !== g.id).map((p) => asBox(p.box))); lines = s.lines; b = { x: s.x, y: s.y, w: s.w, h: s.h }; }
  g.box = b; place(g.d, b);
  for (const a of ["x", "y"]) {
    const line = lines.find((l) => l.axis === a), el = $(`#parts .g${a}`);
    el.hidden = !line; if (line) el.style[a === "x" ? "left" : "top"] = line.at * 100 + "%";
  }
}
function endDrag() {
  const g = L.drag; L.drag = null;
  g.d.onpointermove = null;
  $$("#parts .guide").forEach((x) => x.hidden = true);
  if (g.box) setBox(g.id, g.box, 0);
  else if (L.late) layoutShow(...L.late);
}
function cancelDrag() { L.drag = null; if (L.late) layoutShow(...L.late); else drawBoxes(); }
function setBox(id, b, ms) {
  const r = (v) => Math.round(v * 1e5) / 1e5;
  edit(id, { x: r(b.x), y: r(b.y), w: r(b.w), h: r(b.h) }, ms);
  part(id).box = [b.x, b.y, b.w, b.h];                // the next nudge starts from here, before the server answers
}
function keys(e) {
  const typing = e.target.closest?.("input, textarea, select");
  if ((e.ctrlKey || e.metaKey) && !typing && e.key.toLowerCase() === "z") { e.preventDefault(); e.shiftKey ? restore(L.redo, L.undo) : restore(L.undo, L.redo); return; }
  if ((e.ctrlKey || e.metaKey) && !typing && e.key.toLowerCase() === "y") { e.preventDefault(); restore(L.redo, L.undo); return; }
  if (typing || !e.target.closest?.(".part") || !part()?.shown) return;
  const step = e.shiftKey ? 5 : 1, [W, H] = pageMM();
  const d = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
  if (d) { e.preventDefault(); const b = Geo.move(asBox(part().box), d[0] * step / W, d[1] * step / H); setBox(L.sel, b, 700); place($(`#parts [data-part="${L.sel}"]`), b); }
  else if (e.key === "Escape") select(null);
  else if ((e.key === "Delete" || e.key === "Backspace") && L.sel !== "map") { e.preventDefault(); edit(L.sel, { hidden: true }, 0); }
}

// ---------------------------------------------------------------- list of parts, with show / hide
function drawParts() {
  $("#part-list").innerHTML = [`<li class="${L.sel === "page" ? "sel" : ""}"><span class="ck"></span><button data-pick="page">Page</button></li>`,
    ...L.parts.map((p) => `<li class="${p.id === L.sel ? "sel" : ""}">
      ${p.id === "map" ? `<span class="ck"></span>` : `<input type="checkbox" data-show="${p.id}" ${p.shown ? "checked" : ""} ${p.empty ? "disabled" : ""} aria-label="Show ${esc(p.name)}">`}
      <button data-pick="${p.id}" ${p.shown ? "" : "disabled"}>${esc(p.name)}</button>
      <small>${p.empty ? "nothing to show" : p.dropped ? "no room" : p.moved ? "moved" : ""}</small></li>`)].join("");
  $$("#part-list [data-pick]").forEach((b) => b.onclick = () => select(b.dataset.pick));
  $$("#part-list [data-show]").forEach((c) => c.onchange = () => edit(c.dataset.show, { hidden: !c.checked }, 0));
}

// ---------------------------------------------------------------- the selected part's settings
const FRAME_NAMES = { none: "None", single: "One line", double: "Double line", zones: "Drawing sheet (A-F, 1-8)", ornate: "Ornate" };
const VARIANT_NAMES = { blocks: "Blocks", double: "Double blocks", line: "Line", arrow: "Arrow", compass: "Ring and needle", rose: "Star", slim: "Slim" };
function colourRow(k, label, val, none) {
  const off = val === "none" || !val;
  return `<div class="colour"><span>${label}</span>${none ? `<label class="inline"><input type="checkbox" data-none="${k}" ${off ? "" : "checked"}> on</label>` : ""}
    <input type="color" data-c="${k}" value="${off ? "#ffffff" : esc(val)}" ${off && none ? "disabled" : ""} aria-label="${label}"></div>`;
}
function drawForm() {
  const p = L.sel === "page" ? { id: "page", name: "Page" } : part();
  $("#part-props").hidden = !p || (p.id !== "page" && !p.shown);
  if ($("#part-props").hidden) return;
  $("#part-title").textContent = p.name;
  const e = currentEdits()[p.id] || {}, [W, H] = pageMM();
  let h = "";
  if (p.id === "page") {
    h += `<label>Frame <select data-e="frame">${opt("", "As in the layout", !e.frame)}${S.opts.frames.map((f) => opt(f, FRAME_NAMES[f], e.frame === f)).join("")}</select></label>`
      + colourRow("bg", "Paper colour", e.bg || layoutDef().colors.page)
      + (layoutDef().thumbs[direction()].fills.length ? colourRow("panel", "Side colour", e.panel || layoutDef().colors.panel) : "");
  } else {
    if (p.id === "title" || p.id === "subtitle") h += `<label>Words <textarea rows="2" data-main="${p.id}">${esc(e.text ?? p.text)}</textarea></label>`;
    else if ("text" in p) h += `<label>${p.id === "scale" ? "Line under the bar" : "Words"} <textarea rows="${p.id === "notes" ? 5 : 2}" data-e="text">${esc(e.text ?? p.text)}</textarea></label>`;
    if ("heading" in p) h += `<label>Heading <input data-e="heading" data-empty="1" value="${esc(p.heading)}"></label>`;
    if (p.variant) h += `<label>Kind <select data-e="variant">${S.opts.variants[p.id].map((v) => opt(v, VARIANT_NAMES[v], v === p.variant)).join("")}</select></label>`;
    if (p.id === "map") h += `<label class="inline"><input type="checkbox" data-b="grid" ${p.grid ? "checked" : ""}> Grid lines and coordinates</label>`;
    if (p.id === "scale") h += `<label class="inline"><input type="checkbox" data-b="caption" ${p.caption ? "checked" : ""}> Show the line under the bar</label>`;
    if (p.id === "legend") h += `<div class="entries">${p.items.map((i, n) => `<div><input type="checkbox" data-item="${n}" ${i.hidden ? "" : "checked"} aria-label="Show ${esc(i.label)}"><input data-label="${n}" value="${esc(i.label)}" aria-label="Legend entry ${n + 1}"></div>`).join("")}</div>
      <label>Columns <select data-e="cols">${opt("", "Automatic", !p.cols)}${[1, 2, 3, 4, 5, 6].map((n) => opt(n, n, n === p.cols)).join("")}</select></label>`;
    if (p.pt && p.id !== "locator") h += `<div class="sizer"><span>${p.id === "north" ? "Size" : "Text size"} <small>${p.id === "north" ? Math.round(p.size * 100) + "%" : p.pt + " pt"}</small></span><button data-size="0.9" aria-label="Smaller">−</button><button data-size="1.1111" aria-label="Bigger">+</button></div>`;
    if ("bold" in p && !["north", "locator"].includes(p.id)) h += `<div class="segs">
      <span role="group" aria-label="Align">${["left", "center", "right"].map((a) => `<button data-align="${a}" class="${p.align === a ? "on" : ""}" aria-label="Align ${a}" aria-pressed="${p.align === a}"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="${{ left: "M4 6h16M4 12h9M4 18h13", center: "M4 6h16M8 12h8M6 18h12", right: "M4 6h16M11 12h9M7 18h13" }[a]}"/></svg></button>`).join("")}</span>
      <span><button data-t="bold" class="${p.bold ? "on" : ""}" aria-pressed="${p.bold}"><b>B</b></button><button data-t="italic" class="${p.italic ? "on" : ""}" aria-pressed="${p.italic}"><i>I</i></button></span></div>
      <label>Font <select data-e="font">${opt("", "As in the style", !e.font)}${S.opts.fonts.map((f) => opt(f, f, f === e.font)).join("")}</select></label>`;
    if (p.color) h += colourRow("color", p.id === "north" ? "Colour" : "Text colour", p.color);
    h += colourRow("bg", "Background", p.bg, true) + colourRow("border", "Outline", p.border, true);
    h += `<div class="nums">${[["x", "From left", W], ["y", "From top", H], ["w", "Width", W], ["h", "Height", H]].map(([k, n, m], i) => `<label>${n}<input type="number" step="1" data-n="${k}" value="${(p.box[i] * m).toFixed(0)}"></label>`).join("")}</div><p class="small muted">Millimetres on ${esc($("#paper").value || templateDef().paper)}.</p>`;
  }
  h += `<div class="row2">${p.id !== "page" && p.id !== "map" ? `<button class="btn" id="part-hide">Hide</button>` : ""}<button class="btn" id="part-reset" ${Object.keys(e).length ? "" : "disabled"}>Reset this part</button></div>`;
  $("#part-form").innerHTML = h;
  wire(p);
}
function wire(p) {
  const f = (s, fn) => $$("#part-form " + s).forEach(fn), id = p.id;
  f("[data-main]", (el) => el.onchange = () => {    // same words as in Content; a line break typed here is kept
    const v = el.value.trim();
    remember(); $("#" + id).value = v.replace(/\s*\n\s*/g, " ");
    Edits.set(L.st, pageKey(), id, { text: v.includes("\n") ? v : undefined }); redraw(0);
  });
  f("[data-e]", (el) => el.onchange = () => edit(id, { [el.dataset.e]: el.value === "" && !el.dataset.empty ? undefined : el.dataset.e === "cols" ? Number(el.value) : el.value }, 0));
  f("[data-b]", (el) => el.onchange = () => edit(id, { [el.dataset.b]: el.checked }, 0));
  f("[data-c]", (el) => el.onchange = () => edit(id, { [el.dataset.c]: el.value }, 0));
  f("[data-none]", (el) => el.onchange = () => edit(id, { [el.dataset.none]: el.checked ? (el.dataset.none === "border" ? "#444444" : "#ffffff") : "none" }, 0));
  f("[data-size]", (el) => el.onclick = () => edit(id, { size: Math.min(4, Math.max(0.4, Math.round(p.size * el.dataset.size * 100) / 100)) }, 300));
  f("[data-align]", (el) => el.onclick = () => edit(id, { align: el.dataset.align }, 0));
  f("[data-t]", (el) => el.onclick = () => edit(id, { [el.dataset.t]: !p[el.dataset.t] }, 0));
  f("[data-n]", (el) => el.onchange = () => {
    const [W, H] = pageMM(), b = asBox(p.box), k = el.dataset.n;
    b[k] = Number(el.value) / (k === "x" || k === "w" ? W : H);
    if (Number.isFinite(b[k])) setBox(id, Geo.clamp(b), 0);
  });
  f("[data-label]", (el) => el.onchange = () => {
    const it = p.items[el.dataset.label], labels = { ...(L.st.words.legend?.labels || {}), [it.key]: el.value };
    if (!el.value.trim()) delete labels[it.key];
    edit("legend", { labels }, 0);
  });
  f("[data-item]", (el) => el.onchange = () => {
    const key = p.items[el.dataset.item].key, hide = new Set(L.st.words.legend?.hide || []);
    el.checked ? hide.delete(key) : hide.add(key);
    edit("legend", { hide: [...hide] }, 0);
  });
  if ($("#part-hide")) $("#part-hide").onclick = () => edit(id, { hidden: true }, 0);
  $("#part-reset").onclick = () => { remember(); delete L.st.words[id]; delete (L.st.looks[pageKey()] || {})[id]; redraw(0); };
}
