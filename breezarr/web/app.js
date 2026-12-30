// The page: collects your choices, asks the local server to act, shows the result.
"use strict";

const $ = id => document.getElementById(id);
const token = document.querySelector("meta[name=token]").content;
const GROUPS = [["found", "Found Matches"], ["close", "Close Matches"], ["none", "No Matches"]];

let data = null;          // last search result; each row also remembers your ticks
let picks = [];           // files listed under Import
let cancelled = false;
const collapsed = { none: true };   // which groups are folded away: No Matches starts folded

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
  // Breezarr may run on another device than your browser. If Radarr is "127.0.0.1" for Breezarr, that is
  // the device Breezarr runs on, so point your browser at the address it used to reach Breezarr.
  if (savedSettings.remote) url = url.replace(/^(https?:\/\/)(127\.0\.0\.1|localhost)(?=[:\/]|$)/i, "$1" + location.hostname);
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

// One request to the server. A refusal comes back as an Error carrying the server's own explanation.
async function send(path, options) {
  const response = await fetch(path, options);
  let json = {};
  try { json = await response.json(); } catch (e) { /* an empty or odd body: the status says enough */ }
  if (response.status === 401) {          // signed out (the session ended, or the password was changed)
    setTimeout(() => location.reload(), 2000);
    const ended = new Error("Your session has ended. Reloading so you can sign in again...");
    ended.signin = true;
    throw ended;
  }
  if (!response.ok) throw new Error(json.error || "The request failed (" + response.status + ").");
  return json;
}

async function api(path, body = {}, signal = undefined) {
  const all = { home: $("home").value, ...body };
  return send(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Token": token },
    body: JSON.stringify(all),
    signal,                      // lets Cancel stop waiting for the reply
  });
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
  const buttons = [...document.querySelectorAll("button:not(#cancel):not(#cancelTest):not(.info)")];
  buttons.forEach(b => b.disabled = true);
  try { await work(); }
  catch (e) { $(messageId).textContent = e.message; }
  document.querySelectorAll("button").forEach(b => b.disabled = false);
}

// ---- settings ----------------------------------------------------------------

let savedSettings = {};   // what the server knows (never includes a key)

const SOURCES = {
  radarr: { address: "Radarr address", placeholder: "127.0.0.1:7878", secret: "API key",
    addressTip: "Network address of your Radarr instance. Format: 127.0.0.1:7878",
    secretTip: "Your Radarr API key, used to read your movie library. Found in Radarr under Settings > General > Security. More info in the Readme." },
  kodi: { address: "Kodi address", placeholder: "127.0.0.1:8080", secret: "Password (if set)",
    addressTip: "Network address of Kodi's web server. Format: 127.0.0.1:8080. In Kodi, switch on Allow remote control via HTTP in the Services settings. This is the same setting HTFanControl uses. Kodi can run on another device.",
    secretTip: "The password of Kodi's web server, if you set one. It is sent to Kodi without encryption, so only use it on your home network." },
};

// What you typed for the source you are NOT looking at (address, SSL, user, key), so switching to the other
// source and back loses nothing. The one on screen is not kept here, it is in the fields.
const drafts = {};
let shownSource = "radarr";

// Show the labels and saved values that belong to the chosen library source.
function applySource() {
  const kodi = $("source").value === "kodi", text = SOURCES[$("source").value];
  shownSource = $("source").value;
  $("urlLabel").textContent = text.address;
  $("url").placeholder = text.placeholder;
  $("urlTip").dataset.tip = text.addressTip;
  $("keyLabel").textContent = text.secret;
  $("keyTip").dataset.tip = text.secretTip;
  $("userRow").hidden = !kodi;
  $("kodiTags").hidden = !kodi;
  showAddress((kodi ? savedSettings.kodi_url : savedSettings.url) || "");
  $("user").value = kodi ? savedSettings.kodi_user || "" : "";
  $("key").value = "";
  $("key").placeholder = (kodi ? savedSettings.kodi_has_key : savedSettings.has_key) ? "Saved. Leave empty to keep using it" : "";
  const draft = drafts[shownSource];
  if (draft) {
    $("url").value = draft.url;
    $("ssl").checked = draft.ssl;
    $("user").value = draft.user;
    $("key").value = draft.key;
    delete drafts[shownSource];     // now on screen, where it can be edited further. The other source keeps its own
  }
}
$("source").onchange = () => {
  drafts[shownSource] = { url: $("url").value, ssl: $("ssl").checked, user: $("user").value, key: $("key").value };
  applySource();
  $("connMsg").textContent = "";
};
$("url").addEventListener("input", () => { $("connMsg").textContent = ""; });

