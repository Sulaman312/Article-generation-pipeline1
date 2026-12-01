"""Structured refresh edits: schema validation + exact find/replace application.

The model proposes JSON edits; code applies them. Missing or ambiguous targets
are rejected — never guessed. Unlisted regions stay byte-identical.
"""

from __future__ import annotations

import difflib
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any


VALID_ACTIONS = frozenset(
    {
        "add_section",
        "replace_paragraph",
        "add_faq_question",
        "update_fact",
        "fix_cta",
    }
)

EDIT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["edits"],
    "properties": {
        "no_modification": {"type": "boolean"},
        "edits": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["section", "action", "target_text", "why"],
                "properties": {
                    "section": {"type": "string"},
                    "action": {"type": "string", "enum": sorted(VALID_ACTIONS)},
                    "target_text": {"type": "string"},
                    "replacement": {"type": "string"},
                    "insert_after_heading": {"type": "string"},
                    "why": {"type": "string"},
                },
            },
        },
    },
}


@dataclass
class EditSpec:
    section: str
    action: str
    target_text: str
    why: str
    replacement: str = ""
    insert_after_heading: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AppliedEdit:
    index: int
    section: str
    action: str
    why: str
    status: str  # applied | rejected
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ApplyResult:
    article: str
    applied: list[AppliedEdit] = field(default_factory=list)
    changed: bool = False
    no_modification: bool = False
    change_log_md: str = ""
    diff_text: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "changed": self.changed,
            "no_modification": self.no_modification,
            "applied": [a.to_dict() for a in self.applied],
            "change_log_md": self.change_log_md,
            "diff_text": self.diff_text,
        }


_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)


