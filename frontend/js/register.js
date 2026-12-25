/* Inscription d'un client : crée sa fiche (PostgreSQL) et son compte de connexion (Keycloak). */
import { OFFERS, ZONES, api, esc, icon } from "./core.js";

const RULES = [[/.{10,}/, "10 caractères"], [/[A-Z]/, "une majuscule"], [/[0-9]/, "un chiffre"], [/[^A-Za-z0-9]/, "un caractère spécial"]];

export function renderRegister(app, login) {
  const select = (name, values) => `<select class="input" name="${name}" required><option value="">Choisir</option>${values.map((v) => `<option>${esc(v)}</option>`).join("")}</select>`;
  app.innerHTML = `<div class="register">
    <div class="logo"><div class="logo-mark">${icon("wifi")}</div><div>TelcoCare<small>CRM d'un opérateur télécom</small></div></div>
    <div class="card"><div class="card-head"><div><h3>Créer un compte client</h3><p>Vous pourrez déposer vos réclamations et suivre leur résolution.</p></div></div>
      <form novalidate>
        <label class="field">Prénom<input class="input" name="first_name" autocomplete="given-name" required minlength="2"></label>
        <label class="field">Nom<input class="input" name="last_name" autocomplete="family-name" required minlength="2"></label>
        <label class="field">E-mail<input class="input" name="email" type="email" autocomplete="email" required></label>
        <label class="field">Téléphone<input class="input" name="phone" type="tel" autocomplete="tel" placeholder="+216 20 123 456" required pattern="\\+?[0-9 ]{8,15}"></label>
        <label class="field">Zone${select("zone", ZONES)}</label>
        <label class="field">Offre${select("offer", OFFERS)}</label>
        <label class="field full">Identifiant de connexion<input class="input" name="username" autocomplete="username" autocapitalize="none" required pattern="[a-z0-9._\\-]{3,30}">
          <small>3 à 30 caractères : minuscules, chiffres, point ou tiret</small></label>
        <label class="field">Mot de passe<input class="input" name="password" type="password" autocomplete="new-password" required>
          <small>Au moins ${RULES.map((r) => r[1]).join(", ")}</small></label>
        <label class="field">Confirmer le mot de passe<input class="input" name="confirm" type="password" autocomplete="new-password" required></label>
        <div class="full form-error" role="alert"></div>
        <div class="full row between"><a class="back-link" href="#/">Retour à l'accueil</a><button class="btn primary">Créer mon compte</button></div>
      </form></div></div>`;
  const form = app.querySelector("form"), error = app.querySelector(".form-error");
  const refuse = (text, field) => { error.textContent = text; form.elements[field]?.focus(); };
  form.onsubmit = async (e) => {
    e.preventDefault(); error.textContent = "";
    const v = Object.fromEntries(new FormData(form));
    const bad = [...form.elements].find((f) => f.name && !f.checkValidity());
    if (bad) return refuse(bad.value ? `Vérifiez le champ « ${bad.closest("label").firstChild.textContent.trim()} ».` : "Remplissez tous les champs.", bad.name);
    const missing = RULES.filter(([re]) => !re.test(v.password)).map((r) => r[1]);
    if (missing.length) return refuse(`Il manque dans le mot de passe : ${missing.join(", ")}.`, "password");
    if (v.password !== v.confirm) return refuse("Les deux mots de passe sont différents.", "confirm");
    delete v.confirm;
    const btn = form.querySelector("button"); btn.disabled = true;
    try { created(app, await api("customer", "/register", { method: "POST", body: v }), login); }
    catch (err) { btn.disabled = false; refuse(err.status === 429 ? "Trop d'inscriptions en peu de temps. Réessayez dans une minute." : err.message); }
  };
  form.elements.first_name.focus();
}

function created(app, account, login) {
  app.innerHTML = `<div class="denied"><div class="ic" style="background:var(--ok-50);color:var(--ok)">${icon("check")}</div><h2>Compte créé</h2>
    <p class="muted">Bienvenue ${esc(account.full_name)}. Votre numéro client est <b>${esc(account.customer_id)}</b>.</p>
    <p class="muted">Votre identifiant de connexion : <b>${esc(account.username)}</b></p>
    <button class="btn primary" id="go">${icon("arrow")} Ouvrir mon espace</button></div>`;
  app.querySelector("#go").onclick = () => login("client", { name: account.full_name, username: account.username, roles: ["client"], customer_id: account.customer_id });
}
