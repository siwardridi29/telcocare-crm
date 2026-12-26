# Image non-root (UID 101), port 8080
FROM nginxinc/nginx-unprivileged:1.31-alpine
USER root
RUN apk upgrade --no-cache

COPY --chown=101:101 nginx/default.conf.template /etc/nginx/templates/default.conf.template
COPY --chmod=0755 nginx/10-resolver.envsh /docker-entrypoint.d/10-resolver.envsh
COPY index.html app.js styles.css /usr/share/nginx/html/
COPY js/ /usr/share/nginx/html/js/
COPY vendor/ /usr/share/nginx/html/vendor/

# Seules ces variables sont substituées (les variables nginx $host, $uri... restent intactes)
ENV NGINX_ENVSUBST_FILTER="^(DNS_RESOLVER|API_HOST_SUFFIX|AUTH_ENABLED|KEYCLOAK_REALM|PLATFORM_ENV|KEYCLOAK_UPSTREAM|AUTHZ_UPSTREAM|GRAFANA_UPSTREAM|PROMETHEUS_UPSTREAM|ALERTMANAGER_UPSTREAM|KAFKAUI_UPSTREAM|JAEGER_UPSTREAM|OBS_GRAFANA|OBS_PROMETHEUS|OBS_ALERTMANAGER|OBS_KAFKA_UI|OBS_JAEGER|OBS_TRACES)$"

USER 101
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s CMD wget -qO- http://127.0.0.1:8080/healthz || exit 1
