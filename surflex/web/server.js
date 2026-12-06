// Server management for admins: health and stats, libraries, the processing queue, people and
// invites, the activity log, and uploads.
import { api } from "./api.js";
import { $, $$, ago, bytes, confirmDlg, copy, date, dialog, esc, icon, toast } from "./ui.js";
import { countUp, scramble } from "./fx.js";
import { state, route } from "./app.js";

const TABS = [["overview", "server", "Overview"], ["libraries", "film", "Libraries"], ["processing", "refresh", "Processing"],
  ["people", "user", "People"], ["activity", "list", "Activity"], ["upload", "upload", "Upload"]];
let timer = null;
addEventListener("hashchange", () => { clearTimeout(timer); timer = null; });

export async function serverView(main, tab) {
  main.innerHTML = `<div class="page"><div class="page-head"><h1 id="pt">Server</h1><span class="spacer"></span>
    <button class="btn ghost sm" id="scan">${icon("refresh")} Scan all libraries</button></div>
    <nav class="tabs">${TABS.map(([k, i, l]) => `<a href="#/server/${k}" class="${k === tab ? "on" : ""}">${icon(i)} ${l}</a>`).join("")}</nav>
    <div id="body"></div></div>`;
  scramble($("#pt", main), "Server");
  $("#scan", main).onclick = async () => { await api("/admin/scan", { method: "POST" }); toast("Scanning. New files will appear in Processing."); };
  const body = $("#body", main);
  ({ overview, libraries, processing, people, activity, upload }[tab] || overview)(body);
}

const live = (fn, ms) => { clearTimeout(timer); timer = setTimeout(() => { if (route().parts[0] === "server") fn(); }, ms); };

// ---------------------------------------------------------------------- overview

