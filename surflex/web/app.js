// Surflex web app: router, top bar and the browsing pages (home, movies, home videos, photos, my list,
// search, title pages). The player, sign-in, account and server pages live in their own modules.
import { api, ApiError, m, mediaBase, setToken, token } from "./api.js";
import { $, $$, ago, clock, confirmDlg, date, dialog, dur, el, esc, icon, logo, reduced, toast } from "./ui.js";
import { flipbook, magnetic, reveal, scramble, splitIn, tilt } from "./fx.js";
import { gate } from "./auth.js";
import { openPlayer, closePlayer, loadHls } from "./player.js";
import { accountView } from "./account.js";
import { serverView } from "./server.js";

export const state = { me: null, genres: null };
const root = $("#root");
let renderToken = 0;
let heroCleanup = null;

// images fade in when loaded (inline onload is blocked by the CSP)
document.addEventListener("load", (e) => { if (e.target.tagName === "IMG") e.target.classList.add("ok"); }, true);
window.addEventListener("surflex:signed-out", () => { state.me = null; render(); });

export function route() {
  const h = location.hash.replace(/^#\/?/, "");
  const [path, qs] = h.split("?");
  return { parts: path.split("/").filter(Boolean).map(decodeURIComponent), q: new URLSearchParams(qs || "") };
}
export const go = (hash) => { if (location.hash === hash) render(); else location.hash = hash; };

window.addEventListener("hashchange", render);
render();

async function render() {
  const my = ++renderToken;
  const r = route();
  const [page = "", arg] = r.parts;
  if (page === "join" || page === "reset") return gate(page, arg);
  if (!token()) return gate("signin");
  if (!state.me) {
    try {
      state.me = await api("/me");
      await mediaBase();
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) return gate("signin");
      root.innerHTML = `<div class="empty" style="padding-top:20vh">${icon("server")}<h3>Can't reach Surflex</h3><p>${esc(e.message)}</p><button class="btn ghost" id="retry">Try again</button></div>`;
      $("#retry").onclick = () => location.reload();
      return;
    }
  }
  await mediaBase();
  if (page === "watch") {
    if (!$("main")) shell();
    if (!$("main").children.length) await titleView($("main"), arg, my);
    return openPlayer(arg, { t: parseFloat(r.q.get("t") || "") || null, onClose: () => history.length > 1 ? history.back() : go(`#/title/${arg}`) });
  }
  closePlayer();
  shell();
  heroCleanup?.(); heroCleanup = null;
  const main = $("main");
  main.innerHTML = "";
  main.className = "view-enter";
  void main.offsetWidth;
  setActive(page);
  window.scrollTo({ top: 0, behavior: "instant" in window ? "instant" : "auto" });
  try {
    if (page === "") await homeView(main, my);
    else if (page === "movies") await gridView(main, "movie", r.q, my);
    else if (page === "videos") await gridView(main, "video", r.q, my);
    else if (page === "photos") await photosView(main, my);
    else if (page === "list") await listView(main, my);
    else if (page === "search") await searchView(main, r.q.get("q") || "", my);
    else if (page === "title") await titleView(main, arg, my);
    else if (page === "account") await accountView(main, arg || "profile");
    else if (page === "server") {
      if (!state.me.admin) return go("#/");
      await serverView(main, arg || "overview");
    } else main.innerHTML = `<div class="page empty"><h3>Nothing here</h3><a class="btn ghost" href="#/">Go home</a></div>`;
  } catch (e) {
    if (my !== renderToken) return;
    main.innerHTML = `<div class="page empty">${icon("info")}<h3>Something went wrong</h3><p>${esc(e.message)}</p><a class="btn ghost" href="#/">Go home</a></div>`;
  }
  reveal(main);
}

// ---------------------------------------------------------------------- shell

