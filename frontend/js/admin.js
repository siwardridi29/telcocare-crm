/* Espace administrateur : pilotage, supervision (état, incidents, Grafana, logs, traces, Kafka), sécurité. */
import { CATEGORY, CFG, ROLES, S, act, ago, api, ask, badge, columns, empty, esc, every, fmt, hbars, icon, kpi, num, prom, safe } from "./core.js";
import { DIAG } from "./agent.js";

const SERVICES = ["customer-service", "complaint-service", "ai-service", "diagnostic-service", "outage-service", "billing-service",
  "appointment-service", "notification-service", "feedback-service", "analytics-service", "aiops-agent"];
const API_ID = (svc) => (svc === "aiops-agent" ? "aiops" : svc.replace("-service", ""));
const SEV = { critical: "bad", high: "bad", warning: "warn", info: "info" };
const RISK = { low: ["Risque faible", "ok"], medium: ["Risque moyen", "warn"], high: ["Risque élevé", "bad"] };

/* ------------------------------------------------------------------ Pilotage */
async function dashboard(el) {
  const draw = async () => {
    const [k, tl, outages] = await Promise.all([safe(() => api("analytics", "/kpis")), safe(() => api("analytics", "/kpis/timeline"), []), safe(() => api("outage", "/outages?status=ACTIVE"), [])]);
    if (!k) { el.innerHTML = empty("Indicateurs indisponibles (analytics-service)", "chart"); return; }
    const catRows = Object.entries(k.complaints_by_category).map(([c, v]) => ({ label: CATEGORY[c]?.[0] || c, value: v })).sort((a, b) => b.value - a.value);
    const zoneRows = Object.entries(k.complaints_by_zone).map(([z, v]) => ({ label: z, value: v, color: outages.some((o) => o.zone === z) ? "var(--warn)" : undefined })).sort((a, b) => b.value - a.value);
    const sent = k.sentiment || {}, totalSent = Object.values(sent).reduce((a, b) => a + b, 0) || 1;
    const diagRows = Object.entries(k.diagnosis_results).map(([d, v]) => ({ label: DIAG[d] || d, value: v, color: d === "self_fixed" ? "var(--ok)" : d.includes("outage") ? "var(--warn)" : "var(--info)" }));
    el.innerHTML = `
      <div class="grid g4">
        ${kpi(num(k.complaints_submitted), "réclamations sur 24 h", "inbox", "info")}
        ${kpi(`${Math.round(k.auto_resolution_rate * 100)} %`, "résolues automatiquement", "zap", "ok")}
        ${kpi(k.avg_resolution_minutes === null ? "—" : k.avg_resolution_minutes < 1 ? "< 1 min" : `${num(k.avg_resolution_minutes, 1)} min`, "délai moyen de résolution", "clock", "violet")}
        ${kpi(k.csat_average === null ? "—" : `${num(k.csat_average, 2)} / 5`, "satisfaction client", "star", "warn")}
        ${kpi(num(k.outages_detected), "pannes détectées automatiquement", "wifi")}
        ${kpi(`${num(k.credits_tnd, 2)} TND`, "avoirs émis automatiquement", "receipt", "violet")}
        ${kpi(num(k.escalations), "délais dépassés", "alert", "warn")}
        ${kpi(num(k.churn_alerts), "clients à risque de départ", "heart", "info")}
      </div>
      <div class="grid g-main mt-lg">
        <div class="card"><div class="card-head"><div><h3>Réclamations par heure</h3><p>24 dernières heures</p></div>${badge("Calculé depuis Kafka", "plain")}</div>
          ${columns(tl.map((p) => ({ label: p.hour, short: p.hour.slice(11, 13) + "h", value: p.complaints })))}</div>
        <div class="card"><div class="card-head"><div><h3>Pannes actives</h3><p>Détection automatique</p></div>${icon("wifi")}</div>
          ${outages.map((o) => `<div class="list-item"><div class="ic" style="color:var(--warn)">${icon("alert")}</div><div class="grow"><b>${esc(o.zone)}</b> · ${esc(o.category)}
            <div class="small muted">${o.complaints_count} réclamations · ${ago(o.detected_at)}</div></div>${badge(o.id, "plain")}</div>`).join("") || empty("Aucune panne en cours", "check")}</div>
      </div>
      <div class="grid g3 mt-lg">
        <div class="card"><div class="card-head"><h3>Par catégorie (IA)</h3></div>${hbars(catRows)}</div>
        <div class="card"><div class="card-head"><h3>Par zone</h3><span class="small muted">orange = panne active</span></div>${hbars(zoneRows, "var(--info)")}</div>
        <div class="card"><div class="card-head"><h3>Diagnostic automatique</h3></div>${hbars(diagRows)}
          <div class="section-title">Ton des clients</div>
          <div style="display:flex;height:12px;border-radius:99px;overflow:hidden;background:var(--line-2)">
            <div style="width:${(100 * (sent.negative || 0)) / totalSent}%;background:var(--bad)"></div><div style="width:${(100 * (sent.neutral || 0)) / totalSent}%;background:#cbd5e1"></div><div style="width:${(100 * (sent.positive || 0)) / totalSent}%;background:var(--ok)"></div></div>
          <div class="row small muted mt" style="margin-top:6px"><span>Négatif ${sent.negative || 0}</span><span>Neutre ${sent.neutral || 0}</span><span>Positif ${sent.positive || 0}</span></div></div>
      </div>`;
  };
  await draw(); every(8000, draw);
}

