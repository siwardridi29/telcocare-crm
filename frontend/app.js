/* TelcoCare CRM - point d'entrée : authentification (Keycloak OIDC + PKCE), routage, coquilles d'interface. */
import Keycloak from "./vendor/keycloak/keycloak.js";
import * as client from "./js/client.js";
import * as admin from "./js/admin.js";
import * as agent from "./js/agent.js";
import { renderRegister } from "./js/register.js";
import { CFG, ROLES, S, SPACES, api, closeLayer, esc, icon, initials, roleBadges, safe, setToken, spacesOf } from "./js/core.js";

const app = document.getElementById("app");
const VIEWS = { client: client.views, agent: agent.views, admin: admin.views };

/* Comptes de démonstration (mode sans Keycloak) : mêmes personnes et rôles que le realm Keycloak */
const PERSONAS = [
  { space: "client", name: "Sarra Trabelsi", username: "client1", roles: ["client"], customer_id: "C0012" },
  { space: "agent", name: "Ines Jebali", username: "agent1", roles: ["agent"] },
  { space: "admin", name: "Anwar Admin", username: "admin1", roles: ["admin"] },
];

/* ======================================================== Authentification */
async function initAuth() {
  if (!CFG.authEnabled) {
    try { S.user = JSON.parse(sessionStorage.getItem("tc_demo_user") || "null"); } catch { S.user = null; }
    return;
  }
  if (!window.isSecureContext) {
    const local = `${location.protocol}//localhost${location.port ? ":" + location.port : ""}/`;
    app.innerHTML = `<div class="denied"><div class="ic">${icon("lock")}</div><h2>Connexion sécurisée requise</h2>
      <p class="muted">L'authentification Keycloak (OpenID Connect + PKCE) exige un contexte sécurisé : HTTPS, ou l'adresse <b>localhost</b>.</p>
      <a class="btn primary" href="${esc(local)}">${icon("arrow")} Ouvrir ${esc(local)}</a></div>`;
    throw new Error("contexte non sécurisé");
  }
  // La route (#/...) ne peut pas faire partie de redirect_uri (OAuth 2) : on la mémorise pendant l'aller-retour
  try { if (location.hash.startsWith("#/")) sessionStorage.setItem("tc_hash", location.hash); } catch { /* stockage indisponible */ }
  S.kc = new Keycloak({ url: location.origin + CFG.keycloakPath, realm: CFG.realm, clientId: CFG.clientId });
  try {
    const ok = await S.kc.init({ onLoad: "check-sso", pkceMethod: "S256", checkLoginIframe: false, responseMode: "query",
      redirectUri: `${location.origin}/` });
    try {
      const saved = sessionStorage.getItem("tc_hash"); sessionStorage.removeItem("tc_hash");
      if (saved && !location.hash) history.replaceState(null, "", `${location.pathname}${location.search}${saved}`);
    } catch { /* stockage indisponible */ }
    if (ok) {
      setToken(S.kc.token);
      const t = S.kc.tokenParsed || {};
      S.user = {
        name: [t.given_name, t.family_name].filter(Boolean).join(" ") || t.preferred_username, username: t.preferred_username,
        email: t.email, roles: (t.realm_access?.roles || []).filter((r) => ROLES[r]), customer_id: t.customer_id || null,
      };
      S.kc.onTokenExpired = () => S.kc.updateToken(30).then(() => setToken(S.kc.token)).catch(() => S.kc.login());
    }
  } catch (e) {
    console.error(e);
    app.innerHTML = `<div class="denied"><div class="ic">${icon("lock")}</div><h2>Service d'authentification indisponible</h2>
      <p class="muted">Keycloak ne répond pas encore (${esc(e?.error || e?.message || "erreur")}). Il démarre en 1 à 2 minutes.</p>
      <button class="btn primary" onclick="location.reload()">${icon("refresh")} Réessayer</button></div>`;
    throw e;
  }
}

/** account : compte qui vient d'être créé (sinon, compte de démonstration de l'espace). */
function login(space, account) {
  if (!CFG.authEnabled) {
    S.user = account || PERSONAS.find((p) => p.space === space);
    try { sessionStorage.setItem("tc_demo_user", JSON.stringify(S.user)); } catch { /* stockage indisponible */ }
    if (location.hash === `#/${space}`) render(); else location.hash = `#/${space}`;
    return;
  }
  // Pas de fragment (#) dans redirect_uri (interdit par OAuth 2) : l'espace demandé est mémorisé localement
  try { sessionStorage.setItem("tc_hash", `#/${space}`); } catch { /* stockage indisponible */ }
  S.kc.login({ redirectUri: `${location.origin}/`, loginHint: (account || PERSONAS.find((p) => p.space === space)).username });
}
function logout() {
  setToken(null);
  if (CFG.authEnabled) return S.kc.logout({ redirectUri: location.origin + "/" });
  try { sessionStorage.removeItem("tc_demo_user"); } catch { /* stockage indisponible */ }
  S.user = null; history.replaceState(null, "", location.pathname); render();
}

