# tests/unit/test_response_time_target.py
"""
Correctness tests for avg_response_time_target across dashboard paths.

Validates:
1. KPIStats schema accepts avg_response_time_target field
2. Aggregated path without drill-down → avg_response_time_target is None

Trang cá nhân có mục tiêu này: ``tests/api/test_kpi_officer_pages.py``.
"""
from app.schemas.officer import KPIStats


# =============================================================================
# 1. Schema Contract Tests
# =============================================================================

class TestKPIStatsResponseTimeTarget:
    """Verify KPIStats Pydantic schema includes avg_response_time_target."""

    def test_schema_accepts_float_target(self):
        stats = KPIStats(
            consultations_today=5,
            consultations_target=10,
            consultations_trend={"value": 0, "direction": "neutral", "comparison": ""},
            active_leads=12,
            active_leads_trend={"value": 0, "direction": "neutral", "comparison": ""},
            avg_response_time=2.3,
            avg_response_time_trend={"value": 0, "direction": "neutral", "comparison": ""},
            avg_response_time_target=4.0,
        )
        assert stats.avg_response_time_target == 4.0

    def test_schema_target_defaults_to_none(self):
        stats = KPIStats(
            consultations_today=5,
            consultations_target=10,
            consultations_trend={"value": 0, "direction": "neutral", "comparison": ""},
            active_leads=12,
            active_leads_trend={"value": 0, "direction": "neutral", "comparison": ""},
            avg_response_time=2.3,
            avg_response_time_trend={"value": 0, "direction": "neutral", "comparison": ""},
        )
        assert stats.avg_response_time_target is None

    def test_schema_target_accepts_none_explicitly(self):
        stats = KPIStats(
            consultations_today=0,
            consultations_target=0,
            consultations_trend={"value": 0, "direction": "neutral", "comparison": ""},
            active_leads=0,
            active_leads_trend={"value": 0, "direction": "neutral", "comparison": ""},
            avg_response_time=0,
            avg_response_time_trend={"value": 0, "direction": "neutral", "comparison": ""},
            avg_response_time_target=None,
        )
        assert stats.avg_response_time_target is None

    def test_schema_serialization_includes_target(self):
        stats = KPIStats(
            consultations_today=5,
            consultations_target=10,
            consultations_trend={"value": 0, "direction": "neutral", "comparison": ""},
            active_leads=12,
            active_leads_trend={"value": 0, "direction": "neutral", "comparison": ""},
            avg_response_time=1.5,
            avg_response_time_trend={"value": 0, "direction": "neutral", "comparison": ""},
            avg_response_time_target=2.0,
        )
        data = stats.model_dump()
        assert "avg_response_time_target" in data
        assert data["avg_response_time_target"] == 2.0


# =============================================================================
# 2. Service Layer — Aggregated Path Without Drill-Down
# =============================================================================

class TestAggregatedWithoutDrillDown:
    """When no officer_id, aggregated path sets avg_response_time_target to None."""

    def test_empty_aggregated_stats_has_null_target(self):
        """_empty_aggregated_stats includes avg_response_time_target: None."""
        from app.services.officer_service import _empty_aggregated_stats

        result = _empty_aggregated_stats("team", 7)
        assert result["kpis"]["avg_response_time_target"] is None

    def test_empty_aggregated_stats_has_all_rate_targets_null(self):
        """Aggregated empty stats: all rate targets are None."""
        from app.services.officer_service import _empty_aggregated_stats

        kpis = _empty_aggregated_stats("organization", 30)["kpis"]
        assert kpis["win_rate_target"] is None
        assert kpis["sla_compliance_rate_target"] is None
        assert kpis["new_lead_conversion_rate_target"] is None
        assert kpis["consultation_effectiveness_target"] is None
        assert kpis["avg_response_time_target"] is None
