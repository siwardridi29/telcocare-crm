/* Socle du frontend : configuration, session, appels API, permissions, composants d'interface. */

export const CFG = Object.assign({ authEnabled: false, realm: "telcocare", clientId: "telcocare-frontend",
  keycloakPath: "/auth", env: "local", obs: {} }, window.TELCOCARE || {});

export const S = { user: null, token: null, kc: null, timers: [], route: "" };

/* ---------------- Trois rôles, trois espaces (les API refont chaque contrôle : HTTP 403) ---------------- */
export const ROLES = {
  client: { label: "Client", cls: "info" },
  agent: { label: "Agent", cls: "violet" },
  admin: { label: "Administrateur", cls: "bad" },
};
export const SPACES = {
  client: { label: "Espace client", icon: "user", roles: ["client"], desc: "Déposer une réclamation et suivre sa résolution",
    tabs: [{ id: "home", label: "Mon espace" }] },
  agent: { label: "Espace agent", icon: "inbox", roles: ["agent", "admin"], desc: "Traiter les réclamations et les pannes réseau",
    tabs: [{ id: "complaints", label: "Réclamations", icon: "inbox" }, { id: "outages", label: "Pannes réseau", icon: "wifi" }, { id: "customers", label: "Clients", icon: "users" }] },
  admin: { label: "Espace administrateur", icon: "shield", roles: ["admin"], desc: "Piloter l'activité, superviser la plateforme, contrôler les accès",
    tabs: [{ id: "dashboard", label: "Pilotage", icon: "chart" }, { id: "supervision", label: "Supervision", icon: "activity" }, { id: "security", label: "Sécurité et accès", icon: "shield" }] },
};
export const spacesOf = (user) => Object.keys(SPACES).filter((k) => SPACES[k].roles.some((r) => user.roles.includes(r)));