function shell() {
  if ($(".nav")) return;
  const me = state.me;
  root.innerHTML = `
    <nav class="nav">
      <button class="icon-btn plain burger" aria-label="Menu">${icon("list")}</button>
      <a href="#/" aria-label="Home">${logo()}</a>
      <div class="nav-links">
        <a href="#/" data-p="">Home</a><a href="#/movies" data-p="movies">Movies</a><a href="#/videos" data-p="videos">Home videos</a>
        <a href="#/photos" data-p="photos">Photos</a><a href="#/list" data-p="list">My list</a>
      </div>
      <div class="nav-right">
        <form class="nav-search" role="search"><button type="button" class="icon-btn" aria-label="Search">${icon("search")}</button>
          <input type="search" placeholder="Titles, lines, scenes…" aria-label="Search"></form>
        <button class="avatar" aria-label="Account menu">${esc((me.name || me.email)[0].toUpperCase())}</button>
      </div>
      <div class="menu" role="menu">
        <div class="who"><b>${esc(me.name)}</b><small>${esc(me.email)}</small></div>
        <a href="#/account">${icon("user")} Account and security</a>
        <a href="#/account/keys">${icon("key")} API keys</a>
        ${me.admin ? `<a href="#/server">${icon("server")} Server</a>` : ""}
        <button data-out>${icon("logout")} Sign out</button>
      </div>
    </nav><main></main>`;
  const nav = $(".nav"), menu = $(".menu"), sf = $(".nav-search"), si = $("input", sf);
  addEventListener("scroll", () => nav.classList.toggle("solid", scrollY > 30), { passive: true });
  $(".burger").onclick = () => nav.classList.toggle("open");
  $$(".nav-links a").forEach((a) => a.addEventListener("click", () => nav.classList.remove("open")));
  $(".avatar").onclick = (e) => { e.stopPropagation(); menu.classList.toggle("open"); };
  document.addEventListener("click", (e) => { if (!e.target.closest(".menu")) menu.classList.remove("open"); });
  menu.addEventListener("click", (e) => { if (e.target.closest("a")) menu.classList.remove("open"); });
  $("[data-out]").onclick = async () => { try { await api("/auth/logout", { method: "POST" }); } catch {} setToken(null); state.me = null; location.hash = "#/"; render(); };
  $("button", sf).onclick = () => { sf.classList.add("open"); si.focus(); };
  si.addEventListener("blur", () => { if (!si.value) sf.classList.remove("open"); });
  let t;
  si.addEventListener("input", () => { clearTimeout(t); t = setTimeout(() => { if (si.value.trim()) go(`#/search?q=${encodeURIComponent(si.value.trim())}`); }, 350); });
  sf.addEventListener("submit", (e) => { e.preventDefault(); if (si.value.trim()) go(`#/search?q=${encodeURIComponent(si.value.trim())}`); });
  document.addEventListener("keydown", (e) => {
    if (e.key === "/" && !e.target.closest("input, textarea, select") && !$(".player")) { e.preventDefault(); sf.classList.add("open"); si.focus(); }
  });
}

function setActive(page) {
  $$(".nav-links a").forEach((a) => a.classList.toggle("on", a.dataset.p === page));
  $(".nav")?.classList.toggle("solid", scrollY > 30 || !["", "title"].includes(page));
}

// ---------------------------------------------------------------------- cards and rows

function metaLine(c) {
  const bits = [];
  if (c.kind === "photo") return date(c.taken);
  if (c.kind === "video" && c.taken) bits.push(date(c.taken));
  else if (c.year) bits.push(c.year);
  if (c.duration) bits.push(dur(c.duration));
  if (c.genres?.[0]) bits.push(c.genres[0]);
  return bits.map(esc).join(" · ");
}

export function cardHTML(c, i = 0) {
  const accent = c.accent ? `--accent:${esc(c.accent)};` : "";
  const img = c.card ? `<img loading="lazy" decoding="async" src="${esc(m(c.card))}" alt="">` : `<div class="ph"><span>${esc(c.title)}</span></div>`;
  if (c.kind === "photo") {
    return `<a class="card photo rv" href="#/photos?open=${esc(c.id)}" data-photo="${esc(c.id)}" style="${accent}--d:${Math.min(i, 10) * 35}ms">${img}<span class="shine"></span></a>`;
  }
  const badges = [];
  if (!c.playable) badges.push(`<span class="chip gold">Preparing</span>`);
  if (c.res === "4K") badges.push(`<span class="chip">4K</span>`);
  if (c.hdr) badges.push(`<span class="chip violet">HDR</span>`);
  if (c.versions > 1) badges.push(`<span class="chip">${c.versions} versions</span>`);
  return `<a class="card rv" href="#/title/${esc(c.id)}" data-id="${esc(c.id)}" style="${accent}--d:${Math.min(i, 10) * 35}ms">
    ${img}<div class="flip"></div><span class="shine"></span>
    <div class="badges">${badges.join("")}</div>
    <div class="cap"><b>${esc(c.title)}</b><small>${metaLine(c)}</small></div>
    ${c.playable ? `<div class="hov"><button class="mini play" data-play="${esc(c.id)}" aria-label="Play ${esc(c.title)}">${icon("play")}</button></div>` : ""}
    ${c.progress > 0.01 && !c.finished ? `<div class="prog"><i style="width:${Math.min(100, c.progress * 100).toFixed(1)}%"></i></div>` : ""}
  </a>`;
}

export function wireCards(scope, cards) {
  const byId = Object.fromEntries(cards.map((c) => [c.id, c]));
  $$(".card[data-id]", scope).forEach((n) => {
    const c = byId[n.dataset.id];
    tilt(n, 4);
    if (c?.trick) flipbook(n, c.trick, m(c.trick.sprite));
  });
  scope.addEventListener("click", (e) => {
    const p = e.target.closest("[data-play]");
    if (p) { e.preventDefault(); e.stopPropagation(); go(`#/watch/${p.dataset.play}`); return; }
    const ph = e.target.closest("[data-photo]");
    if (ph) {
      e.preventDefault();
      const list = cards.filter((c) => c.kind === "photo");
      lightbox(list, list.findIndex((c) => c.id === ph.dataset.photo));
    }
  });
}

