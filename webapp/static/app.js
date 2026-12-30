// MapComposer test site - talks to the server's /api; no framework, no build step.
const $ = (s) => document.querySelector(s);
const S = { opts: null, info: null, sid: null, filter: "all", order: [] };

function show(el, on = true) { (typeof el === "string" ? $(el) : el).hidden = !on; }
function esc(s) { return String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }
function opt(v, label, sel) { return `<option value="${esc(v)}"${sel ? " selected" : ""}>${esc(label ?? v)}</option>`; }

async function api(path, body, isForm) {
  setBusy(true);
  try {
    const init = body === undefined ? {} : { method: "POST", body: isForm ? body : JSON.stringify(body),
      headers: isForm ? {} : { "Content-Type": "application/json" } };
    const r = await fetch(path, init);
    const j = await r.json().catch(() => ({ error: `The server answered ${r.status}.` }));
    if (!r.ok) throw new Error(j.error || `The server answered ${r.status}.`);
    show("#error", false);
    return j;
  } catch (e) {
    $("#error").textContent = e.message; show("#error"); throw e;
  } finally { setBusy(false); }
}
function setBusy(on) {
  show("#busy", on);
  document.querySelectorAll("button, .btn").forEach((b) => { if (b.tagName === "BUTTON") b.disabled = on; });
}

// ---------------------------------------------------------------- start
async function init() {
  S.opts = await api("/api/options");
  $("#max-mb").textContent = Math.round(S.opts.max_upload_mb);
  $("#version").textContent = S.opts.version;
  $("#sample").innerHTML = S.opts.samples.map((s) => opt(s, s.replace(/_/g, " "))).join("");
  if (!S.opts.samples.length) { show("#sample", false); show("#load-sample", false); }
  if (!S.opts.links_allowed) { show("#link-row", false); show("#link-hint", false); }
  $("#theme").innerHTML = S.opts.themes.map((t) => opt(t.id, t.name)).join("");
  $("#paper").innerHTML = opt("", "(map type default)") + S.opts.papers.map((p) => opt(p)).join("");
  $("#prepared_by").value = S.opts.credit;
  $("#png_dpi").innerHTML = [150, 200, 300].filter((d) => d <= S.opts.max_dpi).map((d) => opt(d, d, d === 200)).join("");
}

// ---------------------------------------------------------------- data in
async function upload(fileList, fromFolder) {
  const files = [...fileList];
  if (!files.length) return;
  const mb = files.reduce((a, f) => a + f.size, 0) / 1e6;
  if (mb > S.opts.max_upload_mb) {
    $("#error").textContent = `That is ${mb.toFixed(0)} MB; the test site takes up to ${Math.round(S.opts.max_upload_mb)} MB at once. ` +
      "Big rasters: make them Cloud Optimized GeoTIFFs and paste a link. Big vectors: simplify them. Or use the Windows tool.";
    show("#error"); return;
  }
  const fd = new FormData();
  files.forEach((f) => { fd.append("files", f, f.name); fd.append("paths", fromFolder ? (f.webkitRelativePath || f.name) : f.name); });
  loaded(await api("/api/sessions", fd, true));
}

$("#pick-files").onchange = (e) => upload(e.target.files, false);
$("#pick-folder").onchange = (e) => upload(e.target.files, true);
$("#load-sample").onclick = async () => loaded(await api(`/api/sessions/sample/${encodeURIComponent($("#sample").value)}`, {}));
$("#add-link").onclick = async () => {
  const url = $("#link").value.trim();
  if (!url) return;
  if (!S.sid) S.sid = (await api("/api/new", {})).session;
  loaded(await api(`/api/sessions/${S.sid}/link`, { url }));
  $("#link").value = "";
};
const drop = $("#drop");
drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
drop.ondragleave = () => drop.classList.remove("over");
drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("over"); upload(e.dataTransfer.files, false); };

function loaded(info) {
  S.info = info; S.sid = info.session;
  S.order = info.layers.filter((l) => l.type === "vector").map((l) => l.id);
  $("#name").value = info.name;
  fillTemplates();
  renderLayers(); renderQuality();
  show("#step-check"); show("#step-compose"); show("#step-result", false);
  $("#step-check").scrollIntoView({ behavior: "smooth" });
}

// ---------------------------------------------------------------- check
document.querySelectorAll(".chip").forEach((c) => c.onclick = () => {
  document.querySelectorAll(".chip").forEach((x) => x.classList.toggle("on", x === c));
  S.filter = c.dataset.filter; renderLayers();
});

function sortedLayers() {
  const r = S.info.layers.filter((l) => l.type === "raster");
  const v = S.order.map((id) => S.info.layers.find((l) => l.id === id)).filter(Boolean);
  return [...r, ...v];
}

