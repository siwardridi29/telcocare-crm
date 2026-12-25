# Image unique et paramétrée pour tous les microservices Python.
# Construction (depuis la racine du dépôt) :
#   docker build -f services/Dockerfile --build-arg SERVICE=complaint-service -t telcocare/complaint-service .

# ---------- Étape 1 : construction des wheels ----------
FROM python:3.12-slim AS build
ARG SERVICE
WORKDIR /build
COPY libs/crmcommon ./crmcommon
COPY services/${SERVICE}/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir --upgrade pip \
 && pip wheel --no-cache-dir --wheel-dir /wheels ./crmcommon -r requirements.txt

# ---------- Étape 2 : image d'exécution minimale ----------
FROM python:3.12-slim
ARG SERVICE
ARG VERSION=dev
LABEL org.opencontainers.image.title="telcocare-${SERVICE}" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.source="https://github.com/<organisation>/telcocare-crm"

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 SERVICE_NAME=${SERVICE} SERVICE_VERSION=${VERSION}

# Utilisateur non-root dédié (UID fixe pour runAsUser Kubernetes)
RUN groupadd --gid 10001 app && useradd --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app

COPY --from=build /wheels /wheels
RUN pip install --no-cache-dir --no-index /wheels/* && rm -rf /wheels \
 && pip uninstall -y pip setuptools wheel 2>/dev/null || true

WORKDIR /srv
COPY --chown=app:app services/${SERVICE}/app ./app

USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=20s \
  CMD python -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=2)" || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--proxy-headers"]
