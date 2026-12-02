"""Step runners for the article-refresh pipeline (reduced chain)."""

from __future__ import annotations

import json
import logging

from . import artifacts
from . import config
from . import lead_gen_check
from . import layout_research
from . import original_assets
from . import playbooks
from . import prompt_cache
from . import prompts
from . import refresh_edits
from . import refresh_input
from . import structured_data
from .step_markers import extract_step_body, wrap_step_artifact

logger = logging.getLogger(__name__)


def _load(client_id: str, run_id: str, step_name: str) -> str:
    try:
        return artifacts.load_artifact(client_id, run_id, step_name)
    except FileNotFoundError:
        return ""


def _manual(client_id: str, run_id: str) -> dict | None:
    manifest = artifacts.read_run_manifest(client_id, run_id) or {}
    manual = manifest.get("manual_inputs")
    return manual if isinstance(manual, dict) else None


def _lang(client_id: str, run_id: str) -> str:
    from . import editorial_input

    return editorial_input.article_language_from_manual(_manual(client_id, run_id))


def _chat(cached, *, step_label: str, max_tokens: int = 2800) -> str:
    from . import steps as article_steps

    return article_steps._chat_complete(
        cached,
        step_label=step_label,
        check_french=False,
        max_tokens=max_tokens,
    )


def _seed_trust_meta_from_existing(client_id: str, run_id: str, article: str) -> None:
    """Pin content hash so dateModified only moves when refresh actually changes text."""
    if not article.strip():
        return
    structured_data.seed_refresh_trust_meta(client_id, run_id, article)


def run_layout_research(client_id: str, run_id: str, previous_artifact: str = "") -> str:
    step_name = "layout_research"
    run_dir = artifacts.get_run_dir(client_id, run_id)
    try:
        if not bool(getattr(config, "LAYOUT_RESEARCH_ENABLED", True)):
            bench = layout_research.empty_benchmark(note="LAYOUT_RESEARCH_ENABLED=0")
            body = layout_research.format_layout_report(
                note="Layout research disabled (LAYOUT_RESEARCH_ENABLED=0).",
                benchmark=bench,
            )
            layout_research.write_layout_benchmark(run_dir, bench)
            output = wrap_step_artifact(step_name, body)
            artifacts.save_artifact(client_id, run_id, step_name, output)
            logger.info("step complete %s (disabled)", step_name)
            return output

        manual = _manual(client_id, run_id)
        url = refresh_input.existing_url_from_manual(manual)
        body, bench = layout_research.run_layout_research_for_url_with_benchmark(url)
        # Attach SERP excerpt for human context (non-fetched).
        serp = extract_step_body("serp_research", previous_artifact) or extract_step_body(
            "serp_research", _load(client_id, run_id, "serp_research")
        )
        if serp.strip():
            clip = serp.strip()
            if len(clip) > 4000:
                clip = clip[:4000].rsplit("\n", 1)[0] + "\n[… truncated …]"
            body = body.rstrip() + "\n\n## SERP digest (context)\n" + clip + "\n"
        layout_research.write_layout_benchmark(run_dir, bench)
        output = wrap_step_artifact(step_name, body)
        artifacts.save_artifact(client_id, run_id, step_name, output)
        logger.info("step complete %s", step_name)
        return output
    except Exception:
        logger.exception("refresh layout_research failed (non-fatal)")
        bench = layout_research.empty_benchmark(note="layout_research crashed (ignored)")
        body = layout_research.format_layout_report(
            note="Layout research crashed — treated as non-fatal.",
            benchmark=bench,
        )
        try:
            layout_research.write_layout_benchmark(run_dir, bench)
        except Exception:
            logger.exception("layout_benchmark.json write failed")
        output = wrap_step_artifact(step_name, body)
        artifacts.save_artifact(client_id, run_id, step_name, output)
        return output


