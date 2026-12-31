// MapComposer web: talks to the server's /api. No framework, no build step.
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const S = { opts: null, info: null, sid: null, filter: "all", order: [], sel: null, roles: {}, timer: null, busy: 0 };

const ICON = {
  raster: '<path d="M4 4h16v16H4zM4 10h16M4 16h16M10 4v16M16 4v16"/>',
  Polygon: '<path d="M5 18L10 6l9 5z"/>',
  LineString: '<path d="M4 18c4-1 5-10 9-10s4 6 7 4"/>',
  Point: '<path d="M12 21s-6-6-6-11a6 6 0 0 1 12 0c0 5-6 11-6 11zM12 10v.5"/>',
  other: '<path d="M5 18L10 6l9 5z"/>',
};
const icon = (l) => `<svg aria-hidden="true" viewBox="0 0 24 24">${l.type === "raster" ? ICON.raster : (ICON[l.kind] || ICON.other)}</svg>`;
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const opt = (v, label, sel) => `<option value="${esc(v)}"${sel ? " selected" : ""}>${esc(label ?? v)}</option>`;

// ---------------------------------------------------------------- talking to the server
class Replaced extends Error {}                       // a newer preview took this one's place: nothing to show
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function showError(message) { $("#error").textContent = message; $("#error").hidden = !message; }

async function fetchJson(path, init) {
  let r;
  try { r = await fetch(path, init); } catch { throw Object.assign(new Error("No connection to the server. Check your internet and try again."), { offline: true }); }
  const j = await r.json().catch(() => ({ error: `The server answered ${r.status}. Please try again.` }));
  if (!r.ok) throw Object.assign(new Error(j.error || `The server answered ${r.status}. Please try again.`), { status: r.status });
  return j;
}

async function follow(job, label) {                   // wait for a job, and say where it is in the line
  let wait = 400, misses = 0;
  for (;;) {
    await sleep(wait);
    wait = Math.min(wait * 1.3, 2500);
    let s;
    try { s = await fetchJson(`/api/jobs/${job}`); misses = 0; } catch (e) {
      if ((e.offline || e.status >= 500) && ++misses < 8) continue;
      throw e;
    }
    if (s.state === "done") return s.result;
    if (s.state === "failed") throw new Error(s.error);
    if (s.state === "replaced") throw new Replaced();
    $("#busy-text").textContent = s.state === "queued" && s.ahead > 0
      ? `In line: ${s.ahead} job${s.ahead > 1 ? "s" : ""} ahead of yours`
      : s.seconds >= 5 ? `${label} ${s.seconds} s` : label;
  }
}

async function api(path, body, isForm, label = "Working…") {
  setBusy(+1, label);
  try {
    const init = body === undefined ? {} : { method: "POST", body: isForm ? body : JSON.stringify(body),
      headers: isForm ? {} : { "Content-Type": "application/json" } };
    let j = await fetchJson(path, init);
    if (j.job) j = await follow(j.job, label);
    showError("");
    return j;
  } catch (e) {
    if (!(e instanceof Replaced)) showError(e.message);
    throw e;
  } finally { setBusy(-1); }
}
window.addEventListener("unhandledrejection", (e) => { if (e.reason instanceof Error) e.preventDefault(); });   // already shown in the red strip
function setBusy(d, label) {
  S.busy += d;
  if (label) $("#busy-text").textContent = label;
  $("#busy").hidden = S.busy <= 0;
}
function enable(on) {
  ["#tool-check", "#tool-preview", "#tool-export", "#export-top"].forEach((s) => $(s).disabled = !on);
}

// ---------------------------------------------------------------- start
async function init() {
  S.opts = await api("/api/options");
  $("#max-mb").textContent = Math.round(S.opts.max_upload_mb);
  $("#version").textContent = S.opts.version;
  $("#sample").innerHTML = S.opts.samples.map((s) => opt(s, s.replace(/_/g, " "))).join("");
  $("#tool-sample").hidden = !S.opts.samples.length;
  $("#tool-link").hidden = !S.opts.links_allowed;
  $("#theme").innerHTML = opt("", "The layout's own") + S.opts.themes.map((t) => opt(t.id, t.name)).join("");
  $("#paper").innerHTML = opt("", "(map type default)") + S.opts.papers.map((p) => opt(p, `${p}`)).join("");
  $("#png_dpi").innerHTML = [150, 200, 300].filter((d) => d <= S.opts.max_dpi).map((d) => opt(d, `${d} dpi`, d === 200)).join("");
  $("#prepared_by").value = S.opts.credit;
  $("#positioning").innerHTML = S.opts.positioning.map((p) => opt(p.id, p.name)).join("");
  $("#keep-hours").textContent = S.opts.keep_hours;
  layoutInit();
}