async function overview(body) {
  const o = await api("/admin/overview");
  const diskUsed = o.disk.total - o.disk.free;
  const mem = o.memory?.total ? 1 - o.memory.available / o.memory.total : null;
  const first = !body.querySelector(".stats");
  const mlRow = (ok, label, detail) => `<tr><td>${ok ? '<span class="chip surf">On</span>' : '<span class="chip">Off</span>'}</td><td><b>${label}</b></td><td class="muted">${detail}</td></tr>`;
  body.innerHTML = `
    <div class="stats">
      <div class="stat" style="--c:var(--surf)"><b data-n="${o.counts.movies}">${o.counts.movies}</b><small>movies${o.counts.movie_files > o.counts.movies ? ` (${o.counts.movie_files} files)` : ""}</small></div>
      <div class="stat" style="--c:var(--violet)"><b data-n="${o.counts.videos}">${o.counts.videos}</b><small>home videos</small></div>
      <div class="stat" style="--c:var(--coral)"><b data-n="${o.counts.photos}">${o.counts.photos}</b><small>photos</small></div>
      <div class="stat" style="--c:var(--gold)"><b data-n="${o.hours}" data-f="1">${o.hours}</b><small>hours to watch</small></div>
      <div class="stat"><b data-n="${o.users}">${o.users}</b><small>people · ${o.sessions} active today</small></div>
    </div>
    ${o.watching.length ? `<div class="panel"><h3><span class="dot-live"></span> Watching now</h3><div class="wrap-t"><table class="t"><tbody>
      ${o.watching.map((w) => `<tr><td><b>${esc(w.name || w.email)}</b></td><td><a href="#/title/${esc(w.item_id)}">${esc(w.title)}</a></td><td class="muted">${Math.round((w.position / (w.duration || 1)) * 100)}%</td></tr>`).join("")}
      </tbody></table></div></div>` : ""}
    <div class="two">
      <div class="panel"><h3>Storage</h3><p>Your media stays where it is. Surflex keeps streams, stills and subtitles in its cache.</p>
        <div style="display:grid;gap:14px">
          <div><div style="display:flex;justify-content:space-between"><span>Disk</span><span class="muted">${bytes(diskUsed)} of ${bytes(o.disk.total)} · ${bytes(o.disk.free)} free</span></div><div class="meter"><i style="width:${(diskUsed / o.disk.total * 100).toFixed(1)}%"></i></div></div>
          <div style="display:flex;justify-content:space-between"><span>Media in libraries</span><span class="muted">${bytes(o.media_bytes)}</span></div>
          <div style="display:flex;justify-content:space-between"><span>Surflex cache</span><span class="muted">${bytes(o.cache_bytes)}</span></div>
          ${o.missing ? `<div style="display:flex;justify-content:space-between;align-items:center"><span>${o.missing} files have gone from disk</span><button class="btn sm ghost" id="clean">Forget them</button></div>` : ""}
        </div></div>
      <div class="panel"><h3>Machine</h3><p>Load and memory of the computer running Surflex.</p>
        <div style="display:grid;gap:14px">
          <div><div style="display:flex;justify-content:space-between"><span>CPU load</span><span class="muted">${o.load[0]} on ${o.cpus} threads</span></div><div class="meter"><i style="width:${Math.min(100, o.load[0] / o.cpus * 100).toFixed(1)}%"></i></div></div>
          ${mem != null ? `<div><div style="display:flex;justify-content:space-between"><span>Memory</span><span class="muted">${bytes(o.memory.total - o.memory.available)} of ${bytes(o.memory.total)}</span></div><div class="meter"><i style="width:${(mem * 100).toFixed(1)}%"></i></div></div>` : ""}
          ${o.gpu ? `<div><div style="display:flex;justify-content:space-between"><span>${esc(o.gpu.name)}</span><span class="muted">${o.gpu.util}% · ${o.gpu.used_mb} / ${o.gpu.total_mb} MB</span></div><div class="meter"><i style="width:${(o.gpu.used_mb / o.gpu.total_mb * 100).toFixed(1)}%"></i></div></div>` : `<div class="muted" style="font-size:13.5px">No GPU visible to Surflex, so the models run on the CPU.</div>`}
        </div></div>
    </div>
    <div class="panel"><h3>What Surflex understands</h3><p>The models that read your files. Everything runs on this server.</p>
      <div class="wrap-t"><table class="t"><tbody>
        ${mlRow(o.ml.clip, "Pictures (CLIP)", o.ml.clip ? `Scene tags, visual search, best stills and recommendations${o.ml.clip_device ? ` · on ${o.ml.clip_device.toUpperCase()}` : ""}` : "Not installed or SURFLEX_ML is off")}
        ${mlRow(o.ml.whisper, "Speech (Whisper)", o.ml.whisper ? "Subtitles for files without them, and dialogue search" : "Not installed or SURFLEX_ML is off")}
        ${mlRow(o.ml.llm_ok, "Writing (local LLM)", o.ml.llm ? (o.ml.llm_ok ? `Synopses, genres and keywords with ${esc(o.ml.llm)} on Ollama` : `${esc(o.ml.llm)} isn't available on Ollama right now`) : "SURFLEX_LLM isn't set")}
        ${mlRow(o.ml.tmdb, "Movie database (TMDB)", o.ml.tmdb ? "Posters, plots and cast for movies" : "Optional: set SURFLEX_TMDB_KEY for official posters and plots")}
      </tbody></table></div></div>
    <div class="panel"><h3>Processing</h3><p>${o.jobs.running} running · ${o.jobs.queued} waiting · ${o.jobs.failed} failed${o.issues ? ` · ${o.issues} files couldn't be prepared` : ""}</p><a class="btn ghost sm" href="#/server/processing">Open the queue</a></div>
    <p class="muted" style="font-size:13px">Surflex ${esc(o.version)}</p>`;
  if (first) $$("[data-n]", body).forEach((n) => countUp(n, +n.dataset.n, n.dataset.f ? (v) => v.toFixed(1) : undefined));
  $("#clean", body)?.addEventListener("click", async () => {
    if (!await confirmDlg("Forget missing files?", "Their watch history and cached streams are removed. The files themselves are already gone.", "Forget")) return;
    const r = await api("/admin/cleanup", { method: "POST" }); toast(`${r.forgotten} forgotten`); overview(body);
  });
  live(() => overview(body), 10000);
}

// ---------------------------------------------------------------------- libraries

async function libraries(body) {
  const [libs, users] = await Promise.all([api("/admin/libraries"), api("/admin/users")]);
  const who = (a) => a === "everyone" ? "Everyone" : a === "admins" ? "Admins only" : `${a.length} ${a.length === 1 ? "person" : "people"}`;
  const kinds = { auto: "Movies and videos (auto)", movies: "Movies", videos: "Home videos", photos: "Photos" };
  body.innerHTML = `<div class="panel"><h3>Libraries</h3><p>Folders Surflex watches. It never changes or deletes your files; it reads them and keeps what it learns in its own database.</p>
    <div class="wrap-t"><table class="t"><thead><tr><th>Name</th><th>Folder</th><th>Kind</th><th>Who can see it</th><th>Items</th><th>Last scan</th><th></th></tr></thead><tbody>
    ${libs.map((l) => `<tr><td><b>${esc(l.name)}</b></td><td class="muted" style="word-break:break-all">${esc(l.path)}</td><td>${esc(kinds[l.kind] || l.kind)}</td><td>${esc(who(l.access))}</td>
      <td>${l.items}<br><small class="muted">${bytes(l.bytes || 0)}</small></td><td class="muted">${l.scanning ? "Scanning…" : esc(ago(l.last_scan))}<br><small>${esc(l.scan_note || "")}</small></td>
      <td class="acts"><button class="btn sm ghost" data-scan="${esc(l.id)}">Scan</button><button class="btn sm ghost" data-edit="${esc(l.id)}">Edit</button>${l.uploads ? "" : `<button class="btn sm danger" data-del="${esc(l.id)}">Remove</button>`}</td></tr>`).join("")}
    </tbody></table></div><button class="btn surf" id="add" style="margin-top:16px">${icon("plus")} Add a library</button></div>`;
  body.onclick = async (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.scan) { await api(`/admin/libraries/${b.dataset.scan}/scan`, { method: "POST" }); toast("Scanning"); setTimeout(() => libraries(body), 1500); }
    if (b.dataset.del) {
      const l = libs.find((x) => x.id === b.dataset.del);
      if (!await confirmDlg(`Remove “${l.name}”?`, "Its items, watch history and cached streams leave Surflex. The files on disk aren't touched.", "Remove", true)) return;
      await api(`/admin/libraries/${l.id}`, { method: "DELETE" }); toast("Removed"); libraries(body);
    }
    if (b.dataset.edit) editLibrary(libs.find((x) => x.id === b.dataset.edit), users.users, () => libraries(body));
    if (b.id === "add") addLibrary(users.users, () => libraries(body));
  };
  if (libs.some((l) => l.scanning)) live(() => libraries(body), 3000);
}

function accessPicker(current, users) {
  const list = Array.isArray(current) ? current : [];
  const mode = Array.isArray(current) ? "some" : current || "everyone";
  return `<label class="field"><span>Who can see it</span><select id="acc"><option value="everyone" ${mode === "everyone" ? "selected" : ""}>Everyone</option>
    <option value="admins" ${mode === "admins" ? "selected" : ""}>Admins only</option><option value="some" ${mode === "some" ? "selected" : ""}>Only these people…</option></select></label>
    <div id="acc-people" class="${mode === "some" ? "" : "hidden"}" style="display:grid;gap:6px;margin:-4px 0 14px">${users.filter((u) => !u.admin).map((u) =>
      `<label style="display:flex;gap:8px;align-items:center"><input type="checkbox" value="${esc(u.id)}" ${list.includes(u.id) ? "checked" : ""} style="accent-color:var(--surf)"> ${esc(u.name)} <span class="muted">${esc(u.email)}</span></label>`).join("") || '<span class="muted">No members yet. Admins see every library.</span>'}</div>`;
}
const readAccess = (box) => { const v = $("#acc", box).value; return v === "some" ? $$("#acc-people input:checked", box).map((i) => i.value) : v; };
const wireAccess = (box) => { $("#acc", box).onchange = (e) => $("#acc-people", box).classList.toggle("hidden", e.target.value !== "some"); };

async function addLibrary(users, then) {
  let cur = "";
  const draw = async (box) => {
    const f = await api(`/admin/folders?path=${encodeURIComponent(cur)}`);
    $("#path", box).value = f.abs;
    $("#crumbs", box).textContent = f.abs;
    $(".folder-list", box).innerHTML = (cur ? `<button data-up>${icon("back")} Up</button>` : "") +
      (f.dirs.map((d) => `<button data-dir="${esc(d.path)}">${icon("film")} ${esc(d.name)}</button>`).join("") || `<p class="muted" style="padding:10px 12px;margin:0">No folders inside.</p>`);
    if (!$("#nm", box).dataset.touched) $("#nm", box).value = f.abs.split("/").filter(Boolean).pop() || "";
  };
  const v = await dialog({
    title: "Add a library", wide: true,
    body: `<p>Pick a folder the server can see. Folders on your PC are mounted under the server's media folder (see the README to add more).</p>
      <div class="codebox"><span id="crumbs"></span></div><div class="folder-list"></div><input type="hidden" id="path">
      <div class="two"><label class="field"><span>Name</span><input type="text" id="nm"></label>
      <label class="field"><span>What's in it</span><select id="kind"><option value="auto">Movies and videos (Surflex decides)</option><option value="movies">Movies</option><option value="videos">Home videos</option><option value="photos">Photos</option></select></label></div>
      ${accessPicker("everyone", users)}`,
    onOpen: (box) => {
      draw(box);
      wireAccess(box);
      $("#nm", box).addEventListener("input", (e) => { e.target.dataset.touched = "1"; });
      $(".folder-list", box).addEventListener("click", (e) => {
        const d = e.target.closest("[data-dir]"), up = e.target.closest("[data-up]");
        if (d) { cur = d.dataset.dir; draw(box); }
        if (up) { cur = cur.split("/").slice(0, -1).join("/"); draw(box); }
      });
    },
    actions: [{ label: "Cancel", result: null }, { label: "Add and scan", value: (box) => ({ name: $("#nm", box).value, path: $("#path", box).value, kind: $("#kind", box).value, access: readAccess(box) }) }],
  });
  if (!v) return;
  try { await api("/admin/libraries", { method: "POST", body: v }); toast("Added. Scanning now."); then(); }
  catch (x) { toast(x.message, "bad"); }
}

async function editLibrary(l, users, then) {
  const v = await dialog({
    title: `Edit “${l.name}”`,
    body: `<label class="field"><span>Name</span><input type="text" id="nm" value="${esc(l.name)}"></label>
      <label class="field"><span>What's in it</span><select id="kind">${[["auto", "Movies and videos (Surflex decides)"], ["movies", "Movies"], ["videos", "Home videos"], ["photos", "Photos"]].map(([k, t]) => `<option value="${k}" ${k === l.kind ? "selected" : ""}>${t}</option>`).join("")}</select></label>
      ${accessPicker(l.access, users)}<small class="muted">Changing the kind applies to files found from now on.</small>`,
    onOpen: wireAccess,
    actions: [{ label: "Cancel", result: null }, { label: "Save", value: (box) => ({ name: $("#nm", box).value, kind: $("#kind", box).value, access: readAccess(box) }) }],
  });
  if (!v) return;
  await api(`/admin/libraries/${l.id}`, { method: "PATCH", body: v });
  toast("Saved");
  then();
}

// ---------------------------------------------------------------------- processing

async function processing(body) {
  const r = await api("/admin/jobs");
  const c = r.counts;
  body.innerHTML = `<div class="stats">
      <div class="stat" style="--c:var(--gold)"><b>${c.running}</b><small>running</small></div>
      <div class="stat" style="--c:var(--violet)"><b>${c.queued}</b><small>waiting</small></div>
      <div class="stat" style="--c:var(--danger)"><b>${c.failed}</b><small>failed</small></div>
      <div class="stat" style="--c:var(--surf)"><b>${c.done + c.skipped}</b><small>finished</small></div></div>
    <div class="panel"><div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:10px"><h3 style="margin:0">Queue</h3><span class="spacer" style="flex:1"></span>
      ${c.failed ? `<button class="btn sm ghost" id="retry">${icon("refresh")} Retry failed</button>` : ""}
      <button class="btn sm ghost" id="pause">${icon(r.paused ? "play" : "pausecircle")} ${r.paused ? "Resume" : "Pause"} processing</button></div>
      <p>Media work (reading, packaging, frames) and model work (pictures, speech, writing) run side by side, one job each.</p>
      ${r.jobs.length ? r.jobs.map((j) => `<div class="job ${esc(j.state)}"><div><a href="#/title/${esc(j.item_id)}"><b>${esc(j.title)}</b></a><small>${esc(j.label)}${j.error ? ` · ${esc(j.error)}` : j.note ? ` · ${esc(j.note)}` : ""}</small></div>
        <div class="bar"><i style="width:${j.state === "done" ? 100 : Math.round((j.progress || 0) * 100)}%"></i></div>
        <div class="when muted" style="font-size:13px">${esc(j.state === "running" ? `${Math.round((j.progress || 0) * 100)}%` : ago(j.finished || j.created))}</div>
        <div style="display:flex;gap:8px;align-items:center"><span class="state ${esc(j.state)}">${esc(j.state)}</span>${j.state === "failed" ? `<button class="btn sm ghost" data-retry="${j.id}">Retry</button>` : ""}</div></div>`).join("")
        : `<div class="empty" style="padding:30px">${icon("check")}<h3>All caught up</h3><p>Nothing is waiting.</p></div>`}</div>`;
  body.onclick = async (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.retry) await api(`/admin/jobs/${b.dataset.retry}/retry`, { method: "POST" });
    if (b.id === "retry") await api("/admin/jobs/retry-failed", { method: "POST" });
    if (b.id === "pause") await api(`/admin/jobs/pause?paused=${!r.paused}`, { method: "POST" });
    processing(body);
  };
  live(() => processing(body), c.running || c.queued ? 2500 : 10000);
}

// ---------------------------------------------------------------------- people

async function people(body) {
  const r = await api("/admin/users");
  const me = state.me;
  const roleSel = (u) => u.id === me.id || (u.role === "owner" && me.role !== "owner")
    ? `<span class="chip ${u.role === "member" ? "" : "violet"}">${esc(u.role)}</span>`
    : `<select data-role="${esc(u.id)}" style="height:34px;width:auto">${["member", "admin", ...(me.role === "owner" ? ["owner"] : [])].map((x) => `<option ${x === u.role ? "selected" : ""}>${x}</option>`).join("")}</select>`;
  body.innerHTML = `<div class="panel"><h3>People</h3><p>Admins manage libraries, processing and people. Members watch what their libraries allow. Owners can also manage admins.</p>
    <div class="wrap-t"><table class="t"><thead><tr><th>Person</th><th>Role</th><th>Security</th><th>Last sign-in</th><th>Watched</th><th></th></tr></thead><tbody>
    ${r.users.map((u) => `<tr style="${u.disabled ? "opacity:.5" : ""}"><td><b>${esc(u.name)}</b>${u.id === me.id ? ' <span class="chip surf">You</span>' : ""}<br><small class="muted">${esc(u.email)}</small></td>
      <td>${roleSel(u)}</td><td>${u.totp ? '<span class="chip surf">2-step</span>' : '<span class="chip">Password</span>'} <small class="muted">${u.sessions} devices · ${u.keys} keys</small></td>
      <td class="muted">${esc(ago(u.last_login))}</td><td class="muted">${u.watched}</td>
      <td class="acts">${u.id === me.id ? "" : `<button class="btn sm ghost" data-reset="${esc(u.id)}">Reset link</button><button class="btn sm ghost" data-out="${esc(u.id)}">Sign out</button>
        <button class="btn sm ghost" data-toggle="${esc(u.id)}">${u.disabled ? "Turn on" : "Turn off"}</button>${u.role === "owner" ? "" : `<button class="btn sm danger" data-del="${esc(u.id)}">Delete</button>`}`}</td></tr>`).join("")}
    </tbody></table></div></div>
    <div class="panel"><h3>Invite someone</h3><p>Make a link they open to pick a name and password. It works once and expires in 7 days. Send it however you like.</p>
      <form id="inv" style="display:flex;gap:10px;flex-wrap:wrap;align-items:flex-end">
        <label class="field" style="margin:0;flex:1;min-width:220px"><span>Their email (optional)</span><input type="email" id="iem" placeholder="Leave empty to let them type it"></label>
        <label class="field" style="margin:0;width:150px"><span>Role</span><select id="irole"><option value="member">Member</option><option value="admin">Admin</option></select></label>
        <button class="btn surf">${icon("link")} Make invite link</button></form>
      ${r.links.length ? `<h3 style="margin-top:22px">Open links</h3><div class="wrap-t"><table class="t"><tbody>${r.links.map((l) => `<tr><td>${l.kind === "invite" ? '<span class="chip violet">Invite</span>' : '<span class="chip coral">Reset</span>'}</td>
        <td>${esc(l.email || "anyone")}</td><td class="muted">${esc(l.role || "")}</td><td class="muted">expires ${esc(date(l.expires))}</td><td class="acts"><button class="btn sm ghost" data-unlink="${esc(l.id)}">Cancel</button></td></tr>`).join("")}</tbody></table></div>` : ""}</div>`;
  const showLink = (title, path, note) => {
    const url = `${location.origin}/${path}`;
    dialog({ title, body: `<p>${note}</p><div class="codebox"><span>${esc(url)}</span></div>`, actions: [{ label: "Copy link", value: () => { copy(url); return true; } }] });
  };
  $("#inv", body).onsubmit = async (e) => {
    e.preventDefault();
    try {
      const x = await api("/admin/invites", { method: "POST", body: { email: $("#iem", body).value || null, role: $("#irole", body).value } });
      showLink("Invite link", x.link, "Send this to them. It works once, for 7 days.");
      people(body);
    } catch (x) { toast(x.message, "bad"); }
  };
  body.onchange = async (e) => {
    const s = e.target.closest("[data-role]");
    if (!s) return;
    try { await api(`/admin/users/${s.dataset.role}`, { method: "PATCH", body: { role: s.value } }); toast("Role changed"); }
    catch (x) { toast(x.message, "bad"); }
    people(body);
  };
  body.onclick = async (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    const u = r.users.find((x) => x.id === (b.dataset.reset || b.dataset.out || b.dataset.toggle || b.dataset.del));
    try {
      if (b.dataset.reset) { const x = await api(`/admin/users/${u.id}/reset`, { method: "POST" }); showLink(`Reset link for ${u.name}`, x.link, "They open it to set a new password. It works once, for 48 hours, and signs them out everywhere."); people(body); }
      if (b.dataset.out && await confirmDlg(`Sign ${u.name} out everywhere?`, "Every device they're signed in on will need to sign in again.", "Sign out")) { await api(`/admin/users/${u.id}/sign-out`, { method: "POST" }); toast("Signed out"); people(body); }
      if (b.dataset.toggle) { await api(`/admin/users/${u.id}`, { method: "PATCH", body: { disabled: !u.disabled } }); toast(u.disabled ? "Turned on" : "Turned off and signed out"); people(body); }
      if (b.dataset.del && await confirmDlg(`Delete ${u.name}?`, "Their account, watch history, list and keys are removed. This can't be undone.", "Delete", true)) { await api(`/admin/users/${u.id}`, { method: "DELETE" }); toast("Deleted"); people(body); }
      if (b.dataset.unlink) { await api(`/admin/invites/${b.dataset.unlink}`, { method: "DELETE" }); people(body); }
    } catch (x) { toast(x.message, "bad"); }
  };
}

// ---------------------------------------------------------------------- activity

async function activity(body) {
  const rows = await api("/admin/activity");
  body.innerHTML = `<div class="panel"><h3>Activity</h3><p>Sign-ins, failed attempts and changes, newest first.</p>
    <div class="wrap-t"><table class="t"><thead><tr><th>When</th><th>Who</th><th>What</th><th>Detail</th><th>Address</th></tr></thead><tbody>
    ${rows.map((a) => `<tr><td class="muted" title="${esc(new Date(a.at * 1000).toLocaleString())}">${esc(ago(a.at))}</td><td>${esc(a.name || a.email || "—")}</td>
      <td>${a.action.includes("failed") ? `<span class="chip coral">${esc(a.action)}</span>` : esc(a.action)}</td><td class="muted">${esc(a.detail)}</td><td class="muted">${esc(a.ip || "")}</td></tr>`).join("") || `<tr><td class="muted">Nothing yet.</td></tr>`}
    </tbody></table></div></div>`;
}

// ---------------------------------------------------------------------- upload

function upload(body) {
  body.innerHTML = `<div class="panel"><h3>Upload</h3><p>Add videos and photos from this device. They go to the server's Uploads library (admins only until you change who can see it), then get processed like everything else. Big files upload in pieces and can resume.</p>
    <label class="dropzone" id="dz">${icon("upload")}<div><b>Drop files here</b> or click to choose</div><small class="muted">MKV, MP4, MOV, AVI, WebM, JPEG, PNG, HEIC…</small>
    <input type="file" id="fi" multiple accept="video/*,image/*,.mkv,.heic" class="sr"></label>
    <div id="ups" style="margin-top:14px"></div></div>`;
  const dz = $("#dz", body), fi = $("#fi", body), ups = $("#ups", body);
  dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("over"); });
  dz.addEventListener("dragleave", () => dz.classList.remove("over"));
  dz.addEventListener("drop", (e) => { e.preventDefault(); dz.classList.remove("over"); queue([...e.dataTransfer.files]); });
  fi.onchange = () => queue([...fi.files]);
  let chain = Promise.resolve();
  function queue(files) {
    for (const f of files) {
      const row = document.createElement("div");
      row.className = "up-row";
      row.innerHTML = `<span><b>${esc(f.name)}</b> <small class="muted">${bytes(f.size)}</small></span><div class="meter" style="margin:0"><i style="width:0"></i></div><span class="muted st">Waiting</span>`;
      ups.append(row);
      chain = chain.then(() => send(f, row));
    }
  }
  async function send(f, row) {
    const bar = $("i", row), st = $(".st", row);
    try {
      const u = await api("/uploads", { method: "POST", body: { name: f.name, size: f.size } });
      let off = 0;
      while (off < f.size) {
        const end = Math.min(f.size, off + u.chunk);
        let tries = 0;
        for (;;) {
          try { const r = await api(`/uploads/${u.id}?offset=${off}`, { method: "PUT", raw: f.slice(off, end), headers: { "Content-Type": "application/octet-stream" } }); off = r.received; break; }
          catch (x) {
            if (x.body?.received != null) { off = x.body.received; break; }
            if (++tries > 4) throw x;
            await new Promise((res) => setTimeout(res, 1500 * tries));
          }
        }
        bar.style.width = `${(off / f.size * 100).toFixed(1)}%`;
        st.textContent = `${Math.round(off / f.size * 100)}%`;
      }
      await api(`/uploads/${u.id}/complete`, { method: "POST" });
      st.innerHTML = `<span class="state done">Done</span>`;
    } catch (x) { st.innerHTML = `<span class="state failed">Failed</span>`; toast(`${f.name}: ${x.message}`, "bad"); }
  }
}