def run_research_delta(client_id: str, run_id: str, previous_artifact: str = "") -> str:
    step_name = "research_delta"
    step_label = "Step research_delta"
    manual = _manual(client_id, run_id)
    article = refresh_input.existing_article_from_manual(manual)
    _seed_trust_meta_from_existing(client_id, run_id, article)

    serp = _load(client_id, run_id, "serp_research")
    layout = (previous_artifact or "").strip() or _load(client_id, run_id, "layout_research")
    queries_block = refresh_input.top_queries_block_for_run(manual)
    reason = refresh_input.refresh_reason_from_manual(manual)
    intent = playbooks.intent_from_manual(manual)
    assets = original_assets.combined_assets_text(manual=manual, client_id=client_id)
    lead_findings = lead_gen_check.check_article_safe(
        article,
        intent=intent,
        manual=manual,
        original_assets_text=assets,
        client_id=client_id,
        run_id=run_id,
    )
    lead_json = json.dumps(
        [f.to_dict() for f in lead_findings],
        ensure_ascii=False,
        indent=2,
    )

    unique = (
        f"---EXISTING ARTICLE---\n{article}\n\n"
        f"---SERP RESEARCH---\n{extract_step_body('serp_research', serp) or serp}\n\n"
        f"---LAYOUT RESEARCH---\n{extract_step_body('layout_research', layout) or layout}\n\n"
        f"---TOP QUERIES---\n{queries_block or '(no top queries provided)'}\n\n"
        f"---REFRESH REASON---\n{reason or '(none)'}\n\n"
        f"---LEAD-GEN ADVISORY (existing article)---\n{lead_json}\n"
    )
    cached = prompt_cache.build_cached_prompt(
        client_id=client_id,
        run_id=run_id,
        step_prompt=prompts.RESEARCH_DELTA_PROMPT,
        unique_suffix=unique,
        step_label=step_label,
        lang=_lang(client_id, run_id),
        step_name=step_name,
    )
    raw = _chat(cached, step_label=step_label, max_tokens=config.STEP_MAX_TOKENS.get(step_name, 2800))
    output = wrap_step_artifact(step_name, raw)
    artifacts.save_artifact(client_id, run_id, step_name, output)
    logger.info("step complete %s", step_name)
    return output


def _render_brief_markdown(no_mod: bool, edits: list[refresh_edits.EditSpec], errors: list[str]) -> str:
    lines = ["---REFRESH BRIEF START---"]
    if no_mod or not edits:
        lines.append("## Decision")
        lines.append("No modification — nothing worth changing right now.")
        if errors:
            lines.append("")
            lines.append("## Validation notes")
            for err in errors:
                lines.append(f"- {err}")
        lines.append("---REFRESH BRIEF END---")
        return "\n".join(lines) + "\n"

    lines.append("## Targeted edits (minimal)")
    for i, edit in enumerate(edits, start=1):
        lines.append(f"{i}. **{edit.section}** — `{edit.action}`")
        lines.append(f"   - Target: {edit.target_text!r}" if edit.target_text else "   - Target: (insert)")
        lines.append(f"   - Why: {edit.why}")
    if errors:
        lines.append("")
        lines.append("## Validation notes")
        for err in errors:
            lines.append(f"- {err}")
    lines.append("---REFRESH BRIEF END---")
    return "\n".join(lines) + "\n"


def run_refresh_brief(client_id: str, run_id: str, previous_artifact: str = "") -> str:
    step_name = "refresh_brief"
    step_label = "Step refresh_brief"
    manual = _manual(client_id, run_id)
    article = refresh_input.existing_article_from_manual(manual)
    delta = (previous_artifact or "").strip() or _load(client_id, run_id, "research_delta")
    queries_block = refresh_input.top_queries_block_for_run(manual)

    unique = (
        "Return JSON only as specified in the system instructions.\n\n"
        f"---EXISTING ARTICLE---\n{article}\n\n"
        f"---RESEARCH DELTA---\n{extract_step_body('research_delta', delta) or delta}\n\n"
        f"---TOP QUERIES---\n{queries_block or '(no top queries provided)'}\n"
    )
    cached = prompt_cache.build_cached_prompt(
        client_id=client_id,
        run_id=run_id,
        step_prompt=prompts.REFRESH_BRIEF_PROMPT,
        unique_suffix=unique,
        step_label=step_label,
        lang=_lang(client_id, run_id),
        step_name=step_name,
    )
    raw = _chat(cached, step_label=step_label, max_tokens=config.STEP_MAX_TOKENS.get(step_name, 2500))

    # Reject obvious full-article rewrites in the prose sense: if model ignored JSON
    # and dumped a huge article, fail validation and force no_modification path.
    no_mod = False
    edits: list[refresh_edits.EditSpec] = []
    errors: list[str] = []
    payload: dict = {"no_modification": True, "edits": []}
    try:
        payload = refresh_edits.extract_json_object(raw)
        no_mod, edits, errors = refresh_edits.validate_edits_payload(payload)
    except (ValueError, json.JSONDecodeError) as e:
        errors.append(f"JSON parse/validation failed: {e}")
        # Heuristic: very long non-JSON output looks like a rewrite attempt.
        if len(raw) > max(4000, int(len(article) * 0.6)):
            errors.append("response looks like a full-article rewrite — ignored")
        no_mod = True
        edits = []
        payload = {"no_modification": True, "edits": []}

    # Persist machine-readable edits for refresh_apply
    artifacts._write_json_atomic(
        artifacts.get_run_dir(client_id, run_id) / "refresh_edits.json",
        {
            "no_modification": no_mod,
            "edits": [e.to_dict() for e in edits],
            "errors": errors,
            "raw_payload": payload,
        },
    )

    human = _render_brief_markdown(no_mod, edits, errors)
    body = human + "\n## Machine payload\n```json\n" + json.dumps(
        {"no_modification": no_mod, "edits": [e.to_dict() for e in edits]},
        ensure_ascii=False,
        indent=2,
    ) + "\n```\n"
    output = wrap_step_artifact(step_name, body)
    artifacts.save_artifact(client_id, run_id, step_name, output)
    logger.info("step complete %s (edits=%s no_mod=%s)", step_name, len(edits), no_mod)
    return output