// ---------------------------------------------------------------- data in
async function upload(fileList, fromFolder) {
  const files = [...fileList];
  if (!files.length) return;
  const mb = files.reduce((a, f) => a + f.size, 0) / 1e6;
  if (files.length > S.opts.max_files) { showError(`That is ${files.length.toLocaleString()} files; this site takes up to ${S.opts.max_files.toLocaleString()} at once. Untick some, or zip them.`); return; }
  if (mb > S.opts.max_upload_mb) {
    $("#error").textContent = `That is ${mb.toFixed(0)} MB; this site takes up to ${Math.round(S.opts.max_upload_mb)} MB at once. ` +
      "Cut big files to your area or simplify them, or use the Windows tool, which has no limit.";
    $("#error").hidden = false; return;
  }
  const fd = new FormData();
  files.forEach((f) => { fd.append("files", f, f.name); fd.append("paths", fromFolder ? (f.webkitRelativePath || f.name) : f.name); });
  loaded(await api("/api/sessions", fd, true, "Reading your data…"));
}
["#pick-files", "#pick-files-2"].forEach((s) => $(s).onchange = (e) => { upload(e.target.files, false); e.target.value = ""; });
["#pick-folder", "#pick-folder-2"].forEach((s) => $(s).onchange = (e) => { buildTree(e.target.files); e.target.value = ""; });
$("#tool-link").onclick = () => { $("#link-strip").hidden = !$("#link-strip").hidden; $("#sample-strip").hidden = true; $("#link").focus(); };
$("#tool-sample").onclick = () => { $("#sample-strip").hidden = !$("#sample-strip").hidden; $("#link-strip").hidden = true; };
$("#load-sample").onclick = async () => {
  loaded(await api(`/api/sessions/sample/${encodeURIComponent($("#sample").value)}`, {}, false, "Loading the sample…"));
  $("#sample-strip").hidden = true;
};
$("#add-link").onclick = async () => {
  const url = $("#link").value.trim();
  if (!url) return;
  if (!S.sid) S.sid = (await api("/api/new", {})).session;
  loaded(await api(`/api/sessions/${S.sid}/link`, { url }, false, "Reading the linked raster…"));
  $("#link").value = ""; $("#link-strip").hidden = true;
};
for (const el of [$("#sheet"), $("#drop")]) {
  el.ondragover = (e) => { e.preventDefault(); $("#sheet").classList.add("over"); };
  el.ondragleave = () => $("#sheet").classList.remove("over");
  el.ondrop = (e) => { e.preventDefault(); $("#sheet").classList.remove("over"); upload(e.dataTransfer.files, false); };
}

function loaded(info) {
  S.info = info; S.sid = info.session; S.sel = null; S.roles = {};
  info.layers.forEach((l) => { S.roles[l.id] = l.role === "Ignore" ? (l.type === "raster" ? "Basemap" : "Other") : l.role; });
  S.order = info.layers.filter((l) => l.type === "vector").map((l) => l.id);
  $("#name").value = info.name;
  $("#doc-state").textContent = `${info.name} · not saved yet`;
  $("#downloads").innerHTML = "";
  layoutNewData(); fillTemplates(); renderAll();
  enable(info.layers.length > 0);
  if (info.layers.length) preview();
}

// ---------------------------------------------------------------- folder tree (nothing is uploaded until "Add ticked files")
const EXT_V = [".shp", ".gpkg", ".kml", ".kmz", ".geojson", ".json", ".geojsonl", ".topojson", ".csv", ".dxf", ".gpx", ".tab",
  ".mif", ".gml", ".fgb"];
const EXT_R = [".tif", ".tiff", ".img", ".jp2", ".asc", ".bil", ".bip", ".bsq", ".hgt", ".dem", ".rst", ".sdat", ".grd", ".mbtiles"];
const EXT_SIDE = [".shx", ".dbf", ".prj", ".cpg", ".qix", ".sbn", ".sbx", ".xml", ".tfw", ".tifw", ".wld", ".pgw", ".jgw", ".ovr",
  ".aux", ".hdr", ".sdw", ".j2w", ".rdc", ".sgrd", ".mgrd", ".dat", ".map", ".id", ".ind", ".mid", ".gfs", ".xsd"];
