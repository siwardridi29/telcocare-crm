"""Catalogue des topics Kafka (contrat d'événements entre microservices).

Convention : <domaine>.<fait-au-passé>. Chaque topic a UN seul producteur propriétaire.
"""

# Réclamations (producteur : complaint-service)
COMPLAINT_SUBMITTED = "complaint.submitted"
COMPLAINT_RESOLVED = "complaint.resolved"
COMPLAINT_ESCALATED = "complaint.escalated"

# IA (producteur : ai-service)
COMPLAINT_CLASSIFIED = "complaint.classified"

# Diagnostic automatique (producteur : diagnostic-service)
DIAGNOSIS_COMPLETED = "diagnosis.completed"

# Pannes de zone (producteur : outage-service)
OUTAGE_DETECTED = "outage.detected"
OUTAGE_RESOLVED = "outage.resolved"
COMPLAINT_LINKED_OUTAGE = "complaint.linked-outage"

# Facturation (producteur : billing-service)
BILLING_CREDIT_ISSUED = "billing.credit-issued"
BILLING_EXPLAINED = "billing.explained"

# Interventions (producteur : appointment-service)
APPOINTMENT_PROPOSED = "appointment.proposed"
APPOINTMENT_BOOKED = "appointment.booked"
APPOINTMENT_COMPLETED = "appointment.completed"
APPOINTMENT_CANCELLED = "appointment.cancelled"

# Satisfaction et fidélisation (producteur : feedback-service)
FEEDBACK_RECEIVED = "feedback.received"
COMPENSATION_ISSUED = "compensation.issued"
CHURN_RISK_DETECTED = "churn.risk-detected"

# Exploitation (producteur : aiops-agent)
OPS_INCIDENT_OPENED = "ops.incident-opened"

ALL_TOPICS = [
    COMPLAINT_SUBMITTED, COMPLAINT_RESOLVED, COMPLAINT_ESCALATED, COMPLAINT_CLASSIFIED,
    DIAGNOSIS_COMPLETED, OUTAGE_DETECTED, OUTAGE_RESOLVED, COMPLAINT_LINKED_OUTAGE,
    BILLING_CREDIT_ISSUED, BILLING_EXPLAINED, APPOINTMENT_PROPOSED, APPOINTMENT_BOOKED,
    APPOINTMENT_COMPLETED, APPOINTMENT_CANCELLED, FEEDBACK_RECEIVED, COMPENSATION_ISSUED,
    CHURN_RISK_DETECTED, OPS_INCIDENT_OPENED,
]

ZONES = ["Tunis", "Ariana", "Ben Arous", "La Marsa", "Sfax", "Sousse", "Nabeul", "Bizerte"]
TECHNICAL_CATEGORIES = {"internet", "mobile"}