def run_refresh_apply(client_id: str, run_id: str, previous_artifact: str = "") -> str:
    """Pure code step: apply schema-validated edits; never guess missing targets."""
    step_name = "refresh_apply"
    manual = _manual(client_id, run_id)
    article = refresh_input.existing_article_from_manual(manual)
    _seed_trust_meta_from_existing(client_id, run_id, article)

    edits_path = artifacts.get_run_dir(client_id, run_id) / "refresh_edits.json"
    no_mod = True
    edits: list[refresh_edits.EditSpec] = []
    if edits_path.is_file():
        try:
            data = json.loads(edits_path.read_text(encoding="utf-8"))
            no_mod, edits, _errs = refresh_edits.validate_edits_payload(data)
        except (OSError, ValueError):
            logger.exception("refresh_edits.json unreadable — treating as no modification")
            no_mod, edits = True, []
    else:
        # Fallback: parse JSON from brief artifact
        brief = (previous_artifact or "").strip() or _load(client_id, run_id, "refresh_brief")
        try:
            payload = refresh_edits.extract_json_object(brief)
            no_mod, edits, _errs = refresh_edits.validate_edits_payload(payload)
        except (ValueError, json.JSONDecodeError):
            no_mod, edits = True, []

    result = refresh_edits.apply_edits(article, edits, no_modification=no_mod)

    run_dir = artifacts.get_run_dir(client_id, run_id)
    artifacts._write_json_atomic(run_dir / "refresh_apply_result.json", result.to_dict())
    (run_dir / "refresh_change_log.md").write_text(result.change_log_md, encoding="utf-8")
    (run_dir / "refresh_diff.patch").write_text(result.diff_text or "(no diff)\n", encoding="utf-8")

    if result.no_modification:
        body = (
            "No modification — existing article left unchanged.\n\n"
            f"{result.change_log_md}\n\n"
            "## Refreshed article\n\n"
            f"{result.article}"
        )
    else:
        body = (
            f"{result.change_log_md}\n"
            "## Diff\n```diff\n"
            f"{result.diff_text or '(no diff)'}"
            "\n```\n\n"
            "## Refreshed article\n\n"
            f"{result.article}"
        )

    output = wrap_step_artifact(step_name, body)
    artifacts.save_artifact(client_id, run_id, step_name, output)
    # Also store a clean article body for fact_check / final_output.
    artifacts.save_artifact(
        client_id,
        run_id,
        "refresh_article",
        wrap_step_artifact("refresh_article", result.article),
    )
    logger.info(
        "step complete %s changed=%s applied=%s",
        step_name,
        result.changed,
        sum(1 for a in result.applied if a.status == "applied"),
    )
    return output


def _extract_applied_article(client_id: str, run_id: str) -> str:
    clean = _load(client_id, run_id, "refresh_article")
    if clean.strip():
        return extract_step_body("refresh_article", clean) or clean.strip()
    applied = _load(client_id, run_id, "refresh_apply")
    body = extract_step_body("refresh_apply", applied) or applied
    marker = "## Refreshed article"
    if marker in body:
        body = body.split(marker, 1)[-1].strip()
    return body


