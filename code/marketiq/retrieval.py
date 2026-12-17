"""Data discovery, SQLite/CSV loading, and request-scoped evidence retrieval."""

from __future__ import annotations

import contextlib
import csv
import re
import sqlite3
from collections import defaultdict
from pathlib import Path

from .config import DATASET_DIR
from .models import (
    ABTestArmRecord,
    AdCreative,
    AdLimit,
    CaseScope,
    DeliveryRecord,
    EvidenceBundle,
    MarketingRequest,
    OutcomeReport,
    SecondaryReport,
    VideoSegmentMetric,
)


def _opt_float(val: str | None) -> float | None:
    if val is None or val == "":
        return None
    return float(val)


def load_requests(csv_path: Path) -> list[MarketingRequest]:
    """Load marketing requests from CSV."""
    requests: list[MarketingRequest] = []
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            requests.append(
                MarketingRequest(
                    case_id=row["case_id"],
                    campaign_id=row["campaign_id"],
                    question=row["question"],
                    as_of=row["as_of"],
                    decision_deadline=row["decision_deadline"],
                    budget_usd=float(row["budget_usd"]),
                    objective=row["objective"],
                    success_event=row["success_event"],
                    outcome_value_usd=_opt_float(row.get("outcome_value_usd")),
                    incentive_cost_usd=_opt_float(row.get("incentive_cost_usd")),
                    secondary_metric=row["secondary_metric"],
                    secondary_operator=row["secondary_operator"],
                    secondary_limit_pct=float(row["secondary_limit_pct"]),
                )
            )
    return requests


