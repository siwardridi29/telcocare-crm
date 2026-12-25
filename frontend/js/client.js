/* Espace client : déposer une réclamation, suivre son traitement, recevoir les messages. */
import { CATEGORY, S, act, ago, api, empty, esc, every, fmt, icon, num, safe, statusBadge } from "./core.js";

const me = () => S.user.customer_id;
const STEPS = ["Reçue", "Analysée", "En traitement", "Résolue"];
const stepIndex = (s) => (s === "SUBMITTED" ? 0 : s === "CLASSIFIED" ? 1 : s === "RESOLVED" ? 4 : 2);
const stepper = (status) => {
  const idx = stepIndex(status);
  return `<div class="stepper">${STEPS.map((label, i) => {
    const cls = i < idx ? "done" : i === idx ? "cur" : "";
    return `<div class="step ${cls}"><div class="dot">${i < idx ? icon("check") : i + 1}</div>${label}</div>`;
  }).join("")}</div>`;
};
const timeline = (steps) => `<ul class="timeline">${steps.filter((t, i) => i === 0 || t.message !== steps[i - 1].message)
  .map((t) => `<li><time>${fmt(t.at)}</time>${esc(t.message)}</li>`).join("")}</ul>`;
const NOTIF_ICON = { email: "file", push: "bell", sms: "message" };

