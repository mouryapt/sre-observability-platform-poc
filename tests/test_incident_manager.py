"""
Tests for IncidentManager — lifecycle, deduplication, SLO impact, post-mortems.
"""

import time
import pytest
from datetime import datetime, timezone

from incident import (
    Alert,
    Incident,
    IncidentManager,
    IncidentStatus,
    PostMortemGenerator,
)


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture
def sample_alert():
    return Alert(
        alertname="CommerceApiSLOBurnRateCritical",
        severity="critical",
        job="commerce-api",
        summary="Commerce API burning error budget at 14.4x rate",
        description="SLO breach imminent. 1h error rate: 1.44%",
        starts_at=datetime.now(timezone.utc).isoformat(),
        labels={"severity": "critical", "slo": "commerce_api_availability"},
        annotations={"runbook_url": "https://runbooks.internal/commerce-api/slo-burn"},
    )


@pytest.fixture
def manager():
    return IncidentManager(pagerduty_client=None)


@pytest.fixture
def warning_alert():
    return Alert(
        alertname="CommerceApiLatencySLOBreach",
        severity="warning",
        job="commerce-api",
        summary="p99 latency exceeding 500ms SLO",
        description="p99 = 650ms",
        starts_at=datetime.now(timezone.utc).isoformat(),
    )


# ── Alert Parsing ──────────────────────────────────────────────────────────────

class TestAlertParsing:
    def test_from_alertmanager_payload(self):
        payload = {
            "labels": {
                "alertname": "TestAlert",
                "severity": "critical",
                "job": "payment-gateway",
            },
            "annotations": {
                "summary": "Test summary",
                "description": "Test description",
                "runbook_url": "https://runbooks.internal/test",
            },
            "startsAt": "2026-03-19T10:00:00Z",
        }
        alert = Alert.from_alertmanager_payload(payload)
        assert alert.alertname == "TestAlert"
        assert alert.severity == "critical"
        assert alert.job == "payment-gateway"
        assert alert.summary == "Test summary"
        assert alert.annotations["runbook_url"] == "https://runbooks.internal/test"

    def test_missing_fields_use_defaults(self):
        alert = Alert.from_alertmanager_payload({"labels": {}, "annotations": {}})
        assert alert.alertname == "Unknown"
        assert alert.severity == "warning"
        assert alert.job == "unknown"


# ── Incident Lifecycle ─────────────────────────────────────────────────────────

class TestIncidentLifecycle:
    def test_create_incident(self, manager, sample_alert):
        incident = manager.create_incident(sample_alert)
        assert incident.status == IncidentStatus.TRIGGERED
        assert incident.incident_id.startswith("INC-")
        assert incident.alert.alertname == "CommerceApiSLOBurnRateCritical"
        assert incident.resolved_at is None

    def test_incident_has_runbook_url(self, manager, sample_alert):
        incident = manager.create_incident(sample_alert)
        assert "runbooks.internal" in incident.runbook_url

    def test_incident_has_timeline_entry(self, manager, sample_alert):
        incident = manager.create_incident(sample_alert)
        assert len(incident.timeline) == 1
        assert incident.timeline[0]["event"] == "TRIGGERED"

    def test_duplicate_alert_returns_same_incident(self, manager, sample_alert):
        inc1 = manager.create_incident(sample_alert)
        inc2 = manager.create_incident(sample_alert)
        assert inc1.incident_id == inc2.incident_id

    def test_acknowledge_incident(self, manager, sample_alert):
        incident = manager.create_incident(sample_alert)
        acked = manager.acknowledge_incident(incident.incident_id, "alice@example.com")
        assert acked.status == IncidentStatus.ACKNOWLEDGED
        assert any(e["event"] == "ACKNOWLEDGED" for e in acked.timeline)

    def test_resolve_incident(self, manager, sample_alert):
        incident = manager.create_incident(sample_alert)
        resolved = manager.resolve_incident(incident.incident_id, "Root cause fixed")
        assert resolved.status == IncidentStatus.RESOLVED
        assert resolved.resolved_at is not None
        assert resolved.duration_minutes is not None
        assert resolved.duration_minutes >= 0

    def test_resolve_calculates_error_budget(self, manager, sample_alert):
        incident = manager.create_incident(sample_alert)
        resolved = manager.resolve_incident(incident.incident_id)
        assert resolved.error_budget_consumed_minutes is not None
        assert resolved.error_budget_consumed_minutes >= 0

    def test_resolve_removes_from_active(self, manager, sample_alert):
        incident = manager.create_incident(sample_alert)
        manager.resolve_incident(incident.incident_id)
        assert len(manager.active_incidents()) == 0

    def test_resolve_unknown_incident_raises(self, manager):
        with pytest.raises(KeyError):
            manager.resolve_incident("INC-NONEXISTENT")

    def test_active_incidents_list(self, manager, sample_alert, warning_alert):
        manager.create_incident(sample_alert)
        manager.create_incident(warning_alert)
        assert len(manager.active_incidents()) == 2


# ── Alertmanager Webhook Processing ───────────────────────────────────────────

class TestAlertmanagerWebhook:
    def test_process_firing_alerts(self, manager):
        payload = {
            "alerts": [
                {
                    "status": "firing",
                    "labels": {"alertname": "TestAlert", "severity": "critical", "job": "commerce-api"},
                    "annotations": {"summary": "Test alert firing"},
                    "startsAt": datetime.now(timezone.utc).isoformat(),
                }
            ]
        }
        incidents = manager.process_alertmanager_webhook(payload)
        assert len(incidents) == 1
        assert incidents[0].status == IncidentStatus.TRIGGERED

    def test_process_resolved_alerts(self, manager, sample_alert):
        # First create the incident
        existing = manager.create_incident(sample_alert)
        payload = {
            "alerts": [
                {
                    "status": "resolved",
                    "labels": {
                        "alertname": sample_alert.alertname,
                        "severity": sample_alert.severity,
                        "job": sample_alert.job,
                    },
                    "annotations": {"summary": sample_alert.summary},
                    "startsAt": sample_alert.starts_at,
                }
            ]
        }
        incidents = manager.process_alertmanager_webhook(payload)
        assert len(incidents) == 1
        assert incidents[0].status == IncidentStatus.RESOLVED

    def test_process_empty_payload(self, manager):
        incidents = manager.process_alertmanager_webhook({"alerts": []})
        assert incidents == []


# ── Post-Mortem Generation ─────────────────────────────────────────────────────

class TestPostMortemGenerator:
    def test_generate_post_mortem(self, manager, sample_alert):
        incident = manager.create_incident(sample_alert)
        resolved = manager.resolve_incident(incident.incident_id, "Fixed connection pool exhaustion")
        pm = PostMortemGenerator().generate(resolved)
        assert pm["incident_id"] == resolved.incident_id
        assert pm["blameless"] is True
        assert "error_budget_consumed_minutes" in pm["slo_impact"]
        assert len(pm["action_items"]) > 0
        assert pm["severity"] == "critical"

    def test_post_mortem_contains_timeline(self, manager, sample_alert):
        incident = manager.create_incident(sample_alert)
        manager.acknowledge_incident(incident.incident_id)
        resolved = manager.resolve_incident(incident.incident_id)
        pm = PostMortemGenerator().generate(resolved)
        assert len(pm["timeline"]) >= 2

    def test_post_mortem_raises_for_unresolved(self, manager, sample_alert):
        incident = manager.create_incident(sample_alert)
        with pytest.raises(ValueError, match="unresolved"):
            PostMortemGenerator().generate(incident)
