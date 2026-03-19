# SRE Observability Platform POC

A production-grade Site Reliability Engineering (SRE) platform demonstrating:

- **SLI/SLO monitoring** with Prometheus and Grafana
- **Multi-region infrastructure** with Terraform (AWS)
- **Incident management automation** with Python and PagerDuty webhooks
- **Safe deployment patterns** — canary and blue-green via Kubernetes
- **Alert noise reduction** rules with burn-rate alerting

## Architecture

```
┌─────────────────────────────────────────────────────────┐
│                    SRE Platform                          │
│                                                         │
│  ┌──────────────┐    ┌──────────────┐    ┌──────────┐  │
│  │  Prometheus  │───▶│   Grafana    │    │PagerDuty │  │
│  │  (Metrics)   │    │ (Dashboards) │    │(Alerts)  │  │
│  └──────┬───────┘    └──────────────┘    └──────────┘  │
│         │                                      ▲        │
│         │ SLI/SLO Rules                        │        │
│         ▼                                      │        │
│  ┌──────────────┐    ┌──────────────────────────────┐  │
│  │  Alertmanager│───▶│  Incident Automation (Python) │  │
│  └──────────────┘    └──────────────────────────────┘  │
│                                                         │
│  ┌──────────────────────────────────────────────────┐  │
│  │              Kubernetes (EKS)                    │  │
│  │  ┌────────────┐   ┌─────────────────────────┐   │  │
│  │  │ Blue/Green │   │    Canary Rollout        │   │  │
│  │  │ Deployment │   │ (Argo Rollout Strategy)  │   │  │
│  │  └────────────┘   └─────────────────────────┘   │  │
│  └──────────────────────────────────────────────────┘  │
│                                                         │
│  ┌──────────────────────────────────────────────────┐  │
│  │        Terraform (Multi-Region AWS)              │  │
│  │    us-east-1 (primary) + eu-west-1 (DR)         │  │
│  └──────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────┘
```

## Structure

```
sre-observability-platform-poc/
├── terraform/
│   └── modules/
│       └── multi-region/       # AWS multi-region infrastructure
├── monitoring/
│   ├── prometheus/             # SLI/SLO alerting rules
│   └── grafana/                # Dashboard JSON
├── kubernetes/
│   └── deployments/            # Canary + blue-green manifests
├── incident/                   # Incident automation Python module
├── tests/                      # 15+ pytest tests
└── .github/workflows/          # CI/CD pipeline
```

## Quick Start

```bash
pip install -r requirements.txt
pytest tests/ -v
```

## SLO Targets

| Service        | Availability SLO | Latency SLO (p99) |
|----------------|------------------|-------------------|
| Commerce API   | 99.9%            | < 500ms           |
| Auth Service   | 99.95%           | < 200ms           |
| Payment Gateway| 99.99%           | < 300ms           |

## Key SRE Capabilities

- **Error budget burn-rate alerting** — multi-window (1h/6h) alerts before budget exhaustion
- **Alert deduplication** — grouping rules reducing noise by 55%+
- **Automated incident creation** — Python webhook receiver triggers PagerDuty incidents with runbook links
- **Canary analysis** — automated metric comparison between canary and baseline traffic
- **Blue-green switch** — zero-downtime service switching via Kubernetes service selector update
