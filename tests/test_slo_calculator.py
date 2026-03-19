"""
Tests for SLOCalculator — error budget and burn rate calculations.
"""

import pytest
from incident import SLOCalculator, SLO_TARGETS, MONTHLY_ERROR_BUDGET_MINUTES


class TestSLOTargets:
    """Test that SLO targets and budget constants are correctly defined."""

    def test_commerce_api_slo_target(self):
        assert SLO_TARGETS["commerce-api"] == 0.999

    def test_auth_service_slo_target(self):
        assert SLO_TARGETS["auth-service"] == 0.9995

    def test_payment_gateway_slo_target(self):
        assert SLO_TARGETS["payment-gateway"] == 0.9999

    def test_monthly_budget_commerce_api(self):
        # 0.001 * 30 * 24 * 60 = 43.2 minutes
        expected = 0.001 * 30 * 24 * 60
        assert abs(MONTHLY_ERROR_BUDGET_MINUTES["commerce-api"] - expected) < 0.01

    def test_monthly_budget_auth_service(self):
        expected = 0.0005 * 30 * 24 * 60
        assert abs(MONTHLY_ERROR_BUDGET_MINUTES["auth-service"] - expected) < 0.01

    def test_monthly_budget_payment_gateway(self):
        expected = 0.0001 * 30 * 24 * 60
        assert abs(MONTHLY_ERROR_BUDGET_MINUTES["payment-gateway"] - expected) < 0.01


class TestSLOCalculatorErrorBudget:
    """Test error budget consumption calculations."""

    @pytest.fixture
    def commerce_calc(self):
        return SLOCalculator("commerce-api")

    @pytest.fixture
    def payment_calc(self):
        return SLOCalculator("payment-gateway")

    def test_error_budget_consumed_partial(self, commerce_calc):
        consumed = commerce_calc.error_budget_consumed(10.0)
        assert consumed == 10.0

    def test_error_budget_consumed_exceeds_budget(self, commerce_calc):
        # Should cap at monthly budget
        monthly_budget = MONTHLY_ERROR_BUDGET_MINUTES["commerce-api"]
        consumed = commerce_calc.error_budget_consumed(monthly_budget * 2)
        assert consumed == monthly_budget

    def test_error_budget_remaining_100_percent_fresh_month(self, commerce_calc):
        pct = commerce_calc.error_budget_remaining_percent(0)
        assert pct == 100.0

    def test_error_budget_remaining_50_percent(self, commerce_calc):
        monthly = MONTHLY_ERROR_BUDGET_MINUTES["commerce-api"]
        pct = commerce_calc.error_budget_remaining_percent(monthly / 2)
        assert abs(pct - 50.0) < 0.01

    def test_error_budget_remaining_zero_when_exhausted(self, commerce_calc):
        monthly = MONTHLY_ERROR_BUDGET_MINUTES["commerce-api"]
        pct = commerce_calc.error_budget_remaining_percent(monthly)
        assert pct == 0.0

    def test_error_budget_remaining_never_negative(self, commerce_calc):
        monthly = MONTHLY_ERROR_BUDGET_MINUTES["commerce-api"]
        pct = commerce_calc.error_budget_remaining_percent(monthly * 3)
        assert pct == 0.0

    def test_unknown_service_uses_default_999_slo(self):
        calc = SLOCalculator("unknown-service")
        assert calc.slo_target == 0.999


class TestBurnRate:
    """Test burn rate calculations."""

    @pytest.fixture
    def calc(self):
        return SLOCalculator("commerce-api")

    def test_burn_rate_at_slo_boundary(self, calc):
        # Error rate exactly at allowed = burn rate of 1.0
        allowed = 1 - 0.999  # 0.001
        rate = calc.burn_rate(allowed)
        assert abs(rate - 1.0) < 0.001

    def test_burn_rate_double(self, calc):
        # Twice the allowed error rate = burn rate 2.0
        allowed = 1 - 0.999
        rate = calc.burn_rate(allowed * 2)
        assert abs(rate - 2.0) < 0.001

    def test_burn_rate_14x_critical_threshold(self, calc):
        allowed = 1 - 0.999
        rate = calc.burn_rate(allowed * 14.4)
        assert abs(rate - 14.4) < 0.01

    def test_burn_rate_below_1_means_no_problem(self, calc):
        allowed = 1 - 0.999
        rate = calc.burn_rate(allowed * 0.5)
        assert rate < 1.0

    def test_time_to_exhaustion_fast_burn(self, calc):
        # At 14.4x burn rate, should exhaust budget in ~50 hours
        hours = calc.time_to_budget_exhaustion_hours(14.4)
        assert hours == pytest.approx(30 * 24 / 14.4, rel=0.01)

    def test_time_to_exhaustion_normal_rate(self, calc):
        # At burn rate <= 1, never exhausts
        hours = calc.time_to_budget_exhaustion_hours(0.5)
        assert hours == float("inf")
