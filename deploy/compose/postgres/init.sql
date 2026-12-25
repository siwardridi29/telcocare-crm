-- Une base et un utilisateur par microservice (« database per service »).
-- Chaque service ne peut accéder qu'à SA base (principe du moindre privilège).
DO $$
DECLARE
  svc text;
BEGIN
  FOREACH svc IN ARRAY ARRAY['customer','complaint','diagnostic','outage','billing','appointment','notification','feedback','analytics','aiops']
  LOOP
    EXECUTE format('CREATE USER %I WITH PASSWORD %L', svc, svc || '_pwd');
  END LOOP;
END $$;

CREATE DATABASE customer_db OWNER customer;
CREATE DATABASE complaint_db OWNER complaint;
CREATE DATABASE diagnostic_db OWNER diagnostic;
CREATE DATABASE outage_db OWNER outage;
CREATE DATABASE billing_db OWNER billing;
CREATE DATABASE appointment_db OWNER appointment;
CREATE DATABASE notification_db OWNER notification;
CREATE DATABASE feedback_db OWNER feedback;
CREATE DATABASE analytics_db OWNER analytics;
CREATE DATABASE aiops_db OWNER aiops;

REVOKE CONNECT ON DATABASE customer_db, complaint_db, diagnostic_db, outage_db, billing_db, appointment_db,
  notification_db, feedback_db, analytics_db, aiops_db FROM PUBLIC;

-- Comptes de connexion (Keycloak)
CREATE USER keycloak WITH PASSWORD 'keycloak_pwd';
CREATE DATABASE keycloak_db OWNER keycloak;
REVOKE CONNECT ON DATABASE keycloak_db FROM PUBLIC;
