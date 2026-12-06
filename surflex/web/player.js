// The player: HLS (native in Safari and the Mac app, hls.js elsewhere), audio track and subtitle
// switching, scrub thumbnails, resume, keyboard shortcuts and progress saving.
import { api, m } from "./api.js";
import { $, $$, clock, el, esc, icon, toast } from "./ui.js";

let hlsPromise = null;
export function loadHls() {
  if (window.Hls) return Promise.resolve(window.Hls);
  hlsPromise ||= new Promise((resolve) => {
    const s = document.createElement("script");
    s.src = "vendor/hls.min.js";
    s.onload = () => resolve(window.Hls);
    s.onerror = () => resolve(null);
    document.head.append(s);
  });
  return hlsPromise;
}

let current = null;

export function closePlayer() {
  current?.destroy();
  current = null;
}

export async function openPlayer(id, { t = null, onClose } = {}) {
  if (current?.id === id) { if (t != null) current.seek(t); return; }
  closePlayer();
  let p;
  try { p = await api(`/items/${id}/play`); }
  catch (e) { toast(e.message, "bad"); onClose?.(); return; }
  current = new Player(p, t, onClose);
}

const PREF = "surflex.player";
const prefs = () => { try { return JSON.parse(localStorage.getItem(PREF) || "{}"); } catch { return {}; } };
const savePrefs = (o) => localStorage.setItem(PREF, JSON.stringify({ ...prefs(), ...o }));

class Player {
  constructor(p, t, onClose) {
    this.p = p;
    this.id = p.id;
    this.onClose = onClose;
    this.started = false;
    this.lastSave = 0;
    this.subIndex = -1;
    this.cues = [];
    this.root = el(`<div class="player paused ui" role="region" aria-label="Video player">
      <video playsinline preload="auto"></video>
      <div class="shade"></div>
      <div class="cues" aria-live="off"></div>
      <div class="p-spin"></div>
      <div class="p-center">${icon("play")}</div>
      <div class="p-top">
        <button class="icon-btn" data-act="close" aria-label="Back">${icon("back")}</button>
        <div class="p-title">${p.series ? `<b>${esc(p.series)}</b><small>S${esc(p.season ?? 1)} E${esc(p.episode ?? "")} · ${esc(p.title)}</small>`
          : `<b>${esc(p.title)}</b><small>${esc(p.year || "")}</small>`}</div>
      </div>
      <div class="p-bottom">
        <div class="scrub" role="slider" aria-label="Seek" tabindex="0">
          <div class="track"><div class="buf"></div><div class="fill"></div><div class="knob"></div></div>
          <div class="tip"><div class="thumb"></div><span>0:00</span></div>
        </div>
        <div class="p-ctrls">
          <button class="icon-btn" data-act="play" aria-label="Play">${icon("play")}</button>
          <button class="icon-btn" data-act="back" aria-label="Back 10 seconds">${icon("back10")}</button>
          <button class="icon-btn" data-act="fwd" aria-label="Forward 10 seconds">${icon("fwd10")}</button>
          <div class="vol"><button class="icon-btn" data-act="mute" aria-label="Mute">${icon("vol")}</button><input type="range" min="0" max="1" step="0.02" aria-label="Volume"></div>
          <span class="time">0:00 / ${clock(p.duration)}</span>
          <span class="grow"></span>
          ${p.next ? `<button class="btn sm ghost p-next" data-act="next" title="Next episode (N)">Next episode ${icon("fwd10")}</button>` : ""}
          <button class="icon-btn p-q hidden" data-act="quality" aria-label="Quality" title="Quality"><span class="q-label">Auto</span></button>
          <button class="icon-btn p-q p-a hidden" data-act="audio" aria-label="Audio language" title="Audio language (A)">${icon("lang")}<span class="a-label"></span></button>
          <button class="icon-btn" data-act="speed" aria-label="Speed" title="Speed">${icon("speed")}</button>
          <button class="icon-btn" data-act="tracks" aria-label="Subtitles" title="Subtitles (C)">${icon("cc")}</button>
          <button class="icon-btn hide-sm" data-act="pip" aria-label="Picture in picture" title="Picture in picture">${icon("pip")}</button>
          <button class="icon-btn" data-act="full" aria-label="Full screen" title="Full screen (F)">${icon("full")}</button>
        </div>
      </div>
      <div class="p-panel" role="menu"></div>
    </div>`);
    document.body.append(this.root);
    document.body.style.overflow = "hidden";
    this.v = $("video", this.root);
    this.v.volume = prefs().volume ?? 1;
    this.v.muted = !!prefs().muted;
    $(".vol input", this.root).value = this.v.volume;
    if (!document.pictureInPictureEnabled) $("[data-act=pip]", this.root).remove();
    this.bind();
    this.load(t != null ? t : p.resume || 0);
    this.loadSubs();
  }