function rowHTML(row) {
  const photos = row.kind === "photo";
  const more = row.genre ? `<a href="#/movies?genre=${encodeURIComponent(row.genre)}">See all</a>` :
    row.id === "home-videos" ? `<a href="#/videos">See all</a>` : photos ? `<a href="#/photos">See all</a>` :
    row.id === "mylist" ? `<a href="#/list">See all</a>` : row.id === "new" ? `<a href="#/movies">See all</a>` : "";
  return `<section class="row" data-row="${esc(row.id)}"><div class="row-head"><h2>${esc(row.title)}</h2>${more}</div>
    <div class="rail-wrap"><button class="rail-btn l" aria-label="Scroll left" disabled>${icon("back")}</button>
    <div class="rail ${photos ? "photos" : ""}">${row.items.map(cardHTML).join("")}</div>
    <button class="rail-btn r" aria-label="Scroll right">${icon("back")}</button></div></section>`;
}

function wireRails(scope) {
  $$(".rail-wrap", scope).forEach((w) => {
    const rail = $(".rail", w), l = $(".rail-btn.l", w), r = $(".rail-btn.r", w);
    const upd = () => { l.disabled = rail.scrollLeft < 8; r.disabled = rail.scrollLeft + rail.clientWidth >= rail.scrollWidth - 8; };
    l.onclick = () => rail.scrollBy({ left: -rail.clientWidth * 0.85, behavior: reduced() ? "auto" : "smooth" });
    r.onclick = () => rail.scrollBy({ left: rail.clientWidth * 0.85, behavior: reduced() ? "auto" : "smooth" });
    rail.addEventListener("scroll", upd, { passive: true });
    requestAnimationFrame(upd);
  });
}

// ---------------------------------------------------------------------- home

async function homeView(main, my) {
  main.innerHTML = `<div class="hero"><div class="skel" style="position:absolute;inset:0;border-radius:0"></div></div>`;
  const data = await api("/home");
  if (my !== renderToken) return;
  const h = data.hero;
  if (!h && !data.rows.length) {
    main.innerHTML = `<div class="hero-empty"><div>${logo("big")}<h1 class="grad-text" style="font-size:clamp(40px,6vw,80px);letter-spacing:-.05em;margin:24px 0 8px">Nothing here yet</h1>
      <p class="muted" style="max-width:52ch;margin:0 auto 22px">${state.me.admin ? "Add a library folder on the Server page, or upload files. Surflex reads them, prepares them for streaming and learns what's in them." : "An admin hasn't added anything you can see yet."}</p>
      ${state.me.admin ? `<a class="btn surf big" href="#/server/libraries">${icon("server")} Set up libraries</a>` : ""}</div></div>`;
    return;
  }
  main.innerHTML = (h ? heroHTML(h) : "") + `<div class="rows ${h ? "" : "flat"}">${data.rows.map(rowHTML).join("")}</div>`;
  if (h) wireHero(main, h, my);
  const all = data.rows.flatMap((r) => r.items);
  wireCards(main, all);
  wireRails(main);
}

function heroHTML(h) {
  const meta = [h.year, dur(h.duration), h.res, h.genres?.slice(0, 2).join(", ")].filter(Boolean);
  const kicker = h.kind === "video" ? "Home video" : h.progress > 0.02 ? "Keep watching" : "Featured tonight";
  return `<section class="hero" style="--accent:${esc(h.accent || "#2ee6c5")}">
    <img class="hero-bg" src="${esc(m(h.backdrop))}" alt="">
    <div class="hero-body">
      <span class="kicker"><span class="bar"></span>${esc(kicker)}</span>
      <h1 id="hero-title">${esc(h.title)}</h1>
      <div class="meta">${meta.map((x, i) => `${i ? '<span class="dot"></span>' : ""}<span>${esc(x)}</span>`).join("")}${h.hdr ? '<span class="chip violet">HDR</span>' : ""}</div>
      ${h.overview ? `<p class="ov">${esc(h.overview)}</p>` : `<p class="ov"></p>`}
      <div class="acts">
        ${h.playable ? `<a class="btn primary big" href="#/watch/${esc(h.id)}" style="--glow:${esc(h.accent || "#2ee6c5")}">${icon("play")} ${h.progress > 0.02 ? "Resume" : "Play"}</a>` : ""}
        <a class="btn ghost big" href="#/title/${esc(h.id)}">${icon("info")} More info</a>
      </div>
    </div>
    <button class="icon-btn mute" aria-label="Unmute preview">${icon("mute")}</button>
  </section>`;
}

function wireHero(main, h, my) {
  const hero = $(".hero", main);
  splitIn($("#hero-title", hero));
  $$(".hero .btn", main).forEach((b) => magnetic(b, 0.12));
  const prefs = state.me.prefs || {};
  if (reduced() || prefs.previews === false || !h.playable) return;
  let video, hls, stopTimer, gone = false;
  const startTimer = setTimeout(async () => {
    if (gone || my !== renderToken || document.hidden) return;
    try {
      const p = await api(`/items/${h.id}/play`);
      if (gone) return;
      video = el(`<video class="hero-video" muted playsinline preload="auto"></video>`);
      hero.insertBefore(video, $(".hero-body", hero));
      const start = Math.max(0, (h.best_t || p.duration * 0.3) - 4);
      const native = video.canPlayType("application/vnd.apple.mpegurl");
      if (native) { video.src = p.hls + `#t=${start.toFixed(1)}`; }
      else {
        const Hls = await loadHls();
        if (!Hls?.isSupported()) return;
        hls = new Hls({ startPosition: start, capLevelToPlayerSize: true, maxBufferLength: 12 });
        hls.loadSource(p.hls);
        hls.attachMedia(video);
      }
      video.addEventListener("playing", () => hero.classList.add("previewing"), { once: true });
      await video.play().catch(() => {});
      stopTimer = setTimeout(() => { hero.classList.remove("previewing"); setTimeout(() => video?.pause(), 1200); }, 28000);
      const mute = $(".mute", hero);
      mute.onclick = () => { video.muted = !video.muted; mute.innerHTML = icon(video.muted ? "mute" : "vol"); };
    } catch {}
  }, 2600);
  const io = new IntersectionObserver(([e]) => { if (video) e.isIntersecting ? (hero.classList.contains("previewing") && video.play().catch(() => {})) : video.pause(); }, { threshold: 0.3 });
  io.observe(hero);
  heroCleanup = () => { gone = true; clearTimeout(startTimer); clearTimeout(stopTimer); io.disconnect(); hls?.destroy(); if (video) { video.pause(); video.removeAttribute("src"); video.load(); } };
}

