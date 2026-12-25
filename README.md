# TelcoCare CRM

CRM cloud native pour un opérateur télécom : le client dépose une réclamation, la plateforme règle seule les cas simples,
envoie les autres à un agent et détecte les pannes de quartier à partir des réclamations.

> Projet : *Administration des services et exploitation d'un CRM Cloud Native* (microservices, Kafka, Docker,
> Kubernetes, Dapr, CI/CD, DevSecOps, observabilité, supervision, AIOps).

| | |
|---|---|
| **Problème** | Réponses lentes, clients sans suivi, et des centaines de dossiers séparés pour une même panne de quartier |
| **Objectif** | Résoudre vite, prévenir avant l'appel, et garder une plateforme qui résiste aux pannes |
| **Solution** | 11 microservices reliés par Kafka et Dapr, sur Kubernetes, avec 3 espaces : client, agent, administrateur |

**À lire en premier** : [SOUTENANCE.md](SOUTENANCE.md) (défendre le projet, 5 scénarios, questions du prof) et
[GUIDE.md](GUIDE.md) (installer et utiliser).

![Espace client](docs/img/espace-client.png)

## Architecture

```mermaid
flowchart LR
  subgraph Clients
    B[Espace client / agent / administrateur]
  end
  B -->|HTTPS| IN[Ingress NGINX] --> FE[frontend<br/>nginx + reverse proxy]
  FE --> CUS[customer] & CMP[complaint] & OUT[outage] & APP[appointment] & FB[feedback] & AN[analytics] & OPS[aiops-agent]
  subgraph Dapr["Sidecars Dapr (mTLS, accès deny-by-default)"]
    CMP -- invoke --> CUS
    DIA[diagnostic] -- invoke --> OUT
    NOT[notification] -- invoke --> CUS
  end
  CMP & AI[ai] & DIA & OUT & BIL[billing] & APP & FB & NOT & AN <-->|pub/sub| K[(Kafka)]
  CUS & CMP & DIA & OUT & BIL & APP & NOT & FB & AN & OPS --> PG[(PostgreSQL<br/>1 base par service)]
  CMP -->|Dapr State| RD[(Redis)]
  subgraph Observabilité
    P[Prometheus] --> AM[Alertmanager] -->|webhook| OPS
    L[Loki] ; T[Tempo / Jaeger] ; G[Grafana]
  end
  OPS -. lecture seule .-> P & L
  KC[Keycloak OIDC] -. JWT .-> FE
  F[Falco] -->|runtime| OPS
```

### Microservices

| Service | Rôle | Publie | Consomme |
|---|---|---|---|
| `customer-service` | Référentiel clients, fiche 360° | — | churn, avoirs, compensations |
| `complaint-service` | Dépôt et cycle de vie des réclamations (propriétaire du statut), SLA | `complaint.submitted/resolved/escalated` | tous les faits métier |
| `ai-service` | Classification, sentiment, priorité (règles explicables + LLM optionnel) | `complaint.classified` | `complaint.submitted` |
| `diagnostic-service` | État de zone, test de ligne, correction à distance | `diagnosis.completed` | `complaint.classified` |
| `outage-service` | Corrélation des réclamations ⇒ pannes de zone | `outage.detected/resolved`, `complaint.linked-outage` | `complaint.classified` |
| `billing-service` | Contrôle de facture, avoir automatique | `billing.credit-issued/explained` | `complaint.classified` |
| `appointment-service` | Créneaux et affectation des techniciens | `appointment.*` | `diagnosis.completed`, `complaint.linked-outage` |
| `notification-service` | SMS / e-mail / push (envois de masse par zone) | — | 12 topics |
| `feedback-service` | CSAT, compensations, risque de départ | `feedback.received`, `compensation.issued`, `churn.risk-detected` | classified, resolved, escalated, outage.resolved |
| `analytics-service` | Projection CQRS des événements en KPI | — | 12 topics |
| `aiops-agent` | Incidents d'exploitation, diagnostic, propositions, audit, MTTD/MTTR | `ops.incident-opened` | webhooks Alertmanager et Falco |

Chaque topic a **un seul producteur**. Le catalogue est dans [`libs/crmcommon/crmcommon/topics.py`](libs/crmcommon/crmcommon/topics.py).