/* ------------------------------------------------------------------ Une seule page : déposer, suivre, être prévenu */
async function home(el) {
  const c = await safe(() => api("customer", `/customers/${me()}`));
  if (!c) { el.innerHTML = empty("Votre profil est momentanément indisponible. Réessayez dans un instant.", "user"); return; }
  el.innerHTML = `
    <section class="hero-client"><div style="position:relative;z-index:1"><h2>Bonjour ${esc((S.user.name || c.full_name).split(" ")[0])}</h2>
      <div class="chips"><span class="chip">${icon("wifi")}${esc(c.offer)}</span><span class="chip">${icon("map")}${esc(c.zone)}</span><span class="chip">${icon("key")}Client ${esc(c.id)}</span></div></div>
      <div class="row gap-lg" id="perks" style="position:relative;z-index:1"></div></section>
    <div id="zone-alert"></div>
    <div class="client-grid mt-lg">
      <div class="stack">
        <div class="card"><div class="card-head"><h3>Déposer une réclamation</h3><span class="small muted" id="draft" aria-live="polite"></span></div>
          <div class="cat-grid compact">${Object.entries(CATEGORY).map(([k, [label, ic]]) => `<button class="cat" data-cat="${k}" aria-pressed="false"><div class="ic">${icon(ic)}</div><b>${label}</b></button>`).join("")}</div>
          <textarea id="desc" class="input mt" aria-label="Description du problème" placeholder="Décrivez le problème. Par exemple : plus d'internet depuis ce matin, la box clignote rouge."></textarea>
          <div class="row between mt"><span class="small" id="form-error" style="color:var(--bad)" aria-live="polite"></span><button class="btn primary" id="send">Envoyer</button></div></div>
        <div class="card"><div class="card-head"><h3>Mes réclamations</h3></div><div id="list"></div></div>
      </div>
      <div class="stack"><div class="card" id="detail"></div><div class="card"><div class="card-head"><h3>Messages reçus</h3>${icon("bell")}</div><div id="notifs" style="max-height:300px;overflow:auto"></div></div></div>
    </div>`;
  bindForm(el);

  let last = "";
  const draw = async () => {
    const [cust, list, notifs, outages, appts, surveys] = await Promise.all([
      safe(() => api("customer", `/customers/${me()}`), c), safe(() => api("complaint", `/complaints?customer_id=${me()}`), []), safe(() => api("notification", `/notifications?customer_id=${me()}`)),
      safe(() => api("outage", "/outages/public"), []), safe(() => api("appointment", `/appointments?customer_id=${me()}`), []), safe(() => api("feedback", `/surveys?customer_id=${me()}`), [])]);
    if (!list.some((x) => x.id === S.openComplaint)) S.openComplaint = list[0]?.id;
    const detail = S.openComplaint ? await safe(() => api("complaint", `/complaints/${S.openComplaint}`)) : null;
    const sig = JSON.stringify([cust, list, notifs, outages, appts, surveys, detail]);
    if (sig === last || !el.querySelector("#list")) return;   // rien de nouveau : on ne touche pas à la page
    last = sig;
    const zone = outages.find((o) => o.zone === c.zone);
    el.querySelector("#perks").innerHTML = `<div><b style="font-size:20px">${num(cust.credits_tnd, 2)} TND</b><div class="small">d'avoirs</div></div><div><b style="font-size:20px">${cust.data_bonus_gb} Go</b><div class="small">offerts</div></div>`;
    el.querySelector("#zone-alert").innerHTML = zone ? `<div class="card mt-lg" style="border-color:#fde68a;background:var(--warn-50)"><div class="row">${icon("alert")}<div><b>Panne réseau en cours à ${esc(zone.zone)}</b>
      <div class="small">Nos équipes interviennent. Vous serez prévenu dès le rétablissement, inutile de nous contacter.</div></div></div></div>` : "";
    el.querySelector("#list").innerHTML = list.map((x) => `<div class="select-item list-item ${x.id === S.openComplaint ? "active" : ""}" data-id="${esc(x.id)}" tabindex="0" role="button"><div class="ic">${icon(CATEGORY[x.declared_category]?.[1] || "message")}</div>
      <div class="grow"><div class="row between"><b>${esc(CATEGORY[x.declared_category]?.[0] || "")}</b>${statusBadge(x.status)}</div><div class="small muted">${esc(x.id)} · ${ago(x.created_at)}</div></div></div>`).join("") || empty("Aucune réclamation pour le moment", "check");
    el.querySelectorAll("[data-id]").forEach((d) => { d.onclick = () => { S.openComplaint = d.dataset.id; draw(); }; d.onkeydown = (e) => { if (e.key === "Enter") d.onclick(); }; });
    el.querySelector("#detail").innerHTML = detail ? detailCard(detail, appts, surveys) : `<div class="card-head"><h3>Suivi</h3></div>${empty("Le traitement de votre réclamation s'affichera ici, étape par étape.", "activity")}`;
    el.querySelector("#notifs").innerHTML = !notifs ? empty("Messages momentanément indisponibles. Vos réclamations continuent d'être traitées.", "alert") : notifs.slice(0, 12).map((n) => `<div class="list-item"><div class="ic">${icon(NOTIF_ICON[n.channel] || "bell")}</div><div><div class="small">${esc(n.message)}</div><div class="small muted">${ago(n.at)}</div></div></div>`).join("") || empty("Aucun message", "bell");
    bindBooking(el, draw); bindStars(el, draw);
  };
  S.redraw = draw;
  await draw(); every(3000, draw);
}

/* Le brouillon est enregistré côté serveur (Dapr State + Redis, 24 h) : on peut le reprendre sur un autre appareil. */
function bindForm(el) {
  let cat = null, timer;
  const desc = el.querySelector("#desc"), note = el.querySelector("#draft"), err = el.querySelector("#form-error");
  const select = (k) => { cat = k; el.querySelectorAll(".cat").forEach((x) => { x.classList.toggle("sel", x.dataset.cat === k); x.setAttribute("aria-pressed", x.dataset.cat === k); }); };
  const save = () => { clearTimeout(timer); timer = setTimeout(async () => {
    const r = await safe(() => api("complaint", `/drafts/${me()}`, { method: "PUT", body: { category: cat, description: desc.value } }));
    note.textContent = r?.saved ? "Brouillon enregistré" : "";
  }, 700); };
  safe(() => api("complaint", `/drafts/${me()}`)).then((d) => { if (d?.description && !desc.value) { desc.value = d.description; if (d.category) select(d.category); note.textContent = "Brouillon repris"; } });
  el.querySelectorAll(".cat").forEach((b) => (b.onclick = () => { select(b.dataset.cat); err.textContent = ""; if (desc.value) save(); }));
  desc.oninput = () => { err.textContent = ""; save(); };
  el.querySelector("#send").onclick = async (e) => {
    const description = desc.value.trim();
    if (!cat) { err.textContent = "Choisissez un sujet."; return; }
    if (description.length < 10) { err.textContent = "Décrivez le problème en quelques mots."; return; }
    clearTimeout(timer); e.target.disabled = true;
    const c = await act(() => api("complaint", "/complaints", { method: "POST", body: { customer_id: me(), category: cat, channel: "web", description } }), "Réclamation envoyée");
    e.target.disabled = false;
    if (!c) return;
    S.openComplaint = c.id; desc.value = ""; note.textContent = ""; select(null); S.redraw?.();
  };
}

