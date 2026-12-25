/* Espace agent : réclamations, pannes réseau, clients. */
import { CATEGORY, PRIORITY, SENTIMENT, ZONES, act, ago, api, ask, badge, closeLayer, drawer, empty, esc, every, fmt, icon, kpi, num, pick, safe, statusBadge, toast } from "./core.js";

export const DIAG = { self_fixed: "Corrigé à distance", known_outage: "Panne connue", suspected_outage: "Panne suspectée", line_fault: "Défaut de ligne", no_fault: "Aucun défaut" };

/* ------------------------------------------------------------------ Réclamations */
async function complaints(el) {
  const f = { zone: "", open: "true" };
  el.innerHTML = `<div class="grid g4" id="kpis"></div><div class="card mt-lg"><div class="card-head"><div><h3>Réclamations à traiter</h3><p>Les cas simples sont déjà résolus par la plateforme. Il reste ceux qui demandent une décision humaine.</p></div>
      <div class="row"><select class="input" data-f="open" aria-label="Statut"><option value="true">En cours</option><option value="">Toutes</option></select>
      <select class="input" data-f="zone" aria-label="Zone"><option value="">Toutes les zones</option>${ZONES.map((z) => `<option>${z}</option>`).join("")}</select></div></div>
    <div class="table-wrap"><table class="table"><thead><tr><th>Réclamation</th><th>Client</th><th>Catégorie (IA)</th><th>Priorité</th><th>Ton</th><th>Statut</th><th>Échéance</th></tr></thead><tbody id="rows"></tbody></table></div></div>`;
  const draw = async () => {
    const q = new URLSearchParams({ limit: "150", ...(f.open ? { open_only: "true" } : {}), ...(f.zone ? { zone: f.zone } : {}) });
    const [list, st] = await Promise.all([safe(() => api("complaint", `/complaints?${q}`), []), safe(() => api("complaint", "/stats"))]);
    el.querySelector("#kpis").innerHTML = kpi(st?.open ?? "—", "réclamations en cours", "inbox", "info") + kpi(st ? `${Math.round(st.auto_resolution_rate * 100)} %` : "—", "résolues automatiquement", "zap", "ok")
      + kpi((st?.by_status.TECHNICIAN_REQUIRED || 0) + (st?.by_status.TECHNICIAN_SCHEDULED || 0), "interventions techniques", "tool", "violet") + kpi(st?.escalated ?? "—", "délais dépassés", "alert", "warn");
    el.querySelector("#rows").innerHTML = list.map((c) => `<tr class="click" data-id="${esc(c.id)}"><td><b>${esc(c.id)}</b> ${c.escalated ? badge("Délai dépassé", "bad") : ""}<div class="small muted">${ago(c.created_at)}</div></td>
      <td>${esc(c.customer_id)}<div class="small muted">${esc(c.zone)}</div></td><td>${esc(CATEGORY[c.category || c.declared_category]?.[0] || "—")}</td><td>${pick(PRIORITY, c.priority)}</td>
      <td>${c.sentiment ? pick(SENTIMENT, c.sentiment) : "—"}</td><td>${statusBadge(c.status)}</td><td class="small">${c.status === "RESOLVED" ? "—" : fmt(c.due_at)}</td></tr>`).join("")
      || `<tr><td colspan="7">${empty("Aucune réclamation en attente", "check")}</td></tr>`;
    el.querySelectorAll("[data-id]").forEach((r) => (r.onclick = () => complaintDrawer(r.dataset.id, draw)));
  };
  el.querySelectorAll("[data-f]").forEach((s) => (s.onchange = () => { f[s.dataset.f] = s.value; draw(); }));
  await draw(); every(5000, draw);
}