$("tagMovies").onclick = () => busy(async () => {
  $("tagMsg").textContent = "";
  const body = Object.assign(connection(), { tag: $("tagName").value });
  const plan = await api("/kodi_tags", body);
  if (!plan.add && !plan.remove) {
    $("tagMsg").textContent = "Already up to date: " + plan.unchanged + " movie" + (plan.unchanged === 1 ? "" : "s") + " tagged.";
    return;
  }
  const lines = ["Add the tag \"" + $("tagName").value.trim() + "\" to " + plan.add + " Kodi movie" + (plan.add === 1 ? "" : "s") +
    " and remove it from " + plan.remove + "?", "Your other tags are not touched. This changes your Kodi library."];
  if (plan.examples.length) lines.push("", "For example: " + plan.examples.join(", "));
  if (!confirm(lines.join("\n"))) return;
  const done = await api("/kodi_tags", Object.assign(body, { apply: true }));
  $("tagMsg").textContent = done.failed.length
    ? "Stopped: " + done.failed.join("; ")
    : done.remaining ? "Done, but Kodi did not keep " + done.remaining + " of the changes. Check the tag in Kodi."
    : "Done: tagged " + done.add + ", removed from " + done.remove + ".";
}, "tagMsg");

let testing = null;     // the connection test that is running, so Cancel can stop waiting for it

$("testConn").onclick = () => busy(async () => {
  const note = $("connMsg");
  note.className = "";
  note.textContent = "Testing...";
  testing = new AbortController();
  $("cancelTest").hidden = false;
  try {
    await api("/test", connection(), testing.signal);
    note.textContent = "Connection Successful \u2714";
    note.className = "good";
    // With Remember ticked the server has just saved these settings. Show them as saved (the key becomes a note).
    if ($("remember").checked) showSettings(await api("/settings"));
  } catch (e) {
    if (e.name === "AbortError") {
      note.textContent = "Test cancelled.";
    } else {
      note.textContent = e.signin ? e.message : "Connection Failed \u2718 Reason: " + e.message;
      note.className = "bad";
    }
  }
  $("cancelTest").hidden = true;
  testing = null;
}, "connMsg");
$("cancelTest").onclick = () => { if (testing) testing.abort(); };

function showSettings(saved) {
  savedSettings = saved;
  $("source").value = saved.source || "radarr";
  $("home").value = saved.home;
  $("home").placeholder = saved.sample_home || "";
  applySource();
  applyDevice();
}

$("signOut").onclick = async () => {
  try { await api("/logout"); } catch (e) { /* already signed out */ }
  location.reload();
};