/* ------------------------------------------------------------------ Incidents AIOps */
async function aiops(el) {
  let last = "";
  const draw = async () => {
    const [k, incidents] = await Promise.all([safe(() => api("aiops", "/kpis")), safe(() => api("aiops", "/incidents"), [])]);
    const sig = JSON.stringify([k?.open, k?.incidents_total, incidents]);
    if (sig === last) return;   // rien de nouveau : on ne referme pas ce que l'administrateur est en train de lire
    last = sig;
    const opened = new Set([...el.querySelectorAll("details[open]")].map((d) => d.dataset.id));
    el.innerHTML = `<div class="grid g4">${kpi(k?.open ?? "—", "incidents ouverts", "alert", k?.open ? "" : "ok")}${kpi(k?.incidents_total ?? "—", "incidents traités", "layers", "info")}
      ${kpi(k ? `${num(k.mttd_minutes, 1)} min` : "—", "MTTD (temps de détection)", "eye", "violet")}${kpi(k ? `${num(k.mttr_minutes, 1)} min` : "—", "MTTR (temps de rétablissement)", "clock", "warn")}</div>
      <div class="card mt-lg"><div class="card-head"><div><h3>Incidents techniques</h3><p>Ouverts par les alertes Prometheus. L'agent AIOps propose, l'administrateur décide : rien n'est exécuté automatiquement.</p></div>
        <div class="row"><button class="btn" id="scan">${icon("refresh")} Scanner</button><button class="btn primary" id="sim">${icon("play")} Simuler un incident</button></div></div>
        ${incidents.map(incidentCard).join("") || empty("Aucun incident. La plateforme est saine.", "check")}</div>`;
    el.querySelectorAll("details").forEach((d) => { d.open = opened.has(d.dataset.id); });
    el.querySelector("#sim")?.addEventListener("click", async () => {
      const v = await ask("Simuler un incident", "Crée un incident à partir de données simulées (sans rien casser).", [
        { name: "runbook", label: "Scénario", options: ["ServiceDown", "HighErrorRate", "HighLatency", "EventConsumerErrors", "ComplaintSpike", "SecurityRuntimeAlert"], value: "HighErrorRate" },
        { name: "service", label: "Service", options: SERVICES, value: "notification-service" }], "Simuler");
      if (v) act(() => api("aiops", "/simulate", { method: "POST", body: v }), "Incident simulé et diagnostiqué", draw);
    });
    el.querySelector("#scan")?.addEventListener("click", () => act(() => api("aiops", "/scan", { method: "POST" }), (r) => `${r.scanned} services analysés, ${r.opened.length} incident(s)`, draw));
    el.querySelectorAll("[data-decide]").forEach((b) => (b.onclick = () => {
      const [iid, pid, d] = b.dataset.decide.split("|");
      act(() => api("aiops", `/incidents/${iid}/proposals/${pid}/${d}`, { method: "POST", body: { comment: "" } }), (r) => r.next_step || "Proposition refusée", draw);
    }));
    el.querySelectorAll("[data-close]").forEach((b) => (b.onclick = async () => {
      const v = await ask("Clôturer l'incident", "Indiquez la cause racine et l'action menée, après vérification des indicateurs.", [{ name: "note", label: "Note de clôture", type: "textarea", value: "Action exécutée, taux d'erreur revenu sous 1 %" }], "Clôturer");
      if (v) act(() => api("aiops", `/incidents/${b.dataset.close}/resolve`, { method: "POST", body: { note: v.note } }), "Incident clôturé", draw);
    }));
  };
  await draw(); every(6000, draw);
}

