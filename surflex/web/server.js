// Server management for admins: health and stats, libraries, the processing queue, people and
// invites, the activity log, uploads and the trash.
import { api, m } from "./api.js";
import { $, $$, ago, bytes, confirmDlg, copy, date, dialog, esc, icon, toast } from "./ui.js";
import { countUp, scramble } from "./fx.js";
import { state, route } from "./app.js";

const TABS = [["overview", "server", "Overview"], ["libraries", "film", "Libraries"], ["processing", "refresh", "Processing"],
  ["people", "user", "People"], ["activity", "list", "Activity"], ["upload", "upload", "Upload"], ["trash", "trash", "Trash"]];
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
  ({ overview, libraries, processing, people, activity, upload, trash }[tab] || overview)(body);
}

const live = (fn, ms) => { clearTimeout(timer); timer = setTimeout(() => { if (route().parts[0] === "server") fn(); }, ms); };

// ---------------------------------------------------------------------- overview

function storagePanel(o) {
  const st = o.storage;
  if (!st) return "";
  const parts = [
    ["Original files", st.originals, "#6b6b73"],
    ["Streaming copies", st.streams, "var(--red-deep)"],
    ["Low-speed versions", st.ladder, "var(--red)"],
    ["Previews, artwork and subtitles", st.pictures + st.subtitles, "#ff8a7e"],
    ["AI models and database", st.models + st.database + st.working, "#3a3a40"],
  ];
  const total = st.total || 1;
  return `<div class="space-total"><b>${bytes(st.total)}</b><span class="muted">used in all · Surflex's own files ${bytes(st.surflex)}</span></div>
    <div class="stack">${parts.map(([l, n, c]) => n ? `<i style="width:${(n / total * 100).toFixed(2)}%;background:${c}" title="${esc(l)}: ${bytes(n)}"></i>` : "").join("")}</div>
    <div class="space-rows">${parts.map(([l, n, c]) => `<div><span><i class="sw" style="background:${c}"></i>${esc(l)}</span><span class="muted">${bytes(n)}</span></div>`).join("")}</div>
    <small class="muted">Measured ${ago(st.measured)}; it updates every few minutes.</small>`;
}