  async load(start) {
    const v = this.v, p = this.p;
    this.startAt = start;
    // hls.js wherever the browser has Media Source, so there's a Quality menu and audio tracks everywhere (Chrome
    // now also plays HLS natively, but then there's no quality choice and no audio tracks). The browser's own
    // HLS is the fallback: iPhones, and files hls.js can't decode here (HEVC with no H.264 versions yet).
    const canNative = !!v.canPlayType("application/vnd.apple.mpegurl");
    // Safari and the Mac app decode HEVC (10-bit especially) in their own HLS player but not through Media
    // Source: there hls.js runs the clock and the sound over a black picture. HEVC titles use the native player
    // there, with the Quality menu switching between single-version playlists.
    const appleWebKit = /Apple/.test(navigator.vendor || "");
    if (canNative && appleWebKit && /hvc|hev/i.test(p.codec || "") && p.video !== "h264") return this.playNative(start);
    const Hls = await loadHls();
    if (!Hls || !Hls.isSupported()) {
      if (canNative) return this.playNative(start);
      this.fail("This browser can't play streaming video. Try Safari, Chrome or the Surflex Mac app.");
      return;
    }
    // startLevel -1 picks the first version from a bandwidth estimate, then hls.js keeps adjusting to the
    // network, stepping down to the low-speed versions when it slows and back up when it recovers.
    this.hls = new Hls({ startPosition: start > 1 ? start : -1, maxBufferLength: 40, maxMaxBufferLength: 120, enableWorker: true,
      startLevel: -1, abrEwmaDefaultEstimate: 3_000_000, capLevelToPlayerSize: true });
    this.hls.on(Hls.Events.MANIFEST_PARSED, () => this.setupQuality());
    this.hls.on(Hls.Events.LEVEL_SWITCHED, () => this.showQuality());
    this.hls.on(Hls.Events.ERROR, (_, data) => {
      if (!data.fatal) return;
      const codecs = data.details === "manifestIncompatibleCodecsError" || data.details === "bufferAddCodecError" || data.details === "bufferIncompatibleCodecsError";
      if (canNative && (codecs || (data.type === Hls.ErrorTypes.MEDIA_ERROR && this.recovered))) {
        const at = v.currentTime > 1 ? v.currentTime : start;
        this.hls.destroy(); this.hls = null;
        $(".p-q:not(.p-a)", this.root).classList.add("hidden");
        return this.playNative(at);
      }
      if (data.type === Hls.ErrorTypes.MEDIA_ERROR && !this.recovered) { this.recovered = true; this.hls.recoverMediaError(); return; }
      if (data.details === "manifestParsingError" || data.details === "manifestLoadError") return this.fail("The stream couldn't be loaded. The link may have expired: reopen the title.");
      if (/hvc|hev/i.test(p.codec || "") && !(p.versions || []).length) return this.fail("This video is HEVC (H.265) and this browser can't decode it. Open it in Safari or the Surflex Mac app, or ask an admin to set SURFLEX_HEVC=h264.");
      this.fail("Playback stopped: " + (data.details || "unknown error"));
    });
    this.hls.on(Hls.Events.AUDIO_TRACKS_UPDATED, () => this.setupAudio());
    this.hls.on(Hls.Events.AUDIO_TRACK_SWITCHED, () => this.showAudio());
    this.hls.loadSource(p.hls);
    this.hls.attachMedia(v);
    // Safari: Media Source can't be sent to AirPlay, but an HLS alternative can
    if (canNative && window.WebKitPlaybackTargetAvailabilityEvent) {
      v.disableRemotePlayback = false;
      v.append(el(`<source type="application/x-mpegURL" src="${esc(p.hls)}">`));
    }
    if (start > 30) this.notice(`Resuming at ${clock(start)}`, "Start over", () => this.seek(0));
    v.play().catch(() => this.root.classList.add("paused"));
  }