function incidentCard(i) {
  const open = i.status !== "RESOLVED";
  return `<div class="card incident ${i.severity} ${open ? "" : "resolved"}" style="box-shadow:none">
    <div class="row between wrap"><div class="row"><b>${esc(i.id)}</b><span>${esc(i.title)}</span>${badge(i.service, "plain")}</div>
      <div class="row">${badge(i.severity, SEV[i.severity])}${badge({ DIAGNOSED: "Diagnostiqué", ACTION_APPROVED: "Action autorisée", RESOLVED: "Résolu" }[i.status] || i.status, open ? "info" : "ok")}
      <span class="small muted">${esc(i.source)} · ${ago(i.opened_at)}</span></div></div>
    <p style="margin:10px 0 6px">${esc(i.summary)} <span class="small muted">(${i.summary_method === "llm" ? "résumé LLM" : "modèle de texte"})</span></p>
    <details data-id="${esc(i.id)}"><summary class="small" style="cursor:pointer;font-weight:600">Hypothèses et ${i.proposals.length} action(s) proposée(s)</summary>
      <ul class="small">${i.hypotheses.map((h) => `<li>${esc(h)}</li>`).join("")}</ul>
      ${i.proposals.map((p) => `<div class="prop"><div><div class="row wrap"><b>${esc(p.action)}</b>${badge(...RISK[p.risk])}</div><div class="mt" style="margin-top:6px"><code>${esc(p.command)}</code></div>
        <div class="small muted" style="margin-top:6px">Prérequis : ${esc(p.prerequisites)} · Retour arrière : ${esc(p.rollback)}</div></div>
        <div>${p.status === "PROPOSED" && open ? `<div class="row"><button class="btn sm ok" data-decide="${esc(i.id)}|${p.id}|approve">Autoriser</button><button class="btn sm danger" data-decide="${esc(i.id)}|${p.id}|reject">Refuser</button></div>`
          : badge(`${p.status === "APPROVED" ? "Autorisée" : p.status === "REJECTED" ? "Refusée" : p.status}${p.decided_by ? " · " + p.decided_by : ""}`, p.status === "APPROVED" ? "ok" : "")}</div></div>`).join("")}
    </details>
    ${open ? `<div class="row mt"><button class="btn sm" data-close="${esc(i.id)}">${icon("check")} Clôturer après vérification</button></div>` : !open ? `<p class="small muted" style="margin:8px 0 0">Clôture : ${esc(i.resolution_note || "")}</p>` : ""}
  </div>`;
}

