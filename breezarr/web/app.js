// The page: collects your choices, asks the local server to act, shows the result.
"use strict";

const $ = id => document.getElementById(id);
const token = document.querySelector("meta[name=token]").content;
const GROUPS = [["found", "Found Matches"], ["close", "Close Matches"], ["none", "No Matches"]];

let data = null;          // last search result; each row also remembers your ticks
let picks = [];           // files listed under Import
let cancelled = false;
const collapsed = {};     // which groups are folded away

// Older versions stored the API key in the browser. Remove it.
try { localStorage.removeItem("wtm"); } catch (e) {}

// ---- helpers -----------------------------------------------------------------

// Build elements with textContent, so titles can never be read as HTML.
function el(tag, text, parent) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  parent.appendChild(node);
  return node;
}

function link(text, url, parent) {
  if (!/^https?:\/\//.test(url)) return el("span", text, parent);
  const a = el("a", text, parent);
  a.href = url; a.target = "_blank"; a.rel = "noreferrer";
  return a;
}

function tick(text, checked, parent, onchange) {
  const label = el("label", "", parent);
  const box = el("input", "", label);
  box.type = "checkbox";
  box.checked = !!checked;
  box.onchange = () => onchange(box.checked);
  label.append(" " + text);
  return box;
}

async function api(path, body = {}) {
  const all = { home: $("home").value, ...body };
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Token": token },
    body: JSON.stringify(all),
  });
  const json = await response.json();
  if (!response.ok) throw new Error(json.error);
  return json;
}

// Download and import messages each appear next to their own buttons.
const log = (id, lines) => { $(id).textContent = lines.join("\n"); };