function renderLayers() {
  const rows = sortedLayers().filter((l) => S.filter === "all" || l.type === S.filter).map((l) => {
    const role = `<select data-k="role">${l.roles.map((r) => opt(r, r, r === l.role)).join("")}</select>`;
    const what = l.type === "raster"
      ? `${esc(l.kind)} raster · ${esc(l.size)} · ${l.resolution_m < 1 ? (l.resolution_m * 100).toFixed(1) + " cm" : l.resolution_m.toFixed(1) + " m"}`
      : `${esc(l.kind)} · ${l.features.toLocaleString()} features`;
    let colour = "", classes = "", label = "", order = "";
    if (l.type === "vector") {
      colour = `<select data-k="style_field">${opt("", "(one colour)", !l.style_field)}${l.style_fields.map((f) =>
        opt(f, l.numeric_fields.includes(f) ? f + " #" : f, f === l.style_field)).join("")}</select>`;
      classes = `<select data-k="classify">${S.opts.classify.map((c) => opt(c, c, c === l.classify)).join("")}</select>
        <select data-k="classes">${[3, 4, 5, 6, 7, 8, 9].map((n) => opt(n, n, n === l.classes)).join("")}</select>`;
      label = `<select data-k="label_field">${opt("", "(no labels)", !l.label_field)}${l.fields.map((f) => opt(f, f, f === l.label_field)).join("")}</select>`;
      order = `<span class="order"><button data-move="-1" title="Up">▲</button><button data-move="1" title="Down">▼</button></span>`;
    } else if (l.band_count >= 3) {
      colour = `<input data-k="bands" value="${l.bands.join(",")}" size="6" title="Display bands, e.g. 3,2,1">`;
    }
    return `<tr data-id="${l.id}"><td><span class="dot lv-${l.quality}" title="${l.quality}"></span></td>
      <td><b>${esc(l.name)}</b><div class="small">${esc(l.crs)}</div></td><td>${what}</td>
      <td>${role}</td><td>${colour}</td><td>${classes}</td><td>${label}</td><td>${order}</td></tr>`;
  });
  $("#layers tbody").innerHTML = rows.join("") || `<tr><td colspan="8" class="small">No layers of this kind.</td></tr>`;
  $("#layers tbody").querySelectorAll("select, input").forEach((el) => el.onchange = recheck);
  $("#layers tbody").querySelectorAll("[data-move]").forEach((b) => b.onclick = () => {
    const id = b.closest("tr").dataset.id, i = S.order.indexOf(id), j = i + Number(b.dataset.move);
    if (j < 0 || j >= S.order.length) return;
    [S.order[i], S.order[j]] = [S.order[j], S.order[i]];
    $("#layer_order").value = "table"; renderLayers();
  });
}

function layerChoices() {
  const out = [];
  document.querySelectorAll("#layers tbody tr[data-id]").forEach((tr) => {
    const L = { id: tr.dataset.id };
    tr.querySelectorAll("[data-k]").forEach((el) => {
      let v = el.value;
      if (el.dataset.k === "classes") v = Number(v);
      if (el.dataset.k === "bands") v = v.split(/[ ,]+/).filter(Boolean).map(Number);
      L[el.dataset.k] = v;
    });
    out.push(L);
  });
  S.order.forEach((id, i) => { const L = out.find((x) => x.id === id); if (L) L.order = i; else out.push({ id, order: i }); });
  return out;
}

async function recheck() {
  const info = await api(`/api/sessions/${S.sid}/check`, { layers: layerChoices() });
  S.info = info; fillTemplates(); renderLayers(); renderQuality();
}

function renderQuality() {
  const q = S.info.quality;
  $("#quality-summary").textContent = q.summary;
  const items = q.findings.filter((f) => f.level !== "ok").concat(q.findings.filter((f) => f.level === "ok"));
  $("#findings").innerHTML = items.map((f) =>
    `<li><span class="badge lv-${f.level}">${f.level}</span><b>${esc(f.layer)}</b>: ${esc(f.message)}</li>`).join("");
  $("#warnings").innerHTML = S.info.warnings.map((w) => `<li>${esc(w)}</li>`).join("");
}

// ---------------------------------------------------------------- compose
function fillTemplates() {
  const cur = $("#template").value, sug = S.info.suggested;
  const ts = [...S.opts.templates].sort((a, b) => (sug.indexOf(a.id) + 1 || 99) - (sug.indexOf(b.id) + 1 || 99));
  $("#template").innerHTML = ts.map((t) => opt(t.id, (t.id === sug[0] ? "★ " : "") + t.name, cur ? t.id === cur : t.id === sug[0])).join("");
  templateHints();
}
function templateHints() {
  const t = S.opts.templates.find((x) => x.id === $("#template").value);
  if (!t) return;
  $("#title").placeholder = t.title; $("#subtitle").placeholder = t.subtitle || "(none)";
}
$("#template").onchange = templateHints;

function mapChoices() {
  const m = {};
  ["template", "theme", "title", "name", "prepared_by", "source", "paper", "orientation", "scale", "layer_order", "png_dpi"]
    .forEach((k) => m[k] = $("#" + k).value);
  m.subtitle = $("#subtitle").value || null;
  return m;
}

async function render(kind) {
  const r = await api(`/api/sessions/${S.sid}/${kind}`, { layers: layerChoices(), map: mapChoices() });
  const png = r.files.find((f) => f.kind === "PNG");
  if (png) $("#preview").src = png.url + "?t=" + Date.now();
  $("#downloads").innerHTML = kind === "export"
    ? r.files.map((f) => `<a class="btn primary" href="${f.url}?download=1">Download ${f.kind}</a>`).join("")
    : `<span class="small">Preview at screen quality. Happy with it? Press "Make PDF + PNG".</span>`;
  $("#map-notes").innerHTML = [`Scale 1:${(r.scale || 0).toLocaleString()} · ${esc(r.crs)}`, ...r.warnings.map(esc)]
    .map((w) => `<li>${w}</li>`).join("");
  show("#step-result");
  $("#step-result").scrollIntoView({ behavior: "smooth" });
}
$("#preview-btn").onclick = () => render("preview");
$("#export-btn").onclick = () => render("export");

init();