/* ------------------------------------------------------------------ Supervision */
const O = () => CFG.obs || {};
function grafanaExplore(datasource, expr) {
  const pane = { datasource: datasource.uid, queries: [{ refId: "A", datasource, ...(expr ? { expr } : { queryType: "traceqlSearch", filters: [] }) }], range: { from: "now-1h", to: "now" } };
  return `${O().grafana}/explore?schemaVersion=1&orgId=1&kiosk&panes=${encodeURIComponent(JSON.stringify({ a: pane }))}`;
}
function obsTabs() {
  const o = O(), tabs = [{ id: "health", label: "État des services", icon: "activity" }, { id: "incidents", label: "Incidents", icon: "sparkles" }];
  if (o.grafana) tabs.push(
    { id: "g-metier", label: "Grafana métier", icon: "chart", url: `${o.grafana}/d/telcocare-metier/?orgId=1&kiosk&theme=light&refresh=10s` },
    { id: "g-tech", label: "Grafana technique", icon: "cpu", url: `${o.grafana}/d/telcocare-technique/?orgId=1&kiosk&theme=light&refresh=10s` },
    { id: "logs", label: "Logs (Loki)", icon: "file", url: grafanaExplore({ type: "loki", uid: "loki" }, '{container=~".+-service|aiops-agent"} | json | level=~"ERROR|WARNING"') });
  if (o.traces === "tempo" && o.grafana) tabs.push({ id: "traces", label: "Traces (Tempo)", icon: "git", url: grafanaExplore({ type: "tempo", uid: "tempo" }) });
  if (o.traces === "jaeger" && o.jaeger) tabs.push({ id: "traces", label: "Traces (Jaeger)", icon: "git", url: `${o.jaeger}/search?service=complaint-service` });
  if (o.kafkaUi) tabs.push({ id: "kafka", label: "Kafka", icon: "layers", url: `${o.kafkaUi}/` });
  if (o.prometheus) tabs.push({ id: "prom", label: "Prometheus", icon: "database", url: `${o.prometheus}/alerts` });
  if (o.alertmanager) tabs.push({ id: "am", label: "Alertmanager", icon: "bell", url: `${o.alertmanager}/` });
  return tabs;
}

async function supervision(el) {
  const tabs = obsTabs();
  let current = S.obsTab && tabs.find((t) => t.id === S.obsTab) ? S.obsTab : "health";
  const drawTabs = () => {
    el.innerHTML = `<div class="tabs">${tabs.map((t) => `<button data-tab="${t.id}" class="${t.id === current ? "active" : ""}">${icon(t.icon)}${t.label}</button>`).join("")}</div><div id="obs"></div>`;
    el.querySelectorAll("[data-tab]").forEach((b) => (b.onclick = () => { current = S.obsTab = b.dataset.tab; S.timers.forEach(clearInterval); S.timers = []; drawTabs(); }));
    const t = tabs.find((x) => x.id === current), box = el.querySelector("#obs");
    if (current === "health") return health(box);
    if (current === "incidents") return aiops(box);
    box.innerHTML = `<div class="row between" style="margin-bottom:10px"><span class="small muted">${icon("lock")} Accès contrôlé par la passerelle (rôle Administrateur)</span>
      <a class="btn sm" href="${esc(t.url.replace("&kiosk", ""))}" target="_blank" rel="noopener">${icon("external")} Ouvrir dans un nouvel onglet</a></div>
      <iframe class="frame" src="${esc(t.url)}" title="${esc(t.label)}"></iframe>`;
  };
  drawTabs();
}

