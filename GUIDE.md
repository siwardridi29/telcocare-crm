# Guide d'utilisation — TelcoCare CRM

Ce guide explique, étape par étape, comment installer la plateforme, l'utiliser, la superviser et la
présenter. Trois modes d'exécution sont possibles, du plus simple au plus complet :

| Mode | Pour quoi faire | Ce qui tourne | Temps |
|---|---|---|---|
| **1. Sans Docker** | Développer, tester l'application rapidement | 11 services + émulateur Dapr + frontend | 1 min |
| **2. Docker Compose** | Démonstration complète sur un PC | + Kafka, PostgreSQL, Dapr, Prometheus, Grafana, Loki, Jaeger, Alertmanager (+ Keycloak) | 5-10 min |
| **3. Kubernetes (kind)** | Démontrer le Cloud Native : probes, HPA, KEDA, CronJobs, RBAC, NetworkPolicies, mTLS | Tout, dans un cluster | 15-20 min |

---

## 1. Prérequis

| Outil | Mode 1 | Mode 2 | Mode 3 | Installation |
|---|:-:|:-:|:-:|---|
| Python 3.11+ | ✅ | (démonstration) | (démonstration) | python.org |
| Docker Desktop (8 Go de RAM alloués, 12 Go pour kind) | | ✅ | ✅ | docker.com |
| kind, kubectl, helm | | | ✅ | `choco install kind kubernetes-cli kubernetes-helm` (Windows) ou `brew install kind kubectl helm` |
| Git + compte GitHub | | | CI/CD | |

Sous Windows, lancez les scripts `.sh` depuis **Git Bash** ou **WSL2**.

---

## 2. Mode 1 — Sans Docker (le plus rapide)

```bash
cd telcocare-crm
python -m venv .venv && source .venv/bin/activate      # Windows : .venv\Scripts\activate
pip install -e libs/crmcommon pyyaml pytest
python scripts/dev-local.py
```

Ouvrez **http://localhost:8080**. Dans un second terminal : `python scripts/demo.py 1`.

Ce mode remplace Kafka par un bus en mémoire et PostgreSQL par SQLite (`.local-data/`). C'est parfait pour
coder et tester, mais pour la soutenance, utilisez le mode 2 ou 3.

Lancer les tests :

```bash
bash scripts/test-all.sh                 # 68 tests unitaires (11 services)
python -m pytest tests -q                # 6 tests de bout en bout + 3 tests des jetons
```

---

## 3. Mode 2 — Docker Compose (démonstration complète)

```bash
docker compose up -d --build            # 1er lancement : 5 à 10 min (construction des 12 images)
docker compose ps                       # tout doit être « running » / « healthy »
python scripts/demo.py --auto 1 2 3     # premières données
```

