#!/usr/bin/env python3
"""Print which expected pipeline artifacts exist for a run.

Usage:
  python scripts/check_run_artifacts.py <client_id> <run_id>

Read-only. Does not modify the run folder or pipeline behaviour.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend import config  # noqa: E402
from backend.pipeline_steps import ARTICLE_STEP_ORDER, REFRESH_STEP_ORDER  # noqa: E402

# Written inside source_research / draft; not always UI matrix steps.
SUB_ARTIFACTS = (
    "atp_topic_research",
    "paa_faq_research",
    "case_study_research",
    "research_audit",
    "supporting_posts",
)


def _run_dir(client_id: str, run_id: str) -> Path:
    return config.CLIENTS_DIR / client_id / "runs" / run_id


def _status(path: Path) -> str:
    if not path.exists():
        return "MISSING"
    if path.is_file() and path.stat().st_size == 0:
        return "EMPTY"
    return "OK"


def _print_row(label: str, status: str, note: str = "") -> None:
    suffix = f"  # {note}" if note else ""
    print(f"  [{status:7}] {label}{suffix}")


def _named_checks_for(pipeline_id: str) -> tuple[tuple[str, str], ...]:
    """Expected sidecars for the active pipeline (best-effort artifacts included)."""
    layout_note = (
        "layout step artifact (article + refresh when LAYOUT_RESEARCH_ENABLED)"
        if pipeline_id in ("article", "refresh")
        else "layout step artifact"
    )
    return (
        ("layout_research.md", layout_note),
        (
            "layout_benchmark.json",
            "aggregate medians from layout_research (written best-effort)",
        ),
        (
            "lead_gen_check.json",
            "advisory findings after final_output (written when check runs)",
        ),
        (
            "lead_gen_check.quality.json",
            "UI quality sidecar (mirror of advisories when findings exist)",
        ),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="List expected vs present artifacts for one article/refresh run."
    )
    parser.add_argument("client_id", help="Workspace / client id")
    parser.add_argument("run_id", help="Run id under clients/<client_id>/runs/")
    args = parser.parse_args(argv)

    run_dir = _run_dir(args.client_id, args.run_id)
    print(f"Run dir: {run_dir}")
    if not run_dir.is_dir():
        print("MISSING: run directory does not exist")
        return 1

    manifest = run_dir / "run_manifest.json"
    _print_row("run_manifest.json", _status(manifest))

    pipeline_id = "article"
    if manifest.is_file():
        try:
            import json

            data = json.loads(manifest.read_text(encoding="utf-8"))
            pipeline_id = (data.get("pipeline_id") or "article").strip() or "article"
            print(f"pipeline_id: {pipeline_id}")
        except (OSError, ValueError, TypeError) as exc:
            print(f"  (could not parse manifest: {exc})")

    step_order = (
        list(REFRESH_STEP_ORDER)
        if pipeline_id == "refresh"
        else list(ARTICLE_STEP_ORDER)
    )
    named_checks = _named_checks_for(pipeline_id)

    print("\nExpected pipeline step artifacts (.md):")
    for step in step_order:
        path = run_dir / f"{step}.md"
        _print_row(f"{step}.md", _status(path))

    print("\nSub-artifacts (.md):")
    for step in SUB_ARTIFACTS:
        path = run_dir / f"{step}.md"
        _print_row(f"{step}.md", _status(path))

    print("\nNamed expected sidecars:")
    for name, note in named_checks:
        _print_row(name, _status(run_dir / name), note)

    print("\nQuality sidecars (*.quality.json):")
    quality = sorted(run_dir.glob("*.quality.json"))
    if not quality:
        print("  (none)")
    else:
        for path in quality:
            _print_row(path.name, _status(path))

    # Extra .md / .json present but not in the expected lists.
    expected_names = {
        "run_manifest.json",
        *(f"{s}.md" for s in step_order),
        *(f"{s}.md" for s in SUB_ARTIFACTS),
        *(name for name, _ in named_checks),
    }
    extras = sorted(
        p.name
        for p in run_dir.iterdir()
        if p.is_file()
        and p.name not in expected_names
        and not p.name.endswith(".quality.json")
        and not p.name.startswith(".")
    )
    print("\nOther files in run dir:")
    if not extras:
        print("  (none)")
    else:
        for name in extras:
            _print_row(name, _status(run_dir / name))

    print("\nSummary (layout + lead-gen):")
    for name, note in named_checks:
        print(f"  {name}: {_status(run_dir / name)} — {note}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