function renderLogin() {
  app.innerHTML = `<div class="auth">
    <section class="auth-hero">
      <div class="logo"><div class="logo-mark">${icon("wifi")}</div><div>TelcoCare<small>CRM d'un opérateur télécom</small></div></div>
      <div><h1>Vos réclamations, <em>résolues plus vite</em>.</h1>
        <p class="lead">Chaque réclamation est analysée dès son envoi. Les cas simples sont réglés automatiquement, les autres arrivent directement à la bonne personne.</p></div>
      <div></div>
    </section>
    <section class="auth-panel"><div class="auth-box">
      <h2>Choisissez votre espace</h2>
      <p>Vos droits dépendent de votre compte.</p>
      ${Object.entries(SPACES).map(([id, s]) => `<button class="space-card" data-space="${id}"><div class="ic ${id === "admin" ? "dark" : ""}">${icon(s.icon)}</div>
        <div class="grow"><b>${s.label}</b><span>${s.desc}</span></div>${icon("arrow")}</button>`).join("")}
      <p class="signup">Pas encore client ? <a href="#/inscription">Créer un compte</a></p>
      <div class="secure-note">${icon("lock")}<span>${CFG.authEnabled ? "Connexion sécurisée par Keycloak." : "Mode développement, sans mot de passe. Sur Kubernetes, la connexion passe par Keycloak."}</span></div>
    </div></section></div>`;
  app.querySelectorAll("[data-space]").forEach((b) => (b.onclick = () => login(b.dataset.space)));
}

/* ======================================================== Routage : #/<espace>/<onglet> */
async function render() {
  S.timers.forEach(clearInterval); S.timers = []; closeLayer();
  if (!S.user) return location.hash === "#/inscription" ? renderRegister(app, login) : renderLogin();
  const [, id = "", tab = ""] = location.hash.split("/");
  const mine = spacesOf(S.user);
  if (!mine.length) return denied("Votre compte n'a aucun rôle TelcoCare.");
  if (!SPACES[id]) { location.hash = `#/${mine.at(-1)}`; return; }
  if (!mine.includes(id)) return denied(`L'${SPACES[id].label.toLowerCase()} est réservé au rôle ${SPACES[id].roles.map((r) => ROLES[r].label).join(" ou ")}.`);
  const view = VIEWS[id][tab] ? tab : SPACES[id].tabs[0].id;
  shell(id, view);
  return VIEWS[id][view](document.getElementById("content"));
}
window.addEventListener("hashchange", render);

function denied(msg) {
  app.innerHTML = `<div class="denied"><div class="ic">${icon("lock")}</div><h2>Accès refusé</h2><p class="muted">${esc(msg)}</p>
    <p class="small muted">Vous êtes connecté en tant que <b>${esc(S.user.username)}</b>. Les API appliquent la même règle (HTTP 403).</p>
    <div class="row" style="justify-content:center"><button class="btn primary" id="d-home">Revenir à mon espace</button><button class="btn" id="d-out">${icon("logout")} Changer de compte</button></div></div>`;
  document.getElementById("d-home").onclick = () => { location.hash = `#/${spacesOf(S.user).at(-1) || ""}`; };
  document.getElementById("d-out").onclick = logout;
}

/* ======================================================== En-tête commun aux trois espaces */
function shell(id, view) {
  const u = S.user, space = SPACES[id];
  app.innerHTML = `<header class="portal-top"><div class="inner">
      <div class="logo"><div class="logo-mark">${icon("wifi")}</div><div>TelcoCare<small>${space.label}</small></div></div>
      <nav class="portal-nav">${space.tabs.length > 1 ? space.tabs.map((t) => `<a href="#/${id}/${t.id}" class="${t.id === view ? "active" : ""}">${icon(t.icon)}${t.label}</a>`).join("") : ""}</nav>
      <div class="grow"></div><span id="top-alert"></span>
      <button class="user-chip" id="uchip" aria-haspopup="true"><span class="avatar">${esc(initials(u.name))}</span><span class="who"><b>${esc(u.name)}</b><span>${esc(ROLES[u.roles[0]]?.label || "")}</span></span></button>
      <div class="menu hidden" id="umenu"><div class="head"><b>${esc(u.username)}</b><div style="margin-top:6px">${roleBadges(u.roles)}</div></div>
        ${spacesOf(u).filter((s) => s !== id).map((s) => `<a class="btn ghost" href="#/${s}">${icon(SPACES[s].icon)} ${SPACES[s].label}</a>`).join("")}
        <button class="btn ghost" id="logout">${icon("logout")} Se déconnecter</button></div>
    </div></header><main class="portal-main" id="content"><div class="loading"><div class="spinner"></div></div></main>`;
  const menu = document.getElementById("umenu");
  document.getElementById("uchip").onclick = (e) => { e.stopPropagation(); menu.classList.toggle("hidden"); };
  document.getElementById("logout").onclick = logout;
  if (id !== "client") outagePill();
}
document.addEventListener("click", (e) => { const m = document.getElementById("umenu"); if (m && !m.contains(e.target)) m.classList.add("hidden"); });

async function outagePill() {
  const list = await safe(() => api("outage", "/outages/public"), []), el = document.getElementById("top-alert");
  if (el) el.innerHTML = list.length ? `<a href="#/agent/outages" class="alert-pill"><span class="pulse"></span>Panne : ${esc([...new Set(list.map((o) => o.zone))].join(", "))}</a>` : "";
}

/* ======================================================== Démarrage */
initAuth().then(render).catch(() => { /* écran d'erreur déjà affiché */ });