const T = { root: null };
const low = (n) => n.toLowerCase();
const ext = (n) => { const m = low(n).match(/(\.aux\.xml|\.shp\.xml|\.[a-z0-9]+)$/); return m ? m[1] : ""; };
function fileKind(name) {
  const e = ext(name);
  if (S.opts?.refused.includes(e)) return "other";
  if (EXT_V.includes(e)) return "vector";
  if (EXT_R.includes(e)) return "raster";
  if (e === ".zip") return "zip";
  if (EXT_SIDE.includes(e) || e === ".aux.xml" || e === ".shp.xml") return "side";
  if ([".png", ".jpg", ".jpeg"].includes(e)) return "image";
  return "other";
}
const fmtSize = (b) => b < 1e3 ? `${b} B` : b < 1e6 ? `${(b / 1e3).toFixed(0)} KB` : b < 1e9 ? `${(b / 1e6).toFixed(1)} MB` : `${(b / 1e9).toFixed(2)} GB`;
const fmtDate = (t) => new Date(t).toLocaleString(undefined, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });

function buildTree(fileList) {
  const files = [...fileList];
  if (!files.length) return;
  const root = { name: "", dir: true, kids: new Map(), open: true };
  for (const f of files) {
    const parts = (f.webkitRelativePath || f.name).split("/");
    let n = root;
    parts.forEach((p, i) => {
      if (i === parts.length - 1) { n.kids.set(p, { name: p, file: f, kind: fileKind(p), size: f.size, time: f.lastModified }); return; }
      if (!n.kids.has(p)) n.kids.set(p, { name: p, dir: true, kids: new Map(), open: false });
      n = n.kids.get(p);
    });
  }
  (function mark(n, depth) {                       // sizes, dates, and folders that are one dataset (.gdb, ESRI grid)
    n.size = 0; n.time = 0; n.maps = 0;
    for (const k of n.kids.values()) {
      if (k.dir) mark(k, depth + 1);
      n.size += k.size; n.time = Math.max(n.time, k.time);
      if (!k.dir || k.unit) n.maps += ["vector", "raster", "zip"].includes(k.kind) ? 1 : 0; else n.maps += k.maps;
    }
    if (low(n.name).endsWith(".gdb")) { n.unit = true; n.kind = "vector"; }
    else if (n.kids.has("hdr.adf")) { n.unit = true; n.kind = "raster"; }
    if (depth <= 1 || files.length <= 300) n.open = true;      // small folders open fully, big ones (a whole drive) stay tidy
  })(root, 0);
  // a PNG/JPG only counts as map data with a world file next to it
  (function img(n) {
    for (const k of n.kids.values()) {
      if (k.dir) { img(k); continue; }
      if (ext(k.name) === ".csv") {                     // a CSV beside a raster of the same name holds its class names
        const stem = low(k.name).slice(0, -4);
        if ([...n.kids.keys()].some((o) => [".tif", ".tiff", ".img"].some((e) => low(o) === stem + e))) k.kind = "side";
      }
      if (k.kind === "image") {
        const stem = low(k.name).replace(/\.[^.]+$/, "");
        const hasWorld = [...n.kids.keys()].some((o) => low(o).startsWith(stem + ".") && [".pgw", ".jgw", ".wld", ".aux.xml", ".pngw", ".jpgw"].includes(ext(o)));
        k.kind = hasWorld ? "raster" : "other";
      }
    }
  })(root);
  const top = [...root.kids.values()];
  T.root = top.length === 1 && top[0].dir && !top[0].unit ? top[0] : root;
  T.root.open = true;
  (function tick(n) { for (const k of n.kids.values()) { if (k.dir && !k.unit) tick(k); else k.on = ["vector", "raster", "zip"].includes(k.kind); } })(T.root);
  $("#tree-root").textContent = `${T.root.name || "Chosen files"} · ${fmtSize(T.root.size)}`;
  $("#tree-wrap").hidden = false;
  renderTree();
}