async function overview(body) {
  const o = await api("/admin/overview");
  const diskUsed = o.disk.total - o.disk.free;
  const mem = o.memory?.total ? 1 - o.memory.available / o.memory.total : null;
  const first = !body.querySelector(".stats");
  body.innerHTML = `
    <div class="stats">
      <div class="stat" style="--c:var(--red)"><b data-n="${o.counts.movies}">${o.counts.movies}</b><small>movies${o.counts.movie_files > o.counts.movies ? ` (${o.counts.movie_files} files)` : ""}</small></div>
      <div class="stat" style="--c:var(--red)"><b data-n="${o.counts.shows || 0}">${o.counts.shows || 0}</b><small>shows · ${o.counts.episodes || 0} episodes</small></div>
      <div class="stat" style="--c:var(--red-deep)"><b data-n="${o.counts.videos}">${o.counts.videos}</b><small>home videos</small></div>
      <div class="stat" style="--c:var(--muted)"><b data-n="${o.counts.photos}">${o.counts.photos}</b><small>photos</small></div>
      <div class="stat" style="--c:var(--gold)"><b data-n="${o.hours}" data-f="1">${o.hours}</b><small>hours to watch</small></div>
      <div class="stat"><b data-n="${o.users}">${o.users}</b><small>people · ${o.sessions} active today</small></div>
    </div>
    ${o.watching.length ? `<div class="panel"><h3><span class="dot-live"></span> Watching now</h3><div class="wrap-t"><table class="t"><tbody>
      ${o.watching.map((w) => `<tr><td><b>${esc(w.name || w.email)}</b></td><td><a href="#/title/${esc(w.item_id)}">${esc(w.title)}</a></td><td class="muted">${Math.round((w.position / (w.duration || 1)) * 100)}%</td></tr>`).join("")}
      </tbody></table></div></div>` : ""}
    <div class="two">
      <div class="panel"><h3>Storage</h3><p>Your original files stay where they are. Surflex adds a streaming copy of each, smaller versions for slow connections, and previews.</p>
        ${storagePanel(o)}
        <div style="display:grid;gap:14px;margin-top:16px">
          <div><div style="display:flex;justify-content:space-between"><span>Whole disk</span><span class="muted">${bytes(diskUsed)} of ${bytes(o.disk.total)} · ${bytes(o.disk.free)} free</span></div><div class="meter"><i style="width:${(diskUsed / o.disk.total * 100).toFixed(1)}%"></i></div></div>
          ${o.missing ? `<div style="display:flex;justify-content:space-between;align-items:center"><span>${o.missing} files have gone from disk</span><button class="btn sm ghost" id="clean">Forget them</button></div>` : ""}
          ${o.trash?.count ? `<div style="display:flex;justify-content:space-between;align-items:center"><span>${o.trash.count} in the trash · ${bytes(o.trash.bytes)}</span><a class="btn sm ghost" href="#/server/trash">Open the trash</a></div>` : ""}
        </div></div>
      <div class="panel"><h3>Machine</h3><p>Load and memory of the computer running Surflex.</p>
        <div style="display:grid;gap:14px">
          <div><div style="display:flex;justify-content:space-between"><span>CPU load</span><span class="muted">${o.load[0]} on ${o.cpus} threads</span></div><div class="meter"><i style="width:${Math.min(100, o.load[0] / o.cpus * 100).toFixed(1)}%"></i></div></div>
          ${mem != null ? `<div><div style="display:flex;justify-content:space-between"><span>Memory</span><span class="muted">${bytes(o.memory.total - o.memory.available)} of ${bytes(o.memory.total)}</span></div><div class="meter"><i style="width:${(mem * 100).toFixed(1)}%"></i></div></div>` : ""}
          ${o.gpu ? `<div><div style="display:flex;justify-content:space-between"><span>${esc(o.gpu.name)}</span><span class="muted">${o.gpu.util}% · ${o.gpu.used_mb} / ${o.gpu.total_mb} MB</span></div><div class="meter"><i style="width:${(o.gpu.used_mb / o.gpu.total_mb * 100).toFixed(1)}%"></i></div></div>` : `<div class="muted" style="font-size:13.5px">${o.ml.gpu_only ? "No GPU visible to Surflex. GPU-only mode is on, so the models and low-speed versions wait until it's back." : "No GPU visible to Surflex, so the models run on the CPU."}</div>`}
          ${o.ml.gpu_only ? `<div class="muted" style="font-size:13.5px">GPU-only mode: pictures, speech, synopses and low-speed versions run on the GPU or wait for it; they never fall back to the CPU.</div>` : ""}
        </div></div>
    </div>
    <div class="panel" id="models"><h3>What Surflex understands</h3><p>The models that read your files. Everything runs on this server except TMDB, which looks titles up online. Switching one off only affects new files; what it already found stays.</p>
      ${modelRows(o)}</div>
    <div class="panel"><h3>Processing</h3><p>${o.jobs.running} running · ${o.jobs.queued} queued${o.jobs.waiting ? ` · ${o.jobs.waiting} waiting for the GPU` : ""} · ${o.jobs.failed} failed${o.issues ? ` · ${o.issues} files couldn't be prepared` : ""}</p><a class="btn ghost sm" href="#/server/processing">Open the queue</a></div>
    <p class="muted" style="font-size:13px">Surflex ${esc(o.version)}</p>`;
  if (first) $$("[data-n]", body).forEach((n) => countUp(n, +n.dataset.n, n.dataset.f ? (v) => v.toFixed(1) : undefined));
  wireModels(body, () => overview(body));
  $("#clean", body)?.addEventListener("click", async () => {
    if (!await confirmDlg("Forget missing files?", "Their watch history and cached streams are removed. The files themselves are already gone.", "Forget")) return;
    const r = await api("/admin/cleanup", { method: "POST" }); toast(`${r.forgotten} forgotten`); overview(body);
  });
  live(() => overview(body), 10000);
}

// ---------------------------------------------------------------------- models

function modelRows(o) {
  const md = o.models, ml = o.ml;
  const notInstalled = "Not installed on this server, or SURFLEX_ML is off";
  const rows = [
    ["clip", "Pictures", "CLIP", `Scene tags, search by what's on screen, the best still for each title, and recommendations${ml.clip_device ? ` · on the ${ml.clip_device === "cuda" ? "GPU" : ml.clip_device.toUpperCase()}` : ""}`, md.clip.installed ? "" : notInstalled],
    ["whisper", "Speech", "Whisper", "Writes subtitles for files that have none, and makes the dialogue searchable", md.whisper.installed ? "" : notInstalled],
    ["llm", "Writing", "local LLM", ml.llm_ok || !md.llm.on ? `Synopses, genres and keywords with ${esc(md.llm.model)} on Ollama` : `${esc(md.llm.model)} isn't answering on Ollama right now`, md.llm.installed ? "" : "SURFLEX_LLM isn't set on the server"],
    ["tmdb", "Movie database", "TMDB", md.tmdb.has_key ? `Official posters, plots, cast and genres for movies · key ${esc(md.tmdb.key_hint)}${md.tmdb.key_from === "env" ? " (from the server's .env)" : ""}`
      : `Official posters, plots and cast for movies. Needs a free key from themoviedb.org`, ""],
  ];
  return `<div class="models">${rows.map(([k, name, tech, detail, off]) => {
    const m = md[k];
    const on = m.on && !off && (k !== "tmdb" || m.has_key);
    const extra = [];
    if (k === "tmdb") extra.push(`<button class="btn sm ghost" data-key>${icon("key")} ${m.has_key ? "Change key" : "Add key"}</button>`);
    if (on && m.pending && (k !== "llm" || ml.llm_ok)) extra.push(`<button class="btn sm ghost" data-catch="${k}" title="Run it on the titles that were added while it was off">${icon("refresh")} Run on ${m.pending} existing</button>`);
    return `<div class="model ${on ? "" : "off"}">
      <button class="switch" role="switch" aria-checked="${on}" aria-label="${esc(name)}" data-model="${k}" ${k === "tmdb" && !m.has_key ? "data-need-key" : ""} ${off ? "disabled" : ""}><i></i></button>
      <div class="m-text"><b>${esc(name)} <small>${esc(tech)}</small></b><span>${off ? esc(off) : detail}</span></div>
      <div class="m-acts">${extra.join("")}</div></div>`;
  }).join("")}</div>`;
}

