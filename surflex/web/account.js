// Account: profile, password, two-step sign-in, signed-in devices, API keys and playback settings.
import { api } from "./api.js";
import { $, $$, ago, confirmDlg, copy, dialog, esc, icon, toast } from "./ui.js";
import { scramble } from "./fx.js";
import { state, render } from "./app.js";

const TABS = [["profile", "user", "Profile"], ["security", "shield", "Security"], ["keys", "key", "API keys"], ["playback", "play", "Playback"]];

export async function accountView(main, tab) {
  main.innerHTML = `<div class="page"><div class="page-head"><h1 id="pt">Account</h1></div>
    <nav class="tabs">${TABS.map(([k, i, l]) => `<a href="#/account/${k}" class="${k === tab ? "on" : ""}">${icon(i)} ${l}</a>`).join("")}</nav>
    <div id="body"></div></div>`;
  scramble($("#pt", main), "Account");
  const body = $("#body", main);
  if (tab === "security") return security(body);
  if (tab === "keys") return keys(body);
  if (tab === "playback") return playback(body);
  return profile(body);
}

function profile(body) {
  const me = state.me;
  body.innerHTML = `<div class="panel narrow"><h3>Profile</h3><p>How you appear to others on this server.</p>
    <form id="pf"><label class="field"><span>Name</span><input type="text" id="nm" value="${esc(me.name)}"></label>
    <label class="field"><span>Email (you sign in with this)</span><input type="email" id="em" value="${esc(me.email)}"></label>
    <div class="err" id="err"></div><button class="btn primary">Save</button></form></div>
    <div class="panel narrow"><h3>Role</h3><p>You're ${me.role === "owner" ? "an owner: you can manage everything, including other admins." : me.role === "admin" ? "an admin: you can manage libraries, processing and people." : "a member: you can watch everything you've been given access to."}</p></div>`;
  $("#pf", body).onsubmit = async (e) => {
    e.preventDefault();
    try { state.me = { ...state.me, ...(await api("/me", { method: "PATCH", body: { name: $("#nm", body).value, email: $("#em", body).value } })) }; toast("Saved"); }
    catch (x) { $("#err", body).textContent = x.message; }
  };
}

async function security(body) {
  const [sessions, acts] = await Promise.all([api("/me/sessions"), api("/me/activity")]);
  const me = state.me;
  body.innerHTML = `
    <div class="panel narrow"><h3>Password</h3><p>Changing it signs you out on every other device.</p>
      <form id="pw"><label class="field"><span>Current password</span><input type="password" id="cur" autocomplete="current-password" required></label>
      <div class="two"><label class="field"><span>New password</span><input type="password" id="new" autocomplete="new-password" minlength="8" required></label>
      <label class="field"><span>Again</span><input type="password" id="new2" autocomplete="new-password" minlength="8" required></label></div>
      <div class="err" id="perr"></div><button class="btn primary">Change password</button></form></div>
    <div class="panel narrow"><h3>Two-step sign-in ${me.totp ? '<span class="chip surf">On</span>' : '<span class="chip">Off</span>'}</h3>
      <p>${me.totp ? "Signing in needs a code from your authenticator app as well as your password." : "Ask for a code from an authenticator app (1Password, Google Authenticator, Authy…) when you sign in."}</p>
      <button class="btn ${me.totp ? "danger" : "surf"}" id="totp">${me.totp ? "Turn off" : "Set up"}</button></div>
    <div class="panel"><h3>Where you're signed in</h3><p>Sessions end by themselves after ${30} days without use.</p>
      <div class="wrap-t"><table class="t"><thead><tr><th>Device</th><th>Last used</th><th>Address</th><th></th></tr></thead><tbody>
      ${sessions.map((s) => `<tr><td><b>${esc(s.name)}</b>${s.current ? ' <span class="chip surf">This device</span>' : ""}</td><td>${esc(ago(s.last_used))}</td><td class="muted">${esc(s.ip || "")}</td>
        <td class="acts">${s.current ? "" : `<button class="btn sm ghost" data-end="${esc(s.id)}">Sign out</button>`}</td></tr>`).join("")}
      </tbody></table></div>
      ${sessions.length > 1 ? `<button class="btn ghost sm" id="others" style="margin-top:12px">Sign out everywhere else</button>` : ""}</div>
    <div class="panel"><h3>Recent activity</h3><p>Sign-ins and changes to your account.</p>
      <div class="wrap-t"><table class="t"><tbody>${acts.slice(0, 15).map((a) => `<tr><td>${esc(a.action)}</td><td class="muted">${esc(a.detail)}</td><td class="muted">${esc(a.ip || "")}</td><td class="muted">${esc(ago(a.at))}</td></tr>`).join("") || `<tr><td class="muted">Nothing yet.</td></tr>`}</tbody></table></div></div>`;
  $("#pw", body).onsubmit = async (e) => {
    e.preventDefault();
    const err = $("#perr", body);
    err.textContent = "";
    if ($("#new", body).value !== $("#new2", body).value) { err.textContent = "The new passwords don't match."; return; }
    try { await api("/me/password", { method: "POST", body: { current: $("#cur", body).value, new: $("#new", body).value } }); toast("Password changed. Other devices are signed out."); security(body); }
    catch (x) { err.textContent = x.message; }
  };
  body.addEventListener("click", async (e) => {
    const end = e.target.closest("[data-end]");
    if (end) { await api(`/me/sessions/${end.dataset.end}`, { method: "DELETE" }); toast("Signed out"); security(body); }
  });
  $("#others", body)?.addEventListener("click", async () => {
    if (!await confirmDlg("Sign out everywhere else?", "Every other browser and app signed in to your account will need to sign in again.", "Sign them out")) return;
    const r = await api("/me/sessions/sign-out-others", { method: "POST" });
    toast(`${r.ended} signed out`);
    security(body);
  });
  $("#totp", body).onclick = () => me.totp ? totpOff(body) : totpOn(body);
}