/* ---------------- Appels API ---------------- */
export async function api(service, path, opts = {}) {
  if (CFG.authEnabled && S.kc?.authenticated) {
    try { if (await S.kc.updateToken(30)) setToken(S.kc.token); } catch { S.kc.login(); return; }
  }
  const res = await fetch(`/api/${service}${path}`, {
    method: opts.method || "GET",
    headers: { "Content-Type": "application/json", ...(S.token ? { Authorization: `Bearer ${S.token}` } : {}) },
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (!res.ok) {
    let detail = res.statusText;
    try { const j = await res.json(); detail = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch { /* corps vide */ }
    const err = new Error(detail || `Erreur ${res.status}`); err.status = res.status; throw err;
  }
  return res.status === 204 ? null : res.json();
}
export const safe = async (fn, fallback = null) => { try { return await fn(); } catch (e) { console.warn(e); return fallback; } };

export async function prom(query) {
  if (!CFG.obs.prometheus) return [];
  const r = await safe(() => fetch(`${CFG.obs.prometheus}/api/v1/query?query=${encodeURIComponent(query)}`, { credentials: "same-origin" }).then((x) => x.json()));
  return r?.data?.result || [];
}

/* Le jeton est aussi déposé en cookie (même origine, SameSite=Strict) pour que la passerelle
   nginx puisse autoriser l'accès aux outils d'observabilité (Grafana, Prometheus, Kafka UI). */
export function setToken(token) {
  S.token = token;
  const secure = location.protocol === "https:" ? "; Secure" : "";
  document.cookie = token ? `tc_at=${token}; Path=/; SameSite=Strict${secure}` : "tc_at=; Path=/; Max-Age=0; SameSite=Strict";
}

/* ---------------- Utilitaires d'affichage ---------------- */
export const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
export const fmt = (iso, opt = { dateStyle: "short", timeStyle: "short" }) => (iso ? new Date(iso).toLocaleString("fr-FR", opt) : "—");
export const ago = (iso) => {
  if (!iso) return "";
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return "à l'instant"; if (s < 3600) return `il y a ${Math.floor(s / 60)} min`;
  if (s < 86400) return `il y a ${Math.floor(s / 3600)} h`; return `il y a ${Math.floor(s / 86400)} j`;
};
export const num = (v, d = 0) => (v === null || v === undefined || Number.isNaN(+v) ? "—" : (+v).toLocaleString("fr-FR", { maximumFractionDigits: d }));
export const initials = (name) => (name || "?").split(/\s+/).map((p) => p[0]).slice(0, 2).join("").toUpperCase();

const P = {
  home: "M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z",
  plus: "M12 5v14M5 12h14", inbox: "M22 12h-6l-2 3h-4l-2-3H2M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z",
  wifi: "M5 12.55a11 11 0 0 1 14.08 0M1.42 9a16 16 0 0 1 21.16 0M8.53 16.11a6 6 0 0 1 6.95 0M12 20h.01",
  phone: "M7 2h10a1 1 0 0 1 1 1v18a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V3a1 1 0 0 1 1-1zM11 18h2",
  receipt: "M4 2v20l3-2 3 2 3-2 3 2 3-2 1 .7V2l-3 2-3-2-3 2-3-2-3 2zM8 8h8M8 12h8M8 16h5",
  gift: "M20 12v10H4V12M2 7h20v5H2zM12 22V7M12 7H7.5a2.5 2.5 0 0 1 0-5C11 2 12 7 12 7zM12 7h4.5a2.5 2.5 0 0 0 0-5C13 2 12 7 12 7z",
  shield: "M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z", message: "M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z",
  chart: "M3 3v18h18M7 15l4-4 3 3 5-6", users: "M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM23 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75",
  user: "M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2M12 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z",
  heart: "M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78L12 21.23l8.84-8.84a5.5 5.5 0 0 0 0-7.78z",
  tool: "M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.6 2.6-2.4-.6-.6-2.4z",
  sparkles: "M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9zM19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z",
  activity: "M22 12h-4l-3 9L9 3l-3 9H2", bell: "M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9M13.73 21a2 2 0 0 1-3.46 0",
  calendar: "M3 6a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM16 2v4M8 2v4M3 10h18",
  alert: "M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0zM12 9v4M12 17h.01",
  check: "M20 6 9 17l-5-5", x: "M18 6 6 18M6 6l12 12", clock: "M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20zM12 6v6l4 2",
  map: "M12 21s-7-6.2-7-11a7 7 0 0 1 14 0c0 4.8-7 11-7 11zM12 12a2 2 0 1 0 0-4 2 2 0 0 0 0 4z",
  zap: "M13 2 3 14h9l-1 8 10-12h-9z", star: "M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01z",
  search: "M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM21 21l-4.35-4.35", external: "M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6M15 3h6v6M10 14 21 3",
  lock: "M5 11h14v10H5zM8 11V7a4 4 0 0 1 8 0v4", key: "M21 2l-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.78 7.78 5.5 5.5 0 0 1 7.78-7.78zm0 0L15.5 7.5m0 0 3 3L22 7l-3-3m-3.5 3.5L19 4",
  logout: "M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9", refresh: "M23 4v6h-6M1 20v-6h6M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15",
  server: "M2 4h20v6H2zM2 14h20v6H2zM6 7h.01M6 17h.01", database: "M12 8c4.97 0 9-1.34 9-3s-4.03-3-9-3-9 1.34-9 3 4.03 3 9 3zM21 12c0 1.66-4 3-9 3s-9-1.34-9-3M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5",
  layers: "M12 2 2 7l10 5 10-5zM2 17l10 5 10-5M2 12l10 5 10-5", file: "M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8zM14 2v6h6M8 13h8M8 17h5",
  play: "M5 3l14 9-14 9z", arrow: "M5 12h14M12 5l7 7-7 7", eye: "M1 12s4-8 11-8 11 8 11 8-4 8-11 8S1 12 1 12zM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z",
  trend: "M23 6l-9.5 9.5-5-5L1 18M17 6h6v6", cpu: "M4 4h16v16H4zM9 9h6v6H9zM9 1v3M15 1v3M9 20v3M15 20v3M20 9h3M20 14h3M1 9h3M1 14h3",
  git: "M6 3v12M18 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM6 21a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM18 9a9 9 0 0 1-9 9",
};
export const icon = (name, cls = "") => `<svg class="i ${cls}" viewBox="0 0 24 24" aria-hidden="true"><path d="${P[name] || P.alert}"/></svg>`;
export const badge = (text, cls = "") => `<span class="badge ${cls}">${esc(text)}</span>`;
export const roleBadges = (roles) => roles.filter((r) => ROLES[r]).map((r) => badge(ROLES[r].label, `plain ${ROLES[r].cls}`)).join(" ");

export const STATUS = {
  SUBMITTED: ["Reçue", "info"], CLASSIFIED: ["Analysée", "info"], AUTO_RESOLVED: ["Corrigée à distance", "ok"],
  LINKED_OUTAGE: ["Panne de zone", "warn"], UNDER_INVESTIGATION: ["Vérification réseau", "warn"],
  TECHNICIAN_REQUIRED: ["Technicien requis", "violet"], TECHNICIAN_SCHEDULED: ["Technicien programmé", "violet"],
  AWAITING_AGENT: ["Chez un conseiller", "info"], SECURITY_REVIEW: ["Équipe sécurité", "bad"], RESOLVED: ["Résolue", "ok"],
};
export const statusBadge = (s) => badge(...(STATUS[s] || [s, ""]));
export const PRIORITY = { critical: ["Critique", "bad"], high: ["Haute", "bad"], medium: ["Moyenne", "warn"], low: ["Basse", "ok"] };
export const SENTIMENT = { negative: ["Négatif", "bad"], neutral: ["Neutre", ""], positive: ["Positif", "ok"] };
export const CATEGORY = {
  internet: ["Internet / Box", "wifi"], mobile: ["Mobile / Réseau", "phone"], billing: ["Facture", "receipt"],
  offer: ["Offre / Abonnement", "gift"], security: ["Sécurité / Fraude", "shield"], other: ["Autre demande", "message"],
};
export const ZONES = ["Tunis", "Ariana", "Ben Arous", "La Marsa", "Sfax", "Sousse", "Nabeul", "Bizerte"];
export const OFFERS = ["Fibre 100M", "Fibre 1G", "ADSL 20M", "Box 4G", "Mobile Smart 30Go", "Mobile Pro Illimité"];
export const pick = (map, key) => badge(...(map[key] || [key || "—", ""]));

export const kpi = (value, label, ic = "chart", cls = "") =>
  `<div class="card kpi"><div class="ic ${cls}">${icon(ic)}</div><div><b>${esc(value)}</b><span>${esc(label)}</span></div></div>`;
export const empty = (text, ic = "inbox") => `<div class="empty">${icon(ic)}${esc(text)}</div>`;

/* ---------------- Graphiques (SVG natif, sans dépendance) ---------------- */
export function hbars(rows, color = "var(--brand)") {
  if (!rows.length) return empty("Pas encore de données", "chart");
  const max = Math.max(...rows.map((r) => r.value), 1);
  return `<div class="hbar">${rows.map((r) => `<div class="r"><span>${esc(r.label)}</span><div class="track"><div class="fill" style="width:${(100 * r.value) / max}%;background:${r.color || color}"></div></div><span class="v">${num(r.value)}</span></div>`).join("")}</div>`;
}
export function columns(points, h = 170) {
  if (!points.length) return empty("Pas encore de données", "chart");
  const w = 640, pad = 26, max = Math.max(...points.map((p) => p.value), 1), bw = (w - pad * 2) / points.length;
  const bars = points.map((p, i) => {
    const bh = ((h - 40) * p.value) / max, width = Math.min(bw * 0.64, 42), x = pad + i * bw + (bw - width) / 2, y = h - 22 - bh;
    return `<rect x="${x}" y="${y}" width="${width}" height="${bh}" rx="5" fill="url(#g1)"><title>${esc(p.label)} : ${p.value}</title></rect>` +
      `<text x="${x + width / 2}" y="${y - 5}" text-anchor="middle" style="font-weight:600;fill:#334155">${p.value}</text>` +
      (points.length <= 12 || i % Math.ceil(points.length / 12) === 0 ? `<text x="${x + width / 2}" y="${h - 6}" text-anchor="middle">${esc(p.short || p.label)}</text>` : "");
  }).join("");
  return `<svg class="chart" viewBox="0 0 ${w} ${h}" width="100%" height="${h}"><defs><linearGradient id="g1" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fb7185"/><stop offset="1" stop-color="#e11d48"/></linearGradient></defs>
    <line x1="${pad}" y1="${h - 22}" x2="${w - pad}" y2="${h - 22}" stroke="#e2e8f0"/>${bars}</svg>`;
}

/* ---------------- Toasts, modales, tiroirs ---------------- */
export function toast(msg, err = false) {
  const el = document.createElement("div");
  el.className = `toast ${err ? "err" : ""}`;
  el.innerHTML = `${icon(err ? "alert" : "check")}<span>${esc(msg)}</span>`;
  document.getElementById("toasts").appendChild(el);
  setTimeout(() => el.remove(), 4500);
}
export function closeLayer() { document.getElementById("layer").innerHTML = ""; }
export function drawer(title, body, foot = "") {
  document.getElementById("layer").innerHTML = `<div class="overlay" data-close></div><aside class="drawer">
    <div class="drawer-head"><div>${title}</div><button class="btn ghost sm" data-close>${icon("x")}</button></div>
    <div class="drawer-body">${body}</div>${foot ? `<div class="drawer-foot">${foot}</div>` : ""}</aside>`;
  document.querySelectorAll("#layer [data-close]").forEach((b) => (b.onclick = closeLayer));
}
/** Petite fenêtre de saisie : fields = [{name, label, type, value, options}] ; renvoie les valeurs ou null. */
export function ask(title, text, fields, okLabel = "Valider") {
  return new Promise((resolve) => {
    const input = (f) => f.options
      ? `<select class="input" name="${f.name}">${f.options.map((o) => `<option ${o === f.value ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>`
      : f.type === "textarea" ? `<textarea class="input" name="${f.name}" rows="3">${esc(f.value || "")}</textarea>`
        : `<input class="input" name="${f.name}" type="${f.type || "text"}" value="${esc(f.value || "")}">`;
    document.getElementById("layer").innerHTML = `<div class="overlay" data-cancel></div><form class="modal">
      <h3>${esc(title)}</h3><p class="muted">${esc(text)}</p>
      <div class="grid" style="gap:12px">${fields.map((f) => `<label class="field">${esc(f.label)}${input(f)}</label>`).join("")}</div>
      <div class="actions"><button type="button" class="btn" data-cancel>Annuler</button><button class="btn primary">${esc(okLabel)}</button></div></form>`;
    const form = document.querySelector("#layer form");
    document.querySelectorAll("#layer [data-cancel]").forEach((b) => (b.onclick = () => { closeLayer(); resolve(null); }));
    form.onsubmit = (e) => { e.preventDefault(); const v = Object.fromEntries(new FormData(form)); closeLayer(); resolve(v); };
    form.querySelector("input,textarea,select")?.focus();
  });
}
/** Exécute une action, affiche le résultat, et relance le rendu. */
export async function act(fn, okMsg, after) {
  try { const r = await fn(); if (okMsg) toast(typeof okMsg === "function" ? okMsg(r) : okMsg); if (after) after(r); return r; }
  catch (e) { toast(e.status === 403 ? "Action non autorisée pour votre rôle" : e.message, true); return null; }
}
export function every(ms, fn) { S.timers.push(setInterval(fn, ms)); }
