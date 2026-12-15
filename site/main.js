// Surflex site: the moving wall, the word scramble, scroll reveals, card filters, the screens switcher,
// the low-speed ladder, copy buttons and count-ups. No libraries.
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
const fine = matchMedia("(hover: hover) and (pointer: fine)").matches;

// ------------------------------------------------------------------ nav
const nav = $(".nav");
const solid = () => nav.classList.toggle("solid", scrollY > 40);
addEventListener("scroll", solid, { passive: true });
solid();

// ------------------------------------------------------------------ wall of stills behind the hero
const ART = ["harbour0", "space0", "canyon2", "snow0", "neon2", "field0", "sea2", "forest0", "dusk2", "beach0", "party0",
  "harbour2", "snow2", "space2", "canyon0", "neon0", "field2", "sea0", "forest2", "dusk0", "beach2", "party2"];
$$(".wall .row").forEach((row, i) => {
  const pick = ART.map((_, k) => ART[(k * 5 + i * 7) % ART.length]).slice(0, 9);
  const imgs = pick.map((n) => `<img src="assets/wall/${n}.webp" alt="" width="480" height="270" loading="${i < 2 ? "eager" : "lazy"}" decoding="async">`).join("");
  row.innerHTML = imgs + imgs; // twice, so the drift loops without a seam
});

// ------------------------------------------------------------------ word scramble
const sc = $(".scramble");
if (sc && !still) {
  const words = sc.dataset.words.split("|");
  const glyphs = "abcdefghijklmnopqrstuvwxyz";
  let w = 0;
  const to = (next) => {
    const from = sc.textContent;
    const len = Math.max(from.length, next.length);
    let f = 0;
    const tick = () => {
      f++;
      let out = "";
      for (let i = 0; i < len; i++) {
        const settle = i * 1.6 + 6;
        if (f >= settle) out += next[i] || "";
        else if (f >= settle - 6) out += next[i] === " " ? " " : glyphs[(Math.random() * 26) | 0];
        else out += from[i] || "";
      }
      sc.textContent = out;
      if (f < len * 1.6 + 6) requestAnimationFrame(tick);
      else sc.textContent = next;
    };
    requestAnimationFrame(tick);
  };
  setInterval(() => { if (!document.hidden) to(words[(w = (w + 1) % words.length)]); }, 2600);
}

// ------------------------------------------------------------------ reveals, count-ups and the bench bars
const countUp = (b) => {
  const end = +b.dataset.count, suf = b.dataset.suffix || "", t0 = performance.now(), dur = 1100;
  const step = (t) => {
    const p = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - p, 3);
    b.textContent = Math.round(end * e) + suf;
    if (p < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
};
// stagger siblings that come in together
$$(".stats, .grid, .pipe, .steps, .hero-in").forEach((box) => $$(":scope > .rv, :scope > * > .rv", box).forEach((el, i) => el.style.setProperty("--d", `${Math.min(i, 8) * 70}ms`)));
$$(".grid .card").forEach((el, i) => { el.classList.add("rv"); el.style.setProperty("--d", `${(i % 3) * 70}ms`); });

const seen = new IntersectionObserver((list) => {
  for (const e of list) {
    if (!e.isIntersecting) continue;
    const el = e.target;
    el.classList.add("in");
    setTimeout(() => el.style.removeProperty("--d"), 1200); // so later hovers don't wait for the stagger
    $$("[data-count]", el).forEach((b) => !still && countUp(b));
    seen.unobserve(el);
  }
}, { rootMargin: "0px 0px -8% 0px", threshold: 0.12 });
$$(".rv, .bench").forEach((el) => seen.observe(el));
// the hero is on screen at load: show it straight away
requestAnimationFrame(() => $$(".hero .rv").forEach((el) => el.classList.add("in")));

// ------------------------------------------------------------------ tilt
if (fine && !still) {
  $$(".tilt").forEach((el) => {
    const max = el.classList.contains("hero-shot") ? 3 : 5;
    el.addEventListener("pointermove", (e) => {
      const r = el.getBoundingClientRect();
      const x = (e.clientX - r.left) / r.width - 0.5, y = (e.clientY - r.top) / r.height - 0.5;
      el.style.setProperty("--ry", `${(x * max).toFixed(2)}deg`);
      el.style.setProperty("--rx", `${(-y * max).toFixed(2)}deg`);
    });
    el.addEventListener("pointerleave", () => { el.style.setProperty("--ry", "0deg"); el.style.setProperty("--rx", "0deg"); });
  });
}

// ------------------------------------------------------------------ feature filters
const filters = $(".filters");
filters?.addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  $$("button", filters).forEach((x) => { x.classList.toggle("on", x === b); x.setAttribute("aria-selected", x === b); });
  const f = b.dataset.f;
  $$(".grid .card").forEach((c) => {
    const show = f === "all" || c.dataset.c === f;
    c.classList.toggle("hide", !show);
    c.classList.remove("pop");
    if (show && !still) { void c.offsetWidth; c.classList.add("pop"); }
  });
});