// ---------------------------------------------------------------------- grids

async function gridView(main, kind, q, my) {
  const genre = q.get("genre") || "";
  const sort = q.get("sort") || (kind === "video" ? "taken" : "added");
  const [items, genres] = await Promise.all([
    api(`/browse?kind=${kind}&sort=${sort}${genre ? `&genre=${encodeURIComponent(genre)}` : ""}`),
    kind === "movie" ? api("/genres") : Promise.resolve([]),
  ]);
  if (my !== renderToken) return;
  const title = kind === "movie" ? (genre || "Movies") : "Home videos";
  const sorts = kind === "movie" ? [["added", "Recently added"], ["title", "A–Z"], ["year", "Year"], ["length", "Length"]]
    : [["taken", "Date"], ["added", "Recently added"], ["title", "A–Z"], ["length", "Length"]];
  main.innerHTML = `<div class="page">
    <div class="page-head"><h1 id="pt">${esc(title)}</h1><span class="muted">${items.length} ${kind === "movie" ? "titles" : "videos"}</span><span class="spacer"></span>
      <select id="sort" style="width:auto" aria-label="Sort">${sorts.map(([v, l]) => `<option value="${v}" ${v === sort ? "selected" : ""}>${l}</option>`).join("")}</select></div>
    ${genres.length ? `<div class="filters"><button class="pill ${genre ? "" : "on"}" data-g="">All</button>${genres.map((g) => `<button class="pill ${g.name === genre ? "on" : ""}" data-g="${esc(g.name)}">${esc(g.name)}<small>${g.count}</small></button>`).join("")}</div>` : ""}
    ${items.length ? `<div class="grid">${items.map(cardHTML).join("")}</div>` :
      `<div class="empty">${icon(kind === "movie" ? "film" : "video")}<h3>No ${kind === "movie" ? "movies" : "home videos"} yet</h3><p>Files show up here after the server finds them.</p></div>`}
  </div>`;
  scramble($("#pt", main), title);
  const base = kind === "movie" ? "#/movies" : "#/videos";
  const link = (g, s) => { const p = new URLSearchParams(); if (g) p.set("genre", g); if (s && s !== (kind === "video" ? "taken" : "added")) p.set("sort", s); const qs = p.toString(); return base + (qs ? "?" + qs : ""); };
  $$(".pill", main).forEach((b) => b.onclick = () => go(link(b.dataset.g, sort)));
  $("#sort", main).onchange = (e) => go(link(genre, e.target.value));
  wireCards(main, items);
}

async function listView(main, my) {
  const items = await api("/mylist");
  if (my !== renderToken) return;
  main.innerHTML = `<div class="page"><div class="page-head"><h1 id="pt">My list</h1></div>
    ${items.length ? `<div class="grid">${items.map(cardHTML).join("")}</div>` :
      `<div class="empty">${icon("plus")}<h3>Your list is empty</h3><p>Add things you want to watch from their page.</p><a class="btn ghost" href="#/movies">Browse movies</a></div>`}</div>`;
  scramble($("#pt", main), "My list");
  wireCards(main, items);
}

// ---------------------------------------------------------------------- photos