  playNative(start) {
    const v = this.v;
    this.native = true;
    this.audioDone = false;
    v.querySelector("source")?.remove();
    v.removeAttribute("src");
    // pick the version the viewer chose last time (Auto unless they picked one)
    const lv = this.nativeLevels(), want = prefs().quality;
    this.nq = "auto";
    if (lv.length > 1 && want && want !== "auto") this.nq = (want === "original" ? lv[0] : lv.find((l) => l.height && l.height <= +want))?.key || "auto";
    if (lv.length > 1) $(".p-q:not(.p-a)", this.root).classList.remove("hidden");
    this.showQuality();
    v.src = this.nativeSrc(this.nq);
    v.addEventListener("loadedmetadata", () => { if (start > 1) v.currentTime = start; this.setupAudio(); }, { once: true });
    v.audioTracks?.addEventListener?.("addtrack", () => { this.audioDone = false; this.setupAudio(); });
    v.audioTracks?.addEventListener?.("change", () => this.showAudio());
    v.play().catch(() => this.root.classList.add("paused"));
  }

  fail(msg) {
    this.root.querySelector(".p-end")?.remove();
    this.root.append(el(`<div class="p-end"><div><h2 style="letter-spacing:-.03em">Can't play this here</h2><p class="muted" style="max-width:52ch">${esc(msg)}</p><button class="btn ghost" data-act="close">Back</button></div></div>`));
  }

  // ------------------------------------------------------------------ quality (hls.js only; Safari picks on its own)

  // Safari's own HLS picks versions by itself; to choose one, load a playlist with only that version.
  nativeLevels() {
    const vs = [...(this.p.versions || [])].sort((a, b) => b.height - a.height);
    return vs.length ? [{ key: "orig", name: "Original" }, ...vs.map((x) => ({ key: `q${x.height}`, name: `${x.height}p`, height: x.height }))] : [];
  }

  nativeSrc(key) {
    return key && key !== "auto" ? this.p.hls + (this.p.hls.includes("?") ? "&" : "?") + "v=" + key : this.p.hls;
  }

  setNativeQuality(key) {
    const v = this.v, t = v.currentTime, paused = v.paused;
    this.nq = key;
    const l = this.nativeLevels().find((x) => x.key === key);
    savePrefs({ quality: key === "auto" ? "auto" : key === "orig" ? "original" : String(l?.height || "auto") });
    v.addEventListener("loadedmetadata", () => {
      v.currentTime = t;
      this.audioDone = false;
      this.setupAudio();
      if (!paused) v.play().catch(() => {});
    }, { once: true });
    v.src = this.nativeSrc(key);
    this.showQuality();
  }

  levels() {
    if (!this.hls) return [];
    return this.hls.levels.map((l, i) => ({ i, height: Math.min(l.height || 0, l.width || 1e9), original: /\/v\/index\.m3u8/.test((Array.isArray(l.url) ? l.url[0] : l.url) || l.uri || ""), bitrate: l.bitrate }))
      .sort((a, b) => b.height - a.height || b.bitrate - a.bitrate);
  }

  setupQuality() {
    const ls = this.levels();
    if (ls.length < 2) return;
    $(".p-q", this.root).classList.remove("hidden");
    const want = prefs().quality;
    if (want && want !== "auto") {
      const pick = ls.find((l) => (want === "original" ? l.original : l.height <= +want));
      if (pick) this.hls.currentLevel = pick.i;
    }
    this.showQuality();
  }

  qName(l) { return l.original ? `Original${l.height ? ` · ${l.height}p` : ""}` : `${l.height}p`; }