const mapItem = (k) => (!k.dir || k.unit) && ["vector", "raster", "zip"].includes(k.kind);
const passes = (k) => S.filter === "all" || k.kind === S.filter || (k.kind === "zip");
function visible(n) {                                 // does this folder hold anything the filter shows?
  for (const k of n.kids.values()) {
    if (k.dir && !k.unit) { if (visible(k)) return true; }
    else if (S.filter === "all" || (mapItem(k) && passes(k))) return true;
  }
  return false;
}
function ticked(n, out = []) {
  for (const k of n.kids.values()) { if (k.dir && !k.unit) ticked(k, out); else if (k.on && mapItem(k)) out.push(k); }
  return out;
}
function allIn(n, out = []) { for (const k of n.kids.values()) { if (k.dir) allIn(k, out); else out.push(k); } return out; }

function renderTree() {
  if (!T.root) return;
  const ICON_DIR = '<path d="M3 7h6l2 2h10v10H3z"/>';
  const ICON_DOC = '<path d="M6 3h9l4 4v14H6zM15 3v4h4"/>';
  let id = 0; T.index = {};
  const row = (k) => {
    const key = "t" + (id++); T.index[key] = k;
    const shownKids = k.dir && !k.unit;
    const meta = `${fmtSize(k.size)}${k.time ? " · " + fmtDate(k.time) : ""}`;
    if (shownKids) {
      if (!visible(k)) return "";
      const all = ticked(k), maps = k.maps;
      const box = maps ? `<input type="checkbox" data-t="${key}" ${all.length && all.length === countMaps(k) ? "checked" : ""} aria-label="Tick map files in ${esc(k.name)}">` : "";
      return `<li><div class="tr"><button class="tw" data-open="${key}" aria-label="${k.open ? "Close" : "Open"} ${esc(k.name)}">${k.open ? "▾" : "▸"}</button>${box}
        <svg aria-hidden="true" viewBox="0 0 24 24">${ICON_DIR}</svg><span class="fn">${esc(k.name)}<span class="meta">${meta}</span></span></div>
        ${k.open ? `<ul>${[...k.kids.values()].sort(sortKids).map(row).join("")}</ul>` : ""}</li>`;
    }
    if (S.filter !== "all" && !(mapItem(k) && passes(k))) return "";
    const isMap = mapItem(k);
    const ic = k.kind === "raster" ? ICON.raster : k.unit || k.kind === "vector" ? ICON.Polygon : ICON_DOC;
    const box = isMap ? `<input type="checkbox" data-t="${key}" ${k.on ? "checked" : ""} aria-label="Tick ${esc(k.name)}">` : `<span style="width:13px"></span>`;
    return `<li class="${isMap ? "" : "dim"}"><div class="tr"><span class="tw"></span>${box}<svg aria-hidden="true" viewBox="0 0 24 24">${ic}</svg>
      <span class="fn" title="${esc(k.name)}">${esc(k.name)}<span class="meta">${meta}</span></span></div></li>`;
  };
  $("#tree").innerHTML = [...T.root.kids.values()].sort(sortKids).map(row).join("") || `<li class="muted small">No ${S.filter} files in this folder.</li>`;
  $$("#tree [data-open]").forEach((b) => b.onclick = () => { const k = T.index[b.dataset.open]; k.open = !k.open; renderTree(); });
  $$("#tree [data-t]").forEach((c) => c.onchange = () => {
    const k = T.index[c.dataset.t];
    if (k.dir && !k.unit) (function set(n) { for (const x of n.kids.values()) { if (x.dir && !x.unit) set(x); else if (mapItem(x)) x.on = c.checked; } })(k);
    else k.on = c.checked;
    renderTree();
  });
  const sel = ticked(T.root), mb = selectionFiles(sel).reduce((a, f) => a + f.size, 0) / 1e6;
  const cap = S.opts ? S.opts.max_upload_mb : 100, over = mb > cap;
  $("#tree-add").textContent = sel.length ? `Add ${sel.length} ticked file${sel.length > 1 ? "s" : ""} (${mb.toFixed(1)} MB)` : "Tick files to add";
  $("#tree-add").disabled = !sel.length || over;
  $("#tree-add").title = over ? `Over the ${Math.round(cap)} MB limit: untick some files, or use the Windows tool` : "";
}
function countMaps(n) { let c = 0; for (const k of n.kids.values()) { if (k.dir && !k.unit) c += countMaps(k); else if (mapItem(k)) c++; } return c; }
const sortKids = (a, b) => ((b.dir && !b.unit) - (a.dir && !a.unit)) || a.name.localeCompare(b.name);