async function totpOn(body) {
  const s = await api("/me/totp/setup", { method: "POST" });
  const ok = await dialog({
    title: "Set up two-step sign-in", wide: true,
    body: `<div style="display:flex;gap:20px;flex-wrap:wrap;align-items:flex-start"><div class="qr">${s.qr}</div>
      <div style="flex:1;min-width:220px"><p>1. Scan this with your authenticator app.</p><p class="muted" style="font-size:13px">Can't scan? Enter this key:</p>
      <div class="codebox"><span>${esc(s.secret.replace(/(.{4})/g, "$1 ").trim())}</span></div>
      <p style="margin-top:14px">2. Type the 6-digit code it shows.</p>
      <input type="text" id="code" inputmode="numeric" autocomplete="one-time-code" placeholder="123456" maxlength="7"><div class="err" id="cerr"></div></div></div>`,
    actions: [{ label: "Cancel", result: null }, { label: "Turn on", value: (box) => {
      const code = $("#code", box).value;
      api("/me/totp/enable", { method: "POST", body: { code } }).then((r) => {
        box.querySelector("[data-x]").click();
        state.me.totp = true;
        showRecovery(r.recovery, body);
      }).catch((x) => { $("#cerr", box).textContent = x.message; });
      return false;
    } }],
  });
  return ok;
}

async function showRecovery(codes, body) {
  await dialog({
    title: "Save your recovery codes",
    body: `<p>If you lose your phone, each of these signs you in once. Keep them somewhere safe, like a password manager. They won't be shown again.</p>
      <div class="recovery">${codes.map((c) => `<span>${esc(c)}</span>`).join("")}</div>`,
    actions: [{ label: "Copy", kind: "ghost", value: () => { copy(codes.join("\n")); return false; } }, { label: "I've saved them" }],
  });
  security(body);
}

async function totpOff(body) {
  const pw = await dialog({
    title: "Turn off two-step sign-in?",
    body: `<p>Enter your password to confirm.</p><input type="password" id="p" autocomplete="current-password"><div class="err" id="e"></div>`,
    actions: [{ label: "Cancel", result: null }, { label: "Turn off", kind: "danger", value: (b) => $("#p", b).value }],
  });
  if (!pw) return;
  try { await api("/me/totp/disable", { method: "POST", body: { password: pw } }); state.me.totp = false; toast("Two-step sign-in is off"); security(body); }
  catch (x) { toast(x.message, "bad"); }
}