async function complaintDrawer(id, after) {
  const [c, d] = await Promise.all([safe(() => api("complaint", `/complaints/${id}`)), safe(() => api("diagnostic", `/diagnostics/${id}`))]);
  if (!c) return;
  const resolvable = c.status !== "RESOLVED";
  const appt = c.status === "TECHNICIAN_SCHEDULED" ? (await safe(() => api("appointment", `/appointments?customer_id=${c.customer_id}&status=BOOKED`), [])).find((a) => a.complaint_id === c.id) : null;
  drawer(`<b style="font-size:16px">${esc(c.id)}</b> ${statusBadge(c.status)}<div class="small muted">Client ${esc(c.customer_id)} · ${esc(c.zone)} · ${fmt(c.created_at)}</div>`, `
    <p style="background:var(--surface-2);padding:12px 14px;border-radius:12px;margin:0">« ${esc(c.description)} »</p>
    <div class="section-title">Analyse IA</div>
    <dl class="kv"><dt>Catégorie</dt><dd>${esc(CATEGORY[c.category]?.[0] || c.category || "—")} <span class="muted small">(déclarée : ${esc(c.declared_category)})</span></dd>
      <dt>Priorité</dt><dd>${pick(PRIORITY, c.priority)}</dd><dt>Sentiment</dt><dd>${c.sentiment ? pick(SENTIMENT, c.sentiment) : "—"}</dd>
      <dt>Équipe</dt><dd>${esc(c.team || "—")}</dd><dt>À traiter avant</dt><dd>${fmt(c.due_at)} ${c.escalated ? badge("dépassée", "bad") : ""}</dd>
      ${c.outage_id ? `<dt>Panne liée</dt><dd>${badge(c.outage_id, "warn")}</dd>` : ""}</dl>
    ${d ? `<div class="section-title">Diagnostic automatique</div><div class="list-item"><div class="ic">${icon("zap")}</div><div><b>${esc(DIAG[d.result] || d.result)}</b><div class="small muted">${esc(d.details)}</div></div></div>` : ""}
    ${appt ? `<div class="section-title">Intervention</div><div class="list-item"><div class="ic">${icon("tool")}</div><div class="grow"><b>${esc(appt.technician)}</b><div class="small muted">${esc(fmt(appt.slot.replace(" ", "T")))}</div></div><button class="btn sm ok" id="ddone">${icon("check")} Intervention terminée</button></div>` : ""}
    ${c.resolution ? `<div class="section-title">Résolution</div><p class="small">${esc(c.resolution)} ${badge(c.resolution_mode, "ok")}</p>` : ""}
    <div class="section-title">Historique</div><ul class="timeline">${c.timeline.filter((t, i, a) => i === 0 || t.message !== a[i - 1].message).map((t) => `<li><time>${fmt(t.at)}</time>${esc(t.message)}</li>`).join("")}</ul>
    ${resolvable ? `<div class="section-title">Réponse au client</div><textarea id="resol" class="input" placeholder="Solution apportée, explication..."></textarea>` : ""}`,
  `<button class="btn" id="d360">${icon("user")} Fiche 360°</button>
   ${resolvable ? `<button class="btn primary" id="dres">${icon("check")} Résoudre et prévenir le client</button>` : ""}`);
  document.getElementById("ddone")?.addEventListener("click", () => act(() => api("appointment", `/appointments/${appt.id}/complete`, { method: "POST",
    body: { report: "Connecteur remplacé, ligne testée OK" } }), "Intervention terminée, client prévenu", () => { closeLayer(); after?.(); }));
  document.getElementById("d360")?.addEventListener("click", () => customerDrawer(c.customer_id));
  document.getElementById("dres")?.addEventListener("click", () => act(() => api("complaint", `/complaints/${id}/resolve`, { method: "POST",
    body: { resolution: document.getElementById("resol").value.trim() || "Traitée par votre conseiller" } }), "Réclamation résolue, client notifié", () => { closeLayer(); after?.(); }));
}