Chaque microservice tourne avec **deux conteneurs** : `xxx-service` (sidecar Dapr, qui porte le nom DNS) et
`xxx-app` (l'application FastAPI, qui partage le réseau du sidecar). C'est exactement le modèle sidecar de
Kubernetes.

### Adresses

Tout est accessible depuis **http://localhost:8080** (et intégré dans Administrateur > Supervision) :
`/grafana/`, `/prometheus/`, `/alertmanager/`, `/kafka-ui/`, `/jaeger/`, `/auth/` (Keycloak, profil `auth`),
`/api/complaint/docs` (Swagger). Les ports directs restent ouverts pour le débogage : Grafana 3000,
Prometheus 9090, Jaeger 16686, Kafka UI 8085.

### Activer l'authentification Keycloak

```bash
AUTH_ENABLED=true docker compose --profile auth up -d     # PowerShell : $env:AUTH_ENABLED="true"; docker compose ...
```

Les comptes et leurs droits sont décrits au §5.

### Arrêter

```bash
docker compose down        # garde les données
docker compose down -v     # efface aussi PostgreSQL et Kafka
```

---

## 4. Mode 3 — Kubernetes local (kind)

```bash
bash scripts/kind-up.sh          # première installation
bash scripts/upgrade.sh          # mise à jour d'une plateforme déjà installée (images, Ingress, observabilité, Redis, KEDA)
```

Le script crée un cluster de 3 nœuds, construit et charge les images, installe ingress-nginx, metrics-server,
**Dapr (mTLS)**, KEDA, Prometheus/Alertmanager/Grafana, Loki + Alloy, Tempo, le collecteur OpenTelemetry, génère des
**secrets aléatoires**, puis déploie l'application (authentification Keycloak **activée**). Pour Falco :
`WITH_FALCO=1 bash scripts/install-platform.sh`.

### Un seul point d'entrée : http://localhost

Tout passe par le frontend, qui relaie le reste :

| Chemin | Contenu | Accès |
|---|---|---|
| `/` | Application : espaces client, agent et administrateur | connexion Keycloak |
| `/auth/` | Keycloak (page de connexion, console d'administration `/auth/admin/`) | public / admin Keycloak |
| `/api/<service>/` | API des microservices (Swagger : `/api/complaint/docs`) | jeton OIDC |
| `/grafana/`, `/prometheus/`, `/alertmanager/`, `/kafka-ui/` | Outils d'observabilité | rôle **admin** uniquement (passerelle nginx) |

> **Pourquoi `localhost` et pas `telcocare.local` ?** La bibliothèque Keycloak JS exige un *contexte sécurisé* :
> HTTPS, ou l'adresse `localhost`. Sur `http://telcocare.local`, l'application affiche un message et propose
> le bon lien.

Si http://localhost ne répond pas (port 80 occupé, Ingress absent), utilisez l'accès de secours :
`bash scripts/open.sh` puis **http://localhost:8090**.

Commandes utiles :

```bash
kubectl -n telcocare get pods                      # 2/2 = application + sidecar Dapr
kubectl -n telcocare get hpa,scaledobjects,cronjobs,networkpolicies
kubectl -n telcocare logs deploy/complaint-service -c complaint-service
kubectl -n telcocare create job --from=cronjob/postgres-backup backup-manuel   # lancer une sauvegarde
python3 scripts/demo.py verifier
bash scripts/kind-down.sh                          # tout supprimer
```

Pour passer en « production » (2 réplicas, images signées du registre) : `kubectl apply -k k8s/overlays/prod`
(après avoir remplacé `CHANGE_ME` par votre organisation GitHub).

---

## 5. Utiliser la plateforme

![Connexion](docs/img/connexion.png)

| Compte (mot de passe `Telco2026!`) | Espace | Contenu |
|---|---|---|
| `client1` (C0012, La Marsa), `client2` (C0045) | **Client** | Une seule page : déposer, suivre, choisir un créneau, noter. Uniquement ses propres données |
| `agent1` | **Agent** | Réclamations, Pannes réseau, Clients (fiche 360°) |
| `admin1` | **Administrateur** | Pilotage, Supervision, Sécurité et accès. Il peut aussi ouvrir l'espace agent |

**Créer un compte client.** Sur la page d'accueil, « Créer un compte ». La fiche est enregistrée dans la base `customer_db` et le compte
de connexion dans `keycloak_db` (PostgreSQL), créés ensemble. Un compte créé ainsi a toujours le rôle client : les comptes agent et
administrateur se créent dans la console Keycloak.

Un compte qui ouvre un espace interdit voit « Accès refusé », et les API répondent 403 même sans passer par l'interface.
En mode sans Docker, il n'y a pas de Keycloak : on entre dans un espace en un clic.

**Client.** Choisissez un sujet, décrivez le problème, envoyez. Le texte est enregistré pendant la saisie : on le retrouve
après avoir actualisé la page (Dapr State + Redis).

| Sujet | Texte à essayer avec `client1` | Résultat |
|---|---|---|
| Facture | « Des frais de roaming alors que je ne suis jamais partie » | Avoir automatique (une fois ; `demo.py reset` recrée l'erreur) |
| Internet | « Plus d'internet depuis ce matin, c'est inadmissible ! » | Priorité haute, technicien nécessaire |
| Autre | « Mon compte a été piraté » | Reclassée en sécurité, priorité critique |

![Espace agent](docs/img/espace-agent.png)

**Agent.** Dans Clients, la fiche d'un client permet d'enregistrer sa réclamation quand il téléphone. Un clic sur une réclamation ouvre l'analyse, le diagnostic, l'historique et la réponse au client. Quand un
rendez-vous est pris, le bouton « Intervention terminée » clôt le dossier.

**Administrateur.** L'onglet Supervision regroupe tous les outils :

| Sous-onglet | Contenu |
|---|---|
| État des services | Disponibilité, débit, erreurs, latence, nombre de copies, alertes, flux Kafka |
| Incidents | Diagnostic de l'agent AIOps ; l'administrateur autorise ou refuse chaque action |
| Grafana métier et technique | Les deux tableaux de bord |
| Logs (Loki), Traces (Tempo) | Un `trace_id` dans un log ouvre la trace de la requête |
| Kafka | Topics, messages, groupes de consommateurs. *Lag* = messages en attente |
| Prometheus, Alertmanager | Règles d'alerte, requêtes, envoi des alertes |

---

## 6. Démonstration

Les 5 scénarios à faire à la main sont dans **[SOUTENANCE.md](SOUTENANCE.md)**. Le script ci-dessous est facultatif : il sert
à vérifier rapidement la plateforme et aux tests du pipeline.

```bash
python3 scripts/demo.py verifier     # contrôle avant la soutenance
python3 scripts/demo.py 3            # joue le scénario 3, avec une pause à chaque étape
python3 scripts/demo.py --auto 1 2 3 # sans pause
python3 scripts/demo.py reset        # remet les données en état
```

Arrêter un service à la main dans Kubernetes : `notification-service` et `ai-service` sont pilotés par KEDA, qui annule un
`kubectl scale --replicas=0`. Il faut mettre KEDA en pause :

```bash
kubectl -n telcocare annotate scaledobject notification-service autoscaling.keda.sh/paused-replicas=0 --overwrite  # arrêter
kubectl -n telcocare annotate scaledobject notification-service autoscaling.keda.sh/paused-replicas-               # relancer
```

---

## 7. Observabilité et supervision

| Pilier | Où | Exemple |
|---|---|---|
| Métriques | Prometheus / Grafana | `sum by (crm_service) (rate(crm_http_requests_total{status=~"5.."}[5m]))` |
| Logs | Grafana → Explore → Loki | `{container="complaint-service"} \| json \| level="ERROR"` |
| Traces | Jaeger (Compose) ou Grafana → Tempo (k8s) | cliquer le `trace_id` d'un log ouvre la trace |
| Alertes | `observability/prometheus/alerts.yml` | service arrêté ou injoignable, erreurs > 5 %, p95 > 1 s, erreurs Kafka, pic de réclamations, SLA, pannes |

Dashboards fournis : **TelcoCare - Métier** (réclamations, résolution, pannes, sentiment, CSAT, avoirs,
notifications) et **TelcoCare - Technique** (méthode RED, Kafka, CPU/mémoire, redémarrages, MTTD/MTTR, logs
d'erreur).

Toutes les métriques suivent la convention `crm_*` et sont exposées sur `/metrics` par chaque service.

---

## 8. CI/CD et DevSecOps

### Mise en place

```bash
git init && git add . && git commit -m "TelcoCare CRM"
git branch -M main
git remote add origin https://github.com/<vous>/telcocare-crm.git
git push -u origin main
```

Le pipeline `.github/workflows/ci-cd.yml` démarre automatiquement :

```
Gitleaks → Tests (ruff, tests unitaires, bout en bout, jetons) → Semgrep (SAST) → pip-audit + Trivy fs (SCA)
→ Checkov + kubeconform (IaC) → Build des 12 images → Trivy image (bloquant si CRITICAL) → SBOM CycloneDX
→ Push GHCR + signature Cosign (branche main) → Smoke test + OWASP ZAP (DAST)
→ Approbation manuelle → Déploiement Kustomize → vérification + rollback automatique
```

Pour activer le déploiement : *Settings → Environments → production* (ajouter des *required reviewers*), le
secret `KUBECONFIG_B64` (kubeconfig du compte `ci-deployer`, encodé en base64) et la variable
`DEPLOY_ENABLED=true`.

### Démontrer qu'une faille bloque le pipeline

Ajoutez temporairement dans un service : `httpx.get(url, verify=False)`, puis poussez le code. Semgrep échoue
sur la règle `telcocare-no-tls-verify-disabled`. Supprimez la ligne pour revenir au vert. Même principe avec
une image de base vulnérable (Trivy) ou un conteneur root (Checkov).

### Mesures de sécurité en place

| Couche | Mesure |
|---|---|
| Identité | Keycloak OIDC + PKCE, 3 rôles, jetons de 15 min, protection contre la force brute, politique de mot de passe |
| API | Validation des entrées (Pydantic), contrôle d'accès par rôle **et** par client, routes `/internal` bloquées à l'entrée, en-têtes OWASP, limitation de débit |
| Services | Dapr mTLS, contrôle d'accès deny-by-default par opération, secrets lus via Dapr avec RBAC limité à un seul secret par service |
| Conteneurs | Non-root (UID 10001), système de fichiers en lecture seule, capabilities supprimées, seccomp, image sans pip |
| Cluster | NetworkPolicies (refus par défaut), Pod Security Admission, RBAC humains / CI / agent, quarantaine par label |
| Chaîne logicielle | SAST, SCA, scan IaC, scan d'image, SBOM, signature et vérification Cosign, Dependabot |
| Runtime | Falco (shell, outils réseau) → incident de sécurité AIOps |
| Secrets | Aucun secret dans Git en Kubernetes (`scripts/generate-secrets.sh`) ; les mots de passe de Compose sont des valeurs de démonstration documentées |

---

## 9. Les exercices du cours dans le projet

| Exercice (PDF §9.3) | Où le montrer |
|---|---|
| 1. Notification ne consomme plus Kafka | Scénario 4 : alerte `CrmServiceStopped`, runbook `EventConsumerErrors`, lag dans Kafka UI, `crm.deadletter` |
| 2. Campagne lundi 9 h | CronJobs (`k8s/base/ops/cronjobs.yaml`), sauvegarde avant changement, HPA et KEDA, scénario 4 comme test de charge, Grafana technique |
| 3. Alertes simultanées Sales/Customer/PostgreSQL | Incident `HighErrorRate` : l'hypothèse « PostgreSQL indisponible » est retenue, déduplication par empreinte, traces Jaeger |
| 4. Image vulnérable | Job `build` : Trivy bloque sur CRITICAL ; dérogation tracée dans `.trivyignore` (CVE, justification, date de revue) |
| 5. Agent IA qui recommande | `services/aiops-agent` : sources (Prometheus, Loki, Kubernetes, runbooks), permissions (lecture seule), validation humaine, audit, tests (`tests/test_aiops.py`) |

Travaux demandés (§9.2) : ≥ 3 services FastAPI dans k8s ✅ · health checks, limites, NetworkPolicies ✅ ·
OpenTelemetry + Prometheus ✅ · dashboard Grafana ✅ · CronJob de sauvegarde ✅ · pipeline SAST/SCA/scan
d'image ✅ · RBAC documenté ✅ (`k8s/base/security/rbac-teams.yaml`) · agent IA en lecture seule ✅.

---

## 10. Dépannage

| Problème | Solution |
|---|---|
| `docker compose up` : un `xxx-app` redémarre en boucle | `docker compose logs xxx-app` ; souvent PostgreSQL ou Kafka n'est pas encore prêt : attendre 1 min |
| Le tag `daprio/daprd:1.15.5` n'existe plus (Compose) | Remplacez-le dans `docker-compose.yml` par une version récente, par exemple `1.17.2` |
| Rien ne se passe après le dépôt d'une réclamation (Compose) | `docker compose logs complaint-service` (le sidecar) : vérifier la connexion à Kafka |
| Port 8080 déjà utilisé | Changez `"8080:8080"` dans `docker-compose.yml` (ou `FRONT_PORT=8090` pour dev-local) |
| kind : pods `Pending` | Docker manque de mémoire : allouez plus de mémoire, ou supprimez Falco s'il est installé |
| kind : http://localhost ne répond pas (« connection reset ») | `bash scripts/upgrade.sh` (réinstalle l’Ingress sur le bon nœud) ; sinon `bash scripts/open.sh` → http://localhost:8090 |
| La connexion Keycloak boucle ou affiche « contexte sécurisé requis » | Utilisez http://localhost (pas une IP ni telcocare.local) ; Keycloak met 1 à 2 min à démarrer après un redémarrage |
| Observabilité : « Accès refusé » dans un onglet | Connectez-vous avec `admin1` ; les autres rôles n’y ont pas accès (voulu) |
| Compose : Keycloak ne trouve pas `keycloak_db` | Base créée avant cette version : `docker compose down -v` (efface les données), puis relancer |
| Pas de logs dans Grafana (Compose) | Promtail lit `/var/run/docker.sock` : sur Windows, activez *Expose daemon* ou utilisez WSL2 |
| `CrmPodCrashLooping` n'apparaît pas en Compose | Normal : cette règle utilise kube-state-metrics (Kubernetes uniquement) |

---

## 11. Pour aller plus loin

- Kafka en production : opérateur Strimzi, 3 brokers, TLS + SASL/SCRAM, ACL par topic
- Secrets : External Secrets Operator + Vault, ou Sealed Secrets
- GitOps : Argo CD qui surveille `k8s/overlays/prod` (au lieu du `kubectl apply` du pipeline)
- Déploiement canary : Argo Rollouts piloté par les métriques Prometheus
- Restriction des flux sortants (egress) dans les NetworkPolicies, Kyverno pour imposer les images signées
- Affectation optimale des techniciens avec OR-Tools (point d'extension dans `appointment-service`)