function selectionFiles(sel) {                        // ticked files plus the files that travel with them
  const out = new Set();
  const parentOf = (target) => {                       // find the folder that holds a node
    let found = null;
    (function walk(n) { for (const k of n.kids.values()) { if (k === target) { found = n; return; } if (k.dir) walk(k); if (found) return; } })(T.root);
    return found;
  };
  for (const k of sel) {
    if (k.dir) { allIn(k).forEach((x) => out.add(x.file)); continue; }
    out.add(k.file);
    const dir = parentOf(k), stem = low(k.name).replace(/\.[^.]+$/, "");
    for (const o of dir.kids.values()) {
      if (o.dir || o === k) continue;
      const on = low(o.name);
      if (on.startsWith(stem + ".") && (o.kind === "side" || (k.kind === "raster" && ext(on) === ".csv"))) out.add(o.file);
    }
  }
  return [...out];
}
$("#tree-all").onclick = () => { (function set(n) { for (const x of n.kids.values()) { if (x.dir && !x.unit) set(x); else if (mapItem(x)) x.on = true; } })(T.root); renderTree(); };
$("#tree-none").onclick = () => { (function set(n) { for (const x of n.kids.values()) { if (x.dir && !x.unit) set(x); else x.on = false; } })(T.root); renderTree(); };
$("#tree-add").onclick = () => upload(selectionFiles(ticked(T.root)), true);

// ---------------------------------------------------------------- layers + browser
$$(".chip").forEach((c) => c.onclick = () => {
  $$(".chip").forEach((x) => x.classList.toggle("on", x === c));
  S.filter = c.dataset.filter; renderTree();
  if (S.info) { renderLayers(); renderFiles(); }
});
const layer = (id) => S.info.layers.find((l) => l.id === id);
function sortedLayers() {
  const v = S.order.map(layer).filter(Boolean);
  return [...v, ...S.info.layers.filter((l) => l.type === "raster")];   // top of the list is drawn on top
}
const shown = (l) => S.filter === "all" || l.type === S.filter;

function renderAll() { renderLayers(); renderFiles(); renderQuality(); renderLayerForm(); }

function renderLayers() {
  const ls = sortedLayers().filter(shown);
  if (!ls.length) { $("#layers").innerHTML = `<li class="muted small">${S.info?.layers.length ? "No layers of this kind." : "No layers yet."}</li>`; return; }
  $("#layers").innerHTML = ls.map((l) => {
    const q = l.quality !== "ok" && l.quality !== "info" ? `<span class="badge b-${l.quality}">${l.quality}</span>` : "";
    const mv = l.type === "vector" ? `<button class="mv" data-move="-1" aria-label="Move ${esc(l.name)} up">▲</button><button class="mv" data-move="1" aria-label="Move ${esc(l.name)} down">▼</button>` : "";
    return `<li class="layer${l.id === S.sel ? " sel" : ""}${l.role === "Ignore" ? " off" : ""}" data-id="${l.id}">
      <input type="checkbox" ${l.role !== "Ignore" ? "checked" : ""} aria-label="Show ${esc(l.name)}">${icon(l)}
      <span class="nm">${esc(l.name)} <small>${esc(l.role === "Ignore" ? "hidden" : l.role)}</small></span>${q}${mv}</li>`;
  }).join("");
  $$("#layers .layer").forEach((li) => {
    const id = li.dataset.id;
    li.onclick = (e) => { if (e.target.closest("input, button")) return; S.sel = S.sel === id ? null : id; renderLayers(); renderLayerForm(); };
    li.querySelector("input").onchange = (e) => change({ id, role: e.target.checked ? S.roles[id] : "Ignore" });
    li.querySelectorAll("[data-move]").forEach((b) => b.onclick = () => {
      const i = S.order.indexOf(id), j = i + Number(b.dataset.move);
      if (j < 0 || j >= S.order.length) return;
      [S.order[i], S.order[j]] = [S.order[j], S.order[i]];
      $("#layer_order").value = "table"; renderLayers(); later();
    });
  });
}