async function photosView(main, my) {
  const items = await api("/browse?kind=photo&sort=taken");
  if (my !== renderToken) return;
  if (!items.length) {
    main.innerHTML = `<div class="page"><div class="page-head"><h1>Photos</h1></div><div class="empty">${icon("image")}<h3>No photos yet</h3><p>Add a photos library on the Server page.</p></div></div>`;
    return;
  }
  const groups = new Map();
  for (const p of items) {
    const k = p.taken ? new Date(p.taken * 1000).toLocaleDateString(undefined, { month: "long", year: "numeric" }) : "Undated";
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(p);
  }
  let i = 0;
  main.innerHTML = `<div class="page"><div class="page-head"><h1 id="pt">Photos</h1><span class="muted">${items.length} photos</span><span class="spacer"></span>
    <a class="btn ghost sm" href="#/search">${icon("search")} Search what's in them</a></div>
    ${[...groups].map(([k, list]) => `<section class="month"><h3>${esc(k)}</h3><div class="pgrid">${list.map((p) => `<button data-i="${i++}" aria-label="Open photo"><img loading="lazy" decoding="async" src="${esc(m(p.card))}" alt=""></button>`).join("")}</div></section>`).join("")}</div>`;
  scramble($("#pt", main), "Photos");
  main.addEventListener("click", (e) => { const b = e.target.closest("[data-i]"); if (b) lightbox(items, +b.dataset.i); });
  const open = route().q.get("open");
  if (open) { const k = items.findIndex((p) => p.id === open); if (k >= 0) lightbox(items, k); }
}

function lightbox(items, i) {
  if (i < 0) return;
  const lb = el(`<div class="lightbox" role="dialog" aria-modal="true"><header><span class="grow"></span>
    <a class="icon-btn" data-dl title="Open the original" target="_blank" rel="noopener">${icon("link")}</a>
    <button class="icon-btn" data-x aria-label="Close">${icon("close")}</button></header>
    <div class="stagebox"><img alt=""><button class="icon-btn nav-l" aria-label="Previous">${icon("back")}</button><button class="icon-btn nav-r" aria-label="Next">${icon("next")}</button></div>
    <footer></footer></div>`);
  const img = $("img", lb), foot = $("footer", lb), head = $(".grow", lb);
  const show = async () => {
    const p = items[i];
    img.classList.remove("ok");
    img.src = m(`items/${p.id}/photo/large.webp`);
    head.innerHTML = `<b>${esc(date(p.taken) || p.title)}</b> <span class="muted">· ${i + 1} of ${items.length}</span>`;
    $("[data-dl]", lb).href = m(`items/${p.id}/file/original`);
    foot.innerHTML = (p.tags || []).map((t) => `<span class="chip surf">${esc(t)}</span>`).join("");
    try {
      const d = await api(`/items/${p.id}`);
      foot.innerHTML = [d.camera && `<span class="chip">${esc(d.camera)}</span>`, d.width && `<span class="chip">${d.width}×${d.height}</span>`,
        ...(d.tags || []).map((t) => `<span class="chip surf">${esc(t)}</span>`)].filter(Boolean).join("");
    } catch {}
  };
  const close = () => { lb.remove(); removeEventListener("keydown", key); };
  const step = (d) => { i = (i + d + items.length) % items.length; show(); };
  const key = (e) => { if (e.key === "Escape") close(); if (e.key === "ArrowLeft") step(-1); if (e.key === "ArrowRight") step(1); };
  lb.addEventListener("click", (e) => {
    if (e.target.closest("[data-x]") || e.target === lb || e.target.classList.contains("stagebox")) close();
    if (e.target.closest(".nav-l")) step(-1);
    if (e.target.closest(".nav-r")) step(1);
  });
  addEventListener("keydown", key);
  document.body.append(lb);
  show();
}

// ---------------------------------------------------------------------- search

const IDEAS = ["a car at night", "rain", "beach", "birthday cake", "get busy living", "snow", "dog", "fireworks"];

async function searchView(main, q, my) {
  main.innerHTML = `<div class="page"><div class="page-head"><h1 id="pt">Search</h1></div>
    <form class="search-big" role="search">${icon("search")}<input type="search" id="q" value="${esc(q)}" placeholder="A title, a line someone says, or what's on screen" autocomplete="off"></form>
    <div class="search-hint">Try ${IDEAS.map((x) => `<button data-q="${esc(x)}">${esc(x)}</button>`).join("")}</div>
    <div id="res"></div></div>`;
  scramble($("#pt", main), "Search");
  const input = $("#q", main), res = $("#res", main);
  let t, ctrl;
  const run = async (v) => {
    history.replaceState(null, "", `#/search${v ? `?q=${encodeURIComponent(v)}` : ""}`);
    if (!v.trim()) { res.innerHTML = ""; return; }
    ctrl?.abort(); ctrl = new AbortController();
    res.innerHTML = `<div class="loading" style="min-height:30vh"></div>`;
    try {
      const r = await api(`/search?q=${encodeURIComponent(v)}`, { signal: ctrl.signal });
      res.innerHTML = resultsHTML(r);
      wireCards(res, [...r.titles, ...r.photos, ...r.lines.map((l) => l.item)]);
      res.onclick = (e) => {
        const s = e.target.closest("[data-seek]");
        if (s) go(`#/watch/${s.dataset.item}?t=${s.dataset.seek}`);
      };
      reveal(res);
    } catch (e) { if (e.name !== "AbortError") res.innerHTML = `<div class="empty"><p>${esc(e.message)}</p></div>`; }
  };
  input.addEventListener("input", () => { clearTimeout(t); t = setTimeout(() => run(input.value), 280); });
  $("form", main).onsubmit = (e) => { e.preventDefault(); run(input.value); };
  $$("[data-q]", main).forEach((b) => b.onclick = () => { input.value = b.dataset.q; run(b.dataset.q); });
  input.focus();
  if (q) run(q);
}