def run_refresh_fact_check(client_id: str, run_id: str, previous_artifact: str = "") -> str:
    """Fact-check only changed passages; unchanged refresh short-circuits."""
    from . import steps as article_steps

    step_name = "fact_check"
    article = _extract_applied_article(client_id, run_id)
    original = refresh_input.existing_article_from_manual(_manual(client_id, run_id))

    apply_meta_path = artifacts.get_run_dir(client_id, run_id) / "refresh_apply_result.json"
    unchanged = False
    if apply_meta_path.is_file():
        try:
            meta = json.loads(apply_meta_path.read_text(encoding="utf-8"))
            unchanged = bool(meta.get("no_modification")) or not bool(meta.get("changed"))
        except (OSError, ValueError):
            unchanged = article == original

    if unchanged or article == original:
        note = (
            "---REFRESH FACT CHECK---\n"
            "Skipped deep fact-check: article unmodified by refresh_apply.\n"
            "---END REFRESH FACT CHECK---\n\n"
        )
        from . import faq_schema

        wrapped = faq_schema.embed_corrected_article(
            note + "No factual corrections required (unchanged refresh).",
            article,
            [],
        )
        output = wrap_step_artifact(step_name, wrapped)
        # Keep combined shape similar to normal fact_check for final_output extractors.
        combined = (
            "---PERPLEXITY WEB FACT-CHECK (raw audit trail)---\n"
            "[skipped — refresh produced no content changes]\n\n"
            "---EDITOR FACT-CHECK (Claude — publishable block follows)---\n"
            + output.strip()
            + "\n"
        )
        artifacts.save_artifact(client_id, run_id, step_name, combined)
        logger.info("step complete %s (refresh short-circuit)", step_name)
        return combined

    passages = refresh_edits.changed_passages(original, article)
    # Store a temporary draft artifact so the shared fact_check runner can load it.
    artifacts.save_artifact(
        client_id,
        run_id,
        "draft",
        wrap_step_artifact(
            "draft",
            article
            + "\n\n---REFRESH CHANGED PASSAGES ONLY (priority)---\n"
            + (passages or "(diff unavailable — check full article)")
            + "\n",
        ),
    )
    return article_steps.run_step_6(client_id, run_id, previous_artifact)


def run_refresh_final_output(client_id: str, run_id: str, previous_artifact: str = "") -> str:
    """Final gates on the refreshed article (reuse enforce + lead_gen)."""
    from . import faq_schema
    from . import final_output_enforce
    from . import keyword_registry
    from . import quality_execution

    step_name = "final_output"
    fact_check = (previous_artifact or "").strip() or _load(client_id, run_id, "fact_check")
    article = (
        faq_schema.extract_corrected_article_body(fact_check)
        or _extract_applied_article(client_id, run_id)
    )
    if not article.strip():
        raise RuntimeError("No refreshed article body for final_output.")

    # If unmodified, ensure date meta stays pinned to the pre-seeded hash.
    apply_meta_path = artifacts.get_run_dir(client_id, run_id) / "refresh_apply_result.json"
    if apply_meta_path.is_file():
        try:
            meta = json.loads(apply_meta_path.read_text(encoding="utf-8"))
            if meta.get("no_modification") or not meta.get("changed"):
                _seed_trust_meta_from_existing(client_id, run_id, article)
        except (OSError, ValueError):
            pass

    output = faq_schema.wrap_final_article(article)
    quality_execution.candidate_output.set(output)
    output = final_output_enforce.enforce_final_output(
        output, client_id, run_id, allow_llm_repair=True
    )

    if getattr(config, "LEAD_GEN_CHECK_ENABLED", True):
        try:
            manifest = artifacts.read_run_manifest(client_id, run_id) or {}
            intent = playbooks.intent_from_manifest(manifest)
            manual = _manual(client_id, run_id)
            assets_text = original_assets.combined_assets_text(manual=manual, client_id=client_id)
            findings = lead_gen_check.check_article_safe(
                output,
                intent=intent,
                manual=manual,
                original_assets_text=assets_text,
                client_id=client_id,
                run_id=run_id,
            )
            from . import editorial_input

            report = {
                "kind": "advisory",
                "intent": intent,
                "language": editorial_input.article_language_from_manual(manual),
                "body_words": editorial_input.count_article_words(output),
                "issues": [f.to_dict() for f in findings],
            }
            try:
                artifacts._write_json_atomic(
                    artifacts.get_run_dir(client_id, run_id) / "lead_gen_check.json",
                    report,
                )
            except Exception:
                logger.exception("lead_gen_check.json write failed (ignored)")
            if findings:
                quality_execution.save_diagnostic(
                    client_id,
                    run_id,
                    "lead_gen_check",
                    report,
                )
        except Exception:
            logger.exception("lead_gen_check advisory hook failed (ignored)")

    # Attach change log / diff as trailing notes outside the article body when present.
    run_dir = artifacts.get_run_dir(client_id, run_id)
    log_path = run_dir / "refresh_change_log.md"
    if log_path.is_file():
        # Keep change log as a sibling artifact only — do not mutate article bytes.
        pass

    output = wrap_step_artifact(step_name, output)
    artifacts.save_artifact(client_id, run_id, step_name, output)
    try:
        keyword_registry.register_from_final_output(client_id, run_id, output)
    except Exception:
        logger.exception("keyword_registry register after refresh final_output failed")
    logger.info("step complete %s (refresh)", step_name)
    return output