function renderFiles() {
  const ls = S.info.layers.filter(shown);
  $("#files").innerHTML = ls.map((l) => {
    const what = l.type === "raster" ? `${l.kind}, ${l.size}${l.file_mb ? `, ${l.file_mb} MB` : ", by link"}` : `${l.kind}, ${l.features.toLocaleString()} features`;
    return `<li title="${esc(l.crs)}">${icon(l)}<span>${esc(l.name)} <small class="muted">· ${esc(what)}</small></span></li>`;
  }).join("") || `<li class="muted small">Nothing here yet.</li>`;
}

// ---------------------------------------------------------------- one layer's properties
function renderLayerForm() {
  const l = S.sel && layer(S.sel);
  $("#layer-props").hidden = !l;
  $("#props-title").textContent = l ? `Properties: ${l.name}` : "Properties: Map";
  if (!l) return;
  const roles = l.roles.map((r) => opt(r, r === "Ignore" ? "Hidden" : r, r === l.role)).join("");
  let html = `<p class="small muted">${esc(l.crs)} · ${l.type === "raster" ? esc(l.size) : l.features.toLocaleString() + " features"}</p>
    <label>Role on the map <select data-k="role">${roles}</select></label>`;
  if (l.type === "vector") {
    html += `<label>Colour by <select data-k="style_field">${opt("", "One colour", !l.style_field)}${l.style_fields.map((f) =>
        opt(f, l.numeric_fields.includes(f) ? `${f} (numbers)` : f, f === l.style_field)).join("")}</select></label>
      <label>Classes <select data-k="classify">${S.opts.classify.map((c) => opt(c, {
        auto: "Automatic", categories: "Each value its own colour", jenks: "Natural breaks", quantile: "Quantile", equal: "Equal interval" }[c] || c,
        c === l.classify)).join("")}</select></label>
      <label>Number of classes <select data-k="classes">${[3, 4, 5, 6, 7, 8, 9].map((n) => opt(n, n, n === l.classes)).join("")}</select></label>
      <label>Label with <select data-k="label_field">${opt("", "No labels", !l.label_field)}${l.fields.map((f) => opt(f, f, f === l.label_field)).join("")}</select></label>`;
  } else if (l.band_count >= 3) {
    html += `<label>Display bands (red, green, blue) <input data-k="bands" value="${l.bands.join(",")}"></label>`;
  }
  $("#layer-form").innerHTML = html;
  $$("#layer-form [data-k]").forEach((el) => el.onchange = () => {
    let v = el.value;
    if (el.dataset.k === "classes") v = Number(v);
    if (el.dataset.k === "bands") v = v.split(/[ ,]+/).filter(Boolean).map(Number);
    if (el.dataset.k === "role" && v !== "Ignore") S.roles[l.id] = v;
    change({ id: l.id, [el.dataset.k]: v });
  });
}

async function change(L) {
  const sid = S.sid;
  const info = await api(`/api/sessions/${S.sid}/check`, { layers: [L] }, false, "Checking…");
  if (sid !== S.sid) return;
  S.info = info;
  fillTemplates(); renderAll(); later(50);
}
$("#tool-check").onclick = async () => { S.info = await api(`/api/sessions/${S.sid}/check`, { layers: [] }, false, "Checking…"); renderAll(); };

// ---------------------------------------------------------------- data check
function renderQuality() {
  const q = S.info.quality, n = q.counts;
  $("#quality-summary").textContent = q.summary;
  const rank = { error: 0, warning: 1, info: 2, ok: 3 };
  $("#findings").innerHTML = [...q.findings].sort((a, b) => rank[a.level] - rank[b.level]).map((f) =>
    `<li><span class="badge b-${f.level}">${f.level}</span> <b>${esc(f.layer)}</b>: ${esc(f.message)}</li>`).join("")
    + S.info.warnings.map((w) => `<li><span class="badge b-info">note</span> ${esc(w)}</li>`).join("");
  $("#st-layers").textContent = `${S.info.layers.length} layer${S.info.layers.length === 1 ? "" : "s"}`;
  const st = $("#st-check");
  st.textContent = n.error ? `Data check: ${n.error} problem(s) to fix` : n.warning ? `Data check: ${n.warning} warning(s)` : "Data check: all good";
  st.className = n.error ? "bad" : n.warning ? "warn" : "";
}