function detailCard(d, appts, surveys) {
  const appt = appts.find((a) => a.complaint_id === d.id && a.status !== "CANCELLED"), survey = surveys.find((s) => s.complaint_id === d.id);
  return `<div class="card-head"><div><h3>Suivi de ${esc(d.id)}</h3><p>« ${esc(d.description)} »</p></div>${statusBadge(d.status)}</div>${stepper(d.status)}
    ${d.resolution ? `<div class="card" style="background:var(--ok-50);border-color:#a7f3d0;box-shadow:none;padding:14px;margin-bottom:12px"><b>Résolue</b><div class="small">${esc(d.resolution)}</div></div>` : ""}
    ${appt ? appointmentBlock(appt) : ""}${survey ? surveyBlock(survey) : ""}<div class="section-title">Étapes</div>${timeline(d.timeline)}`;
}

function appointmentBlock(a) {
  if (a.status === "PROPOSED") {
    return `<div class="card mt" style="box-shadow:none;border-color:#ddd6fe;background:var(--violet-50)"><b>${icon("calendar")} Choisissez un créneau d'intervention</b>
      <div class="small muted">Technicien : ${esc(a.technician)}</div><div class="row wrap mt">${a.proposed_slots.map((s) => `<button class="btn sm" data-book="${esc(a.id)}" data-slot="${esc(s)}">${esc(fmt(s.replace(" ", "T"), { weekday: "short", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }))}</button>`).join("")}</div></div>`;
  }
  return `<div class="list-item">${icon("calendar")}<div><b>Intervention ${a.status === "COMPLETED" ? "réalisée" : "confirmée"}</b><div class="small muted">${esc(a.technician)} · ${a.slot ? esc(fmt(a.slot.replace(" ", "T"))) : ""} ${a.report ? "· " + esc(a.report) : ""}</div></div></div>`;
}
function surveyBlock(s) {
  if (s.answered) return `<div class="list-item">${icon("star")}<div><b>Merci pour votre avis</b><div class="small muted">Note : ${"★".repeat(s.rating)}${"☆".repeat(5 - s.rating)}</div></div></div>`;
  return `<div class="card mt" style="box-shadow:none;background:var(--warn-50);border-color:#fde68a"><div class="row between"><b>Êtes-vous satisfait du traitement ?</b>
    <span class="stars">${[1, 2, 3, 4, 5].map((r) => `<button data-rate="${esc(s.id)}" data-v="${r}" title="${r}/5">${icon("star")}</button>`).join("")}</span></div></div>`;
}
function bindBooking(el, after) {
  el.querySelectorAll("[data-book]").forEach((b) => (b.onclick = () =>
    act(() => api("appointment", `/appointments/${b.dataset.book}/book`, { method: "POST", body: { slot: b.dataset.slot } }), "Rendez-vous confirmé", after)));
}
function bindStars(el, after) {
  el.querySelectorAll("[data-rate]").forEach((b) => (b.onclick = () =>
    act(() => api("feedback", `/surveys/${b.dataset.rate}`, { method: "POST", body: { rating: +b.dataset.v } }), "Merci pour votre avis !", after)));
}

export const views = { home };
