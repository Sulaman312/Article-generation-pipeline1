import { useState } from "react";
import * as api from "../../services/api";
import {
  EMPTY_EDITORIAL_FIELDS,
  EMPTY_REFRESH_FIELDS,
  EDITORIAL_FIELD_SPECS,
  REFRESH_FIELD_SPECS,
  buildManualInputsPayload,
  buildRefreshManualInputsPayload,
  hasRequiredTopic,
  hasRequiredRefreshFields,
} from "../../utils/editorialFields";
import "./ManualArticleForm.css";

function FieldGrid({ specs, fields, setField, creating, idPrefix }) {
  return (
    <div className="manual-article-grid">
      {specs.map((spec) => (
        <div
          key={spec.key}
          className={`manual-article-field${spec.wide ? " manual-article-field--wide" : ""}`}
        >
          <label className="label" htmlFor={`${idPrefix}-${spec.key}`}>
            {spec.label}
            {spec.required ? (
              <span className="manual-article-req"> *</span>
            ) : null}
          </label>
          {spec.hint ? (
            <p className="manual-article-field-hint">{spec.hint}</p>
          ) : null}
          {spec.type === "select" ? (
            <select
              id={`${idPrefix}-${spec.key}`}
              className="input"
              value={fields[spec.key]}
              onChange={(ev) => setField(spec.key, ev.target.value)}
              disabled={creating}
              required={Boolean(spec.required)}
            >
              {(spec.options || []).map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          ) : spec.wide ? (
            <textarea
              id={`${idPrefix}-${spec.key}`}
              className="textarea"
              rows={
                spec.key === "existing_article"
                  ? 10
                  : spec.key === "top_queries"
                    ? 6
                    : spec.key === "notes"
                      ? 3
                      : 2
              }
              value={fields[spec.key]}
              onChange={(ev) => setField(spec.key, ev.target.value)}
              disabled={creating}
            />
          ) : (
            <input
              id={`${idPrefix}-${spec.key}`}
              className="input"
              type="text"
              value={fields[spec.key]}
              onChange={(ev) => setField(spec.key, ev.target.value)}
              disabled={creating}
            />
          )}
        </div>
      ))}
    </div>
  );
}

export default function ManualArticleForm({ client, onOpenRun, onCreated }) {
  const [mode, setMode] = useState("article");
  const [fields, setFields] = useState(() => EMPTY_EDITORIAL_FIELDS());
  const [refreshFields, setRefreshFields] = useState(() => EMPTY_REFRESH_FIELDS());
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState(null);

  function setField(key, value) {
    setFields((prev) => ({ ...prev, [key]: value }));
  }

  function setRefreshField(key, value) {
    setRefreshFields((prev) => ({ ...prev, [key]: value }));
  }

  function switchMode(next) {
    setMode(next);
    setError(null);
  }

  async function handleSubmit(e) {
    e.preventDefault();
    if (creating) return;

    if (mode === "refresh") {
      if (!hasRequiredRefreshFields(refreshFields)) return;
      setCreating(true);
      setError(null);
      const { manual_inputs, pipeline_id } =
        buildRefreshManualInputsPayload(refreshFields);
      try {
        const result = await api.createRun(client, null, {
          manual_inputs,
          pipeline_id,
        });
        const newId = result?.run_id;
        setRefreshFields(EMPTY_REFRESH_FIELDS());
        onCreated?.();
        if (newId) onOpenRun?.(newId);
      } catch (err) {
        setError(err?.message || String(err));
      } finally {
        setCreating(false);
      }
      return;
    }

    if (!hasRequiredTopic(fields)) return;
    setCreating(true);
    setError(null);
    const { manual_inputs } = buildManualInputsPayload(fields);
    try {
      const result = await api.createRun(client, null, { manual_inputs });
      const newId = result?.run_id;
      setFields(EMPTY_EDITORIAL_FIELDS());
      onCreated?.();
      if (newId) onOpenRun?.(newId);
    } catch (err) {
      setError(err?.message || String(err));
    } finally {
      setCreating(false);
    }
  }

  const canSubmit =
    mode === "refresh"
      ? hasRequiredRefreshFields(refreshFields)
      : hasRequiredTopic(fields);

  return (
    <form className="manual-article-form" onSubmit={handleSubmit}>
      <div className="manual-article-mode" role="tablist" aria-label="Run type">
        <button
          type="button"
          role="tab"
          aria-selected={mode === "article"}
          className={`manual-article-mode-btn${mode === "article" ? " is-active" : ""}`}
          onClick={() => switchMode("article")}
          disabled={creating}
        >
          New article
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mode === "refresh"}
          className={`manual-article-mode-btn${mode === "refresh" ? " is-active" : ""}`}
          onClick={() => switchMode("refresh")}
          disabled={creating}
        >
          Refresh published
        </button>
      </div>

      {mode === "refresh" ? (
        <p className="manual-article-field-hint manual-article-mode-hint">
          Paste the live article and optional Search Console queries. No Google
          login — refresh uses only what you paste. Edits stay surgical.
        </p>
      ) : null}

      {mode === "article" ? (
        <FieldGrid
          specs={EDITORIAL_FIELD_SPECS}
          fields={fields}
          setField={setField}
          creating={creating}
          idPrefix="maf"
        />
      ) : (
        <FieldGrid
          specs={REFRESH_FIELD_SPECS}
          fields={refreshFields}
          setField={setRefreshField}
          creating={creating}
          idPrefix="mrf"
        />
      )}

      {mode === "article" && !(fields.original_assets || "").trim() ? (
        <div className="manual-article-warn" role="status">
          No original assets yet. Add client-only proof (case result, SME quote,
          benchmark, certification) so the article is not commodity SERP
          restatement. You can also fill workspace{" "}
          <code>proof_library.md</code>. The run can still complete; final
          lead-gen will warn if proof stays empty.
        </div>
      ) : null}

      <div className="manual-article-actions">
        <button
          type="submit"
          className="btn btn-primary"
          disabled={!canSubmit || creating}
        >
          {creating ? (
            <>
              <span className="spinner spinner-light" /> Creating run…
            </>
          ) : mode === "refresh" ? (
            <>+ Create refresh run</>
          ) : (
            <>+ Create article run</>
          )}
        </button>
        {error ? (
          <span className="manual-article-error" role="alert">
            {error}
          </span>
        ) : null}
      </div>
    </form>
  );
}