async function health(box) {
  const draw = async () => {
    const o = O();
    if (!o.prometheus) {
      const checks = await Promise.all(SERVICES.map(async (s) => [s, !!(await safe(() => fetch(`/api/${API_ID(s)}/health/ready`).then((r) => r.ok)))]));
      box.innerHTML = `<div class="card"><div class="card-head"><div><h3>Santé des services</h3><p>Prometheus n'est pas disponible dans ce mode (exécution locale) : sondes /health uniquement.</p></div></div>
        <div class="health">${checks.map(([s, ok]) => `<div class="svc"><b><span class="dot-s ${ok ? "ok" : "bad"}"></span>${esc(s)}</b><div class="m">${ok ? "prêt" : "indisponible"}</div></div>`).join("")}</div></div>`;
      return;
    }
    const [up, reps, pending, rps, err, p95, topics, alerts] = await Promise.all([
      prom('max by (service) (up{crm="true"})'), prom('max by (deployment) (kube_deployment_status_replicas_available{namespace="telcocare"})'),
      prom("sum(crm_outbox_pending)"), prom("sum by (crm_service) (rate(crm_http_requests_total[5m]))"),
      prom('sum by (crm_service) (rate(crm_http_requests_total{status=~"5.."}[5m])) / sum by (crm_service) (rate(crm_http_requests_total[5m]))'),
      prom("histogram_quantile(0.95, sum by (le, crm_service) (rate(crm_http_request_duration_seconds_bucket[5m])))"),
      prom("sum by (topic) (increase(crm_events_published_total[1h]))"),
      safe(() => fetch(`${o.prometheus}/api/v1/alerts`).then((r) => r.json()).then((j) => j.data.alerts), []),
    ]);
    const val = (arr, key, name) => { const m = arr.find((x) => x.metric[key] === name); return m ? +m.value[1] : null; };
    const firing = alerts.filter((a) => a.state === "firing");
    const svcs = SERVICES.map((s) => ({ s, reps: val(reps, "deployment", s), up: val(reps, "deployment", s) === 0 ? 0 : val(up, "service", s), rps: val(rps, "crm_service", s), err: val(err, "crm_service", s), p95: val(p95, "crm_service", s) }));
    box.innerHTML = `<div class="grid g4">${kpi(`${svcs.filter((x) => x.up === 1).length}/${SERVICES.length}`, "services disponibles", "server", svcs.some((x) => x.up === 0) ? "" : "ok")}
        ${kpi(num(svcs.reduce((a, x) => a + (x.rps || 0), 0), 2), "requêtes / seconde", "activity", "info")}
        ${kpi(firing.length, "alertes actives", "bell", firing.length ? "" : "ok")}
        ${kpi(num(pending[0] ? +pending[0].value[1] : 0), "événements en attente d’envoi", "layers", "violet")}</div>
      <div class="card mt-lg"><div class="card-head"><div><h3>Santé des microservices</h3><p>Débit, erreurs, latence (Prometheus). ×2 ou ×3 : réplicas ajoutés par l’autoscaling.</p></div>${badge("rafraîchi toutes les 10 s", "plain")}</div>
        <div class="health">${svcs.map((x) => {
          const st = x.up === 0 ? "bad" : (x.err || 0) > 0.05 || (x.p95 || 0) > 1 ? "warn" : x.up === 1 ? "ok" : "";
          return `<div class="svc"><b><span class="dot-s ${st}"></span>${esc(x.s)}${x.reps > 1 ? ` ${badge(`×${x.reps}`, "plain violet")}` : ""}</b><div class="m"><span>${x.up === 0 ? "ARRÊTÉ" : `${num(x.rps, 2)} req/s`}</span>
            <span>err ${x.err === null ? "0" : num(x.err * 100, 1)} %</span><span>p95 ${x.p95 === null || Number.isNaN(x.p95) ? "—" : num(x.p95 * 1000) + " ms"}</span></div></div>`;
        }).join("")}</div></div>
      <div class="grid g2 mt-lg">
        <div class="card"><div class="card-head"><div><h3>Alertes Prometheus</h3><p>Transmises par Alertmanager à l'agent AIOps</p></div>${icon("bell")}</div>
          ${alerts.map((a) => `<div class="list-item"><span class="dot-s ${a.state === "firing" ? "bad" : "warn"}" style="margin-top:6px"></span><div class="grow"><b>${esc(a.labels.alertname)}</b> ${badge(a.state, a.state === "firing" ? "bad" : "warn")}
            <div class="small muted">${esc(a.annotations?.summary || "")} · ${ago(a.activeAt)}</div></div></div>`).join("") || empty("Aucune alerte : tout est nominal", "check")}</div>
        <div class="card"><div class="card-head"><div><h3>Flux d'événements Kafka (1 h)</h3><p>Messages publiés, par type d'événement</p></div>${icon("layers")}</div>
          ${hbars(topics.map((t) => ({ label: t.metric.topic, value: Math.round(+t.value[1]) })).sort((a, b) => b.value - a.value).slice(0, 12), "var(--violet)")}</div>
      </div>`;
  };
  await draw(); every(10000, draw);
}