### Correspondance avec le cahier des charges

| Exigence | Réalisation |
|---|---|
| Microservices | 11 services FastAPI + frontend, une base par service, socle commun `crmcommon` |
| Kafka | Bus d'événements (KRaft), un groupe de consommateurs par service, dead-letter `crm.deadletter`, outbox et inbox en base (ni perte, ni double traitement) |
| Dapr | Pub/Sub Kafka, State (Redis), service invocation (mTLS + contrôle d'accès), Secrets, Resiliency (retries, timeouts, disjoncteur), traçage |
| Docker | Image multi-stage unique, non-root, sans pip, HEALTHCHECK ; `docker-compose.yml` complet |
| Kubernetes | Kustomize base + overlays dev/prod, probes, limites CPU/mémoire, HPA et KEDA (retard Kafka), PDB, CronJobs, Ingress, RBAC, NetworkPolicies, PSA |
| CI/CD | GitHub Actions : tests, build, push, signature, déploiement avec approbation et rollback automatique |
| Authentification | Keycloak OIDC + PKCE (comptes dans PostgreSQL), inscription des clients, 3 espaces et 3 rôles, droits vérifiés par l'interface **et** par chaque API |
| DevSecOps | Gitleaks, Semgrep (SAST), pip-audit + Trivy (SCA), Checkov + kubeconform (IaC), Trivy image, SBOM, Cosign, OWASP ZAP (DAST), Falco (runtime), Keycloak OIDC |
| Observabilité | Métriques RED + métier (Prometheus), logs JSON corrélés (Loki), traces distribuées (OpenTelemetry → Tempo/Jaeger), 2 dashboards Grafana |
| Supervision | 9 règles d'alerte, Alertmanager → agent AIOps, KPI MTTD / MTTR ; Grafana, Prometheus, Loki, Tempo et Kafka UI intégrés dans l'espace administrateur |
| Maintenance / planification | CronJobs : SLA (5 min), scan AIOps (5 min), churn (nuit), sauvegarde PostgreSQL avec rétention ; Dependabot |
| IA | Classification et sentiment ; agent AIOps (cycle Observer → Diagnostiquer → Proposer → Autoriser → Vérifier → Tracer) |

## Démarrage rapide

```bash
# Option 1 — sans Docker (le plus rapide, pour développer)
pip install -e libs/crmcommon pyyaml
python scripts/dev-local.py                 # http://localhost:8080

# Option 2 — Docker Compose (plateforme complète + observabilité)
docker compose up -d --build                # http://localhost:8080, Grafana :3000, Jaeger :16686

# Option 3 — Kubernetes local (kind)
bash scripts/kind-up.sh                     # http://localhost  (comptes : client1, agent1, admin1)

# Démonstration (5 scénarios)
python3 scripts/demo.py
```

## Structure du dépôt

```
libs/crmcommon/         socle commun : Dapr, OpenTelemetry, métriques, logs JSON, OIDC/RBAC, base de données
services/<service>/     code (app/) et tests (tests/) de chaque microservice ; Dockerfile commun
frontend/               les 3 espaces (JS natif, Keycloak OIDC), nginx = point d'entrée unique et passerelle d'observabilité
docker-compose.yml      environnement local complet (34 services + Keycloak en option)
deploy/compose/         configuration Dapr, Redis, Prometheus, Alertmanager, Grafana, Promtail, PostgreSQL
k8s/base, k8s/overlays  manifests Kubernetes (Kustomize)
k8s/observability       valeurs Helm (Prometheus, Loki, Alloy, Tempo), OTel Collector, ServiceMonitors, règles
k8s/keda                autoscaling selon le retard Kafka
k8s/security            valeurs Falco ; security/ dans base : NetworkPolicies et RBAC
observability/          règles d'alerte et dashboards Grafana (partagés Compose / Kubernetes)
.github/workflows/      pipeline CI/CD DevSecOps
scripts/                lancement local, kind, secrets, démonstration, tests
tests/                  tests de bout en bout des 11 services et tests des jetons
```

## Qualité

- 68 tests unitaires, 6 tests de bout en bout et 3 tests des jetons (`bash scripts/test-all.sh && python -m pytest tests -q`)
- Lint `ruff` (dont les règles de sécurité Bandit), manifests validés par `kubeconform`
