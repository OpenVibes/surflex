// Motion: text reveals, scroll reveals, card tilt, hover flipbooks and count-ups.
// Every effect is short (150–600 ms) and switches off under prefers-reduced-motion.
import { reduced } from "./ui.js";

const GLYPHS = "▁▂▃▄▅▆▇█▓▒░~≈∿";

export function scramble(node, text, ms = 520) {
  if (!node) return;
  if (reduced()) { node.textContent = text; return; }
  const start = performance.now();
  const tick = (t) => {
    const p = Math.min(1, (t - start) / ms);
    const keep = Math.floor(text.length * p);
    let out = text.slice(0, keep);
    for (let i = keep; i < text.length; i++) out += text[i] === " " ? " " : GLYPHS[(Math.random() * GLYPHS.length) | 0];
    node.textContent = out;
    if (p < 1) requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
}

// Split a heading into words that blur in one after another.
export function splitIn(node) {
  if (!node || reduced()) return;
  const words = node.textContent.trim().split(/\s+/);
  node.innerHTML = words.map((w, i) => `<span class="w" style="--i:${i}">${w.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]))}</span>`).join(" ");
  node.classList.add("split");
}

let io;
export function reveal(root = document) {
  if (reduced() || !("IntersectionObserver" in window)) {
    root.querySelectorAll(".rv").forEach((n) => n.classList.add("in"));
    return;
  }
  io ||= new IntersectionObserver((entries) => {
    for (const e of entries) if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); }
  }, { rootMargin: "0px 0px -6% 0px", threshold: 0.05 });
  root.querySelectorAll(".rv:not(.in)").forEach((n) => io.observe(n));
}

export function tilt(node, max = 5) {
  if (reduced() || !matchMedia("(pointer: fine)").matches) return;
  node.addEventListener("pointermove", (e) => {
    const r = node.getBoundingClientRect();
    const x = (e.clientX - r.left) / r.width - 0.5, y = (e.clientY - r.top) / r.height - 0.5;
    node.style.setProperty("--ry", `${(x * max).toFixed(2)}deg`);
    node.style.setProperty("--rx", `${(-y * max).toFixed(2)}deg`);
    node.style.setProperty("--mx", `${((x + 0.5) * 100).toFixed(1)}%`);
    node.style.setProperty("--my", `${((y + 0.5) * 100).toFixed(1)}%`);
  });
  node.addEventListener("pointerleave", () => { node.style.removeProperty("--rx"); node.style.removeProperty("--ry"); });
}

export function magnetic(node, pull = 0.18) {
  if (reduced() || !matchMedia("(pointer: fine)").matches) return;
  node.addEventListener("pointermove", (e) => {
    const r = node.getBoundingClientRect();
    node.style.transform = `translate(${((e.clientX - r.left - r.width / 2) * pull).toFixed(1)}px, ${((e.clientY - r.top - r.height / 2) * pull).toFixed(1)}px)`;
  });
  node.addEventListener("pointerleave", () => { node.style.transform = ""; });
}

// Hovering a card flips through its scrub thumbnails: a preview without loading any video.
export function flipbook(node, trick, url) {
  if (!trick || !url || reduced()) return;
  const layer = node.querySelector(".flip");
  if (!layer) return;
  let timer = null, i = 0, ready = false;
  const show = () => {
    const n = Math.max(1, trick.count);
    const k = Math.floor(((i++ % 12) + 0.5) * n / 12);
    const col = k % trick.cols, row = Math.floor(k / trick.cols);
    layer.style.backgroundPosition = `${(col / (trick.cols - 1)) * 100}% ${(row / (trick.rows - 1)) * 100}%`;
  };
  node.addEventListener("pointerenter", () => {
    if (!ready) {
      layer.style.backgroundImage = `url("${url}")`;
      layer.style.backgroundSize = `${trick.cols * 100}% ${trick.rows * 100}%`;
      ready = true;
    }
    timer = setTimeout(function go() { show(); node.classList.add("flipping"); timer = setTimeout(go, 420); }, 380);
  });
  node.addEventListener("pointerleave", () => { clearTimeout(timer); node.classList.remove("flipping"); i = 0; });
}

export function countUp(node, to, fmt = (v) => Math.round(v).toLocaleString(), ms = 600) {
  if (!node) return;
  if (reduced()) { node.textContent = fmt(to); return; }
  const start = performance.now();
  const step = (t) => {
    const p = Math.min(1, (t - start) / ms);
    node.textContent = fmt(to * (1 - Math.pow(1 - p, 3)));
    if (p < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}