function wireModels(body, again) {
  const box = $("#models", body);
  if (!box) return;
  box.onclick = async (e) => {
    const sw = e.target.closest("[data-model]");
    const key = e.target.closest("[data-key]");
    const catchUp = e.target.closest("[data-catch]");
    try {
      if (sw) {
        const k = sw.dataset.model, want = sw.getAttribute("aria-checked") !== "true";
        if (want && sw.hasAttribute("data-need-key")) return tmdbKey(again);
        sw.setAttribute("aria-checked", String(want));
        sw.closest(".model").classList.toggle("off", !want);
        const r = await api("/admin/models", { method: "PATCH", body: { [k]: want } });
        const p = r[k]?.pending;
        toast(want ? (p ? `On. ${p} existing titles haven't had it yet; use “Run on ${p} existing” to catch up.` : "On") : "Off. New files skip it.");
        again();
      } else if (key) {
        tmdbKey(again);
      } else if (catchUp) {
        catchUp.disabled = true;
        const r = await api(`/admin/models/${catchUp.dataset.catch}/catch-up`, { method: "POST" });
        toast(`${r.queued} queued. Follow them in Processing.`);
        again();
      }
    } catch (x) { toast(x.message, "bad"); again(); }
  };
}

async function tmdbKey(again) {
  const v = await dialog({
    title: "TMDB key",
    body: `<p>With a key, Surflex fetches each movie's official poster, plot, cast and genres from The Movie Database. Only the title and year are sent.</p>
      <ol class="muted" style="margin:0 0 14px;padding-left:20px;line-height:1.6"><li>Make a free account at <a href="https://www.themoviedb.org/signup" target="_blank" rel="noopener">themoviedb.org</a>.</li>
      <li>Open <a href="https://www.themoviedb.org/settings/api" target="_blank" rel="noopener">Settings → API</a> and ask for a key (personal use).</li>
      <li>Paste the <b>API Key</b> or the longer <b>API Read Access Token</b> here.</li></ol>
      <label class="field"><span>Key or token</span><input type="password" id="tk" autocomplete="off" spellcheck="false" placeholder="Paste it here"></label>
      <small class="muted">Surflex checks it with TMDB before saving. It's stored on the server and never shown again in full.</small>`,
    actions: [{ label: "Remove key", kind: "ghost", result: "" }, { label: "Cancel", result: null },
      { label: "Check and save", value: (box) => $("#tk", box).value.trim() || false }],
  });
  if (v === null) return;
  try {
    const r = await api("/admin/models", { method: "PATCH", body: { tmdb_key: v } });
    if (v) toast(r.tmdb.pending ? `Key works. ${r.tmdb.pending} movies can get posters now: use “Run on ${r.tmdb.pending} existing”.` : "Key works and is saved");
    else toast(r.tmdb.has_key ? "Removed. The key in the server's .env is still used." : "Key removed");
  } catch (x) { toast(x.message, "bad"); }
  again();
}

