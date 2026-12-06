// Sign in, first-run owner setup, joining from an invite, and resetting a password from a link.
import { api, setToken } from "./api.js";
import { $, esc, icon, logo, reduced } from "./ui.js";
import { scramble } from "./fx.js";

const root = document.getElementById("root");
let swapTimer = null;

function frame(card) {
  clearInterval(swapTimer);
  root.innerHTML = `<div class="gate">
    <div class="aurora" aria-hidden="true"><i></i><i></i><i></i></div>
    <svg class="waves" viewBox="0 0 1440 400" preserveAspectRatio="none" aria-hidden="true">
      <path d="M0 260 C 240 200 480 320 720 260 S 1200 200 1440 250 L 1600 400 L 0 400Z" fill="rgba(46,230,197,.10)"/>
      <path d="M0 300 C 260 250 520 350 760 300 S 1220 250 1460 300 L 1600 400 L 0 400Z" fill="rgba(139,124,255,.10)"/>
      <path d="M0 340 C 280 300 560 380 820 340 S 1240 300 1500 345 L 1600 400 L 0 400Z" fill="rgba(6,7,12,.6)"/>
    </svg>
    <section class="gate-left">
      <div>${logo("big")}</div>
      <div>
        <h1>Your <span class="swap grad-text">movies</span>.<br>Your server.</h1>
        <p>Surflex streams everything on your own computer to every screen you own, and learns what's in it on the way in.</p>
        <div class="gate-feats">
          <span class="chip surf">${icon("eye")} Search by what's on screen</span>
          <span class="chip violet">${icon("mic")} Find any line of dialogue</span>
          <span class="chip coral">${icon("shield")} Nothing leaves your network</span>
        </div>
      </div>
      <small class="muted foot">Self-hosted · open source</small>
    </section>
    <section class="gate-right"><div class="gate-card">${card}</div></section>
  </div>`;
  const swap = $(".swap", root);
  const words = ["movies", "home videos", "photos", "library"];
  let k = 0;
  if (!reduced()) swapTimer = setInterval(() => { if (!document.body.contains(swap)) return clearInterval(swapTimer); k = (k + 1) % words.length; scramble(swap, words[k], 480); }, 2800);
}

function done(r) {
  clearInterval(swapTimer);
  setToken(r.token);
  location.hash = "#/";
  location.reload();
}

const pwField = (id = "pw", label = "Password", auto = "current-password") =>
  `<label class="field"><span>${label}</span><input type="password" id="${id}" autocomplete="${auto}" minlength="8" required></label>`;

export async function gate(kind, arg) {
  if (kind === "join" || kind === "reset") return linkScreen(kind, arg);
  let st = { setup: false, registration: false };
  try { st = await api("/auth/state"); } catch {}
  if (st.setup) return setupScreen();
  signInScreen(st.registration);
}

function signInScreen(canRegister) {
  frame(`<h2>Welcome back</h2><p>Sign in to your Surflex.</p>
    <form id="f">
      <label class="field"><span>Email</span><input type="email" id="em" autocomplete="username" required></label>
      ${pwField()}
      <label class="field hidden" id="code-f"><span>Code from your authenticator app</span><input type="text" id="code" inputmode="numeric" autocomplete="one-time-code" placeholder="123456 or a recovery code"></label>
      <div class="err" id="err"></div>
      <button class="btn surf big">${icon("play")} Sign in</button>
    </form>
    ${canRegister ? `<div class="alt">New here? <a href="#" id="reg" class="grad-text" style="font-weight:700">Make an account</a></div>` : `<div class="alt">Forgot your password? Ask an admin for a reset link.</div>`}`);
  const f = $("#f"), err = $("#err");
  f.onsubmit = async (e) => {
    e.preventDefault();
    err.textContent = "";
    const btn = $("button", f);
    btn.disabled = true;
    try {
      done(await api("/auth/login", { method: "POST", body: { email: $("#em").value, password: $("#pw").value, code: $("#code").value || null } }));
    } catch (x) {
      if (x.code === "totp_required") { $("#code-f").classList.remove("hidden"); $("#code").focus(); }
      err.textContent = x.message;
    } finally { btn.disabled = false; }
  };
  $("#reg")?.addEventListener("click", (e) => { e.preventDefault(); registerScreen(); });
  $("#em").focus();
}