// Buttons that open dialogs or folders on the computer Breezarr runs on only make sense when you sit at
// it. On a headless device (a Raspberry Pi) the browser does that work instead: files are added by upload.
function applyDevice() {
  const here = savedSettings.desktop !== false;
  for (const id of ["browse", "openImport", "openImportTip"]) $(id).hidden = !here;
  for (const id of ["addFiles", "addFilesTip"]) $(id).hidden = here;
  $("browse").textContent = "Locate " + (savedSettings.program || "HTFanControl.exe");
  $("collect").textContent = here ? "Collect manual downloads" : "Add downloaded files";
  $("collectTip").dataset.tip = here
    ? "Select manually downloaded files on your computer to move to Import folder for processing"
    : "Choose the wind tracks you downloaded by hand (from your Downloads folder, say). They are copied into the Import folder for processing. You can also drag files onto this page.";
  $("account").hidden = !savedSettings.user;      // only when a password is set
  $("accountName").textContent = savedSettings.user || "";
  const where = savedSettings.remote ? (savedSettings.device || "that device") : "this computer";
  $("rememberText").textContent = "Remember these settings on " + where;
  $("rememberTip").dataset.tip = "Saves your settings, including the API key, on " + where + ". Only use this if you trust it. See the Readme.";
  $("remoteNote").hidden = !savedSettings.remote;
  $("remoteNote").textContent = savedSettings.remote
    ? "Breezarr is running on " + (savedSettings.device || "another device") + ", not on the computer you are browsing from. "
      + "The addresses below (Radarr, Kodi) are as seen from there, so 127.0.0.1 means that device itself."
    : "";
}

// What the server needs to reach the library.
const connection = () => ({ source: $("source").value, url: radarrUrl(), user: $("user").value, key: $("key").value,
                            remember: $("remember").checked });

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

const MANUAL_TIP = "Additional Fingerprints files only needed when using Audio sync.";

// Which track, and which of its two files, an automatic download would use.
// A close match uses the track that was ticked, otherwise the first usable one. Parts of a
// split movie are never chosen for you, since HTFanControl cannot play them for one movie file.
function pickTrack(row) {
  const order = row.pick >= 0 ? [row.pick] : row.tracks.map((t, i) => i).filter(i => !row.tracks[i].split);
  if ($("preferFp").checked) {
    const i = order.find(n => row.tracks[n].app_file);
    if (i !== undefined) return { track: i, app: true };
  }
  const j = order.find(n => row.tracks[n].file);
  return j !== undefined ? { track: j, app: false } : null;
}
const downloadable = row => row.status !== "none" && !!pickTrack(row);
// Ticked rows count only while their group is on screen (hidden close matches are not downloaded).
// A found match is ticked as a movie; a close match by the one track ticked for it.
const chosen = row => row.status === "found" ? !!row.sel : row.status === "close" && $("showClose").checked && row.pick >= 0;

// A header cell with the "i" button that explains the manual download column.
function manualHeader(parent) {
  const th = el("th", "Manual Download ", parent);
  el("button", "i", th).className = "info";
  th.lastChild.dataset.tip = MANUAL_TIP;
}

