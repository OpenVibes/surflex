// Talks to the Surflex server. The sign-in token lives in localStorage; pictures and video use a
// short-lived signed path (/m/<token>/…) because <img> and <video> can't send headers.

const KEY = "surflex.token";
let media = null; // { base, expires }

export const token = () => localStorage.getItem(KEY);
export const setToken = (t) => { t ? localStorage.setItem(KEY, t) : localStorage.removeItem(KEY); media = null; };

export class ApiError extends Error {
  constructor(status, body) {
    super(body?.message || `Request failed (${status})`);
    this.status = status;
    this.code = body?.error;
    this.body = body;
  }
}

export async function api(path, { method = "GET", body, raw, headers = {}, signal } = {}) {
  const h = { ...headers };
  const t = token();
  if (t) h.Authorization = `Bearer ${t}`;
  let payload;
  if (raw !== undefined) payload = raw;
  else if (body !== undefined) { h["Content-Type"] = "application/json"; payload = JSON.stringify(body); }
  let r;
  try {
    r = await fetch(`/api/v1${path}`, { method, headers: h, body: payload, signal });
  } catch (e) {
    if (e.name === "AbortError") throw e;
    throw new ApiError(0, { message: "Can't reach the server. Check your connection." });
  }
  const data = r.headers.get("content-type")?.includes("json") ? await r.json() : await r.text();
  if (!r.ok) {
    if (r.status === 401 && t && !path.startsWith("/auth/")) {
      setToken(null);
      window.dispatchEvent(new CustomEvent("surflex:signed-out"));
    }
    throw new ApiError(r.status, typeof data === "object" ? data : { message: data });
  }
  return data;
}

export async function mediaBase() {
  const now = Date.now() / 1000;
  if (!media || media.expires - now < 3600) {
    const m = await api("/media-token");
    media = { base: m.base, expires: m.expires };
  }
  return media.base;
}

// sync version for templates, after mediaBase() has resolved once
export const m = (path) => (path && media ? media.base + path : "");
