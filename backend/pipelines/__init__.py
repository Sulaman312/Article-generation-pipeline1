"""Article pipeline registry (standalone article service)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from backend.pipeline_steps import VALID_PIPELINE_IDS

RunnerFn = Callable[[str, str, str], str]


@dataclass(frozen=True)
class PipelineSpec:
    pipeline_id: str
    step_order: list[str]
    step_runners: dict[str, RunnerFn]


def resolve_pipeline_id(manifest: dict | None) -> str:
    if isinstance(manifest, dict):
        pid = str(manifest.get("pipeline_id") or "article").strip().lower()
        if pid in VALID_PIPELINE_IDS:
            return pid
    return "article"


def upgrade_manifest(manifest: dict) -> tuple[dict, bool]:
    if not isinstance(manifest, dict):
        return manifest, False

    out = dict(manifest)
    pipeline_id = resolve_pipeline_id(out)
    changed = out.get("pipeline_id") != pipeline_id
    out["pipeline_id"] = pipeline_id

    pipeline = get_pipeline(pipeline_id)
    statuses = dict(out.get("statuses") or {})

    if pipeline_id == "article":
        # Migrate pre-combined 14-step runs: ATP+PAA+case+audit → source_research.
        if "source_research" not in statuses or statuses.get("source_research") == "pending":
            if statuses.get("research_audit") == "done" or (
                statuses.get("atp_topic_research") == "done"
                and statuses.get("paa_faq_research") == "done"
                and statuses.get("case_study_research") == "done"
            ):
                statuses["source_research"] = "done"
                changed = True

    for name in pipeline.step_order:
        if name not in statuses:
            statuses[name] = "pending"
            changed = True

    # Drop statuses that are not part of this pipeline (keep extras only if done? drop).
    ordered = {name: statuses[name] for name in pipeline.step_order}
    if ordered != out.get("statuses"):
        out["statuses"] = ordered
        changed = True

    return out, changed


def get_pipeline(pipeline_id: str) -> PipelineSpec:
    pid = (pipeline_id or "article").strip().lower()
    if pid == "refresh":
        from backend import content_to_cms
        from backend import refresh_steps
        from backend import steps
        from backend.pipeline_steps import REFRESH_STEP_ORDER

        runners: dict[str, RunnerFn] = {
            "serp_research": steps.run_serp_research,
            "layout_research": refresh_steps.run_layout_research,
            "research_delta": refresh_steps.run_research_delta,
            "refresh_brief": refresh_steps.run_refresh_brief,
            "refresh_apply": refresh_steps.run_refresh_apply,
            "fact_check": refresh_steps.run_refresh_fact_check,
            "final_output": refresh_steps.run_refresh_final_output,
            "content_to_cms": content_to_cms.run_content_to_cms,
        }
        return PipelineSpec(
            pipeline_id="refresh",
            step_order=list(REFRESH_STEP_ORDER),
            step_runners=runners,
        )

    from backend.pipeline import STEP_ORDER, STEP_RUNNERS

    return PipelineSpec(
        pipeline_id="article",
        step_order=list(STEP_ORDER),
        step_runners=STEP_RUNNERS,
    )