async function keys(body) {
  const list = await api("/me/keys");
  const host = location.origin;
  body.innerHTML = `<div class="panel"><h3>API keys</h3>
    <p>For scripts and other apps. Send one as <code>Authorization: Bearer sfk_…</code> (or <code>X-Api-Key</code>). A read-only key can't change anything.
    The API is documented at <a class="grad-text" href="/api/docs" target="_blank" rel="noopener">/api/docs</a>.</p>
    <form id="kf" style="display:flex;gap:10px;flex-wrap:wrap;align-items:flex-end;margin-bottom:18px">
      <label class="field" style="margin:0;flex:1;min-width:200px"><span>Name</span><input type="text" id="kn" placeholder="e.g. Home Assistant, backup script" required></label>
      <label class="field" style="margin:0;width:170px"><span>Access</span><select id="ks"><option value="read">Read only</option><option value="full">Full</option></select></label>
      <button class="btn surf">${icon("plus")} New key</button></form>
    <div class="wrap-t"><table class="t"><thead><tr><th>Name</th><th>Key</th><th>Access</th><th>Last used</th><th></th></tr></thead><tbody>
    ${list.map((k) => `<tr><td><b>${esc(k.name)}</b></td><td><code>${esc(k.prefix)}…</code></td><td>${k.scope === "read" ? '<span class="chip">Read</span>' : '<span class="chip coral">Full</span>'}</td>
      <td class="muted">${esc(ago(k.last_used))}</td><td class="acts"><button class="btn sm danger" data-del="${esc(k.id)}">Delete</button></td></tr>`).join("") || `<tr><td colspan="5" class="muted">No keys yet.</td></tr>`}
    </tbody></table></div></div>
    <div class="panel"><h3>Try it</h3><div class="codebox"><span>curl -H "Authorization: Bearer sfk_…" ${esc(host)}/api/v1/home</span></div></div>
    <div class="panel"><h3>For agents</h3>
    <p>Claude Code, Codex and other agents that speak MCP can find films, lines and scenes here, and keep your list. They can't delete anything.</p>
    <div class="codebox"><span>claude mcp add --transport http surflex ${esc(host)}/mcp --header "Authorization: Bearer sfk_…"</span></div></div>`;
  $("#kf", body).onsubmit = async (e) => {
    e.preventDefault();
    try {
      const k = await api("/me/keys", { method: "POST", body: { name: $("#kn", body).value, scope: $("#ks", body).value } });
      await dialog({ title: "Your new key", body: `<p>Copy it now. For your safety it won't be shown again.</p><div class="codebox"><span>${esc(k.key)}</span></div>`,
        actions: [{ label: "Copy", kind: "ghost", value: () => { copy(k.key); return false; } }, { label: "Done" }] });
      keys(body);
    } catch (x) { toast(x.message, "bad"); }
  };
  body.onclick = async (e) => {
    const d = e.target.closest("[data-del]");
    if (!d) return;
    if (!await confirmDlg("Delete this key?", "Anything using it stops working right away.", "Delete", true)) return;
    await api(`/me/keys/${d.dataset.del}`, { method: "DELETE" });
    toast("Key deleted");
    keys(body);
  };
}

function playback(body) {
  const p = state.me.prefs || {};
  const local = (() => { try { return JSON.parse(localStorage.getItem("surflex.player") || "{}"); } catch { return {}; } })();
  body.innerHTML = `<div class="panel narrow"><h3>Playback</h3><p>Saved to your account, except where noted.</p>
    <label class="field" style="display:flex;gap:10px;align-items:center;flex-direction:row"><input type="checkbox" id="prev" ${p.previews === false ? "" : "checked"} style="width:18px;height:18px;accent-color:var(--red)"> <span>Play silent previews on the home page</span></label>
    <p class="muted" style="font-size:13.5px">On this device: audio language <b>${esc(local.audio || "the file's default")}</b>, subtitles <b>${esc(local.subs || "off")}</b>. Change them in the player and they're remembered.</p>
    <button class="btn ghost sm" id="reset">Forget this device's player settings</button></div>
    <div class="panel narrow"><h3>Keyboard</h3><p>In the player:</p>
      <div style="display:grid;grid-template-columns:auto 1fr;gap:8px 16px;font-size:14px">
      <span class="kbd">Space</span><span>Play or pause</span><span class="kbd">← →</span><span>Back or forward 5 s</span><span class="kbd">J L</span><span>Back or forward 10 s</span>
      <span class="kbd">↑ ↓</span><span>Volume</span><span class="kbd">F</span><span>Full screen</span><span class="kbd">M</span><span>Mute</span><span class="kbd">C</span><span>Next subtitle track</span><span class="kbd">0–9</span><span>Jump to 0–90%</span>
      <span class="kbd">/</span><span>Search (outside the player)</span></div></div>`;
  $("#prev", body).onchange = async (e) => {
    state.me = { ...state.me, ...(await api("/me", { method: "PATCH", body: { prefs: { previews: e.target.checked } } })) };
    toast("Saved");
  };
  $("#reset", body).onclick = () => { localStorage.removeItem("surflex.player"); toast("Forgotten"); playback(body); };
}

export { render };