function highlight(text, q) {
  const words = q.toLowerCase().match(/\w+/g) || [];
  let out = esc(text);
  for (const w of words) out = out.replace(new RegExp(`\\b(${w.replace(/[^\w]/g, "")})`, "gi"), "<mark>$1</mark>");
  return out;
}

function resultsHTML(r) {
  const parts = [];
  if (r.titles.length) parts.push(`<section class="sect"><h2>${icon("film")} Titles <small>${r.titles.length}</small></h2><div class="grid">${r.titles.map(cardHTML).join("")}</div></section>`);
  if (r.lines.length) parts.push(`<section class="sect"><h2>${icon("mic")} Said on screen <small>from subtitles and speech recognition</small></h2>
    ${r.lines.map((l) => `<div class="said rv">${cardHTML(l.item)}<div class="lines">${l.hits.map((h) => `<button class="line" data-item="${esc(l.item.id)}" data-seek="${h.t}"><time>${clock(h.t)}</time><span>${highlight(h.text, r.q)}</span></button>`).join("")}</div></div>`).join("")}</section>`);
  if (r.scenes.length) parts.push(`<section class="sect"><h2>${icon("eye")} Scenes that look like “${esc(r.q)}” <small>matched by the picture, not the words</small></h2>
    <div class="grid">${r.scenes.map((s, i) => `<button class="scene rv" style="--d:${i * 30}ms" data-item="${esc(s.item_id)}" data-seek="${s.t}"><img loading="lazy" src="${esc(m(s.thumb))}" alt=""><span>${esc(s.title)} · ${clock(s.t)}</span><div class="play-ic">${icon("play")}</div></button>`).join("")}</div></section>`);
  if (r.photos.length) parts.push(`<section class="sect"><h2>${icon("image")} Photos <small>${r.photos.length}</small></h2><div class="rail photos" style="padding-left:0">${r.photos.map(cardHTML).join("")}</div></section>`);
  return parts.join("") || `<div class="empty">${icon("search")}<h3>Nothing matched “${esc(r.q)}”</h3><p>Search looks at titles, plots, what's said, and what's in the pictures.</p></div>`;
}

// ---------------------------------------------------------------------- title page