// ------------------------------------------------------------------ screens
const SHOTS = {
  title: ["A title page: a synopsis written by the local AI from the dialogue and pictures, the scenes it picked, audio and subtitle tracks, and what's on screen.", "The Night Harbour title page with its synopsis, scenes and tracks"],
  show: ["Episodes named like Show.S01E02 group themselves into a show, with seasons, up next and auto-play.", "The Harbour Watch show page with its episodes"],
  search: ["Search finds titles, lines people say, and scenes that look like what you typed, matched by CLIP.", "Search results for night city, with matching titles and scenes"],
  player: ["The player: subtitles written by Whisper, every audio track, a quality menu, picture-in-picture and keyboard shortcuts.", "The player paused on a line of auto-written subtitles"],
  server: ["The Server page: storage by kind, the GPU, and switches for each model, with your own TMDB key.", "The server overview with storage, the GPU and the model switches"],
};
const tabs = $(".tabs"), shot = $("#shot"), cap = $("#shot-cap");
const show = (k) => {
  const [text, alt] = SHOTS[k];
  cap.textContent = text;
  if (shot.getAttribute("src").endsWith(`/${k}.webp`)) { shot.alt = alt; return; }
  shot.classList.add("swap");
  const next = new Image();
  next.src = `assets/shots/${k}.webp`;
  next.decode().catch(() => {}).then(() => { shot.src = next.src; shot.alt = alt; shot.classList.remove("swap"); });
};
tabs?.addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  $$("button", tabs).forEach((x) => { x.classList.toggle("on", x === b); x.setAttribute("aria-selected", x === b); });
  show(b.dataset.shot);
});
if (shot) show("title");
// warm the other screenshots once the section is near
new IntersectionObserver((l, o) => { if (l[0].isIntersecting) { Object.keys(SHOTS).forEach((k) => { new Image().src = `assets/shots/${k}.webp`; }); o.disconnect(); } }, { rootMargin: "400px" }).observe($(".screens"));

// ------------------------------------------------------------------ the low-speed ladder
// The same rungs the server makes (caps in Mbit/s); the original is whatever the file is.
const RUNGS = [["Original", 8.0], ["1080p", 4.5], ["720p", 2.5], ["480p", 1.0], ["360p", 0.6], ["240p", 0.3]];
const speed = $("#speed"), rungs = $("#rungs"), pick = $("#pick"), mbps = $("#mbps");
if (speed) {
  const top = RUNGS[0][1];
  rungs.innerHTML = RUNGS.map(([n, r]) => `<li><b>${n}</b><span class="track"><i style="--w:${Math.max(4, (r / top) * 100)}%"></i></span><small>${r.toFixed(1)} Mbit/s</small></li>`).join("");
  const lis = $$("li", rungs);
  // slider 0..1000 maps onto 0.15..50 Mbit/s on a log scale
  const toMbps = (v) => 0.15 * Math.pow(50 / 0.15, v / 1000);
  const fmt = (x) => (x < 1 ? x.toFixed(2) : x < 10 ? x.toFixed(1) : Math.round(x)) + " Mbit/s";
  const update = () => {
    const bw = toMbps(+speed.value);
    mbps.textContent = fmt(bw);
    // like hls.js: the biggest version that fits in about 80% of the measured speed
    let at = RUNGS.findIndex(([, r]) => r <= bw * 0.8);
    if (at < 0) at = RUNGS.length - 1;
    lis.forEach((li, i) => { li.classList.toggle("on", i === at); li.classList.toggle("fits", RUNGS[i][1] <= bw * 0.8); });
    const [n, r] = RUNGS[at];
    const where = bw >= 20 ? "Home Wi-Fi or fibre" : bw >= 6 ? "a decent connection" : bw >= 2 ? "busy 4G or hotel Wi-Fi" : bw >= 0.6 ? "a weak mobile signal" : "a train in a tunnel";
    pick.innerHTML = bw * 0.8 < RUNGS[RUNGS.length - 1][1]
      ? `<b>${where}:</b> even 240p is tight here, so it plays 240p and buffers a little more ahead.`
      : at === 0 ? `<b>${where}:</b> you get the original file's picture, untouched.` : `<b>${where}:</b> you get the ${n} version, ${r} Mbit/s, and it moves up the moment the connection allows.`;
  };
  speed.addEventListener("input", update);
  update();
}

// ------------------------------------------------------------------ copy buttons
$$(".copy").forEach((b) => b.addEventListener("click", async () => {
  const text = $("code", b.parentElement).textContent;
  try { await navigator.clipboard.writeText(text); b.textContent = "Copied"; } catch { b.textContent = "Select and copy"; }
  b.classList.add("done");
  setTimeout(() => { b.textContent = "Copy"; b.classList.remove("done"); }, 1600);
}));

// ------------------------------------------------------------------ launch film
const filmStage = $("#film-stage"), filmVideo = $("#film-video"), filmPlay = $("#film-play"), filmErr = $("#film-err");
if (filmStage && filmVideo && filmPlay) {
  const fail = () => { filmStage.classList.remove("playing"); if (filmErr) filmErr.hidden = false; };
  filmPlay.addEventListener("click", () => {
    if (filmErr) filmErr.hidden = true;
    const p = filmVideo.play();
    if (p && p.catch) p.catch(fail);
  });
  filmVideo.addEventListener("play", () => filmStage.classList.add("playing"));
  filmVideo.addEventListener("ended", () => filmStage.classList.remove("playing"));
  filmVideo.addEventListener("error", fail);
  $("source", filmVideo)?.addEventListener("error", fail);
}
