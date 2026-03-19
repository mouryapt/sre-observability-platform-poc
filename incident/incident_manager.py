"""
SRE Incident Management Automation
-----------------------------------
- Receives Alertmanager webhooks
- Calculates SLO impact and error budget consumed
- Creates PagerDuty incidents with runbook links
- Logs structured post-mortem data
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional
import hashlib

logger = logging.getLogger(__name__)


# ── Enums & Constants ─────────────────────────────────────────────────────────

class Severity(str, Enum):
    CRITICAL = "critical"
    WARNING = "warning"
    INFO = "info"


class IncidentStatus(str, Enum):
    TRIGGERED = "triggered"
    ACKNOWLEDGED = "acknowledged"
    RESOLVED = "resolved"


SLO_TARGETS: dict[str, float] = {
    "commerce-api": 0.999,
    "auth-service": 0.9995,
    "payment-gateway": 0.9999,
}

MONTHLY_ERROR_BUDGET_MINUTES: dict[str, float] = {
    service: (1 - slo) * 30 * 24 * 60
    for service, slo in SLO_TARGETS.items()
}

RUNBOOK_BASE_URL = "https://runbooks.internal"


# ── Data Classes ──────────────────────────────────────────────────────────────

@dataclass
class Alert:
    alertname: str
    severity: str
    job: str
    summary: str
    description: str
    starts_at: str
    labels: dict[str, str] = field(default_factory=dict)
    annotations: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_alertmanager_payload(cls, payload: dict[str, Any]) -> "Alert":
        labels = payload.get("labels", {})
        annotations = payload.get("annotations", {})
        return cls(
            alertname=labels.get("alertname", "Unknown"),
            severity=labels.get("severity", "warning"),
            job=labels.get("job", labels.get("service", "unknown")),
            summary=annotations.get("summary", "No summary provided"),
            description=annotations.get("description", ""),
            starts_at=payload.get("startsAt", datetime.now(timezone.utc).isoformat()),
            labels=labels,
            annotations=annotations,
        )


@dataclass
class Incident:
    incident_id: str
    alert: Alert
    status: IncidentStatus
    created_at: str
    resolved_at: Optional[str]
    duration_minutes: Optional[float]
    error_budget_consumed_minutes: Optional[float]
    runbook_url: str
    pagerduty_incident_key: Optional[str]
    timeline: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["alert"] = asdict(self.alert)
        d["status"] = self.status.value
        return d


# ── SLO Calculator ────────────────────────────────────────────────────────────

class SLOCalculator:
    """Calculate error budget consumption and burn rates."""

    def __init__(self, service: str):
        self.service = service
        self.slo_target = SLO_TARGETS.get(service, 0.999)
        self.monthly_budget_minutes = MONTHLY_ERROR_BUDGET_MINUTES.get(
            service, (1 - 0.999) * 30 * 24 * 60
        )

    def error_budget_consumed(self, downtime_minutes: float) -> float:
        """Return minutes of error budget consumed."""
        return min(downtime_minutes, self.monthly_budget_minutes)

    def error_budget_remaining_percent(self, consumed_minutes: float) -> float:
        """Return percentage of monthly error budget remaining."""
        if self.monthly_budget_minutes == 0:
            return 0.0
        remaining = self.monthly_budget_minutes - consumed_minutes
        return max(0.0, (remaining / self.monthly_budget_minutes) * 100)

    def burn_rate(self, error_rate: float) -> float:
        """Calculate burn rate multiplier relative to SLO."""
        allowed_error_rate = 1 - self.slo_target
        if allowed_error_rate == 0:
            return float("inf")
        return error_rate / allowed_error_rate

    def time_to_budget_exhaustion_hours(self, current_burn_rate: float) -> float:
        """Hours until error budget is exhausted at current burn rate."""
        if current_burn_rate <= 1:
            return float("inf")
        # Monthly budget / (burn_rate * hourly consumption)
        hours_in_month = 30 * 24
        return hours_in_month / current_burn_rate


# ── Incident Manager ──────────────────────────────────────────────────────────

class IncidentManager:
    """Core incident lifecycle management."""

    def __init__(self, pagerduty_client=None):
        self._pagerduty = pagerduty_client
        self._active_incidents: dict[str, Incident] = {}

    def _generate_incident_id(self, alert: Alert) -> str:
        key = f"{alert.alertname}-{alert.job}-{alert.starts_at}"
        return "INC-" + hashlib.sha256(key.encode()).hexdigest()[:8].upper()

    def _runbook_url(self, alert: Alert) -> str:
        explicit = alert.annotations.get("runbook_url")
        if explicit:
            return explicit
        return f"{RUNBOOK_BASE_URL}/{alert.job}/{alert.alertname.lower()}"

    def create_incident(self, alert: Alert) -> Incident:
        """Create a new incident from an alert."""
        incident_id = self._generate_incident_id(alert)

        if incident_id in self._active_incidents:
            logger.info("Incident %s already active, skipping duplicate", incident_id)
            return self._active_incidents[incident_id]

        incident = Incident(
            incident_id=incident_id,
            alert=alert,
            status=IncidentStatus.TRIGGERED,
            created_at=datetime.now(timezone.utc).isoformat(),
            resolved_at=None,
            duration_minutes=None,
            error_budget_consumed_minutes=None,
            runbook_url=self._runbook_url(alert),
            pagerduty_incident_key=None,
            timeline=[
                {
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "event": "TRIGGERED",
                    "detail": alert.summary,
                }
            ],
        )

        self._active_incidents[incident_id] = incident

        if self._pagerduty:
            pd_key = self._pagerduty.trigger(
                summary=alert.summary,
                severity=alert.severity,
                source=alert.job,
                custom_details={
                    "incident_id": incident_id,
                    "runbook": incident.runbook_url,
                    "description": alert.description,
                },
            )
            incident.pagerduty_incident_key = pd_key

        logger.info("Created incident %s for alert %s", incident_id, alert.alertname)
        return incident

    def acknowledge_incident(self, incident_id: str, acknowledger: str = "on-call") -> Incident:
        """Acknowledge an active incident."""
        incident = self._get_incident(incident_id)
        incident.status = IncidentStatus.ACKNOWLEDGED
        incident.timeline.append(
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "event": "ACKNOWLEDGED",
                "detail": f"Acknowledged by {acknowledger}",
            }
        )
        return incident

    def resolve_incident(self, incident_id: str, resolution_note: str = "") -> Incident:
        """Resolve an incident and calculate SLO impact."""
        incident = self._get_incident(incident_id)
        now = datetime.now(timezone.utc)
        incident.resolved_at = now.isoformat()
        incident.status = IncidentStatus.RESOLVED

        # Calculate duration
        created = datetime.fromisoformat(incident.created_at)
        incident.duration_minutes = (now - created).total_seconds() / 60

        # Calculate error budget impact
        calc = SLOCalculator(incident.alert.job)
        incident.error_budget_consumed_minutes = calc.error_budget_consumed(
            incident.duration_minutes
        )

        incident.timeline.append(
            {
                "timestamp": now.isoformat(),
                "event": "RESOLVED",
                "detail": resolution_note or "Incident resolved",
            }
        )

        del self._active_incidents[incident_id]
        logger.info(
            "Resolved incident %s. Duration: %.1f min, Budget consumed: %.2f min",
            incident_id,
            incident.duration_minutes,
            incident.error_budget_consumed_minutes,
        )
        return incident

    def _get_incident(self, incident_id: str) -> Incident:
        if incident_id not in self._active_incidents:
            raise KeyError(f"Incident {incident_id} not found or already resolved")
        return self._active_incidents[incident_id]

    def active_incidents(self) -> list[Incident]:
        return list(self._active_incidents.values())

    def process_alertmanager_webhook(self, payload: dict[str, Any]) -> list[Incident]:
        """Process an Alertmanager webhook payload."""
        incidents = []
        for alert_data in payload.get("alerts", []):
            status = alert_data.get("status", "firing")
            alert = Alert.from_alertmanager_payload(alert_data)

            if status == "firing":
                incident = self.create_incident(alert)
                incidents.append(incident)
            elif status == "resolved":
                incident_id = self._generate_incident_id(alert)
                if incident_id in self._active_incidents:
                    resolved = self.resolve_incident(incident_id, "Auto-resolved by Alertmanager")
                    incidents.append(resolved)

        return incidents


# ── Post-Mortem Generator ─────────────────────────────────────────────────────

class PostMortemGenerator:
    """Generate structured post-mortem data from resolved incidents."""

    TEMPLATE = {
        "title": "",
        "incident_id": "",
        "date": "",
        "duration_minutes": 0,
        "severity": "",
        "services_affected": [],
        "impact": "",
        "timeline": [],
        "root_cause": "To be determined",
        "contributing_factors": [],
        "action_items": [],
        "slo_impact": {
            "error_budget_consumed_minutes": 0,
            "error_budget_remaining_percent": 0,
        },
        "lessons_learned": "",
        "blameless": True,
    }

    def generate(self, incident: Incident) -> dict[str, Any]:
        if incident.status != IncidentStatus.RESOLVED:
            raise ValueError("Cannot generate post-mortem for unresolved incident")

        calc = SLOCalculator(incident.alert.job)
        consumed = incident.error_budget_consumed_minutes or 0
        remaining_pct = calc.error_budget_remaining_percent(consumed)

        pm = dict(self.TEMPLATE)
        pm.update(
            {
                "title": f"Post-Mortem: {incident.alert.summary}",
                "incident_id": incident.incident_id,
                "date": incident.resolved_at or "",
                "duration_minutes": round(incident.duration_minutes or 0, 1),
                "severity": incident.alert.severity,
                "services_affected": [incident.alert.job],
                "impact": incident.alert.description,
                "timeline": incident.timeline,
                "slo_impact": {
                    "error_budget_consumed_minutes": round(consumed, 2),
                    "error_budget_remaining_percent": round(remaining_pct, 1),
                },
                "action_items": [
                    f"Review runbook at {incident.runbook_url}",
                    "Add alerting rule to catch earlier",
                    "Update incident response playbook",
                ],
            }
        )
        return pm
