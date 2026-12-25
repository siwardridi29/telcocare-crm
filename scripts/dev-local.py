#!/usr/bin/env python3
"""Mode développement SANS Docker : lance les 11 microservices (uvicorn), un émulateur Dapr minimal
et le frontend sur http://localhost:8080. Utile pour coder et déboguer rapidement (Windows, macOS, Linux).

  pip install -e libs/crmcommon pyyaml
  python scripts/dev-local.py

Limites (volontaires) : bus d'événements en mémoire au lieu de Kafka, SQLite au lieu de PostgreSQL,
pas de mTLS ni de traces. Pour la plateforme complète : docker compose up, ou Kubernetes.
"""

from __future__ import annotations

import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / ".local-data"
DAPR_PORT, FRONT_PORT = 3500, int(os.getenv("FRONT_PORT", "8080"))
SERVICES = {  # app-id : (dossier, port)
    "customer": ("customer-service", 8001), "complaint": ("complaint-service", 8002), "ai": ("ai-service", 8003),
    "diagnostic": ("diagnostic-service", 8004), "outage": ("outage-service", 8005),
    "billing": ("billing-service", 8006), "appointment": ("appointment-service", 8007),
    "notification": ("notification-service", 8008), "feedback": ("feedback-service", 8009),
    "analytics": ("analytics-service", 8010), "aiops": ("aiops-agent", 8011),
}
SUBSCRIPTIONS: dict[str, list[tuple[str, str]]] = {}
BUS: queue.Queue = queue.Queue()
STATE: dict = {}


def http(method: str, url: str, body: bytes | None = None, headers: dict | None = None, timeout: float = 10):
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(), r.headers.get("Content-Type", "application/json")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type", "application/json")
    except OSError:  # service arrêté : les autres doivent continuer à fonctionner
        return 503, b'{"detail":"service indisponible"}', "application/json"


# ---------------------------------------------------------------- émulateur Dapr
class DaprHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _reply(self, status: int, body: bytes = b"", ctype: str = "application/json"):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _route(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        parts = self.path.split("/")  # /v1.0/publish/<pubsub>/<topic>  |  /v1.0/invoke/<app>/method/<path>
        if len(parts) > 4 and parts[2] == "publish":
            BUS.put((parts[4], json.loads(body or b"{}")))
            return self._reply(204)
        if len(parts) > 5 and parts[2] == "invoke":
            app_id, method_path = parts[3], "/".join(parts[5:])
            if app_id not in SERVICES:
                return self._reply(404, b'{"error":"app inconnue"}')
            status, data, ctype = http(self.command, f"http://127.0.0.1:{SERVICES[app_id][1]}/{method_path}", body,
                                       {"Content-Type": "application/json"})
            return self._reply(status, data, ctype)
        if len(parts) > 3 and parts[2] == "state":  # /v1.0/state/<store>[/<clé>]
            if self.command == "POST":
                for item in json.loads(body or b"[]"):
                    STATE[item["key"]] = item["value"]
                return self._reply(204)
            key = urllib.parse.unquote(parts[4]) if len(parts) > 4 else ""
            if self.command == "DELETE":
                STATE.pop(key, None)
                return self._reply(204)
            return self._reply(200, json.dumps(STATE[key]).encode()) if key in STATE else self._reply(204)
        if "/secrets/" in self.path:
            return self._reply(404, b"{}")
        return self._reply(404, b'{"error":"route Dapr non emulee"}')

    do_GET = do_POST = do_PUT = do_DELETE = _route


def bus_worker():
    while True:
        topic, payload = BUS.get()
        envelope = json.dumps({"specversion": "1.0", "type": "com.dapr.event.sent", "topic": topic,
                               "data": payload, "datacontenttype": "application/json"}).encode()
        for app_id, route in SUBSCRIPTIONS.get(topic, []):
            for attempt in range(3):  # retries comme la politique de résilience Dapr
                status, _, _ = http("POST", f"http://127.0.0.1:{SERVICES[app_id][1]}{route}", envelope,
                                    {"Content-Type": "application/cloudevents+json"})
                if status < 300:
                    break
                time.sleep(0.5 * (attempt + 1))
            else:
                print(f"  [bus] {app_id} n'a pas pu traiter {topic} (dead-letter)")


# ---------------------------------------------------------------- frontend + proxy /api
class FrontHandler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(ROOT / "frontend"), **kw)

    def log_message(self, *a):
        pass

    def _proxy(self):
        if self.path == "/config.js":
            cfg = b'window.TELCOCARE={authEnabled:false,env:"dev-local",keycloakPath:"/auth",obs:{}};'
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript")
            self.send_header("Content-Length", str(len(cfg)))
            self.end_headers()
            self.wfile.write(cfg)
            return
        if not self.path.startswith("/api/"):
            return super().do_GET() if self.command == "GET" else self.send_error(405)
        _, _, svc, *rest = self.path.split("/")
        target = "/" + "/".join(rest)
        if svc not in SERVICES or target.startswith(("/internal", "/dapr", "/events", "/metrics")):
            return self.send_error(403)
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        headers = {"Content-Type": "application/json", "X-Forwarded-Prefix": f"/api/{svc}"}
        if self.headers.get("Authorization"):
            headers["Authorization"] = self.headers["Authorization"]
        status, data, ctype = http(self.command, f"http://127.0.0.1:{SERVICES[svc][1]}{target}", body, headers)
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do_PUT = do_DELETE = _proxy


def main():
    DATA.mkdir(exist_ok=True)
    threading.Thread(target=ThreadingHTTPServer(("127.0.0.1", DAPR_PORT), DaprHandler).serve_forever, daemon=True).start()
    threading.Thread(target=bus_worker, daemon=True).start()
    procs = []
    for app_id, (folder, port) in SERVICES.items():
        env = {**os.environ, "DAPR_ENABLED": "true", "DAPR_HTTP_PORT": str(DAPR_PORT), "OTEL_ENABLED": "false",
               "AUTH_ENABLED": os.getenv("AUTH_ENABLED", "false"), "DEMO_MODE": "true",
               "LOG_LEVEL": os.getenv("LOG_LEVEL", "WARNING"),
               "ENVIRONMENT": "dev-local",
               "DATABASE_URL": f"sqlite+pysqlite:///{DATA / (app_id + '.db')}",
               "PROMETHEUS_URL": "http://127.0.0.1:9", "LOKI_URL": "http://127.0.0.1:9"}
        procs.append(subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port), "--log-level", "warning"],
            cwd=ROOT / "services" / folder, env=env))
    print("Démarrage des microservices...")
    for app_id, (_, port) in SERVICES.items():
        for _ in range(60):
            try:
                status, data, _ = http("GET", f"http://127.0.0.1:{port}/dapr/subscribe", timeout=1)
                if status == 200:
                    for sub in json.loads(data):
                        SUBSCRIPTIONS.setdefault(sub["topic"], []).append((app_id, sub["route"]))
                    print(f"  {app_id:<13} prêt sur :{port}")
                    break
            except Exception:
                pass
            time.sleep(0.5)
        else:
            print(f"  {app_id} ne démarre pas")
    front = ThreadingHTTPServer(("127.0.0.1", FRONT_PORT), FrontHandler)
    threading.Thread(target=front.serve_forever, daemon=True).start()
    print(f"\nTelcoCare prêt : http://localhost:{FRONT_PORT}   (Ctrl+C pour arrêter)")

    def stop(*_):
        for p in procs:
            p.terminate()
        sys.exit(0)

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    while True:
        time.sleep(1)


if __name__ == "__main__":
    main()