async function titleView(main, id, my) {
  const d = await api(`/items/${id}`);
  if (my !== renderToken && !location.hash.startsWith("#/watch")) return;
  const res = [d.year, dur(d.duration), d.res, d.edition].filter(Boolean);
  const pos = d.position && d.duration ? d.position / d.duration : 0;
  const resume = pos > 0.01 && !d.finished;
  const aud = d.audio?.map((a) => a.label).filter((v, i, s) => s.indexOf(v) === i) || [];
  const subs = d.subs?.map((s) => s.label) || [];
  const src = { ai: "Written by Surflex's local AI from the dialogue and pictures.", tmdb: "From The Movie Database.", user: "" }[d.overview_src] || "";
  const back = d.backdrop ? m(d.backdrop) : "";
  main.innerHTML = `<div class="title-page">
    <section class="title-top" style="--accent:${esc(d.accent || "#2ee6c5")}">${back ? `<img src="${esc(back)}" alt="">` : ""}
      <div class="title-body">
        <span class="kicker"><span class="bar"></span>${d.kind === "movie" ? "Movie" : "Home video"}${d.mood ? ` · ${esc(d.mood)}` : ""}</span>
        <h1 id="tt">${esc(d.title)}</h1>
        <div class="meta">${res.map((x) => `<span class="chip">${esc(x)}</span>`).join("")}${d.hdr ? '<span class="chip violet">HDR</span>' : ""}
          ${d.genres.map((g) => `<a class="chip surf" href="#/movies?genre=${encodeURIComponent(g)}">${esc(g)}</a>`).join("")}${d.maturity ? `<span class="chip">${esc({ all: "All ages", teen: "13+", adult: "18+" }[d.maturity] || d.maturity)}</span>` : ""}</div>
        ${d.overview ? `<p class="ov">${esc(d.overview)}</p>${src ? `<div class="ai-note">${icon(d.overview_src === "ai" ? "sparkle" : "info")}${esc(src)}</div>` : ""}` : ""}
        <div class="title-acts">
          ${d.playable ? `<a class="btn primary big" href="#/watch/${esc(d.id)}" style="--glow:${esc(d.accent || "#2ee6c5")}">${icon("play")} ${resume ? `Resume · ${clock(d.duration - d.position)} left` : "Play"}</a>`
            : `<span class="btn ghost big" aria-disabled="true">${d.status === "error" ? "Couldn't prepare this file" : "Preparing for streaming…"}</span>`}
          ${resume ? `<a class="btn ghost big" href="#/watch/${esc(d.id)}?t=0">${icon("refresh")} Start over</a>` : ""}
          <button class="icon-btn ${d.in_list ? "on" : ""}" id="mylist" aria-label="${d.in_list ? "Remove from my list" : "Add to my list"}" title="My list">${icon(d.in_list ? "check" : "plus")}</button>
          <button class="icon-btn ${d.rating > 0 ? "on" : ""}" data-rate="1" aria-label="I like this" title="I like this">${icon("up")}</button>
          <button class="icon-btn ${d.rating < 0 ? "on" : ""}" data-rate="-1" aria-label="Not for me" title="Not for me">${icon("down")}</button>
          ${state.me.admin ? `<button class="icon-btn" id="edit" aria-label="Edit details" title="Edit details">${icon("edit")}</button>` : ""}
        </div>
        ${resume ? `<div class="resume-bar"><i style="width:${(pos * 100).toFixed(1)}%"></i></div>` : ""}
      </div>
    </section>
    <section class="title-main">
      <div>
        ${d.versions.length > 1 ? `<h2>Versions</h2><div class="versions">${d.versions.map((v) => `<a class="pill ${v.current ? "on" : ""}" href="#/title/${esc(v.id)}">${esc(v.edition)} ${v.res ? `<small>${esc(v.res)}</small>` : ""}</a>`).join("")}</div>` : ""}
        ${d.scenes.length ? `<h2>Scenes</h2><div class="scenes">${d.scenes.map((s) => `<button class="scene" data-seek="${s.t}"><img loading="lazy" src="${esc(m(s.thumb))}" alt=""><span>${clock(s.t)}</span><div class="play-ic">${icon("play")}</div></button>`).join("")}</div>` : ""}
        ${d.kind !== "photo" ? `<h2>Find a moment</h2>
          <form class="inside"><input type="search" placeholder="A line someone says, or what's on screen" aria-label="Search inside this title"><button class="btn ghost">${icon("search")} Find</button></form>
          <div id="inside"></div>` : ""}
        ${d.similar.length ? `<h2>More like this</h2><div class="grid" id="sim">${d.similar.map(cardHTML).join("")}</div>` : ""}
      </div>
      <aside class="facts">
        <dl>
          ${aud.length ? `<div><dt>Audio</dt><dd>${aud.map(esc).join(", ")}</dd></div>` : ""}
          ${subs.length ? `<div><dt>Subtitles</dt><dd>${subs.map(esc).join(", ")}</dd></div>` : ""}
          ${d.people.length ? `<div><dt>Cast and crew</dt><dd>${d.people.map((p) => esc(p.name) + (p.role === "Director" ? " (director)" : "")).join(", ")}</dd></div>` : ""}
          ${d.tags.length ? `<div><dt>On screen</dt><dd>${d.tags.map((t) => `<a class="chip" href="#/search?q=${encodeURIComponent(t)}">${esc(t)}</a>`).join(" ")}</dd></div>` : ""}
          ${d.keywords.length ? `<div><dt>Keywords</dt><dd>${d.keywords.map(esc).join(", ")}</dd></div>` : ""}
          ${d.taken && d.kind === "video" ? `<div><dt>Recorded</dt><dd>${esc(date(d.taken))}</dd></div>` : ""}
          ${d.vcodec ? `<div><dt>File</dt><dd>${esc((d.vcodec || "").toUpperCase())}${d.width ? ` · ${d.width}×${d.height}` : ""}${d.size ? ` · ${esc(bytesSafe(d.size))}` : ""}</dd></div>` : ""}
          ${d.path_name ? `<div><dt>On disk</dt><dd style="word-break:break-all">${esc(d.path_name)}</dd></div>` : ""}
        </dl>
        ${state.me.admin ? `<div class="pipeline">${d.pipeline.map((p) => `<div class="stage ${esc(p.state)}" title="${esc(p.error || p.note || "")}"><span class="dot"></span><span>${esc(p.label)}<br><small>${esc(p.error ? "Failed: " + p.error : p.note || p.state)}</small></span>
          ${["failed", "done", "skipped"].includes(p.state) ? `<button class="btn sm ghost" data-redo="${esc(p.stage)}">Redo</button>` : p.state === "running" ? `<small>${Math.round((p.progress || 0) * 100)}%</small>` : ""}</div>`).join("")}</div>` : ""}
      </aside>
    </section></div>`;
  splitIn($("#tt", main));
  if ($("#sim", main)) wireCards($("#sim", main), d.similar);
  main.addEventListener("click", async (e) => {
    const s = e.target.closest("[data-seek]");
    if (s) return go(`#/watch/${s.dataset.item || d.id}?t=${s.dataset.seek}`);
    const rate = e.target.closest("[data-rate]");
    if (rate) {
      const v = +rate.dataset.rate, nv = d.rating === v ? 0 : v;
      await api(`/items/${d.id}/rating`, { method: "PUT", body: { value: nv } });
      d.rating = nv;
      $$("[data-rate]", main).forEach((b) => b.classList.toggle("on", +b.dataset.rate === nv));
      toast(nv > 0 ? "Noted. You'll see more like this." : nv < 0 ? "Got it. Fewer like this." : "Rating removed");
    }
    const redo = e.target.closest("[data-redo]");
    if (redo) { await api(`/items/${d.id}/reprocess`, { method: "POST", body: { stage: redo.dataset.redo } }); toast("Queued"); setTimeout(() => render(), 600); }
  });
  $("#mylist", main).onclick = async (e) => {
    const b = e.currentTarget;
    d.in_list = !d.in_list;
    await api(`/items/${d.id}/mylist`, { method: d.in_list ? "PUT" : "DELETE" });
    b.classList.toggle("on", d.in_list);
    b.innerHTML = icon(d.in_list ? "check" : "plus");
    toast(d.in_list ? "Added to my list" : "Removed from my list");
  };
  $("#edit", main)?.addEventListener("click", () => editDetails(d));
  const form = $(".inside", main);
  if (form) form.onsubmit = async (e) => {
    e.preventDefault();
    const q = $("input", form).value.trim();
    const box = $("#inside", main);
    if (!q) { box.innerHTML = ""; return; }
    box.innerHTML = `<div class="loading" style="min-height:120px"></div>`;
    const r = await api(`/search?q=${encodeURIComponent(q)}&item=${d.id}`);
    const lines = r.lines[0]?.hits || [];
    box.innerHTML = (lines.length ? `<div class="lines">${lines.map((h) => `<button class="line" data-seek="${h.t}"><time>${clock(h.t)}</time><span>${highlight(h.text, q)}</span></button>`).join("")}</div>` : "")
      + (r.scenes.length ? `<div class="scenes" style="margin-top:12px">${r.scenes.map((s) => `<button class="scene" data-seek="${s.t}"><img src="${esc(m(s.thumb))}" alt=""><span>${clock(s.t)}</span><div class="play-ic">${icon("play")}</div></button>`).join("")}</div>` : "")
      || `<p class="muted">Nothing found for “${esc(q)}” in this one.</p>`;
  };
  if (state.me.admin && d.pipeline.some((p) => p.state === "running" || p.state === "queued")) {
    const t = setTimeout(() => { if (route().parts[1] === d.id && route().parts[0] === "title") render(); }, 8000);
    addEventListener("hashchange", () => clearTimeout(t), { once: true });
  }
}