  showQuality() {
    const b = $(".p-q .q-label", this.root);
    if (b && !this.hls && this.native) {
      b.textContent = this.nq === "auto" ? "Auto" : this.nativeLevels().find((l) => l.key === this.nq)?.name || "Auto";
      return;
    }
    if (!b || !this.hls) return;
    const cur = this.levels().find((l) => l.i === this.hls.currentLevel);
    const auto = this.hls.autoLevelEnabled;
    b.textContent = auto ? (cur ? `Auto · ${cur.original ? "HD" : cur.height + "p"}` : "Auto") : (cur ? (cur.original ? "Original" : `${cur.height}p`) : "Auto");
  }

  setQuality(v) {
    if (!this.hls) return this.native && this.setNativeQuality(v);
    if (v === "auto") { this.hls.currentLevel = -1; savePrefs({ quality: "auto" }); }
    else {
      const l = this.levels().find((x) => x.i === +v);
      this.hls.currentLevel = +v;
      savePrefs({ quality: l?.original ? "original" : String(l?.height || "auto") });
    }
    this.showQuality();
  }

  // ------------------------------------------------------------------ tracks

  audioTracks() {
    if (this.hls) return this.hls.audioTracks.map((t, i) => ({ i, label: t.name || t.lang || `Track ${i + 1}`, lang: t.lang || "", on: i === this.hls.audioTrack }));
    const at = this.v.audioTracks;
    if (!at) return [];
    return [...at].map((t, i) => ({ i, label: t.label || t.language || `Track ${i + 1}`, lang: t.language || "", on: t.enabled }));
  }

  setAudio(i) {
    if (this.hls) this.hls.audioTrack = i;
    else if (this.v.audioTracks) [...this.v.audioTracks].forEach((t, k) => { t.enabled = k === i; });
    const label = this.audioTracks()[i]?.label;
    if (label) savePrefs({ audio: label.split(" ")[0] });
    this.showAudio();
  }

