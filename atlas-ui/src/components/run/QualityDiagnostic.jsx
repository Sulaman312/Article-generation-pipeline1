import { useEffect, useMemo, useState } from "react";
import { getQualityDiagnostic } from "../../services/api";
import { WORD_COUNT_SCOPE } from "../../utils/textStats";
import {
  articleLanguageFromManual,
  countBySeverity,
  defaultExpandedForFindings,
  findingDetail,
  findingTitle,
  normalizeSeverity,
  preflightPanelLabel,
  readSessionExpanded,
  sessionExpandKey,
  sortFindings,
  summarizeCounts,
  writeSessionExpanded,
} from "../../utils/preflightFindings";
import "./QualityDiagnostic.css";

function SeverityIcon({ severity }) {
  const s = normalizeSeverity(severity);
  const label = s === "error" ? "!" : s === "warning" ? "▲" : "i";
  return (
    <span className={`qd-sev-icon qd-sev-icon--${s}`} aria-hidden>
      {label}
    </span>
  );
}

function FindingRow({ issue }) {
  const [open, setOpen] = useState(false);
  const title = findingTitle(issue);
  const detail = findingDetail(issue);
  const showToggle = Boolean(detail) && detail !== title;
  return (
    <li className={`qd-finding qd-finding--${normalizeSeverity(issue.severity)}`}>
      <div className="qd-finding-main">
        <SeverityIcon severity={issue.severity} />
        <span className="qd-finding-title">{title}</span>
        {showToggle ? (
          <button
            type="button"
            className="qd-finding-details-btn"
            aria-expanded={open}
            onClick={() => setOpen((v) => !v)}
          >
            {open ? "Hide details" : "Details"}
          </button>
        ) : null}
      </div>
      {open && detail ? <p className="qd-finding-detail">{detail}</p> : null}
    </li>
  );
}

export default function QualityDiagnostic({
  client,
  runId,
  stepName,
  showEmpty = false,
  language: languageProp,
  manualInputs = null,
  targetWordCount = null,
}) {
  const [report, setReport] = useState(null);
  const [error, setError] = useState("");
  const [expanded, setExpanded] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setReport(null);
    setError("");
    getQualityDiagnostic(client, runId, stepName)
      .then((value) => {
        if (cancelled) return;
        setReport(value);
        const issues = value?.issues || [];
        const key = sessionExpandKey(client, runId, stepName);
        const fallback = defaultExpandedForFindings(issues);
        setExpanded(readSessionExpanded(key, fallback));
      })
      .catch((e) => {
        if (!cancelled) setError(e.message);
      });
    return () => {
      cancelled = true;
    };
  }, [client, runId, stepName]);

  const language = useMemo(() => {
    if (languageProp) return languageProp;
    if (report?.language) return report.language;
    return articleLanguageFromManual(manualInputs);
  }, [languageProp, report, manualInputs]);

  const sorted = useMemo(
    () => sortFindings(report?.issues || []),
    [report]
  );
  const counts = useMemo(() => countBySeverity(sorted), [sorted]);
  const total = sorted.length;
  const topTitle = sorted.length ? findingTitle(sorted[0]) : "";

  function toggleExpanded() {
    setExpanded((prev) => {
      const next = !prev;
      writeSessionExpanded(sessionExpandKey(client, runId, stepName), next);
      return next;
    });
  }

  if (error) return <p role="alert">Could not load quality diagnostics: {error}</p>;
  if (!report) return <p className="qd-loading">Loading quality diagnostics…</p>;
  if (!showEmpty && !report.content && !total) return null;

  // Rejected model output: keep the safer full review layout (not the compact bar).
  if (report.kind === "rejected") {
    const terms = [...new Set((report.issues || []).map((i) => i.term).filter(Boolean))];
    const escaped = terms
      .sort((a, b) => b.length - a.length)
      .map((term) => term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
    const pattern = escaped.length ? new RegExp(`(${escaped.join("|")})`, "gi") : null;
    const text = report.content || "";
    const pieces = pattern ? text.split(pattern) : [text];
    return (
      <section className="run-artifact-card qd-rejected" aria-label="Quality diagnostics">
        <div className="run-artifact-body">
          <p>
            {report.check === "fact_check"
              ? "Fact-check output could not be validated and was saved for review. See the details below before re-running this step."
              : "This output failed the French check and is saved for review. Re-run this step after correcting the reported terms."}
          </p>
          {report.message && (
            <p role="alert" style={{ whiteSpace: "pre-wrap" }}>
              {report.message}
            </p>
          )}
          {text ? (
            <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
              {pieces.map((piece, i) =>
                i % 2 ? <mark key={i}>{piece}</mark> : piece
              )}
            </pre>
          ) : null}
        </div>
      </section>
    );
  }

  const heading =
    preflightPanelLabel({ kind: report.kind, language }) || "Preflight findings";
  const bodyWords =
    typeof report.body_words === "number" && report.body_words >= 0
      ? report.body_words
      : null;
  const countSummary = total
    ? `${total} finding${total === 1 ? "" : "s"}: ${summarizeCounts(counts)}`
    : "No findings";

  return (
    <section className="qd-bar" aria-label={heading}>
      <button
        type="button"
        className="qd-bar-toggle"
        aria-expanded={expanded}
        aria-label={heading}
        onClick={toggleExpanded}
      >
        <span className="qd-bar-label">{heading}</span>
        <span className="qd-bar-badges" aria-hidden={total === 0}>
          {counts.error > 0 ? (
            <span className="qd-badge qd-badge--error">{counts.error} error</span>
          ) : null}
          {counts.warning > 0 ? (
            <span className="qd-badge qd-badge--warning">
              {counts.warning} warning
            </span>
          ) : null}
          {counts.advisory > 0 ? (
            <span className="qd-badge qd-badge--advisory">
              {counts.advisory} advisory
            </span>
          ) : null}
        </span>
        <span className="qd-bar-summary">
          {countSummary}
          {topTitle ? (
            <>
              <span className="qd-bar-sep" aria-hidden>
                ·
              </span>
              <span className="qd-bar-top">{topTitle}</span>
            </>
          ) : null}
        </span>
        {bodyWords != null ? (
          <span
            className="qd-bar-words"
            title={WORD_COUNT_SCOPE}
          >
            {bodyWords.toLocaleString()}w
            {Number(targetWordCount) > 0
              ? ` / target ${Number(targetWordCount).toLocaleString()}`
              : ""}
          </span>
        ) : null}
        <span className="qd-bar-chevron" aria-hidden>
          {expanded ? "▾" : "▸"}
        </span>
      </button>
      {expanded ? (
        <div className="qd-bar-panel">
          {total > 0 ? (
            <ul className="qd-finding-list">
              {sorted.map((issue, index) => (
                <FindingRow
                  key={`${issue.rule || issue.term || "f"}-${index}`}
                  issue={issue}
                />
              ))}
            </ul>
          ) : (
            <p className="qd-empty">No saved quality findings for this step.</p>
          )}
        </div>
      ) : null}
    </section>
  );
}