const bytesSafe = (n) => { const u = ["B", "KB", "MB", "GB", "TB"]; let i = 0; while (n >= 1024 && i < 4) { n /= 1024; i++; } return `${n.toFixed(i > 2 ? 1 : 0)} ${u[i]}`; };

async function editDetails(d) {
  const all = ["Action", "Adventure", "Animation", "Comedy", "Crime", "Documentary", "Drama", "Family", "Fantasy", "History", "Horror", "Music", "Mystery", "Romance", "Sci-Fi", "Thriller", "War", "Western"];
  const v = await dialog({
    title: "Edit details", wide: true,
    body: `<label class="field"><span>Title</span><input type="text" id="e-title" value="${esc(d.title)}"></label>
      <div class="two"><label class="field"><span>Year</span><input type="number" id="e-year" value="${esc(d.year || "")}"></label>
      <label class="field"><span>Kind</span><select id="e-kind"><option value="movie" ${d.kind === "movie" ? "selected" : ""}>Movie</option><option value="video" ${d.kind === "video" ? "selected" : ""}>Home video</option></select></label></div>
      <label class="field"><span>Overview</span><textarea id="e-ov">${esc(d.overview || "")}</textarea></label>
      <div class="field"><span>Genres</span><div class="filters" style="margin:0">${all.map((g) => `<button type="button" class="pill ${d.genres.includes(g) ? "on" : ""}" data-gg="${g}">${g}</button>`).join("")}</div></div>
      <small class="muted">What you change here is kept: rescans and the AI won't overwrite it.</small>`,
    onOpen: (box) => box.addEventListener("click", (e) => { const b = e.target.closest("[data-gg]"); if (b) b.classList.toggle("on"); }),
    actions: [{ label: "Cancel", result: null }, { label: "Save", value: (box) => ({
      title: $("#e-title", box).value, year: parseInt($("#e-year", box).value) || 0, overview: $("#e-ov", box).value,
      kind: $("#e-kind", box).value, genres: $$("[data-gg].on", box).map((b) => b.dataset.gg) }) }],
  });
  if (!v) return;
  try { await api(`/items/${d.id}`, { method: "PATCH", body: v }); toast("Saved"); render(); }
  catch (e) { toast(e.message, "bad"); }
}

export { render };