  showAudio() {
    const b = $(".p-a", this.root);
    if (!b) return;
    const tracks = this.audioTracks();
    b.classList.toggle("hidden", tracks.length < 2);
    const cur = tracks.find((t) => t.on) || tracks[0];
    const word = cur ? cur.label.split(/[ (·,]/)[0] : "";
    $(".a-label", b).textContent = word.length <= 10 ? word : (cur.lang || word).slice(0, 3).toUpperCase();
  }

  cycleAudio() {
    const tracks = this.audioTracks();
    if (tracks.length < 2) return toast("This one has a single audio track");
    const cur = tracks.findIndex((t) => t.on);
    const next = tracks[(cur + 1) % tracks.length];
    this.setAudio(next.i);
    toast(`Audio: ${next.label}`);
  }

  setupAudio() {
    if (this.audioDone) return;
    const want = prefs().audio || this.p.audio?.find((a) => a.default)?.label;
    const tracks = this.audioTracks();
    if (!tracks.length) return;
    this.audioDone = true;
    const k = tracks.findIndex((t) => want && t.label.startsWith(want));
    if (k >= 0 && !tracks[k].on) this.setAudio(k);
    this.showAudio();
  }

  async loadSubs() {
    const list = this.p.subs || [];
    const want = prefs().subs;
    const k = want ? list.findIndex((s) => s.label === want || s.lang === want) : -1;
    if (k >= 0) this.setSub(k, false);
  }

  async setSub(i, remember = true) {
    this.subIndex = i;
    this.cues = [];
    $(".cues", this.root).innerHTML = "";
    if (remember) savePrefs({ subs: i >= 0 ? this.p.subs[i].label : "" });
    if (i < 0) return;
    try {
      const r = await fetch(this.p.subs[i].url);
      this.cues = parseVtt(await r.text());
    } catch { toast("Couldn't load those subtitles", "bad"); }
  }

  drawCues() {
    const box = $(".cues", this.root);
    if (!this.cues.length) { if (box.innerHTML) box.innerHTML = ""; return; }
    const t = this.v.currentTime;
    const on = this.cues.filter((c) => c[0] <= t && t <= c[1]).map((c) => c[2]);
    const text = on.join("\n");
    if (box.dataset.t !== text) { box.dataset.t = text; box.innerHTML = text ? `<span>${esc(text)}</span>` : ""; }
  }

  panel(kind) {
    const pn = $(".p-panel", this.root);
    if (pn.classList.contains("open") && pn.dataset.kind === kind) { pn.classList.remove("open"); return; }
    pn.dataset.kind = kind;
    if (kind === "quality" && !this.hls) {
      pn.innerHTML = `<h4>Quality</h4><button class="${this.nq === "auto" ? "on" : ""}" data-q="auto">${icon("check")} Auto <small class="muted">adjusts to your connection</small></button>`
        + this.nativeLevels().map((l) => `<button class="${l.key === this.nq ? "on" : ""}" data-q="${l.key}">${icon("check")} ${esc(l.name)}</button>`).join("");
    } else if (kind === "quality") {
      const auto = this.hls?.autoLevelEnabled;
      pn.innerHTML = `<h4>Quality</h4><button class="${auto ? "on" : ""}" data-q="auto">${icon("check")} Auto <small class="muted">adjusts to your connection</small></button>`
        + this.levels().map((l) => `<button class="${!auto && l.i === this.hls.currentLevel ? "on" : ""}" data-q="${l.i}">${icon("check")} ${esc(this.qName(l))} <small class="muted">${(l.bitrate / 1e6).toFixed(1)} Mbps</small></button>`).join("");
    } else if (kind === "speed") {
      const r = this.v.playbackRate;
      pn.innerHTML = `<h4>Speed</h4>` + [0.75, 1, 1.25, 1.5, 2].map((s) => `<button class="${s === r ? "on" : ""}" data-speed="${s}">${icon("check")} ${s === 1 ? "Normal" : s + "×"}</button>`).join("");
    } else if (kind === "audio") {
      pn.innerHTML = `<h4>Audio</h4>` + this.audioTracks().map((a) => `<button class="${a.on ? "on" : ""}" data-aud="${a.i}">${icon("check")} ${esc(a.label)}</button>`).join("");
    } else {
      pn.innerHTML = `<h4>Subtitles</h4><button class="${this.subIndex < 0 ? "on" : ""}" data-sub="-1">${icon("check")} Off</button>`
        + (this.p.subs || []).map((s, i) => `<button class="${i === this.subIndex ? "on" : ""}" data-sub="${i}">${icon("check")} ${esc(s.label)}${s.forced ? " (forced)" : ""}${s.sdh ? " (SDH)" : ""}</button>`).join("")
        + (!(this.p.subs || []).length ? `<p class="muted" style="padding:4px 10px;margin:0;font-size:13px">None yet. Surflex writes subtitles with speech recognition when a file has none.</p>` : "");
    }
    pn.classList.add("open");
  }

  // ------------------------------------------------------------------ controls

  bind() {
    const v = this.v, r = this.root;
    const scrub = $(".scrub", r), fill = $(".fill", r), buf = $(".buf", r), knob = $(".knob", r), tip = $(".tip", r);
    const timeEl = $(".time", r), center = $(".p-center", r);
    const D = () => v.duration && isFinite(v.duration) ? v.duration : this.p.duration || 0;
    let hideT;
    const wake = () => {
      r.classList.add("ui");
      clearTimeout(hideT);
      hideT = setTimeout(() => { if (!v.paused && !$(".p-panel.open", r)) r.classList.remove("ui"); }, 2600);
    };
    this.wake = wake;
    const bump = (name) => { center.innerHTML = icon(name); center.classList.remove("bump"); void center.offsetWidth; center.classList.add("bump"); };
    const toggle = () => { if (v.paused) { v.play(); bump("play"); } else { v.pause(); bump("pause"); } };
    this.toggle = toggle;

    v.addEventListener("play", () => { r.classList.remove("paused"); $("[data-act=play]", r).innerHTML = icon("pause"); wake(); });
    v.addEventListener("pause", () => { r.classList.add("paused"); $("[data-act=play]", r).innerHTML = icon("play"); this.save(true); });
    v.addEventListener("waiting", () => r.classList.add("waiting"));
    v.addEventListener("playing", () => r.classList.remove("waiting"));
    v.addEventListener("canplay", () => r.classList.remove("waiting"));
    v.addEventListener("volumechange", () => {
      $("[data-act=mute]", r).innerHTML = icon(v.muted || v.volume === 0 ? "mute" : "vol");
      savePrefs({ volume: v.volume, muted: v.muted });
    });
    v.addEventListener("timeupdate", () => {
      const d = D();
      if (!this.dragging && d) { const f = v.currentTime / d; fill.style.width = `${f * 100}%`; knob.style.left = `${f * 100}%`; }
      timeEl.textContent = `${clock(v.currentTime)} / ${clock(d)}`;
      if (this.p.next && d) r.classList.toggle("near-end", d - v.currentTime < Math.min(60, d * 0.06));
      this.drawCues();
      this.save();
    });
    v.addEventListener("progress", () => {
      const d = D();
      if (!d || !v.buffered.length) return;
      for (let i = 0; i < v.buffered.length; i++) if (v.buffered.start(i) <= v.currentTime + 1) buf.style.width = `${(v.buffered.end(i) / d) * 100}%`;
    });
    v.addEventListener("ended", () => this.ended());
    v.addEventListener("error", () => { if (this.native) this.fail("This file couldn't be played here. The link may have expired: reopen the title."); });

    // scrub with thumbnails
    const at = (e) => { const b = scrub.getBoundingClientRect(); return Math.min(1, Math.max(0, (e.clientX - b.left) / b.width)); };
    const preview = (f) => {
      const d = D(), t = f * d, tr = this.p.trick;
      tip.style.left = `${Math.min(Math.max(f * 100, 8), 92)}%`;
      $("span", tip).textContent = clock(t);
      const th = $(".thumb", tip);
      if (tr && tr.sprites?.length) {
        const k = Math.min(tr.count - 1, Math.floor(t / tr.interval)), per = tr.cols * tr.rows;
        const sheet = tr.sprites[Math.floor(k / per)];
        if (sheet) {
          const n = k % per, col = n % tr.cols, row = Math.floor(n / tr.cols);
          const rows = Math.ceil(Math.min(per, tr.count - Math.floor(k / per) * per) / tr.cols);
          th.style.display = "";
          th.style.backgroundImage = `url("${tr.base}${sheet}")`;
          th.style.backgroundSize = `${tr.cols * 100}% ${rows * 100}%`;
          th.style.backgroundPosition = `${(col / (tr.cols - 1)) * 100}% ${rows > 1 ? (row / (rows - 1)) * 100 : 0}%`;
        }
      } else th.style.display = "none";
    };
    scrub.addEventListener("pointermove", (e) => { preview(at(e)); if (this.dragging) { const f = at(e); fill.style.width = `${f * 100}%`; knob.style.left = `${f * 100}%`; } });
    scrub.addEventListener("pointerdown", (e) => { this.dragging = true; scrub.classList.add("drag"); scrub.setPointerCapture(e.pointerId); preview(at(e)); });
    scrub.addEventListener("pointerup", (e) => { if (!this.dragging) return; this.dragging = false; scrub.classList.remove("drag"); this.seek(at(e) * D()); });
    scrub.addEventListener("keydown", (e) => { if (e.key === "ArrowLeft" || e.key === "ArrowRight") { e.stopPropagation(); this.seek(v.currentTime + (e.key === "ArrowLeft" ? -5 : 5)); } });

    $(".vol input", r).addEventListener("input", (e) => { v.volume = +e.target.value; v.muted = v.volume === 0; });
    r.addEventListener("pointermove", wake);
    r.addEventListener("click", (e) => {
      const a = e.target.closest("[data-act]")?.dataset.act;
      const pn = $(".p-panel", r);
      if (e.target.closest(".p-panel")) {
        const b = e.target.closest("button");
        if (b?.dataset.aud) this.setAudio(+b.dataset.aud);
        if (b?.dataset.sub) this.setSub(+b.dataset.sub);
        if (b?.dataset.speed) v.playbackRate = +b.dataset.speed;
        if (b?.dataset.q) this.setQuality(b.dataset.q);
        if (b) pn.classList.remove("open");
        return;
      }
      if (!a && (e.target === v || e.target.classList.contains("shade") || e.target.classList.contains("cues"))) {
        if (pn.classList.contains("open")) { pn.classList.remove("open"); return; }
        return toggle();
      }
      const panels = ["tracks", "speed", "quality", "audio"];
      if (!panels.includes(a)) pn.classList.remove("open");
      if (a === "play") toggle();
      if (a === "back") this.seek(v.currentTime - 10);
      if (a === "fwd") this.seek(v.currentTime + 10);
      if (a === "mute") v.muted = !v.muted;
      if (a === "full") this.fullscreen();
      if (a === "pip") v.requestPictureInPicture?.().catch(() => {});
      if (panels.includes(a)) this.panel(a);
      if (a === "next") this.playNext();
      if (a === "close") this.close();
    });
    r.addEventListener("dblclick", (e) => { if (e.target === v || e.target.classList.contains("shade")) this.fullscreen(); });
    this.key = (e) => {
      if (e.target.closest("input, textarea, select") && e.target.type !== "range") return;
      const k = e.key.toLowerCase();
      const map = {
        " ": toggle, k: toggle, f: () => this.fullscreen(), m: () => { v.muted = !v.muted; },
        j: () => this.seek(v.currentTime - 10), l: () => this.seek(v.currentTime + 10),
        arrowleft: () => this.seek(v.currentTime - 5), arrowright: () => this.seek(v.currentTime + 5),
        arrowup: () => { v.volume = Math.min(1, v.volume + 0.1); v.muted = false; }, arrowdown: () => { v.volume = Math.max(0, v.volume - 0.1); },
        c: () => this.cycleSubs(), a: () => this.cycleAudio(), n: () => this.p.next && this.playNext(), escape: () => { if (!document.fullscreenElement && !document.webkitFullscreenElement) this.close(); },
      };
      if (/^[0-9]$/.test(k)) { this.seek((D() * +k) / 10); e.preventDefault(); wake(); return; }
      if (map[k]) { e.preventDefault(); map[k](); wake(); }
    };
    addEventListener("keydown", this.key);
    this.vis = () => { if (document.hidden) this.save(true); };
    document.addEventListener("visibilitychange", this.vis);
    this.unload = () => this.save(true, true);
    addEventListener("pagehide", this.unload);
    if ("mediaSession" in navigator) {
      navigator.mediaSession.metadata = new MediaMetadata({ title: this.p.title, artist: "Surflex" });
      navigator.mediaSession.setActionHandler("seekbackward", () => this.seek(v.currentTime - 10));
      navigator.mediaSession.setActionHandler("seekforward", () => this.seek(v.currentTime + 10));
    }
    wake();
  }

  cycleSubs() {
    const n = (this.p.subs || []).length;
    if (!n) return toast("No subtitles for this one yet");
    const next = this.subIndex + 1 >= n ? -1 : this.subIndex + 1;
    this.setSub(next);
    toast(next < 0 ? "Subtitles off" : `Subtitles: ${this.p.subs[next].label}`);
  }

  seek(t) {
    const d = this.v.duration || this.p.duration || 0;
    this.v.currentTime = Math.max(0, Math.min(d ? d - 0.5 : t, t));
    this.wake?.();
  }

  fullscreen() {
    const r = this.root;
    const fs = document.fullscreenElement || document.webkitFullscreenElement;
    if (fs) (document.exitFullscreen || document.webkitExitFullscreen).call(document);
    else if (r.requestFullscreen) r.requestFullscreen().catch(() => {});
    else if (r.webkitRequestFullscreen) r.webkitRequestFullscreen();
    else if (this.v.webkitEnterFullscreen) this.v.webkitEnterFullscreen();
    setTimeout(() => { $("[data-act=full]", r).innerHTML = icon(document.fullscreenElement || document.webkitFullscreenElement ? "unfull" : "full"); }, 200);
  }

  notice(text, action, fn) {
    const n = el(`<div class="p-toast">${esc(text)}${action ? `<button class="btn sm ghost">${esc(action)}</button>` : ""}</div>`);
    if (action) $("button", n).onclick = (e) => { e.stopPropagation(); fn(); n.remove(); };
    this.root.append(n);
    setTimeout(() => n.remove(), 6000);
  }

  save(force = false, beacon = false) {
    const v = this.v;
    if (!v || !(v.currentTime > 0)) return;
    const now = Date.now();
    if (!force && now - this.lastSave < 10000) return;
    this.lastSave = now;
    const body = { position: v.currentTime, duration: v.duration && isFinite(v.duration) ? v.duration : this.p.duration, started: !this.started };
    this.started = true;
    if (beacon) {
      fetch(`/api/v1/items/${this.id}/progress`, { method: "POST", keepalive: true,
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${localStorage.getItem("surflex.token")}` }, body: JSON.stringify(body) }).catch(() => {});
      return;
    }
    api(`/items/${this.id}/progress`, { method: "POST", body }).catch(() => {});
  }

  playNext() {
    const n = this.p.next;
    if (!n) return;
    this.save(true);
    location.replace(`#/watch/${n.id}`);
  }

  ended() {
    this.save(true);
    if (this.p.next) return this.upNext();
    const end = el(`<div class="p-end"><div><span class="kicker"><span class="bar"></span>Finished</span>
      <h2 style="font-size:40px;letter-spacing:-.04em;margin:10px 0 18px">${esc(this.p.title)}</h2>
      <div style="display:flex;gap:10px;justify-content:center"><button class="btn ghost" data-again>${icon("refresh")} Watch again</button><button class="btn primary" data-act="close">Back to Surflex</button></div></div></div>`);
    $("[data-again]", end).onclick = (e) => { e.stopPropagation(); end.remove(); this.seek(0); this.v.play(); };
    this.root.append(end);
  }

  upNext() {
    const n = this.p.next;
    let left = 10;
    const end = el(`<div class="p-end"><div class="up-next">
      ${n.card ? `<img src="${esc(m(n.card))}" alt="">` : ""}
      <span class="kicker"><span class="bar"></span>Up next</span>
      <h2>S${esc(n.season ?? 1)} E${esc(n.episode ?? "")} · ${esc(n.title)}</h2>
      <p class="muted">Playing in <b class="count">${left}</b> seconds</p>
      <div style="display:flex;gap:10px;justify-content:center"><button class="btn primary" data-go>${icon("play")} Play now</button><button class="btn ghost" data-stay>Cancel</button></div></div></div>`);
    const t = setInterval(() => { left -= 1; $(".count", end).textContent = left; if (left <= 0) { clearInterval(t); this.playNext(); } }, 1000);
    this.upTimer = t;
    $("[data-go]", end).onclick = (e) => { e.stopPropagation(); clearInterval(t); this.playNext(); };
    $("[data-stay]", end).onclick = (e) => { e.stopPropagation(); clearInterval(t); end.remove(); this.close(); };
    this.root.append(end);
  }

  close() {
    this.save(true);
    const cb = this.onClose;
    closePlayer();
    cb?.();
  }

  destroy() {
    clearInterval(this.upTimer);
    this.save(true);
    removeEventListener("keydown", this.key);
    removeEventListener("pagehide", this.unload);
    document.removeEventListener("visibilitychange", this.vis);
    if (document.fullscreenElement) document.exitFullscreen?.().catch(() => {});
    this.hls?.destroy();
    this.v.pause();
    this.v.removeAttribute("src");
    this.v.load();
    this.root.remove();
    document.body.style.overflow = "";
  }
}

function parseVtt(text) {
  const out = [];
  const ts = (s) => { const m = s.trim().match(/(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{3})/); return m ? (+(m[1] || 0)) * 3600 + +m[2] * 60 + +m[3] + +m[4] / 1000 : 0; };
  for (const block of text.replace(/\r/g, "").split(/\n\s*\n/)) {
    const lines = block.split("\n");
    const i = lines.findIndex((l) => l.includes("-->"));
    if (i < 0) continue;
    const [a, b] = lines[i].split("-->");
    const body = lines.slice(i + 1).join("\n").replace(/<[^>]+>/g, "").replace(/\{[^}]*\}/g, "").trim();
    if (body) out.push([ts(a), ts(b), body]);
  }
  return out;
}
