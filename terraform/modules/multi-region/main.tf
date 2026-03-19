terraform {
  required_version = ">= 1.5.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

# ── Variables ─────────────────────────────────────────────────────────────────

variable "primary_region" {
  description = "Primary AWS region"
  type        = string
  default     = "us-east-1"
}

variable "dr_region" {
  description = "Disaster recovery AWS region"
  type        = string
  default     = "eu-west-1"
}

variable "environment" {
  description = "Deployment environment"
  type        = string
  default     = "production"
}

variable "cluster_name" {
  description = "EKS cluster name prefix"
  type        = string
  default     = "sre-platform"
}

variable "availability_slo" {
  description = "Availability SLO target (e.g. 0.999)"
  type        = number
  default     = 0.999
}

# ── Primary Region Provider ───────────────────────────────────────────────────

provider "aws" {
  alias  = "primary"
  region = var.primary_region
}

provider "aws" {
  alias  = "dr"
  region = var.dr_region
}

# ── Locals ────────────────────────────────────────────────────────────────────

locals {
  common_tags = {
    Environment  = var.environment
    ManagedBy    = "terraform"
    SLOTarget    = tostring(var.availability_slo)
    Platform     = "sre-observability"
  }
}

# ── VPC — Primary ─────────────────────────────────────────────────────────────

resource "aws_vpc" "primary" {
  provider             = aws.primary
  cidr_block           = "10.0.0.0/16"
  enable_dns_hostnames = true
  enable_dns_support   = true

  tags = merge(local.common_tags, {
    Name   = "${var.cluster_name}-primary-vpc"
    Region = var.primary_region
  })
}

resource "aws_subnet" "primary_private" {
  count             = 2
  provider          = aws.primary
  vpc_id            = aws_vpc.primary.id
  cidr_block        = cidrsubnet("10.0.0.0/16", 8, count.index)
  availability_zone = data.aws_availability_zones.primary.names[count.index]

  tags = merge(local.common_tags, {
    Name = "${var.cluster_name}-primary-private-${count.index + 1}"
    "kubernetes.io/role/internal-elb" = "1"
  })
}

data "aws_availability_zones" "primary" {
  provider = aws.primary
  state    = "available"
}

# ── VPC — DR ──────────────────────────────────────────────────────────────────

resource "aws_vpc" "dr" {
  provider             = aws.dr
  cidr_block           = "10.1.0.0/16"
  enable_dns_hostnames = true
  enable_dns_support   = true

  tags = merge(local.common_tags, {
    Name   = "${var.cluster_name}-dr-vpc"
    Region = var.dr_region
    Role   = "disaster-recovery"
  })
}

resource "aws_subnet" "dr_private" {
  count             = 2
  provider          = aws.dr
  vpc_id            = aws_vpc.dr.id
  cidr_block        = cidrsubnet("10.1.0.0/16", 8, count.index)
  availability_zone = data.aws_availability_zones.dr.names[count.index]

  tags = merge(local.common_tags, {
    Name = "${var.cluster_name}-dr-private-${count.index + 1}"
    "kubernetes.io/role/internal-elb" = "1"
  })
}

data "aws_availability_zones" "dr" {
  provider = aws.dr
  state    = "available"
}

# ── Route 53 Health Check ─────────────────────────────────────────────────────

resource "aws_route53_health_check" "primary_api" {
  fqdn              = "api.commerce.example.com"
  port              = 443
  type              = "HTTPS"
  resource_path     = "/health"
  failure_threshold = 2
  request_interval  = 10

  tags = merge(local.common_tags, {
    Name = "${var.cluster_name}-primary-health-check"
  })
}

resource "aws_route53_record" "commerce_api_primary" {
  zone_id = data.aws_route53_zone.commerce.zone_id
  name    = "api.commerce.example.com"
  type    = "A"

  failover_routing_policy {
    type = "PRIMARY"
  }

  health_check_id = aws_route53_health_check.primary_api.id
  set_identifier  = "primary"

  alias {
    name                   = "primary-lb.example.com"
    zone_id                = "Z35SXDOTRQ7X7K"
    evaluate_target_health = true
  }
}

resource "aws_route53_record" "commerce_api_dr" {
  zone_id = data.aws_route53_zone.commerce.zone_id
  name    = "api.commerce.example.com"
  type    = "A"

  failover_routing_policy {
    type = "SECONDARY"
  }

  set_identifier = "dr"

  alias {
    name                   = "dr-lb.example.com"
    zone_id                = "Z35SXDOTRQ7X7K"
    evaluate_target_health = true
  }
}

data "aws_route53_zone" "commerce" {
  name = "commerce.example.com"
}

# ── Outputs ───────────────────────────────────────────────────────────────────

output "primary_vpc_id" {
  description = "Primary region VPC ID"
  value       = aws_vpc.primary.id
}

output "dr_vpc_id" {
  description = "DR region VPC ID"
  value       = aws_vpc.dr.id
}

output "health_check_id" {
  description = "Route 53 health check ID for primary region"
  value       = aws_route53_health_check.primary_api.id
}

output "slo_target" {
  description = "Configured availability SLO"
  value       = var.availability_slo
}
