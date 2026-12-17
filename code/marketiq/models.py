"""Typed domain models for MarketIQ AI."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class MarketingRequest:
    case_id: str
    campaign_id: str
    question: str
    as_of: str
    decision_deadline: str
    budget_usd: float
    objective: str
    success_event: str
    outcome_value_usd: float | None
    incentive_cost_usd: float | None
    secondary_metric: str
    secondary_operator: str
    secondary_limit_pct: float


@dataclass(frozen=True)
class CaseScope:
    scope_id: str
    case_id: str
    country: str
    region: str
    audience: str
    platform: str
    channel: str
    device: str
    os: str
    language: str
    age_band: str
    eligible: int
    max_spend_usd: float | None


@dataclass(frozen=True)
class AdCreative:
    ad_id: str
    campaign_id: str
    ad_copy: str
    cta: str
    media_path: str | None
    ad_source: str
    brand: str


@dataclass(frozen=True)
class DeliveryRecord:
    delivery_id: str
    scope_id: str
    delivery_date: str
    impressions: int
    clicks: int
    interactions: int
    video_starts: int | None
    spend_usd: float
    ad_id: str


@dataclass(frozen=True)
class OutcomeReport:
    report_id: str
    delivery_id: str
    event: str
    stage: str
    count: int | None
    reported_on: str
    settles_on: str | None
    measurement_definition: str | None


@dataclass(frozen=True)
class SecondaryReport:
    report_id: str
    delivery_id: str
    metric: str
    numerator: int | None
    denominator: int | None
    window_days: int | None
    reported_on: str
    settles_on: str | None


@dataclass(frozen=True)
class AdLimit:
    limit_id: str
    scope_id: str
    ad_id: str
    max_spend_usd: float
    remaining_capacity: int | None
    effective_on: str
    reported_on: str
    reason: str | None


@dataclass(frozen=True)
class ABTestArmRecord:
    comparison_id: str
    arm_id: str
    delivery_id: str
    assignment_method: str
    changed_element: str
    held_fixed: str
    reported_on: str


@dataclass(frozen=True)
class VideoSegmentMetric:
    segment_report_id: str
    delivery_id: str
    segment_start_ms: int
    segment_end_ms: int
    playbacks_at_start: int
    playbacks_at_end: int
    cta_clicks: int
    reported_on: str


@dataclass
class EvidenceBundle:
    request: MarketingRequest
    brief_text: str
    scopes: list[CaseScope]
    deliveries: list[DeliveryRecord]
    ads: dict[str, AdCreative]
    outcome_reports: dict[tuple[str, str, str], OutcomeReport]
    all_outcome_reports_for_deliveries: list[OutcomeReport]
    secondary_reports: dict[tuple[str, str], SecondaryReport]
    ad_limits: dict[tuple[str, str], AdLimit]
    ab_tests: list[ABTestArmRecord]
    video_segments: dict[str, list[VideoSegmentMetric]]
    reference_deliveries: list[DeliveryRecord] = field(default_factory=list)
    reference_ads: dict[str, AdCreative] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


@dataclass
class CandidatePerformance:
    ad_variant_id: str
    scope_id: str
    scope: CaseScope
    delivery_ids: list[str]
    spend_usd: float
    qualifying_outcomes: int | None
    primary_name: str
    primary_value: float | int | None
    primary_unit: str
    primary_status: str
    secondary_name: str
    secondary_value: float | None
    secondary_unit: str
    secondary_status: str
    secondary_operator: str
    secondary_limit: float
    meets_limit: bool | None
    secondary_numerator: int | None
    secondary_denominator: int | None
    ad_limit: AdLimit | None
    outcome_report_ids: list[str] = field(default_factory=list)
    secondary_report_ids: list[str] = field(default_factory=list)
    efficiency_score: float | None = None
    is_fundable: bool = False
    ineligible_reason: str | None = None
    warnings: list[str] = field(default_factory=list)


@dataclass
class ConstraintViolation:
    code: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class CasePlan:
    case_id: str
    allocations_json: list[dict[str, Any]]
    unallocated_budget_usd: float | int
    decision_metrics_json: list[dict[str, Any]]
    creative_recommendations_json: list[dict[str, Any]]
    comparisons_json: list[dict[str, Any]]
    evidence_refs_json: list[dict[str, str]]
    rationale: str
    violations: list[ConstraintViolation] = field(default_factory=list)