function setupScreen() {
  frame(`<span class="chip surf" style="margin-bottom:14px">${icon("sparkle")} First run</span>
    <h2>Make the owner account</h2><p>You'll manage libraries, people and keys. Everyone else joins with an invite link.</p>
    <form id="f">
      <label class="field"><span>Your name</span><input type="text" id="nm" autocomplete="name" required></label>
      <label class="field"><span>Email</span><input type="email" id="em" autocomplete="username" required></label>
      ${pwField("pw", "Password (8+ characters)", "new-password")}
      <div class="err" id="err"></div>
      <button class="btn surf big">Create and continue</button>
    </form>`);
  bindRegister();
}

function registerScreen() {
  frame(`<h2>Make an account</h2><p>This server lets people sign up.</p>
    <form id="f">
      <label class="field"><span>Your name</span><input type="text" id="nm" autocomplete="name"></label>
      <label class="field"><span>Email</span><input type="email" id="em" autocomplete="username" required></label>
      ${pwField("pw", "Password (8+ characters)", "new-password")}
      <div class="err" id="err"></div>
      <button class="btn surf big">Create account</button>
    </form><div class="alt"><a href="#/">Back to sign in</a></div>`);
  bindRegister();
}

function bindRegister() {
  const f = $("#f");
  f.onsubmit = async (e) => {
    e.preventDefault();
    $("#err").textContent = "";
    try { done(await api("/auth/register", { method: "POST", body: { name: $("#nm").value, email: $("#em").value, password: $("#pw").value } })); }
    catch (x) { $("#err").textContent = x.message; }
  };
  $("#nm")?.focus();
}

async function linkScreen(kind, raw) {
  let info;
  try { info = await api(`/auth/link/${encodeURIComponent(raw || "")}`); }
  catch (x) {
    frame(`<h2>Link not valid</h2><p>${esc(x.message)}</p><a class="btn ghost big" href="#/">Go to sign in</a>`);
    return;
  }
  const invite = info.kind === "invite";
  frame(invite
    ? `<span class="chip violet" style="margin-bottom:14px">${icon("link")} Invite${info.role === "admin" ? " · admin" : ""}</span>
       <h2>Join this Surflex</h2><p>Pick a name and a password and you're in.</p>
       <form id="f">
         <label class="field"><span>Your name</span><input type="text" id="nm" autocomplete="name" required></label>
         ${info.email ? `<label class="field"><span>Email</span><input type="email" value="${esc(info.email)}" disabled></label>` : `<label class="field"><span>Email</span><input type="email" id="em" autocomplete="username" required></label>`}
         ${pwField("pw", "Password (8+ characters)", "new-password")}
         <div class="err" id="err"></div><button class="btn surf big">Join</button></form>`
    : `<span class="chip coral" style="margin-bottom:14px">${icon("key")} Password reset</span>
       <h2>New password${info.name ? ` for ${esc(info.name)}` : ""}</h2><p>${esc(info.email)} will be signed out everywhere else.</p>
       <form id="f">${pwField("pw", "New password (8+ characters)", "new-password")}${pwField("pw2", "Again", "new-password")}
         <div class="err" id="err"></div><button class="btn surf big">Set password and sign in</button></form>`);
  $("#f").onsubmit = async (e) => {
    e.preventDefault();
    $("#err").textContent = "";
    if (!invite && $("#pw").value !== $("#pw2").value) { $("#err").textContent = "The passwords don't match."; return; }
    try {
      done(await api(`/auth/link/${encodeURIComponent(raw)}`, { method: "POST", body: { password: $("#pw").value, name: $("#nm")?.value || "", email: $("#em")?.value || null } }));
    } catch (x) { $("#err").textContent = x.message; }
  };
  ($("#nm") || $("#pw")).focus();
}
