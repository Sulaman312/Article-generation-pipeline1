/** Helpers for the compact preflight / lead-gen findings bar (presentation only). */

const SEVERITY_RANK = {
  error: 0,
  blocking: 0,
  warning: 1,
  warn: 1,
  advisory: 2,
  info: 3,
};

export function normalizeSeverity(raw) {
  const s = String(raw || "advisory").toLowerCase();
  if (s === "error" || s === "blocking") return "error";
  if (s === "warning" || s === "warn") return "warning";
  if (s === "info") return "info";
  return "advisory";
}

export function severityRank(raw) {
  return SEVERITY_RANK[normalizeSeverity(raw)] ?? 2;
}

export function findingTitle(issue) {
  if (!issue) return "Finding";
  if (issue.rule) {
    return String(issue.rule)
      .replace(/_/g, " ")
      .replace(/\b\w/g, (c) => c.toUpperCase());
  }
  if (issue.term) {
    const src = issue.source ? `${issue.source}: ` : "";
    return `${src}${issue.term}`.trim();
  }
  const msg = String(issue.message || "").trim();
  if (!msg) return "Finding";
  const cut = msg.split(/[.!?]/)[0] || msg;
  return cut.length > 72 ? `${cut.slice(0, 69).trim()}…` : cut;
}

export function findingDetail(issue) {
  if (!issue) return "";
  if (issue.message) return String(issue.message);
  const bits = [];
  if (issue.source) bits.push(issue.source);
  if (issue.term) bits.push(issue.term);
  if (issue.suggestion) bits.push(`→ ${issue.suggestion}`);
  return bits.join(": ");
}

export function sortFindings(issues) {
  return [...(issues || [])].sort((a, b) => {
    const d = severityRank(a.severity) - severityRank(b.severity);
    if (d !== 0) return d;
    return findingTitle(a).localeCompare(findingTitle(b));
  });
}

export function countBySeverity(issues) {
  const counts = { error: 0, warning: 0, advisory: 0, info: 0 };
  for (const issue of issues || []) {
    const key = normalizeSeverity(issue.severity);
    if (key in counts) counts[key] += 1;
    else counts.advisory += 1;
  }
  return counts;
}

export function summarizeCounts(counts) {
  const parts = [];
  if (counts.error) parts.push(`${counts.error} error${counts.error === 1 ? "" : "s"}`);
  if (counts.warning) {
    parts.push(`${counts.warning} warning${counts.warning === 1 ? "" : "s"}`);
  }
  if (counts.advisory) {
    parts.push(`${counts.advisory} advisor${counts.advisory === 1 ? "y" : "ies"}`);
  }
  return parts.join(", ");
}

/**
 * Panel heading. "French" only when the article language is French.
 * Rejected / draft kinds keep their specific copy.
 */
export function preflightPanelLabel({ kind, language } = {}) {
  if (kind === "rejected") return null; // caller uses dedicated rejected copy
  if (kind === "draft_preflight") return "Draft findings";
  const lang = String(language || "").toLowerCase();
  if (lang === "fr" || lang.startsWith("fr-") || lang === "french") {
    return "French preflight findings";
  }
  return "Preflight findings";
}

export function articleLanguageFromManual(manual) {
  if (!manual || typeof manual !== "object") return "en";
  const raw = String(
    manual.Language || manual.language || manual.Langue || ""
  )
    .trim()
    .toLowerCase();
  if (["fr", "french", "français", "francais"].includes(raw)) return "fr";
  if (["de", "german", "deutsch"].includes(raw)) return "de";
  if (["es", "spanish", "español", "espanol"].includes(raw)) return "es";
  if (["it", "italian", "italiano"].includes(raw)) return "it";
  const notes = String(manual.Notes || manual.notes || "").toLowerCase();
  if (/\b(french|français|en français|in french)\b/.test(notes)) return "fr";
  return "en";
}

/** Default expanded when any blocking/error finding exists; else collapsed. */
export function defaultExpandedForFindings(issues) {
  return (issues || []).some((i) => {
    const s = normalizeSeverity(i.severity);
    return s === "error";
  });
}

export function sessionExpandKey(client, runId, stepName) {
  return `preflight-expanded:${client || ""}:${runId || ""}:${stepName || ""}`;
}

export function readSessionExpanded(key, fallback) {
  try {
    const raw = sessionStorage.getItem(key);
    if (raw === "1") return true;
    if (raw === "0") return false;
  } catch {
    /* private mode */
  }
  return fallback;
}

export function writeSessionExpanded(key, value) {
  try {
    sessionStorage.setItem(key, value ? "1" : "0");
  } catch {
    /* ignore */
  }
}