// The address box holds host:port; the SSL checkbox chooses http or https.
const radarrUrl = () => ($("ssl").checked ? "https://" : "http://") + $("url").value.trim().replace(/^https?:\/\//i, "");

function showAddress(url) {
  const scheme = url.match(/^(https?):\/\//i);
  if (scheme) $("ssl").checked = scheme[1].toLowerCase() === "https";
  $("url").value = url.replace(/^https?:\/\//i, "");
}
$("url").onchange = () => showAddress($("url").value.trim());

// ---- info tooltips -----------------------------------------------------------

// One shared bubble: an "i" opens it, a click anywhere else closes it.
let tipOwner = null;
document.addEventListener("click", event => {
  const tip = $("tip");
  if (tip.contains(event.target)) return;
  const button = event.target.closest("button.info");
  tipOwner = button === tipOwner ? null : button;
  tip.hidden = !tipOwner;
  if (!tipOwner) return;
  tip.textContent = button.dataset.tip;
  const box = button.getBoundingClientRect();
  const left = Math.min(box.left, document.documentElement.clientWidth - tip.offsetWidth - 8);
  tip.style.left = Math.max(8, left) + window.scrollX + "px";
  tip.style.top = box.bottom + window.scrollY + 6 + "px";
});
document.addEventListener("keydown", e => { if (e.key === "Escape") { $("tip").hidden = true; tipOwner = null; } });

// Disable buttons while working, so an action cannot be started twice.
async function busy(work, messageId = "msg") {
  const buttons = [...document.querySelectorAll("button:not(#cancel):not(.info)")];
  buttons.forEach(b => b.disabled = true);
  try { await work(); }
  catch (e) { $(messageId).textContent = e.message; }
  document.querySelectorAll("button").forEach(b => b.disabled = false);
}

// ---- settings ----------------------------------------------------------------

function showSettings(saved) {
  showAddress(saved.url);
  $("home").value = saved.home;
  $("key").value = "";
  $("key").placeholder = saved.has_key ? "Saved. Leave empty to keep using it" : "";
}

async function checkFolder() {
  let info = await api("/setup");
  if (info.missing.length && confirm("Create " + info.missing.join(" and ") + " in " + info.home + "?"))
    info = await api("/setup", { create: true });
  $("home").value = info.home;
  $("folderMsg").textContent = info.warning ||
    (info.missing.length ? "Missing: " + info.missing.join(", ") : "Folders are ready.");
}

$("check").onclick = () => busy(checkFolder, "folderMsg");
$("browse").onclick = () => busy(async () => {
  const chosen = (await api("/browse")).home;
  if (chosen) { $("home").value = chosen; await checkFolder(); }
}, "folderMsg");
$("forget").onclick = () => busy(async () => {
  showSettings(await api("/forget"));
  $("remember").checked = false;
  $("folderMsg").textContent = "Saved settings removed.";
}, "folderMsg");

// ---- search results ----------------------------------------------------------

const downloadable = row => row.tracks.some(t => t.file);
const approved = row => row.status === "found" || (row.status === "close" && row.ok && $("showClose").checked);

// The Download column: track chooser, confirmation and checkbox.
function choices(row, cell) {
  if (row.status === "none") return;
  const usable = row.tracks.map((t, i) => [t, i]).filter(([t]) => t.file);
  if (!usable.length) return el("small", "Use the app file link or HTFanControl", cell);
  if (row.track === undefined) row.track = usable[0][1];
  if (usable.length > 1) {
    const select = el("select", "", cell);
    for (const [t, i] of usable) el("option", t.label + " (" + t.source + ")", select).value = i;
    select.value = row.track;
    select.onchange = () => { row.track = +select.value; row.ok = row.sel = false; draw(); };
  }
  if (row.status === "close")
    tick("Confirm match", row.ok, cell, v => { row.ok = v; if (!v) row.sel = false; draw(); });
  const box = tick("Download", row.sel, cell, v => row.sel = v);
  box.disabled = row.status === "close" && !row.ok;
}

function drawRow(row, table) {
  const tr = el("tr", "", table);
  tr.className = row.status;
  link(row.title, row.link, el("td", "", tr));
  const cell = el("td", row.tracks.length ? "" : "-", tr);
  for (const t of row.tracks) {
    const line = el("div", "", cell);
    link(t.label, t.url, line);
    if (t.source) el("span", " (" + t.source + ") ", line);
    if (t.file) link("file", t.file, line);
    if (t.app_file) { line.append(" "); link("app file", t.app_file, line); }
    if (t.reason) el("small", t.reason, line);
  }
  choices(row, el("td", "", tr));
}

function draw() {
  $("out").textContent = "";
  $("actions").hidden = !data;
  if (!data) return;
  const table = el("table", "", $("out"));
  const head = el("tr", "", table);
  ["Movies", "Wind Tracks", "Download"].forEach(name => el("th", name, head));
  for (const [status, name] of GROUPS) {
    if (status === "close" && !$("showClose").checked) continue;
    const rows = data.rows.filter(r => r.status === status);
    const group = el("tr", "", table);
    group.className = "group";
    const title = el("th", "", group);
    title.colSpan = 3;
    const toggle = el("button", collapsed[status] ? "+" : "−", title);
    toggle.title = collapsed[status] ? "Expand" : "Collapse";
    toggle.setAttribute("aria-expanded", !collapsed[status]);
    toggle.onclick = () => { collapsed[status] = !collapsed[status]; draw(); };
    title.append(name + " (" + rows.length + ")");
    if (!collapsed[status]) rows.forEach(r => drawRow(r, table));
  }
}

$("go").onclick = () => busy(async () => {
  data = null; draw();
  $("all").checked = false;
  $("msg").textContent = "Searching...";
  data = await api("/search", {
    url: radarrUrl(), key: $("key").value,
    exclude: $("exclude").checked, remember: $("remember").checked,
  });
  if ($("remember").checked) showSettings(await api("/settings"));
  $("msg").textContent = data.total + " movies with files, " + data.excluded + " excluded as owned. " +
    data.tracks + " tracks from " + data.origin + ". " + data.warning;
  draw();
});
$("showClose").onchange = draw;
$("all").onchange = () => {
  data.rows.filter(r => r.status === "found").forEach(r => r.sel = $("all").checked && downloadable(r));
  draw();
};

// ---- downloads ---------------------------------------------------------------

function downloadRows(rows) {
  return busy(async () => {
    const wanted = rows.filter(r => downloadable(r) && approved(r));
    if (!wanted.length) return log("downloadLog", ["Nothing to download. Tick some rows (close matches need Confirm first)."]);
    if (!confirm("Download " + wanted.length + " wind track(s) into the Import folder?")) return;
    cancelled = false;
    $("cancel").hidden = false;
    const messages = [];
    try {
      for (const [n, row] of wanted.entries()) {
        if (cancelled) { messages.push("Cancelled."); break; }
        log("downloadLog", ["Downloading " + (n + 1) + " of " + wanted.length + "...", ...messages]);
        const reply = await api("/download", { id: row.id, track: row.track });
        messages.push(reply.message);
        if (reply.stop) { messages.push("Stopped: the remaining downloads were not attempted."); break; }
      }
    } finally {
      $("cancel").hidden = true;
    }
    log("downloadLog", messages);
    await showFiles();
  }, "downloadLog");
}

$("dlSel").onclick = () => downloadRows(data.rows.filter(r => r.sel));
$("dlAll").onclick = () => downloadRows(data.rows);
$("cancel").onclick = () => { cancelled = true; $("cancel").disabled = true; };

// ---- import ------------------------------------------------------------------

async function showFiles() {
  const info = await api("/pending");
  $("files").textContent = "";
  picks = [];
  if (!info.files.length) return el("p", "No .txt or .zip files in Import.", $("files"));
  const table = el("table", "", $("files"));
  for (const file of info.files) {
    const tr = el("tr", "", table);
    const pick = { name: file.name, on: true };
    tick(file.name, true, el("td", "", tr), v => pick.on = v);
    const cell = el("td", file.movie, tr);
    if (!file.movie) {
      const select = el("select", "", cell);
      el("option", info.movies.length ? "Choose movie..." : "Search first to choose a movie", select).value = "";
      for (const m of info.movies) el("option", m.title, select).value = m.id;
      select.value = pick.id = file.guess;
      select.onchange = () => pick.id = select.value;
      if (file.guess) el("small", "Guessed from the filename: please check", cell);
    }
    picks.push(pick);
  }
}

function runImport(rename) {
  return busy(async () => {
    const items = picks.filter(p => p.on);
    if (!items.length) return log("importLog", ["No files selected. Click Show files in Import."]);
    const reply = await api("/import", { items, rename, replace: $("replace").checked, lite: $("lite").checked });
    await showFiles();
    log("importLog", reply.messages);
  }, "importLog");
}

$("refresh").onclick = () => busy(async () => { log("importLog", []); await showFiles(); }, "importLog");
$("imp").onclick = () => runImport(false);
$("impRen").onclick = () => runImport(true);

// ---- upgraded files ----------------------------------------------------------

let upgraded = [];        // tracks to rename, each remembering its tick and checkbox

// Split two filenames into (same start, different middle, same end), cutting at word edges,
// so only the part that changed is highlighted.
function splitDiff(a, b) {
  const edge = c => " ._-()[]".includes(c);
  let p = 0;
  while (p < a.length && p < b.length && a[p] === b[p]) p++;
  while (p > 0 && !(edge(a[p - 1]) || ((p >= a.length || edge(a[p])) && (p >= b.length || edge(b[p]))))) p--;
  let q = 0;
  while (q < a.length - p && q < b.length - p && a[a.length - 1 - q] === b[b.length - 1 - q]) q++;
  while (q > 0 && !edge(a[a.length - q])) q--;
  const cut = text => [text.slice(0, p), text.slice(p, text.length - q), text.slice(text.length - q)];
  return [cut(a), cut(b)];
}

function nameCell(tr, tag, parts, mark) {
  const td = el("td", "", tr);
  td.className = "t " + (mark === "old" ? "old" : "new");
  el("span", tag, td).className = "tag";
  td.append(parts[0]);
  if (parts[1]) el("span", parts[1], td).className = "d";
  td.append(parts[2]);
  return td;
}

function updateUpgradeCount() {
  const usable = upgraded.filter(u => !u.clash);
  const chosen = usable.filter(u => u.on).length;
  $("upCount").textContent = chosen + " of " + usable.length + " selected";
  $("upAll").textContent = usable.length && chosen === usable.length ? "Select none" : "Select all";
}

async function checkUpgrades(messages = []) {
  log("upgradeLog", ["Checking..."]);
  const reply = await api("/upgrades", { url: radarrUrl(), key: $("key").value, remember: $("remember").checked });
  upgraded = reply.items.map(item => ({ ...item, on: !item.guess && !item.clash }));
  $("upgrades").textContent = "";
  $("upActions").hidden = $("upBar").hidden = !upgraded.length;
  const table = el("table", "", $("upgrades"));
  table.className = "renames";
  for (const item of upgraded) {
    const [oldParts, newParts] = splitDiff(item.file, item.new);
    const top = el("tr", "", table), bottom = el("tr", "", table);
    bottom.className = "end";
    const cell = el("td", "", top);
    cell.className = "c"; cell.rowSpan = 2;
    const box = el("input", "", cell);
    box.type = "checkbox"; box.checked = item.on; box.disabled = item.clash;
    box.setAttribute("aria-label", "Rename " + item.file);
    box.onchange = () => { item.on = box.checked; updateUpgradeCount(); };
    item.box = box;
    nameCell(top, "now", oldParts, "old");
    const target = nameCell(bottom, "to", newParts, "new");
    if (item.guess) el("small", "Matched by title and year only: check it is the same cut.", target);
    if (item.clash) el("small", "A track with the new name already exists, so it is left alone.", target);
  }
  updateUpgradeCount();
  const summary = upgraded.length
    ? upgraded.length + " track(s) no longer match their movie file."
    : "All " + reply.checked + " tracks match their movie files.";
  const parts = reply.parts.length
    ? ["", "Left alone: " + reply.parts.join("; "),
       "These are parts of a movie that was split in two. HTFanControl plays one track per movie file, so a part cannot be renamed to a single movie file."]
    : [];
  log("upgradeLog", [...messages, summary, ...(reply.warning ? [reply.warning] : []), ...parts]);
}

$("upAll").onclick = () => {
  const usable = upgraded.filter(u => !u.clash);
  const on = !usable.every(u => u.on);
  usable.forEach(u => { u.on = u.box.checked = on; });
  updateUpgradeCount();
};

$("upCheck").onclick = () => busy(() => checkUpgrades(), "upgradeLog");
$("upRename").onclick = () => busy(async () => {
  const ids = upgraded.filter(u => u.on && !u.clash).map(u => u.id);
  if (!ids.length) return log("upgradeLog", ["Nothing selected."]);
  const reply = await api("/rename", { ids });
  await checkUpgrades(reply.messages);
}, "upgradeLog");

// Fill in saved settings on load.
api("/settings", { home: "" }).then(showSettings).catch(e => $("msg").textContent = e.message);