// ---------------------------------------------------------------- map settings
function fillTemplates() {
  const cur = $("#template").value, sug = S.info.suggested;
  const ts = [...S.opts.templates].sort((a, b) => (sug.indexOf(a.id) + 1 || 99) - (sug.indexOf(b.id) + 1 || 99));
  const pick = (t) => opt(t.id, (t.id === sug[0] ? "★ " : "") + t.name, cur && ts.some((x) => x.id === cur) ? t.id === cur : t.id === sug[0]);
  const fit = ts.filter((t) => sug.includes(t.id)), rest = ts.filter((t) => !sug.includes(t.id));
  $("#template").innerHTML = (fit.length ? `<optgroup label="Fits your data">${fit.map(pick).join("")}</optgroup>` : "")
    + (rest.length ? `<optgroup label="${fit.length ? "Other map types" : "Map types"}">${rest.map(pick).join("")}</optgroup>` : "");
  templateHints();
}
function templateHints() {
  const t = S.opts.templates.find((x) => x.id === $("#template").value);
  $("#pos-row").hidden = !t?.positioning;
  $("#rmse-row").hidden = $("#positioning").value !== "gcp";
  if (t) { $("#title").placeholder = t.title; $("#subtitle").placeholder = t.subtitle || "(none)"; }
}
["#template", "#theme", "#paper", "#layer_order", "#png_dpi", "#positioning"].forEach((s) => $(s).addEventListener("change", () => { templateHints(); later(); }));
["#title", "#subtitle", "#name", "#prepared_by", "#source", "#scale", "#rmse"].forEach((s) => $(s).addEventListener("change", () => later()));
$$('input[name="orientation"]').forEach((r) => r.onchange = () => { drawGallery(); later(); });
$("#template").addEventListener("change", () => drawGallery());

function mapChoices() {
  const m = {};
  ["template", "theme", "title", "name", "prepared_by", "source", "paper", "scale", "layer_order", "png_dpi", "positioning", "rmse"].forEach((k) => m[k] = $("#" + k).value);
  m.subtitle = $("#subtitle").value || null;
  m.layout = L.id; m.edits = currentEdits();
  m.orientation = $('input[name="orientation"]:checked').value;
  return m;
}
const orderChoices = () => S.order.map((id, i) => ({ id, order: i }));

// ---------------------------------------------------------------- drawing
function later(ms = 500) { clearTimeout(S.timer); if (S.sid && S.info?.layers.length) S.timer = setTimeout(preview, ms); }

async function preview() {
  if (S.drawing) { S.again = true; return; }           // one drawing at a time; the newest choices are drawn right after
  S.drawing = true;
  try { await drawPreview(); } catch (e) { /* the message is already on screen */ } finally { S.drawing = false; $("#sheet").classList.remove("soft"); }
  if (S.again) { S.again = false; preview(); }
}
async function drawPreview() {
  const sid = S.sid;
  const r = await api(`/api/sessions/${sid}/preview`, { layers: orderChoices(), map: mapChoices() }, false, "Drawing the map…");
  if (sid === S.sid) show(r, false);                   // other data may have been loaded meanwhile
}
async function exportMap() {
  const r = await api(`/api/sessions/${S.sid}/export`, { layers: orderChoices(), map: mapChoices() }, false, "Making the PDF and PNG…");
  show(r, true);
  $("#doc-state").textContent = `${S.info.name} · exported`;
}
function show(r, exported) {
  const png = r.files.find((f) => f.kind === "PNG");
  if (png) {
    $("#preview").src = png.url + "?t=" + Date.now();
    $("#preview").hidden = false; $("#welcome").hidden = true; $("#sheet").classList.remove("empty");
    $("#edit-bar").hidden = false;
    layoutShow(r.elements, $("#preview").src);
  }
  $("#downloads").innerHTML = exported
    ? r.files.map((f) => `<a class="btn primary" href="${f.url}?download=1">Download ${f.kind}</a>`).join("")
    : "";
  $("#st-crs").textContent = r.crs || "";
  $("#st-scale").textContent = r.scale ? `Scale 1:${r.scale.toLocaleString()}` : "";
  $("#notes").textContent = r.warnings.length ? "Map notes: " + r.warnings.join(" · ") : "";
  $("#notes").hidden = !r.warnings.length;
}
$("#tool-preview").onclick = preview;
$("#tool-export").onclick = exportMap;
$("#export-top").onclick = exportMap;

init();