// The two manual download buttons of one track. Grey when that file does not exist.
function manualButtons(track, parent) {
  for (const [text, url] of [["Wind Track only", track.file], ["Wind Track with Fingerprints", track.app_file]]) {
    if (/^https?:\/\//.test(url || "")) link(text, url, parent).className = "btn";
    else {
      const off = el("span", text, parent);
      off.className = "btn off";
      off.title = "Not available";
    }
  }
}

// Write a title, with the parts that differ from your movie in red.
function marked(text, ranges, parent) {
  let at = 0;
  for (const [from, to] of ranges || []) {
    parent.append(text.slice(at, from));
    el("span", text.slice(from, to), parent).className = "diff";
    at = to;
  }
  parent.append(text.slice(at));
}

function drawRow(row, table) {
  const count = Math.max(row.tracks.length, 1);
  const trs = Array.from({ length: count }, (_, i) => {
    const tr = el("tr", "", table);
    tr.className = row.status + (i < count - 1 ? " more" : "");
    return tr;
  });
  // Download column: one checkbox per movie
  const first = el("td", "", trs[0]);
  first.rowSpan = count;
  if (row.status !== "none") {
    const box = el("input", "", first);
    box.type = "checkbox";
    box.checked = !!row.sel;
    box.disabled = !downloadable(row);
    box.setAttribute("aria-label", "Download " + row.title);
    box.onchange = () => { row.sel = box.checked; };
  }
  const movie = el("td", "", trs[0]);
  movie.rowSpan = count;
  link(row.title, row.link, movie);
  if (row.file) { el("br", "", movie); el("small", row.file, movie); }   // one of several copies of this movie
  if (!row.tracks.length) {
    el("td", "-", trs[0]).colSpan = 3;
    return;
  }
  row.tracks.forEach((t, i) => {
    const cell = el("td", "", trs[i]);
    const title = /^https?:\/\//.test(t.url || "") ? Object.assign(el("a", "", cell), { href: t.url, target: "_blank", rel: "noreferrer" }) : el("span", "", cell);
    marked(t.label, t.marks, title);
    if (t.reason) el("small", t.reason, cell);
    el("td", t.source || "", trs[i]);
    manualButtons(t, el("td", "", trs[i]));
  });
}

// A close match: one row for the movie, then one row per candidate track, each with its own tickbox.
// Only one track can be ticked per movie. Titles start in the same place so differences stand out.
function drawCloseRow(row, table) {
  const top = el("tr", "", table);
  top.className = "movie";
  const spacer = el("input", "", el("td", "", top));
  spacer.type = "checkbox"; spacer.disabled = true;
  spacer.setAttribute("aria-hidden", "true");
  const movie = el("td", "", top);
  movie.colSpan = 4;
  link(row.title, row.link, movie);
  if (row.file) { el("br", "", movie); el("small", row.file, movie); }
  const boxes = [];
  row.tracks.forEach((t, i) => {
    const tr = el("tr", "", table);
    tr.className = "close";
    const box = el("input", "", el("td", "", tr));
    box.type = "checkbox";
    box.checked = row.pick === i;
    box.disabled = !(t.file || (t.app_file && $("preferFp").checked));
    box.setAttribute("aria-label", "Download " + t.label + " for " + row.title);
    box.onchange = () => {
      row.pick = box.checked ? i : -1;
      boxes.forEach((other, j) => { if (j !== i) other.checked = false; });
    };
    boxes.push(box);
    const cell = el("td", "", tr);
    cell.className = "title";
    const title = /^https?:\/\//.test(t.url || "") ? Object.assign(el("a", "", cell), { href: t.url, target: "_blank", rel: "noreferrer" }) : el("span", "", cell);
    marked(t.label, t.marks, title);
    el("td", t.source || "", tr);
    el("td", t.reason || "", tr).className = "note";
    manualButtons(t, el("td", "", tr));
  });
}

function groupButtons(rows, table) {
  const tr = el("tr", "", table);
  tr.className = "groupend";
  const cell = el("td", "", tr);
  cell.colSpan = 5;
  el("button", "Download Selected", cell).onclick = () => startDownloads(rows.filter(chosen));
  cell.append(" ");
  el("button", "Download All", cell).onclick = () => startDownloads(rows);
}

function draw() {
  $("out").textContent = "";
  $("actions").hidden = !data;
  if (!data) return;
  data.rows.forEach(r => {
    if (!downloadable(r)) r.sel = false;
    if (r.status === "close" && r.pick >= 0 && !downloadable(r)) r.pick = -1;
  });
  // Found and No Matches share the layout of one movie per row; Close Matches has its own table.
  for (const [status, name] of GROUPS) {
    if (status === "close" && !$("showClose").checked) continue;
    const rows = data.rows.filter(r => r.status === status);
    const table = el("table", "", $("out"));
    table.className = "results " + status;
    const heading = status === "close" ? ["Download", "Movie / Wind Track", "Author", "Note"] : ["Download", "Movies", "Wind Track", "Author"];
    const columns = () => {
      const head = el("tr", "", table);
      heading.forEach(text => el("th", text, head));
      manualHeader(head);
    };
    if (status === "found") columns();
    const group = el("tr", "", table);
    group.className = "group";
    const title = el("th", "", group);
    title.colSpan = 5;
    const toggle = el("button", collapsed[status] ? "+" : "−", title);
    toggle.title = collapsed[status] ? "Expand" : "Collapse";
    toggle.setAttribute("aria-expanded", !collapsed[status]);
    toggle.onclick = () => { collapsed[status] = !collapsed[status]; draw(); };
    title.append(name + " (" + rows.length + ")");
    if (collapsed[status]) continue;
    if (status === "close" && rows.length) columns();
    rows.forEach(r => status === "close" ? drawCloseRow(r, table) : drawRow(r, table));
    if (status !== "none" && rows.length) groupButtons(rows, table);
  }
}

$("go").onclick = () => busy(async () => {
  data = null; draw();
  $("all").checked = false;
  $("msg").textContent = "Searching...";
  data = await api("/search", Object.assign(connection(), { exclude: $("exclude").checked }));
  if ($("remember").checked) showSettings(await api("/settings"));
  $("msg").textContent = data.total + " movies with files, " + data.excluded + " excluded as owned. " +
    data.tracks + " tracks from " + data.origin + ". " + data.warning + " " + data.notice;
  draw();
});
$("showClose").onchange = draw;
$("preferFp").onchange = draw;
$("all").onchange = () => {
  data.rows.filter(r => r.status === "found").forEach(r => r.sel = $("all").checked && downloadable(r));
  draw();
};

// ---- downloads ---------------------------------------------------------------

let queue = [];           // one entry per movie being downloaded: { row, track, app, state, note }
const STATES = { wait: "Waiting", run: "Downloading", ok: "Completed", fail: "Failed", cancel: "Cancelled" };

function drawQueue() {
  const list = $("dlList");
  list.textContent = "";
  const table = el("table", "", list);
  table.className = "queue";
  const head = el("tr", "", table);
  ["Movie", "Download Status"].forEach(name => el("th", name, head));
  manualHeader(head);
  for (const item of queue) {
    const tr = el("tr", "", table);
    tr.className = "dl-" + item.state;
    el("td", item.row.title, tr);
    const status = el("td", "", tr);
    if (item.state === "run") {
      const bar = el("div", "", status);   // fills over the time the download may take before giving up
      bar.className = "bar";
      const fill = el("div", "", bar);
      fill.style.animationDuration = data.timeouts[item.app ? "app" : "file"] + "s, 1.2s";
      const wind = el("img", "", fill);   // the thumb rides on the leading edge of the fill
      wind.src = "/wind.png";
      wind.alt = "";
      el("small", "Downloading", status);
    } else {
      status.textContent = STATES[item.state];
      if (item.note) el("small", item.note, status);
    }
    manualButtons(item.row.tracks[item.track], el("td", "", tr));
  }
  const done = state => queue.filter(q => q.state === state).length;
  $("dlSummary").textContent = done("ok") + " of " + queue.length + " downloaded" +
    (done("fail") ? ", " + done("fail") + " failed: use the manual download buttons, then Collect manual downloads" : "") +
    (done("cancel") ? ", " + done("cancel") + " cancelled" : "") + ".";
}

function startDownloads(rows) {
  return busy(async () => {
    const wanted = rows.filter(downloadable);
    if (!wanted.length) return ($("msg").textContent = "Nothing to download. Tick some rows first.");
    if (!confirm("Download " + wanted.length + " wind track(s) into the Import folder?")) return;
    queue = wanted.map(row => ({ row, ...pickTrack(row), state: "wait", note: "" }));
    $("dlSection").hidden = false;
    $("downloadLog").textContent = "";
    drawQueue();
    $("dlSection").scrollIntoView({ behavior: "smooth", block: "start" });
    cancelled = false;
    $("cancel").hidden = false;
    const refused = new Set();   // a site that said no once is not asked again
    try {
      for (const item of queue) {
        const kind = item.app ? "app" : "file";
        if (cancelled) item.state = "cancel";
        else if (refused.has(kind)) {
          item.state = "fail";
          item.note = "Not attempted: " + (item.app ? "Google Drive" : "AVS") + " refused the earlier download.";
        } else {
          item.state = "run";
          drawQueue();
          try {
            const reply = await api("/download", { id: item.row.id, track: item.track, app: item.app });
            item.state = reply.ok ? "ok" : "fail";
            item.note = reply.ok ? "" : reply.reason;
            if (reply.stop) refused.add(kind);
          } catch (e) {
            item.state = "fail";
            item.note = e.message;
          }
        }
        drawQueue();
      }
    } finally {
      $("cancel").hidden = true;
    }
    await showFiles();
  }, "downloadLog");
}

$("dlSel").onclick = () => startDownloads(data.rows.filter(chosen));
$("dlAll").onclick = () => startDownloads(data.rows.filter(r => r.status === "found" || chosen(r)));
$("cancel").onclick = () => { cancelled = true; $("cancel").disabled = true; };

$("collect").onclick = () => {
  if (savedSettings.desktop === false) return $("picker").click();   // no screen here: the browser picks the files
  busy(async () => {
    const reply = await api("/collect");
    log("downloadLog", reply.messages);
    await showFiles();
  }, "downloadLog");
};

// ---- import ------------------------------------------------------------------

async function showFiles() {
  const info = await api("/pending");
  $("files").textContent = "";
  picks = [];
  $("selBar").hidden = !info.files.length;
  $("selAll").checked = true;
  if (!info.files.length) return el("p", "No .txt or .zip files in Import.", $("files"));
  const table = el("table", "", $("files"));
  for (const file of info.files) {
    const tr = el("tr", "", table);
    const pick = { name: file.name, on: true };
    pick.box = tick(file.name, true, el("td", "", tr), v => { pick.on = v; $("selAll").checked = picks.every(p => p.on); });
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

// What the last import did, shown briefly: the files that went in, and those left behind with the reason.
function showImportResult(reply) {
  const box = $("importResult");
  box.textContent = "";
  if (reply.imported.length) {
    el("h3", "Imported", box);
    const list = el("ul", "", box);
    for (const item of reply.imported) el("li", item.saved + (item.note ? " (" + item.note + ")" : ""), list);
  }
  if (reply.skipped.length) {
    el("h3", "Skipped", box);
    const table = el("table", "", box);
    table.className = "skipped";
    for (const item of reply.skipped) {
      const tr = el("tr", "", table);
      el("td", item.name, tr);
      el("td", item.reason, tr);
    }
  }
  log("importLog", reply.messages);
  $("logBar").hidden = !reply.messages.length;
}

function selectedFiles() { return picks.filter(p => p.on); }

$("selAll").onchange = () => {
  picks.forEach(p => { p.on = p.box.checked = $("selAll").checked; });
};

$("process").onclick = () => busy(async () => {
  const items = selectedFiles();
  if (!items.length) { $("importMsg").textContent = "No files selected. Click Refresh to list the files in Import."; return; }
  const rename = $("rename").checked, replace = $("replace").checked, lite = $("lite").checked;
  const anyZip = items.some(p => /\.zip$/i.test(p.name));   // Lite only changes zip files
  const question = "This will " + (rename ? "rename and " : "") + "import " + items.length + " windtrack" +
    (items.length === 1 ? "" : "s") + " to your windtracks folder" +
    (replace ? ", overwriting existing tracks" : "") + (lite && anyZip ? ", dropping audio fingerprints" : "") + ".";
  if (!confirm(question + "\n\nContinue?")) return;
  $("importMsg").textContent = "";
  const reply = await api("/import", { items, rename, replace, lite });
  await showFiles();
  showImportResult(reply);
}, "importMsg");

$("refresh").onclick = () => busy(async () => {
  $("importMsg").textContent = "";
  await showFiles();
}, "importMsg");

$("openImport").onclick = () => busy(() => api("/openimport"), "importMsg");

// ---- adding files from the browser ----------------------------------------------------

const MAX_UPLOAD = 20 * 1024 * 1024;   // the same limit the server applies

// Send files to the Import folder one at a time, so one bad file does not stop the others and the
// progress is visible. Files are checked here first only to save the trip; the server checks again.
async function uploadFiles(files) {
  const list = [...files], notes = [];
  let added = 0;
  for (const [number, file] of list.entries()) {
    $("importMsg").textContent = "Adding " + (number + 1) + " of " + list.length + ": " + file.name;
    if (!/\.(txt|zip)$/i.test(file.name)) { notes.push(file.name + ": not a .txt or .zip file"); continue; }
    if (file.size > MAX_UPLOAD) { notes.push(file.name + ": file is too large"); continue; }
    try {
      await send("/upload", {
        method: "POST",
        headers: { "X-Token": token, "X-Filename": encodeURIComponent(file.name), "X-Home": encodeURIComponent($("home").value) },
        body: file,
      });
      added++;
    } catch (e) {
      notes.push(file.name + ": " + e.message);
    }
  }
  $("importMsg").textContent = [added ? "Added " + added + " file" + (added === 1 ? "" : "s") + " to Import." : "Nothing was added.",
                                ...notes.map(n => "Skipped " + n)].join("\n");
  if (added) await showFiles();
}

$("addFiles").onclick = () => $("picker").click();
$("picker").onchange = () => {
  const files = [...$("picker").files];
  $("picker").value = "";            // so choosing the same file again still counts
  if (files.length) busy(() => uploadFiles(files), "importMsg");
};

// Dropping files anywhere on the page adds them. Without this, the browser would leave the page and open the file.
let dragging = 0;
const hasFiles = e => e.dataTransfer && [...e.dataTransfer.types].includes("Files");
window.addEventListener("dragenter", e => { if (hasFiles(e)) { dragging++; $("dropHint").hidden = false; } });
window.addEventListener("dragleave", e => { if (hasFiles(e) && --dragging <= 0) { dragging = 0; $("dropHint").hidden = true; } });
window.addEventListener("dragover", e => { if (hasFiles(e)) e.preventDefault(); });
window.addEventListener("drop", e => {
  if (!hasFiles(e)) return;
  e.preventDefault();
  dragging = 0;
  $("dropHint").hidden = true;
  $("importMsg").scrollIntoView({ block: "center" });
  busy(() => uploadFiles(e.dataTransfer.files), "importMsg");
});

$("emptyImport").onclick = () => busy(async () => {
  const info = await api("/pending");
  if (!info.files.length) { $("importMsg").textContent = "The Import folder has no wind track files."; return; }
  if (!confirm("Delete " + info.files.length + " file" + (info.files.length === 1 ? "" : "s") +
               " from the Import folder? This cannot be undone.")) return;
  const reply = await api("/emptyimport");
  $("importMsg").textContent = "Deleted " + reply.removed + " file" + (reply.removed === 1 ? "" : "s") + ".";
  await showFiles();
}, "importMsg");

$("showLog").onclick = () => { $("importLog").hidden = !$("importLog").hidden; };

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
  const leftovers = upgraded.filter(u => u.clash && u.on).length;
  $("upCount").textContent = chosen + " of " + usable.length + " selected" +
    (upgraded.some(u => u.clash) ? ", " + leftovers + " leftover to remove" : "");
  $("upAll").textContent = usable.length && chosen === usable.length ? "Select none" : "Select all";
}

async function checkUpgrades(messages = []) {
  log("upgradeLog", ["Checking..."]);
  const reply = await api("/upgrades", connection());
  upgraded = reply.items.map(item => ({ ...item, on: !item.guess && !item.clash }));
  $("upgrades").textContent = "";
  $("upActions").hidden = $("upBar").hidden = !upgraded.length;
  $("upRemove").hidden = $("upRemoveTip").hidden = !upgraded.some(u => u.clash);
  const table = el("table", "", $("upgrades"));
  table.className = "renames";
  for (const item of upgraded) {
    const [oldParts, newParts] = splitDiff(item.file, item.new);
    const top = el("tr", "", table), bottom = el("tr", "", table);
    bottom.className = "end";
    const cell = el("td", "", top);
    cell.className = "c"; cell.rowSpan = 2;
    const box = el("input", "", cell);
    box.type = "checkbox"; box.checked = item.on;
    box.setAttribute("aria-label", (item.clash ? "Remove " : "Rename ") + item.file);
    box.onchange = () => { item.on = box.checked; updateUpgradeCount(); };
    item.box = box;
    nameCell(top, "now", oldParts, "old");
    const target = nameCell(bottom, "to", newParts, "new");
    if (item.guess) el("small", "Matched by title and year only: check it is the same cut.", target);
    if (item.clash) el("small", "A track with the new name already exists, so this one is left over. Tick it to remove it with Remove selected.", target);
  }
  updateUpgradeCount();
  const summary = upgraded.length
    ? upgraded.length + " track(s) no longer match their movie file."
    : reply.orphans.length || reply.parts.length
      ? (reply.checked - reply.orphans.length - reply.parts.length) + " of " + reply.checked + " tracks match their movie files."
      : "All " + reply.checked + " tracks match their movie files.";
  const parts = reply.parts.length
    ? ["", "Left alone: " + reply.parts.join("; "),
       "These are parts of a movie that was split in two. HTFanControl plays one track per movie file, so a part cannot be renamed to a single movie file."]
    : [];
  log("upgradeLog", [...messages, summary, ...(reply.warning ? [reply.warning] : []), ...parts]);
  drawOrphans(reply.orphans);
}

// Tracks in windtracks that belong to no movie in the library: listed one per row, ticked by default.
let orphaned = [];

function drawOrphans(list) {
  const box = $("orphans");
  box.textContent = "";
  orphaned = list.map(o => ({ ...o, on: true }));
  box.hidden = !orphaned.length;
  if (!orphaned.length) return;
  const n = orphaned.length;
  el("p", n + (n === 1 ? " track has" : " tracks have") + " no movie in your library, or " + (n === 1 ? "its" : "their") + " location can't be reached.", box);
  el("h3", "Orphaned files", box);
  const everything = tick("Select all", true, el("p", "", box), v => { orphaned.forEach(o => { o.on = o.box.checked = v; }); });
  const table = el("table", "", box);
  table.className = "orphans";
  for (const o of orphaned) {
    const tr = el("tr", "", table);
    o.box = tick(o.name, true, el("td", "", tr), v => {
      o.on = v;
      everything.checked = orphaned.every(x => x.on);
    });
  }
  const remove = el("button", "Delete Selected", el("p", "", box));
  remove.onclick = () => busy(async () => {
    const chosen = orphaned.filter(o => o.on);
    if (!chosen.length) return log("upgradeLog", ["Nothing selected."]);
    if (!confirm("Delete " + chosen.length + " orphaned track" + (chosen.length === 1 ? "" : "s") +
                 " from your windtracks folder? This cannot be undone.")) return;
    const reply = await api("/removeorphans", { ids: chosen.map(o => o.id) });
    await checkUpgrades(reply.messages);
  }, "upgradeLog");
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

$("upRemove").onclick = () => busy(async () => {
  const chosen = upgraded.filter(u => u.on && u.clash);
  if (!chosen.length) return log("upgradeLog", ["Nothing selected. Tick the leftover tracks first."]);
  if (!confirm("Delete " + chosen.length + " leftover track" + (chosen.length === 1 ? "" : "s") +
               " from your windtracks folder? A track with the new name already exists for each. This cannot be undone.")) return;
  const reply = await api("/remove", { ids: chosen.map(u => u.id) });
  await checkUpgrades(reply.messages);
}, "upgradeLog");

// Fill in saved settings on load.
api("/settings", { home: "" }).then(saved => {
  showSettings(saved);
  // Behind a login, on a device you reach from elsewhere, remembering the settings saves typing them on every
  // visit from every browser. Start with it ticked until something has been saved (you can untick it).
  if (saved.remote && saved.user && !saved.has_key && !saved.kodi_has_key) $("remember").checked = true;
}).catch(e => $("msg").textContent = e.message);