/* ------------------------------------------------------------------ Sécurité et accès */
const RIGHTS = [
  ["Déposer et suivre ses propres réclamations", "client"], ["Voir les données d'un autre client", "agent", "admin"], ["Enregistrer la réclamation d'un client qui téléphone", "agent", "admin"], ["Répondre à une réclamation, terminer une intervention", "agent", "admin"],
  ["Déclarer ou réparer une panne réseau", "agent", "admin"], ["Indicateurs de pilotage", "admin"], ["Supervision : Grafana, Prometheus, Kafka, logs, traces", "admin"],
  ["Autoriser ou refuser une action de l'agent AIOps", "admin"], ["Journal d'audit", "admin"]];
const MEASURES = [["lock", "Connexion", "Keycloak, OpenID Connect + PKCE, jetons signés de 15 minutes"], ["key", "Droits", "3 rôles, vérifiés par chaque API (HTTP 403)"],
  ["layers", "Entre services", "Dapr : mTLS et liste blanche des appels autorisés"], ["server", "Réseau", "NetworkPolicies : tout est refusé, sauf les flux déclarés"],
  ["database", "Secrets", "générés au déploiement, un seul secret lisible par service"], ["git", "Pipeline", "Gitleaks, Semgrep, pip-audit, Trivy, Checkov, ZAP, signature Cosign"]];

async function security(el) {
  const roles = Object.keys(ROLES);
  const audit = await safe(() => api("aiops", "/audit?limit=30"), []);
  el.innerHTML = `<div class="grid g2">
      <div class="card"><div class="card-head"><div><h3>Qui a le droit de faire quoi</h3><p>Appliqué dans l'interface et vérifié par chaque API</p></div>
        ${CFG.authEnabled ? `<a class="btn sm" href="${CFG.keycloakPath}/admin/${CFG.realm}/console/" target="_blank" rel="noopener">${icon("external")} Keycloak</a>` : ""}</div>
        <div class="table-wrap"><table class="table matrix"><thead><tr><th>Action</th>${roles.map((r) => `<th>${ROLES[r].label}</th>`).join("")}</tr></thead><tbody>
        ${RIGHTS.map(([label, ...ok]) => `<tr><td>${esc(label)}</td>${roles.map((r) => `<td>${ok.includes(r) ? '<span class="yes">✓</span>' : '<span class="no">—</span>'}</td>`).join("")}</tr>`).join("")}</tbody></table></div></div>
      <div class="card"><div class="card-head"><div><h3>Protection à chaque niveau</h3><p>De la connexion au déploiement</p></div>${icon("shield")}</div>
        ${MEASURES.map(([ic, t, d]) => `<div class="list-item"><div class="ic">${icon(ic)}</div><div><b>${t}</b><div class="small muted">${d}</div></div></div>`).join("")}</div>
    </div>
    <div class="card mt-lg"><div class="card-head"><div><h3>Journal d'audit</h3><p>Chaque décision d'exploitation est tracée</p></div>${icon("file")}</div>
      ${audit.map((a) => `<div class="list-item"><div class="ic">${icon("file")}</div><div><b>${esc(AUDIT[a.action] || a.action)}</b> par ${esc(a.actor)} ${a.incident_id ? badge(a.incident_id, "plain") : ""}
        <div class="small muted">${fmt(a.at)} · ${esc(a.details)}</div></div></div>`).join("") || empty("Aucune décision enregistrée", "file")}</div>`;
}
const AUDIT = { incident_opened: "Incident ouvert", incident_resolved: "Incident clôturé", proposal_approve: "Action autorisée", proposal_reject: "Action refusée" };

export const views = { dashboard, supervision, security };