def extract_json_object(raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    if not text:
        raise ValueError("empty refresh edits payload")
    fence = _JSON_FENCE_RE.search(text)
    if fence:
        text = fence.group(1).strip()
    # Prefer outermost object
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object found in model output")
    payload = json.loads(text[start : end + 1])
    if not isinstance(payload, dict):
        raise ValueError("refresh edits root must be an object")
    return payload


def validate_edits_payload(payload: dict[str, Any]) -> tuple[bool, list[EditSpec], list[str]]:
    """Validate against EDIT_SCHEMA. Returns (no_modification, edits, errors)."""
    errors: list[str] = []
    if not isinstance(payload, dict):
        return False, [], ["payload must be an object"]

    no_mod = bool(payload.get("no_modification"))
    raw_edits = payload.get("edits")
    if raw_edits is None:
        raw_edits = []
    if not isinstance(raw_edits, list):
        return False, [], ["edits must be an array"]

    edits: list[EditSpec] = []
    for i, item in enumerate(raw_edits):
        if not isinstance(item, dict):
            errors.append(f"edits[{i}]: must be an object")
            continue
        section = str(item.get("section") or "").strip()
        action = str(item.get("action") or "").strip()
        target = str(item.get("target_text") or "")
        why = str(item.get("why") or "").strip()
        replacement = str(item.get("replacement") or "")
        insert_after = str(item.get("insert_after_heading") or "").strip()
        if not section:
            errors.append(f"edits[{i}]: section required")
            continue
        if action not in VALID_ACTIONS:
            errors.append(f"edits[{i}]: invalid action {action!r}")
            continue
        if not why:
            errors.append(f"edits[{i}]: why required")
            continue
        if action in {"replace_paragraph", "update_fact", "fix_cta"} and not target:
            errors.append(f"edits[{i}]: target_text required for {action}")
            continue
        if action in {"replace_paragraph", "update_fact", "fix_cta"} and not replacement:
            errors.append(f"edits[{i}]: replacement required for {action}")
            continue
        if action in {"add_section", "add_faq_question"} and not replacement:
            errors.append(f"edits[{i}]: replacement (new content) required for {action}")
            continue
        edits.append(
            EditSpec(
                section=section,
                action=action,
                target_text=target,
                why=why,
                replacement=replacement,
                insert_after_heading=insert_after,
            )
        )

    if no_mod and edits:
        # Prefer explicit no_modification: drop edits with a warning.
        errors.append("no_modification=true with non-empty edits — treating as no modification")
        return True, [], errors
    if no_mod:
        return True, [], errors
    return False, edits, errors


def _count_occurrences(haystack: str, needle: str) -> int:
    if not needle:
        return 0
    count = 0
    start = 0
    while True:
        idx = haystack.find(needle, start)
        if idx < 0:
            return count
        count += 1
        start = idx + max(len(needle), 1)


def _insert_after_heading(article: str, heading: str, block: str) -> tuple[str, str]:
    """Insert block after the first markdown heading that contains ``heading`` text."""
    if not heading.strip():
        return article, "insert_after_heading missing"
    lines = article.splitlines(keepends=True)
    needle = heading.strip().lstrip("#").strip().casefold()
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped.startswith("#"):
            continue
        title = stripped.lstrip("#").strip().casefold()
        if needle in title or title == needle:
            insert = block if block.endswith("\n") else block + "\n"
            if not insert.startswith("\n"):
                insert = "\n" + insert
            new_lines = lines[: i + 1] + [insert] + lines[i + 1 :]
            return "".join(new_lines), "applied"
    return article, "heading not found for insert_after_heading"


def apply_edits(article: str, edits: list[EditSpec], *, no_modification: bool = False) -> ApplyResult:
    original = article if article is not None else ""
    if no_modification or not edits:
        result = ApplyResult(
            article=original,
            changed=False,
            no_modification=True,
            applied=[],
        )
        result.change_log_md = build_change_log(result, original_hash_changed=False)
        result.diff_text = unified_diff(original, original)
        return result

    current = original
    applied: list[AppliedEdit] = []
    for idx, edit in enumerate(edits, start=1):
        if edit.action in {"add_section", "add_faq_question"}:
            if edit.target_text.strip():
                # Prefer replace-style insert: find target (e.g. FAQ heading / last FAQ item)
                count = _count_occurrences(current, edit.target_text)
                if count == 0:
                    # Fall back to heading insert
                    current2, detail = _insert_after_heading(
                        current, edit.insert_after_heading or edit.section, edit.replacement
                    )
                    status = "applied" if detail == "applied" else "rejected"
                    if status == "applied":
                        current = current2
                    applied.append(
                        AppliedEdit(
                            index=idx,
                            section=edit.section,
                            action=edit.action,
                            why=edit.why,
                            status=status,
                            detail=detail if status == "rejected" else "inserted after heading",
                        )
                    )
                    continue
                if count > 1:
                    applied.append(
                        AppliedEdit(
                            index=idx,
                            section=edit.section,
                            action=edit.action,
                            why=edit.why,
                            status="rejected",
                            detail=f"ambiguous target_text ({count} matches)",
                        )
                    )
                    continue
                # Insert replacement after the matched target occurrence
                pos = current.find(edit.target_text)
                end = pos + len(edit.target_text)
                insert = edit.replacement
                if not insert.startswith("\n"):
                    insert = "\n" + insert
                current = current[:end] + insert + current[end:]
                applied.append(
                    AppliedEdit(
                        index=idx,
                        section=edit.section,
                        action=edit.action,
                        why=edit.why,
                        status="applied",
                        detail="inserted after target_text",
                    )
                )
                continue

            current2, detail = _insert_after_heading(
                current, edit.insert_after_heading or edit.section, edit.replacement
            )
            status = "applied" if detail == "applied" else "rejected"
            if status == "applied":
                current = current2
            applied.append(
                AppliedEdit(
                    index=idx,
                    section=edit.section,
                    action=edit.action,
                    why=edit.why,
                    status=status,
                    detail=detail if status == "rejected" else "inserted after heading",
                )
            )
            continue

        # replace_paragraph / update_fact / fix_cta
        count = _count_occurrences(current, edit.target_text)
        if count == 0:
            applied.append(
                AppliedEdit(
                    index=idx,
                    section=edit.section,
                    action=edit.action,
                    why=edit.why,
                    status="rejected",
                    detail="target_text not found",
                )
            )
            continue
        if count > 1:
            applied.append(
                AppliedEdit(
                    index=idx,
                    section=edit.section,
                    action=edit.action,
                    why=edit.why,
                    status="rejected",
                    detail=f"ambiguous target_text ({count} matches)",
                )
            )
            continue
        current = current.replace(edit.target_text, edit.replacement, 1)
        applied.append(
            AppliedEdit(
                index=idx,
                section=edit.section,
                action=edit.action,
                why=edit.why,
                status="applied",
                detail="replaced target_text",
            )
        )

    changed = current != original
    any_applied = any(a.status == "applied" for a in applied)
    result = ApplyResult(
        article=current,
        applied=applied,
        changed=changed and any_applied,
        no_modification=not (changed and any_applied),
    )
    result.change_log_md = build_change_log(result, original_hash_changed=result.changed)
    result.diff_text = unified_diff(original, current)
    return result


def unified_diff(before: str, after: str, *, fromfile: str = "existing", tofile: str = "refreshed") -> str:
    return "".join(
        difflib.unified_diff(
            before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            fromfile=fromfile,
            tofile=tofile,
        )
    )


def build_change_log(result: ApplyResult, *, original_hash_changed: bool, when: str | None = None) -> str:
    stamp = when or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    lines = [
        "# Refresh change log",
        f"- Date: {stamp}",
        f"- Content changed: {'yes' if original_hash_changed else 'no'}",
        "",
    ]
    if result.no_modification or not result.applied:
        lines.append("No modification — refresh brief found nothing worth changing, or all edits were rejected.")
        lines.append("")
        return "\n".join(lines)

    lines.append("| # | Section | Action | Status | Why |")
    lines.append("| --- | --- | --- | --- | --- |")
    for item in result.applied:
        why = item.why.replace("|", "/")
        detail = f" ({item.detail})" if item.detail else ""
        lines.append(
            f"| {item.index} | {item.section.replace('|', '/')} | {item.action} | "
            f"{item.status}{detail} | {why} |"
        )
    lines.append("")
    return "\n".join(lines)


def changed_passages(before: str, after: str, *, context_chars: int = 200) -> str:
    """Extract a compact text of regions that differ for fact-check scoping."""
    if before == after:
        return ""
    matcher = difflib.SequenceMatcher(a=before, b=after)
    chunks: list[str] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        new = after[j1:j2]
        if not new.strip():
            continue
        # Pad with a little surrounding context from the new article
        start = max(0, j1 - context_chars)
        end = min(len(after), j2 + context_chars)
        snippet = after[start:end].strip()
        chunks.append(f"### Changed passage\n{snippet}\n")
    return "\n".join(chunks).strip()