/* ------------------------------------------------------------------ Pannes */
async function outages(el) {
  const draw = async () => {
    const list = await safe(() => api("outage", "/outages"), []);
    const active = list.filter((o) => o.status === "ACTIVE");
    el.innerHTML = `
      <div class="grid g3">${kpi(active.length, "pannes actives", "alert", active.length ? "" : "ok")}${kpi(list.filter((o) => o.source === "auto").length, "détectées automatiquement", "sparkles", "violet")}
        ${kpi(list.reduce((a, o) => a + o.complaints_count, 0), "réclamations rattachées", "inbox", "info")}</div>
      <div class="card mt-lg"><div class="card-head"><div><h3>Historique des pannes</h3><p>Règle : 5 clients d’une même zone signalent le même problème en 10 minutes</p></div>
        <button class="btn" id="declare">${icon("plus")} Déclarer une panne</button></div>
        <div class="table-wrap"><table class="table"><thead><tr><th>Panne</th><th>Zone</th><th>Type</th><th>Origine</th><th>Réclamations</th><th>Détectée</th><th>Statut</th><th></th></tr></thead><tbody>
        ${list.map((o) => `<tr><td class="mono"><b>${esc(o.id)}</b></td><td>${esc(o.zone)}</td><td>${esc(o.category)}</td><td>${o.source === "auto" ? badge("Automatique", "violet") : badge("Manuelle", "plain")}</td>
          <td>${o.complaints_count}</td><td class="small">${fmt(o.detected_at)}</td><td>${o.status === "ACTIVE" ? badge("Active", "bad") : badge("Réparée", "ok")}<div class="small muted">${esc(o.root_cause || "")}</div></td>
          <td>${o.status === "ACTIVE" ? `<button class="btn sm ok" data-fix="${esc(o.id)}">${icon("check")} Réparée</button>` : ""}</td></tr>`).join("")
          || `<tr><td colspan="8">${empty("Aucune panne enregistrée", "check")}</td></tr>`}</tbody></table></div></div>`;
    el.querySelector("#declare")?.addEventListener("click", async () => {
      const v = await ask("Déclarer une panne", "Tous les clients de la zone seront prévenus par SMS.", [
        { name: "zone", label: "Zone", options: ZONES, value: "Nabeul" }, { name: "category", label: "Type", options: ["internet", "mobile"], value: "internet" },
        { name: "eta", label: "Durée estimée (minutes)", type: "number", value: "90" }], "Déclarer");
      if (v) act(() => api("outage", "/outages", { method: "POST", body: { zone: v.zone, category: v.category, eta_minutes: +v.eta || 90 } }), `Panne déclarée à ${v.zone} : clients prévenus`, draw);
    });
    el.querySelectorAll("[data-fix]").forEach((b) => (b.onclick = async () => {
      const v = await ask("Clôturer la panne", "Les réclamations liées seront résolues et la zone notifiée. Une compensation est accordée si la panne a duré plus d'une heure.",
        [{ name: "cause", label: "Cause racine", value: "Carte OLT défaillante remplacée" }], "Marquer réparée");
      if (v) act(() => api("outage", `/outages/${b.dataset.fix}/resolve`, { method: "POST", body: { root_cause: v.cause } }), "Panne réparée : clients notifiés", draw);
    }));
  };
  await draw(); every(6000, draw);
}

/* ------------------------------------------------------------------ Clients */
async function customers(el) {
  el.innerHTML = `<div class="card"><div class="toolbar"><div class="row" style="position:relative">${icon("search")}<input class="input" id="q" placeholder="Nom ou numéro client (ex. C0012)"></div>
    <select class="input" id="zone"><option value="">Toutes les zones</option>${ZONES.map((z) => `<option>${z}</option>`).join("")}</select>
    <label class="row small"><input type="checkbox" id="risk"> À risque uniquement</label><div class="grow"></div><span class="small muted" id="count"></span></div>
    <div class="table-wrap"><table class="table"><thead><tr><th>Client</th><th>Zone</th><th>Offre</th><th>Segment</th><th>Avoirs</th><th>Risque</th></tr></thead><tbody id="rows"></tbody></table></div></div>`;
  const draw = async () => {
    const q = new URLSearchParams({ limit: "100" });
    const s = el.querySelector("#q").value.trim(), z = el.querySelector("#zone").value;
    if (s) q.set("q", s); if (z) q.set("zone", z); if (el.querySelector("#risk").checked) q.set("at_risk", "true");
    const list = await safe(() => api("customer", `/customers?${q}`), []);
    el.querySelector("#count").textContent = `${list.length} client(s)`;
    el.querySelector("#rows").innerHTML = list.map((c) => `<tr class="click" data-id="${esc(c.id)}"><td><b>${esc(c.full_name)}</b><div class="small muted">${esc(c.id)} · ${esc(c.phone)}</div></td>
      <td>${esc(c.zone)}</td><td>${esc(c.offer)}</td><td>${badge(c.segment === "business" ? "Entreprise" : "Particulier", "plain")}</td><td>${num(c.credits_tnd, 2)} TND</td>
      <td>${c.churn_risk ? badge(`Score ${c.churn_score}`, "bad") : badge("Stable", "ok")}</td></tr>`).join("") || `<tr><td colspan="6">${empty("Aucun client")}</td></tr>`;
    el.querySelectorAll("[data-id]").forEach((r) => (r.onclick = () => customerDrawer(r.dataset.id)));
  };
  let t; el.querySelector("#q").oninput = () => { clearTimeout(t); t = setTimeout(draw, 300); };
  el.querySelector("#zone").onchange = draw; el.querySelector("#risk").onchange = draw;
  await draw();
}