class DatasetStore:
    """Indexed, read-only store for all project SQLite tables and campaign briefs."""

    def __init__(self, dataset_dir: Path = DATASET_DIR) -> None:
        self.dataset_dir = dataset_dir
        self.briefs_by_campaign: dict[str, str] = {}
        self.ads_by_id: dict[str, AdCreative] = {}
        self.scopes_by_case: dict[str, list[CaseScope]] = defaultdict(list)
        self.deliveries_by_scope: dict[str, list[DeliveryRecord]] = defaultdict(list)
        self.deliveries_by_id: dict[str, DeliveryRecord] = {}
        self.outcomes_by_delivery: dict[str, list[OutcomeReport]] = defaultdict(list)
        self.secondary_by_delivery: dict[str, list[SecondaryReport]] = defaultdict(list)
        self.ad_limits_by_key: dict[tuple[str, str], list[AdLimit]] = defaultdict(list)
        self.ab_tests_by_delivery: dict[str, list[ABTestArmRecord]] = defaultdict(list)
        self.ab_tests_by_comparison: dict[str, list[ABTestArmRecord]] = defaultdict(list)
        self.video_segments_by_delivery: dict[str, list[VideoSegmentMetric]] = defaultdict(list)

        self._load_all()

    def _load_all(self) -> None:
        self._load_briefs()
        self._load_ads()
        self._load_scopes()
        self._load_deliveries()
        self._load_outcomes()
        self._load_secondary()
        self._load_ad_limits()
        self._load_ab_tests()
        self._load_video_segments()

    def _load_briefs(self) -> None:
        briefs_dir = self.dataset_dir / "campaign_briefs"
        if not briefs_dir.is_dir():
            return
        for path in sorted(briefs_dir.glob("*.md")):
            text = path.read_text(encoding="utf-8")
            m = re.search(r"\b(campaign_\d+)\b", text)
            if m:
                self.briefs_by_campaign[m.group(1)] = text

    def _connect(self, filename: str):
        db_path = self.dataset_dir / filename
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        return contextlib.closing(conn)

    def _load_ads(self) -> None:
        with self._connect("ads.sqlite") as conn:
            for r in conn.execute("SELECT * FROM ads"):
                ad = AdCreative(
                    ad_id=r["ad_id"],
                    campaign_id=r["campaign_id"],
                    ad_copy=r["ad_copy"],
                    cta=r["cta"],
                    media_path=r["media_path"],
                    ad_source=r["ad_source"],
                    brand=r["brand"],
                )
                self.ads_by_id[ad.ad_id] = ad

    def _load_scopes(self) -> None:
        with self._connect("case_scopes.sqlite") as conn:
            for r in conn.execute("SELECT * FROM case_scopes"):
                sc = CaseScope(
                    scope_id=r["scope_id"],
                    case_id=r["case_id"],
                    country=r["country"],
                    region=r["region"],
                    audience=r["audience"],
                    platform=r["platform"],
                    channel=r["channel"],
                    device=r["device"],
                    os=r["os"],
                    language=r["language"],
                    age_band=r["age_band"],
                    eligible=int(r["eligible"]) if r["eligible"] is not None else 0,
                    max_spend_usd=float(r["max_spend_usd"]) if r["max_spend_usd"] is not None else None,
                )
                self.scopes_by_case[sc.case_id].append(sc)

    def _load_deliveries(self) -> None:
        with self._connect("delivery_report.sqlite") as conn:
            for r in conn.execute("SELECT * FROM delivery_report"):
                d = DeliveryRecord(
                    delivery_id=r["delivery_id"],
                    scope_id=r["scope_id"],
                    delivery_date=r["delivery_date"],
                    impressions=int(r["impressions"]),
                    clicks=int(r["clicks"]),
                    interactions=int(r["interactions"]),
                    video_starts=int(r["video_starts"]) if r["video_starts"] is not None else None,
                    spend_usd=float(r["spend_usd"]),
                    ad_id=r["ad_id"],
                )
                self.deliveries_by_scope[d.scope_id].append(d)
                self.deliveries_by_id[d.delivery_id] = d

    def _load_outcomes(self) -> None:
        with self._connect("outcome_reports.sqlite") as conn:
            for r in conn.execute("SELECT * FROM outcome_reports"):
                o = OutcomeReport(
                    report_id=r["report_id"],
                    delivery_id=r["delivery_id"],
                    event=r["event"],
                    stage=r["stage"],
                    count=int(r["count"]) if r["count"] is not None else None,
                    reported_on=r["reported_on"],
                    settles_on=r["settles_on"],
                    measurement_definition=r["measurement_definition"],
                )
                self.outcomes_by_delivery[o.delivery_id].append(o)

    def _load_secondary(self) -> None:
        with self._connect("secondary_reports.sqlite") as conn:
            for r in conn.execute("SELECT * FROM secondary_reports"):
                s = SecondaryReport(
                    report_id=r["report_id"],
                    delivery_id=r["delivery_id"],
                    metric=r["metric"],
                    numerator=int(r["numerator"]) if r["numerator"] is not None else None,
                    denominator=int(r["denominator"]) if r["denominator"] is not None else None,
                    window_days=int(r["window_days"]) if r["window_days"] is not None else None,
                    reported_on=r["reported_on"],
                    settles_on=r["settles_on"],
                )
                self.secondary_by_delivery[s.delivery_id].append(s)

    def _load_ad_limits(self) -> None:
        with self._connect("ad_limits.sqlite") as conn:
            for r in conn.execute("SELECT * FROM ad_limits"):
                lim = AdLimit(
                    limit_id=r["limit_id"],
                    scope_id=r["scope_id"],
                    ad_id=r["ad_id"],
                    max_spend_usd=float(r["max_spend_usd"]),
                    remaining_capacity=(
                        int(r["remaining_capacity"]) if r["remaining_capacity"] is not None else None
                    ),
                    effective_on=r["effective_on"],
                    reported_on=r["reported_on"],
                    reason=r["reason"],
                )
                self.ad_limits_by_key[(lim.scope_id, lim.ad_id)].append(lim)

    def _load_ab_tests(self) -> None:
        with self._connect("ab_tests.sqlite") as conn:
            for r in conn.execute("SELECT * FROM ab_tests"):
                ab = ABTestArmRecord(
                    comparison_id=r["comparison_id"],
                    arm_id=r["arm_id"],
                    delivery_id=r["delivery_id"],
                    assignment_method=r["assignment_method"],
                    changed_element=r["changed_element"],
                    held_fixed=r["held_fixed"],
                    reported_on=r["reported_on"],
                )
                self.ab_tests_by_delivery[ab.delivery_id].append(ab)
                self.ab_tests_by_comparison[ab.comparison_id].append(ab)

    def _load_video_segments(self) -> None:
        with self._connect("video_segment_metrics.sqlite") as conn:
            for r in conn.execute("SELECT * FROM video_segment_metrics"):
                vs = VideoSegmentMetric(
                    segment_report_id=r["segment_report_id"],
                    delivery_id=r["delivery_id"],
                    segment_start_ms=int(r["segment_start_ms"]),
                    segment_end_ms=int(r["segment_end_ms"]),
                    playbacks_at_start=int(r["playbacks_at_start"]),
                    playbacks_at_end=int(r["playbacks_at_end"]),
                    cta_clicks=int(r["cta_clicks"]),
                    reported_on=r["reported_on"],
                )
                self.video_segments_by_delivery[vs.delivery_id].append(vs)

    def retrieve_case_evidence(self, req: MarketingRequest) -> EvidenceBundle:
        """Retrieve all request-scoped evidence strictly filtered by as_of."""
        warnings: list[str] = []
        brief_text = self.briefs_by_campaign.get(req.campaign_id, "")
        scopes = self.scopes_by_case.get(req.case_id, [])

        deliveries: list[DeliveryRecord] = []
        for sc in scopes:
            for d in self.deliveries_by_scope.get(sc.scope_id, []):
                if d.delivery_date <= req.as_of:
                    deliveries.append(d)
                else:
                    warnings.append(
                        f"Excluded delivery {d.delivery_id} ({d.delivery_date} > as_of {req.as_of})."
                    )

        ads: dict[str, AdCreative] = {}
        for d in deliveries:
            if d.ad_id in self.ads_by_id:
                ads[d.ad_id] = self.ads_by_id[d.ad_id]

        # Outcome reports: filter reported_on <= as_of and resolve supersession per (delivery_id, event, stage)
        outcome_reports: dict[tuple[str, str, str], OutcomeReport] = {}
        all_outcomes: list[OutcomeReport] = []
        for d in deliveries:
            grouped: dict[tuple[str, str], list[OutcomeReport]] = defaultdict(list)
            for o in self.outcomes_by_delivery.get(d.delivery_id, []):
                if o.reported_on <= req.as_of:
                    grouped[(o.event, o.stage)].append(o)
                    all_outcomes.append(o)
            for (ev, st), candidates in grouped.items():
                candidates.sort(key=lambda x: (x.reported_on, x.report_id))
                if len(candidates) > 1:
                    warnings.append(
                        f"Outcome supersession for {d.delivery_id} ({ev}/{st}): "
                        f"selected {candidates[-1].report_id} ({candidates[-1].reported_on}) over {len(candidates)-1} earlier row(s)."
                    )
                outcome_reports[(d.delivery_id, ev, st)] = candidates[-1]

        # Secondary reports: filter reported_on <= as_of and resolve supersession per (delivery_id, metric)
        secondary_reports: dict[tuple[str, str], SecondaryReport] = {}
        for d in deliveries:
            grouped_sec: dict[str, list[SecondaryReport]] = defaultdict(list)
            for s in self.secondary_by_delivery.get(d.delivery_id, []):
                if s.reported_on <= req.as_of:
                    grouped_sec[s.metric].append(s)
            for metric, candidates in grouped_sec.items():
                candidates.sort(key=lambda x: (x.reported_on, x.report_id))
                if len(candidates) > 1:
                    warnings.append(
                        f"Secondary supersession for {d.delivery_id} ({metric}): "
                        f"selected {candidates[-1].report_id} ({candidates[-1].reported_on})."
                    )
                secondary_reports[(d.delivery_id, metric)] = candidates[-1]

        # Ad limits: filter reported_on <= as_of AND effective_on <= as_of
        ad_limits: dict[tuple[str, str], AdLimit] = {}
        seen_keys = {(d.scope_id, d.ad_id) for d in deliveries}
        for key in seen_keys:
            candidates_lim = [
                lim
                for lim in self.ad_limits_by_key.get(key, [])
                if lim.reported_on <= req.as_of and lim.effective_on <= req.as_of
            ]
            if candidates_lim:
                candidates_lim.sort(key=lambda x: (x.effective_on, x.reported_on, x.limit_id))
                ad_limits[key] = candidates_lim[-1]
            future_lims = [
                lim
                for lim in self.ad_limits_by_key.get(key, [])
                if lim.reported_on <= req.as_of and lim.effective_on > req.as_of
            ]
            if future_lims:
                warnings.append(
                    f"Ignored future-effective ad_limit {future_lims[0].limit_id} "
                    f"(effective_on {future_lims[0].effective_on} > as_of {req.as_of})."
                )

        # A/B tests: comparisons whose deliveries appear in this case and reported_on <= as_of
        comp_ids: set[str] = set()
        for d in deliveries:
            for ab in self.ab_tests_by_delivery.get(d.delivery_id, []):
                if ab.reported_on <= req.as_of:
                    comp_ids.add(ab.comparison_id)
        ab_tests: list[ABTestArmRecord] = []
        for cid in sorted(comp_ids):
            for ab in self.ab_tests_by_comparison.get(cid, []):
                if ab.reported_on <= req.as_of:
                    ab_tests.append(ab)

        # Video segments: reported_on <= as_of
        video_segments: dict[str, list[VideoSegmentMetric]] = {}
        for d in deliveries:
            segs = [
                vs
                for vs in self.video_segments_by_delivery.get(d.delivery_id, [])
                if vs.reported_on <= req.as_of
            ]
            if segs:
                segs.sort(key=lambda x: (x.segment_start_ms, x.segment_report_id))
                video_segments[d.delivery_id] = segs

        # Reference deliveries explicitly named in question (e.g. peer benchmarks like delivery_1977)
        reference_deliveries: list[DeliveryRecord] = []
        reference_ads: dict[str, AdCreative] = {}
        seen_deliv_ids = {d.delivery_id for d in deliveries}
        for ref_did in re.findall(r"\bdelivery_\d+\b", req.question):
            if ref_did in seen_deliv_ids:
                continue
            ref_d = self.deliveries_by_id.get(ref_did)
            if ref_d is not None:
                if ref_d.delivery_date <= req.as_of:
                    reference_deliveries.append(ref_d)
                    if ref_d.ad_id in self.ads_by_id:
                        reference_ads[ref_d.ad_id] = self.ads_by_id[ref_d.ad_id]
                else:
                    warnings.append(
                        f"Excluded post-cutoff reference delivery {ref_did} ({ref_d.delivery_date} > {req.as_of})."
                    )

        return EvidenceBundle(
            request=req,
            brief_text=brief_text,
            scopes=scopes,
            deliveries=deliveries,
            ads=ads,
            outcome_reports=outcome_reports,
            all_outcome_reports_for_deliveries=all_outcomes,
            secondary_reports=secondary_reports,
            ad_limits=ad_limits,
            ab_tests=ab_tests,
            video_segments=video_segments,
            reference_deliveries=reference_deliveries,
            reference_ads=reference_ads,
            warnings=warnings,
        )