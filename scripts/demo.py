#!/usr/bin/env python3
"""Démonstration TelcoCare : 5 scénarios reproductibles (bibliothèque standard uniquement).

  python3 scripts/demo.py              # liste des scénarios
  python3 scripts/demo.py verifier     # contrôle avant la soutenance
  python3 scripts/demo.py 1            # joue le scénario 1, avec une pause à chaque étape
  python3 scripts/demo.py --auto 1 2 3 # enchaîne sans pause (utilisé par la CI)
  python3 scripts/demo.py reset        # remet les données de démonstration en état

Chaque scénario se remet lui-même en état avant de commencer : on peut répéter autant que nécessaire.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

PASSWORD = "Telco2026!"  # comptes de démonstration du realm Keycloak
CLIENT, ZONE = "C0012", "La Marsa"  # client1 = Sarra Trabelsi
SCENARIOS = {
    "1": "Facture contestée : remboursée sans intervention humaine",
    "2": "Internet en panne chez un client : diagnostic puis technicien",
    "3": "Panne de quartier : détectée grâce aux clients",
    "4": "Un service tombe : aucun message perdu, puis autoscaling",
    "5": "Sécurité : chaque accès interdit est refusé",
}


def title(text: str) -> None:
    print(f"\n\033[1;35m{'─' * 78}\n{text}\n{'─' * 78}\033[0m")


def step(text: str) -> None:
    print(f"\n\033[1;36m▶ {text}\033[0m")


def ok(text: str) -> None:
    print(f"  \033[32m✔\033[0m {text}")


def fail(text: str) -> None:
    print(f"  \033[31m✘ {text}\033[0m")
    Demo.failures += 1


class Demo:
    failures = 0

    def __init__(self, base: str, auth: bool, auto: bool):
        self.base, self.auth, self.auto = base, auth, auto
        self.tokens: dict[str, str] = {}

    # ------------------------------------------------------------ HTTP
    def raw(self, method: str, path: str, body=None, headers=None) -> tuple[int, object]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                status, content = r.status, r.read()
        except urllib.error.HTTPError as e:
            status, content = e.code, e.read()
        except OSError as e:
            sys.exit(f"Plateforme injoignable sur {self.base} : {e}")
        try:
            return status, json.loads(content or b"null")
        except ValueError:
            return status, None

    def login(self, user: str) -> str:
        form = urllib.parse.urlencode({"grant_type": "password", "client_id": "telcocare-simulator",
                                       "username": user, "password": PASSWORD}).encode()
        url = f"{self.base}/auth/realms/telcocare/protocol/openid-connect/token"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=form), timeout=20) as r:
                return json.loads(r.read())["access_token"]
        except OSError as e:
            sys.exit(f"Connexion Keycloak impossible pour {user} : {e}\n"
                     "Keycloak met 1 à 2 minutes à démarrer : kubectl -n telcocare get pods")

    def status(self, user: str | None, method: str, path: str, body=None, cookie: bool = False) -> tuple[int, object]:
        headers = {}
        if self.auth and user:
            token = self.tokens.get(user) or self.tokens.setdefault(user, self.login(user))
            headers = {"Cookie": f"tc_at={token}"} if cookie else {"Authorization": f"Bearer {token}"}
        code, data = self.raw(method, path, body, headers)
        if code == 401 and headers:  # jeton expiré (15 min) : nouvelle connexion
            self.tokens[user] = self.login(user)
            headers = {k: v.replace(token, self.tokens[user]) for k, v in headers.items()}
            code, data = self.raw(method, path, body, headers)
        return code, data

    def api(self, user: str, method: str, path: str, body=None, done_ok: bool = False):
        """done_ok : l'action a pu être faite à la main dans l'interface pendant la pause (HTTP 409)."""
        code, data = self.status(user, method, "/api" + path, body)
        if done_ok and code == 409:
            return data
        if code >= 400:
            sys.exit(f"  Erreur {code} sur {method} {path} : {data}")
        return data

    # ------------------------------------------------------------ outils
    def pause(self, text: str) -> None:
        if self.auto:
            print(f"  → {text}")
        else:
            input(f"  \033[33m→ {text}\n    [Entrée] pour continuer \033[0m")

    def wait(self, read, done, timeout: float = 45):
        end = time.time() + timeout
        while True:
            value = read()
            if done(value):
                return value
            if time.time() > end:
                return None
            time.sleep(1)

    def complain(self, user: str, customer: str, category: str, text: str) -> str:
        return self.api(user, "POST", "/complaint/complaints",
                        {"customer_id": customer, "category": category, "description": text})["id"]

    def complaint(self, cid: str) -> dict:
        return self.api("agent1", "GET", f"/complaint/complaints/{cid}")

    def until(self, cid: str, *statuses: str) -> dict | None:
        return self.wait(lambda: self.complaint(cid), lambda c: c["status"] in statuses)

    def timeline(self, c: dict) -> None:
        for s in c["timeline"]:
            print(f"    {datetime.fromisoformat(s['at']).astimezone():%H:%M:%S}  {s['message']}")

    def reset(self) -> None:
        for o in self.api("agent1", "GET", "/outage/outages?status=ACTIVE"):
            self.api("agent1", "POST", f"/outage/outages/{o['id']}/resolve", {"root_cause": "Remise en état de la démonstration"})
        self.api("admin1", "POST", "/outage/demo/reset")
        self.api("admin1", "POST", f"/billing/demo/anomaly/{CLIENT}")

    # ------------------------------------------------------------ scénarios
    def s1(self) -> None:
        self.reset()
        step("Une erreur de 18,5 TND (roaming) se trouve sur la facture de Sarra, cliente C0012")
        self.pause("Écran : espace client, connecté avec client1")
        step("Sarra dépose sa réclamation")
        start = time.time()
        cid = self.complain("client1", CLIENT, "billing",
                            "Ma facture contient des frais de roaming alors que je ne suis jamais partie.")
        c = self.until(cid, "RESOLVED")
        if not c or c["resolution_mode"] != "auto":
            return fail(f"Réclamation {cid} non résolue automatiquement")
        ok(f"{cid} résolue en {time.time() - start:.0f} s, sans agent")
        self.timeline(c)
        self.pause("À montrer : Supervision > Kafka, topics complaint.submitted, complaint.classified, billing.credit-issued")

    def s2(self) -> None:
        self.reset()
        step("Sarra signale une panne internet")
        cid = self.complain("client1", CLIENT, "internet", "Plus d'internet depuis ce matin, c'est inadmissible !")
        c = self.until(cid, "TECHNICIAN_REQUIRED")
        if not c:
            return fail("Le diagnostic n'a pas demandé de technicien")
        ok("Analyse IA : problème internet, priorité haute, client mécontent"
           if (c["category"], c["priority"], c["sentiment"]) == ("internet", "high", "negative")
           else f"Analyse IA : {c['category']}, {c['priority']}, {c['sentiment']}")
        ok("Test de ligne à distance (simulé) : défaut physique, technicien nécessaire")
        appt = self.wait(lambda: [a for a in self.api("client1", "GET", f"/appointment/appointments?customer_id={CLIENT}")
                                  if a["complaint_id"] == cid], bool)[0]
        self.pause("Écran client : les créneaux proposés apparaissent")
        step("Sarra choisit son créneau, puis l'agent confirme la fin de l'intervention")
        self.api("client1", "POST", f"/appointment/appointments/{appt['id']}/book",
                 {"slot": appt["proposed_slots"][0]}, done_ok=True)
        if not self.until(cid, "TECHNICIAN_SCHEDULED", "RESOLVED"):
            return fail("Rendez-vous non enregistré")
        ok(f"Rendez-vous enregistré avec {appt['technician']}")
        self.pause("Écran agent : ouvrir la réclamation, l'intervention est planifiée")
        self.api("agent1", "POST", f"/appointment/appointments/{appt['id']}/complete",
                 {"report": "Connecteur remplacé"}, done_ok=True)
        c = self.until(cid, "RESOLVED")
        if not c:
            return fail("Réclamation non clôturée")
        ok("Réclamation résolue")
        self.timeline(c)
        survey = self.wait(lambda: [s for s in self.api("client1", "GET", f"/feedback/surveys?customer_id={CLIENT}")
                                    if s["complaint_id"] == cid], bool)
        if survey:
            self.api("client1", "POST", f"/feedback/surveys/{survey[0]['id']}", {"rating": 5}, done_ok=True)
            ok("Sarra donne la note de 5 sur 5")

    def s3(self) -> None:
        self.reset()
        step(f"Cinq habitants de {ZONE} signalent une coupure. Sarra, elle, n'a rien signalé.")
        people = [c["id"] for c in self.api("agent1", "GET", f"/customer/customers?zone={urllib.parse.quote(ZONE)}&limit=20")
                  if c["id"] != CLIENT][:5]
        self.pause("Écrans : agent > Pannes réseau, et client1")
        text = "Plus d'internet du tout, tout est coupé dans le quartier."
        ids = [self.complain("agent1", p, "internet", text) for p in people]
        found = self.wait(lambda: [o for o in self.api("agent1", "GET", "/outage/outages?status=ACTIVE")
                                   if o["zone"] == ZONE], bool)
        if not found:
            return fail("Panne non détectée")
        ok(f"Panne {found[0]['id']} détectée automatiquement à la 5e réclamation")
        warned = self.wait(lambda: self.api("client1", "GET", f"/notification/notifications?customer_id={CLIENT}"),
                           lambda n: n and n[0]["template"] == "outage_detected")
        (ok if warned else fail)("Sarra est prévenue avant même d'avoir réclamé (SMS simulé)")
        self.pause("Écran client : bandeau « panne en cours ». Écran agent : 5 réclamations, 1 seule panne")
        step("L'équipe réseau répare : une seule action clôt tous les dossiers")
        self.api("agent1", "POST", f"/outage/outages/{found[0]['id']}/resolve",
                 {"root_cause": "Fibre sectionnée par des travaux"}, done_ok=True)
        closed = [c for c in ids if self.until(c, "RESOLVED")]
        (ok if len(closed) == len(ids) else fail)(f"{len(closed)} réclamations sur {len(ids)} clôturées, quartier informé")

    def kubectl(self, *args: str) -> str:
        r = subprocess.run(["kubectl", "-n", "telcocare", *args], capture_output=True, text=True, timeout=60)
        return r.stdout.strip()

    def lag(self) -> int | None:
        out = self.kubectl("exec", "kafka-0", "--", "/opt/kafka/bin/kafka-consumer-groups.sh", "--bootstrap-server",
                           "localhost:9092", "--describe", "--group", "notification")
        values = [line.split()[5] for line in out.splitlines() if line.startswith("notification ") and len(line.split()) > 5]
        return sum(int(v) for v in values if v.isdigit()) if values else None

    def replicas(self) -> str:
        return self.kubectl("get", "deploy", "notification-service", "-o", "jsonpath={.status.readyReplicas}") or "0"

    def sent(self) -> int:
        """Numéro du dernier message envoyé aux clients."""
        rows = self.api("agent1", "GET", "/notification/notifications/recent?limit=1")
        return rows[0]["id"] if rows else 0

    def s4(self) -> None:
        if not shutil.which("kubectl") or not self.kubectl("get", "scaledobject", "notification-service", "-o", "name"):
            return fail("Ce scénario demande le cluster Kubernetes (scripts/kind-up.sh ou upgrade.sh) et KEDA")
        self.reset()
        pause_key = "autoscaling.keda.sh/paused-replicas"
        before = self.sent()
        step("On arrête complètement notification-service")
        self.kubectl("annotate", "scaledobject", "notification-service", f"{pause_key}=0", "--overwrite")
        try:
            stopped = self.wait(lambda: self.kubectl("get", "pods", "-l", "app=notification-service", "-o", "name"),
                                lambda v: not v, 120)
            (ok if stopped == "" else fail)("0 pod de notification")
            step("Pendant la panne, 40 clients réclament")
            for i in range(40):
                self.complain("agent1", f"C{100 + i:04d}", "billing", "Je ne comprends pas le montant de ma facture ce mois-ci.")
            ok("Les 40 réclamations sont acceptées et traitées : le reste de la plateforme continue")
            lag = self.wait(self.lag, lambda v: v and v >= 40, 30) or self.lag()
            ok(f"Kafka conserve {lag} messages en attente pour notification-service")
            self.pause("Écran admin > Supervision : service « ARRÊTÉ », puis après 1 à 2 min un incident AIOps")
        finally:
            step("On relance le service : KEDA lit le retard dans Kafka et ajoute des réplicas")
            self.kubectl("annotate", "scaledobject", "notification-service", f"{pause_key}-")
        peak, end, left = 0, time.time() + 240, None
        while time.time() < end:
            ready, left = int(self.replicas()), self.lag()
            peak = max(peak, ready)
            print(f"    {time.strftime('%H:%M:%S')}  {ready} réplica(s) prêt(s), {left} message(s) en attente")
            if ready and left == 0:
                break
            time.sleep(5)
        (ok if left == 0 else fail)(f"Retard rattrapé, jusqu'à {peak} réplica(s) prêt(s)")
        sent = self.sent() - before  # au minimum un accusé et une résolution par réclamation
        (ok if sent >= 80 else fail)(f"{sent} messages envoyés après la reprise pour 40 réclamations : aucun perdu")

    def s5(self) -> None:
        if not self.auth:
            return fail("Ce scénario demande Keycloak (AUTH_ENABLED=true) : lancez-le sur Kubernetes")
        step("On essaie des accès interdits, directement sur les API (sans passer par l'interface)")
        checks = [
            ("Sans connexion, lire les réclamations", None, "/api/complaint/complaints", 401, False),
            ("client1 lit les données d'un autre client", "client1", "/api/customer/customers/C0045", 403, False),
            ("client1 lit ses propres données", "client1", f"/api/customer/customers/{CLIENT}", 200, False),
            ("client1 ouvre la liste des clients", "client1", "/api/customer/customers", 403, False),
            ("agent1 ouvre les incidents techniques", "agent1", "/api/aiops/incidents", 403, False),
            ("agent1 ouvre Grafana", "agent1", "/grafana/", 403, True),
            ("admin1 ouvre Grafana", "admin1", "/grafana/", 200, True),
            ("admin1 appelle une route interne", "admin1", "/api/customer/internal/customers/C0001", 403, False),
        ]
        for label, user, path, expected, cookie in checks:
            code, _ = self.status(user, "GET", path, cookie=cookie)
            (ok if code == expected else fail)(f"{label} : HTTP {code}" + ("" if code == expected else f" (attendu {expected})"))
        if shutil.which("kubectl"):
            step("Entre services : billing essaie d'appeler customer, ce que Dapr n'autorise pas")
            code = ("import urllib.request,urllib.error\n"
                    "try: print(urllib.request.urlopen('http://127.0.0.1:3500/v1.0/invoke/customer/method/internal/customers/C0001').status)\n"
                    "except urllib.error.HTTPError as e: print(e.code, e.read().decode()[:200])")
            out = self.kubectl("exec", "deploy/billing-service", "-c", "billing-service", "--", "python", "-c", code)
            denied = out.startswith("403") or "denied" in out.lower()
            (ok if denied else fail)(f"Appel refusé par le sidecar Dapr : HTTP {out[:3] or 'inconnu'}")
        self.pause("Écran : client1 ouvre http://localhost/#/admin puis montrer le pipeline GitHub (onglet Actions)")

    def check(self) -> None:
        step(f"Contrôle de la plateforme sur {self.base}")
        ok("Authentification Keycloak activée" if self.auth else "Mode développement (sans Keycloak)")
        for svc in ("customer", "complaint", "ai", "diagnostic", "outage", "billing", "appointment", "notification",
                    "feedback", "analytics", "aiops"):
            code, _ = self.raw("GET", f"/api/{svc}/health/ready")
            (ok if code == 200 else fail)(f"{svc} : {'prêt' if code == 200 else f'HTTP {code}'}")
        if self.auth:
            for user in ("client1", "agent1", "admin1"):
                self.tokens[user] = self.login(user)
                ok(f"connexion {user}")
            for tool in ("grafana/", "prometheus/-/ready", "kafka-ui/"):
                code, _ = self.status("admin1", "GET", f"/{tool}", cookie=True)
                (ok if code == 200 else fail)(f"{tool.split('/')[0]} : HTTP {code}")


def find_base() -> tuple[str, bool]:
    """Trouve TelcoCare, même si une autre application occupe l'un des ports."""
    for url in ("http://localhost", "http://localhost:8090", "http://localhost:8080"):
        try:
            with urllib.request.urlopen(f"{url}/config.js", timeout=4) as r:
                text = r.read().decode(errors="replace")
        except OSError:
            continue
        if "TELCOCARE" in text:
            return url, '"true"==="true"' in text
    sys.exit("TelcoCare est introuvable sur les ports 80, 8090 et 8080.\n"
             "Lancez « bash scripts/open.sh » dans un autre terminal, puis réessayez.")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("actions", nargs="*", help="1 à 5, verifier ou reset")
    p.add_argument("--auto", action="store_true", help="sans pause")
    p.add_argument("--base-url", help="par défaut : détection automatique")
    a = p.parse_args()
    if not a.actions:
        print("Scénarios :")
        for k, v in SCENARIOS.items():
            print(f"  {k}. {v}")
        print("\nExemple : python3 scripts/demo.py 1      Avant la soutenance : python3 scripts/demo.py verifier")
        return
    if a.base_url:
        base = a.base_url.rstrip("/")
        with urllib.request.urlopen(f"{base}/config.js", timeout=10) as r:
            auth = b'"true"==="true"' in r.read()
    else:
        base, auth = find_base()
    demo = Demo(base, auth, a.auto)
    for action in a.actions:
        if action in SCENARIOS:
            title(f"Scénario {action}. {SCENARIOS[action]}")
            getattr(demo, f"s{action}")()
        elif action == "verifier":
            demo.check()
        elif action == "reset":
            demo.reset()
            ok("Données de démonstration remises en état")
        else:
            p.error(f"action inconnue : {action}")
    print()
    sys.exit(1 if Demo.failures else 0)


if __name__ == "__main__":
    main()