export async function customerDrawer(id) {
  const v = await safe(() => api("customer", `/customers/${id}/360`));
  if (!v) return;
  const c = v.customer;
  drawer(`<b style="font-size:16px">${esc(c.full_name)}</b><div class="small muted">${esc(c.id)} · Fiche 360°</div>`, `
    <div class="row wrap">${badge(c.offer, "info")}${badge(c.zone, "plain")}${c.churn_risk ? badge(`Risque de départ ${c.churn_score}`, "bad") : badge("Client stable", "ok")}${v.partial ? badge("Vue partielle", "warn") : ""}</div>
    <div class="section-title">Coordonnées</div><dl class="kv"><dt>Téléphone</dt><dd>${esc(c.phone)}</dd><dt>E-mail</dt><dd>${esc(c.email)}</dd><dt>Ligne</dt><dd class="mono">${esc(c.line_id)}</dd>
      <dt>Type</dt><dd>${c.segment === "business" ? "Entreprise" : "Particulier"}</dd><dt>Avoirs</dt><dd>${num(c.credits_tnd, 2)} TND</dd><dt>Bonus data</dt><dd>${c.data_bonus_gb} Go</dd></dl>
    <div class="section-title">Réclamations (${v.complaints.length})</div>
    ${v.complaints.map((x) => `<div class="list-item"><div class="ic">${icon(CATEGORY[x.declared_category]?.[1] || "message")}</div><div class="grow"><div class="row between"><b>${esc(x.id)}</b>${statusBadge(x.status)}</div>
      <div class="small muted">${esc(x.description.slice(0, 80))}… · ${ago(x.created_at)}</div></div></div>`).join("") || empty("Aucune réclamation")}
    <div class="section-title">Satisfaction</div>
    ${v.surveys.map((s) => `<div class="list-item">${icon("star")}<div>${esc(s.complaint_id)} : ${s.rating ? "★".repeat(s.rating) + "☆".repeat(5 - s.rating) : "<span class='muted'>sans réponse</span>"}</div></div>`).join("") || empty("Aucune enquête", "star")}
    ${c.churn_risk ? `<div class="mt"><button class="btn ok" id="churn">${icon("check")} Client recontacté</button></div>` : ""}
    ${v.partial ? `<p class="small muted">${icon("alert")} Un service est indisponible : la vue est partielle (dégradation gracieuse).</p>` : ""}`,
  `<button class="btn primary" id="newc">${icon("plus")} Enregistrer une réclamation</button>`);
  document.getElementById("newc").onclick = async () => {
    const labels = Object.fromEntries(Object.entries(CATEGORY).map(([k, [label]]) => [label, k]));
    const r = await ask("Enregistrer une réclamation", `${c.full_name} (${c.id}) appelle le service client. Notez son problème.`,
      [{ name: "category", label: "Sujet", options: Object.keys(labels) }, { name: "description", label: "Description", type: "textarea" }], "Enregistrer");
    if (!r) return;
    if (r.description.trim().length < 10) return toast("Décrivez le problème en quelques mots.", true);
    act(() => api("complaint", "/complaints", { method: "POST", body: { customer_id: id, category: labels[r.category], channel: "call_center", description: r.description.trim() } }),
      (x) => `Réclamation ${x.id} enregistrée`);
  };
  document.getElementById("churn")?.addEventListener("click", () => act(() => api("feedback", `/churn/${id}/handled`, { method: "POST" }), "Suivi enregistré", closeLayer));
}

export const views = { complaints, outages, customers };