// ---------------------------------------------------------------------- libraries

async function libraries(body) {
  const [libs, users] = await Promise.all([api("/admin/libraries"), api("/admin/users")]);
  const who = (a) => a === "everyone" ? "Everyone" : a === "admins" ? "Admins only" : `${a.length} ${a.length === 1 ? "person" : "people"}`;
  const kinds = { auto: "Movies and videos (auto)", movies: "Movies", videos: "Home videos", photos: "Photos" };
  body.innerHTML = `<div class="panel"><h3>Libraries</h3><p>Folders Surflex watches. It reads your files and keeps what it learns in its own database. It only moves or deletes a file when an admin deletes that title (it goes to the Trash first), and only adds files you upload.</p>
    <div class="wrap-t"><table class="t"><thead><tr><th>Name</th><th>Folder</th><th>Kind</th><th>Who can see it</th><th>Items</th><th>Last scan</th><th></th></tr></thead><tbody>
    ${libs.map((l) => `<tr><td><b>${esc(l.name)}</b>${l.writable ? "" : `<br><small class="muted">Read-only: no deleting or uploading</small>`}</td><td class="muted" style="word-break:break-all">${esc(l.path)}</td><td>${esc(kinds[l.kind] || l.kind)}</td><td>${esc(who(l.access))}</td>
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
      `<label style="display:flex;gap:8px;align-items:center"><input type="checkbox" value="${esc(u.id)}" ${list.includes(u.id) ? "checked" : ""} style="accent-color:var(--red)"> ${esc(u.name)} <span class="muted">${esc(u.email)}</span></label>`).join("") || '<span class="muted">No members yet. Admins see every library.</span>'}</div>`;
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
      <div class="stat" style="--c:var(--red-deep)"><b>${c.queued}</b><small>queued</small></div>
      ${c.waiting ? `<div class="stat" style="--c:var(--muted)"><b>${c.waiting}</b><small>waiting for the GPU</small></div>` : ""}
      <div class="stat" style="--c:var(--danger)"><b>${c.failed}</b><small>failed</small></div>
      <div class="stat" style="--c:var(--red)"><b>${c.done + c.skipped}</b><small>finished</small></div></div>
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

const DEST_KEY = "surflex.upload-dest";

async function upload(body) {
  const targets = await api("/uploads/targets").catch(() => []);
  const keyOf = (t) => `${t.library || ""}|${t.folder}`;
  const saved = localStorage.getItem(DEST_KEY);
  const pick = targets.find((t) => keyOf(t) === saved) || targets.find((t) => /^movies$/i.test(t.folder))
    || targets.find((t) => !t.uploads) || targets[0];
  const who = { everyone: "everyone can see it", admins: "admins only", some: "chosen people" };
  body.innerHTML = `<div class="panel"><h3>Upload</h3><p>Send movies, episodes, videos and photos from this device to the server. Big files go in pieces, and a dropped connection picks up where it stopped. Surflex then prepares them for streaming like everything else.</p>
    <div class="up-dest"><label class="field"><span>Save to</span><select id="dest">${targets.map((t) => `<option value="${esc(keyOf(t))}" ${t === pick ? "selected" : ""}>${esc(t.label)}${t.uploads ? " (dated folders)" : ""}</option>`).join("")}</select></label>
      <small class="muted" id="dest-note"></small></div>
    <label class="dropzone" id="dz">${icon("upload")}<div><b>Drop files here</b> or click to choose</div><small class="muted">MKV, MP4, MOV, AVI, WebM, JPEG, PNG, HEIC…</small>
    <input type="file" id="fi" multiple accept="video/*,image/*,.mkv,.heic" class="sr"></label>
    <div id="ups" style="margin-top:14px"></div></div>`;
  const dz = $("#dz", body), fi = $("#fi", body), ups = $("#ups", body), dest = $("#dest", body);
  const current = () => targets.find((t) => keyOf(t) === dest.value) || {};
  const note = () => { const t = current(); $("#dest-note", body).textContent = t.access ? `In this library ${who[t.access] || t.access}.` : targets.length ? "" : "No library the server can write to."; };
  dest.onchange = () => { localStorage.setItem(DEST_KEY, dest.value); note(); };
  note();
  dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("over"); });
  dz.addEventListener("dragleave", () => dz.classList.remove("over"));
  dz.addEventListener("drop", (e) => { e.preventDefault(); dz.classList.remove("over"); queue([...e.dataTransfer.files]); });
  fi.onchange = () => queue([...fi.files]);
  let chain = Promise.resolve();
  async function queue(files) {
    if (!files.length) return;
    const t = current();
    const rows = files.map((f) => {
      const row = document.createElement("div");
      row.className = "up-row";
      row.innerHTML = `<span class="nm"><b>${esc(f.name)}</b> <small class="muted">${bytes(f.size)}</small></span><div class="meter" style="margin:0"><i style="width:0"></i></div><span class="muted st">Checking</span>`;
      row.title = `To ${t.label || "Uploads"}`;
      ups.append(row);
      return row;
    });
    // Ask once for the whole batch which names the server already has, so those show as skipped straight away.
    const have = await api("/uploads/check", { method: "POST", body: { files: files.map((f) => ({ name: f.name, size: f.size })) } }).catch(() => []);
    let skipped = 0;
    files.forEach((f, i) => {
      if (have[i]) { skip(f, rows[i], t, have[i]); skipped++; return; }
      $(".st", rows[i]).textContent = "Waiting";
      chain = chain.then(() => send(f, rows[i], t));
    });
    if (skipped) toast(`${skipped} of ${files.length} skipped: the server already has ${skipped === 1 ? "a file" : "files"} with that name.`);
    fi.value = "";
  }
  function skip(f, row, t, h) {
    row.classList.add("skipped");
    $(".st", row).innerHTML = `<a class="state skipped" href="#/title/${esc(h.item)}" title="Open what's already there">Skipped</a>`;
    const why = `Already on the server: ${h.title} in ${h.library}${h.same_size ? "" : " (different size)"}`;
    $(".meter", row).outerHTML = `<small class="muted why">${esc(why)} · <button class="linkbtn" type="button">Upload anyway</button></small>`;
    $(".linkbtn", row).onclick = () => {
      row.classList.remove("skipped");
      $(".why", row).outerHTML = `<div class="meter" style="margin:0"><i style="width:0"></i></div>`;
      $(".st", row).textContent = "Waiting";
      chain = chain.then(() => send(f, row, t, true));
    };
  }
  async function send(f, row, t, force = false) {
    const bar = $("i", row), st = $(".st", row);
    try {
      const u = await api("/uploads", { method: "POST", body: { name: f.name, size: f.size, library: t.library || null, folder: t.folder || "", force } });
      if (u.skipped) { skip(f, row, t, u); return; }  // e.g. the same name twice in one batch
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
      const done = await api(`/uploads/${u.id}/complete`, { method: "POST" });
      st.innerHTML = done.item ? `<a class="state done" href="#/title/${esc(done.item)}">Done</a>` : `<span class="state done">Done</span>`;
    } catch (x) { st.innerHTML = `<span class="state failed">Failed</span>`; toast(`${f.name}: ${x.message}`, "bad"); }
  }
}

// ---------------------------------------------------------------------- trash

async function trash(body) {
  const t = await api("/admin/trash");
  const kinds = { movie: "Movie", episode: "Episode", video: "Home video", photo: "Photo", show: "Show" };
  const left = (e) => e.days_left <= 1 ? "Deleted for good within a day" : `${e.days_left} days left`;
  body.innerHTML = `<div class="panel"><div style="display:flex;gap:12px;align-items:start;flex-wrap:wrap"><div style="flex:1;min-width:240px"><h3>Trash</h3>
      <p style="margin:0 0 16px;color:var(--muted)">Deleted titles wait here for ${t.days} days with their files, streaming copies and watch history, then the server deletes them for good.${t.count ? ` ${t.count} in the trash, ${bytes(t.bytes)}.` : ""}</p></div>
      ${t.entries.length ? `<button class="btn sm danger" id="empty">${icon("trash")} Empty the trash</button>` : ""}</div>
    ${t.entries.length ? t.entries.map((e) => `<div class="trash-row">
      <div class="tthumb">${e.thumb ? `<img src="${esc(m(e.thumb))}" alt="" loading="lazy">` : icon(e.kind === "photo" ? "image" : "film")}</div>
      <div><b>${esc(e.title)}</b><small>${[kinds[e.kind] || e.kind, e.subtitle, e.count > 1 && e.kind !== "show" ? `${e.count} versions` : null, bytes(e.bytes)].filter(Boolean).map(esc).join(" · ")}</small>
        <small>Deleted ${esc(ago(e.deleted))}${e.by ? ` by ${esc(e.by)}` : ""} · <span class="left ${e.days_left <= 3 ? "soon" : ""}">${esc(left(e))}</span></small></div>
      <div class="acts"><button class="btn sm ghost" data-restore="${esc(e.id)}">${icon("refresh")} Restore</button><button class="btn sm danger" data-purge="${esc(e.id)}">Delete for good</button></div>
    </div>`).join("") : `<div class="empty" style="padding:40px 20px">${icon("trash")}<h3>The trash is empty</h3><p>Delete a title from its page and it waits here for ${t.days} days.</p></div>`}</div>`;
  body.onclick = async (ev) => {
    const b = ev.target.closest("button");
    if (!b) return;
    const e = t.entries.find((x) => x.id === (b.dataset.restore || b.dataset.purge));
    try {
      if (b.dataset.restore) {
        b.disabled = true;
        const r = await api(`/admin/trash/${e.id}/restore`, { method: "POST" });
        toast(r.renamed?.length ? `Put back. A file with the same name was there, so it's now “${r.renamed[0]}”.` : `“${e.title}” is back`);
        if (r.failed?.length) toast(`Some couldn't come back: ${r.failed.join("; ")}`, "bad");
      } else if (b.dataset.purge) {
        if (!await confirmDlg(`Delete “${e.title}” for good?`, `Its ${e.count > 1 ? `${e.count} files` : "file"}, streaming copies, previews and watch history are deleted now (${bytes(e.bytes)}). This can't be undone.`, "Delete for good", true)) return;
        const r = await api(`/admin/trash/${e.id}`, { method: "DELETE" });
        toast(`Deleted for good · ${bytes(r.freed)} freed`);
      } else if (b.id === "empty") {
        if (!await confirmDlg("Empty the trash?", `All ${t.entries.length} titles in the trash (${bytes(t.bytes)}) are deleted for good now. This can't be undone.`, "Empty the trash", true)) return;
        const r = await api("/admin/trash", { method: "DELETE" });
        toast(`Trash emptied · ${bytes(r.freed)} freed`);
      } else return;
    } catch (x) { toast(x.message, "bad"); }
    trash(body);
  };
}
