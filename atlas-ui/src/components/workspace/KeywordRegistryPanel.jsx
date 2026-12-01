import { useCallback, useEffect, useState } from "react";
import * as api from "../../services/api";
import "./KeywordRegistryPanel.css";

export default function KeywordRegistryPanel({ client }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    if (!client) return;
    setLoading(true);
    setError(null);
    try {
      const payload = await api.getKeywordRegistry(client);
      setData(payload);
    } catch (err) {
      setError(err?.message || String(err));
      setData(null);
    } finally {
      setLoading(false);
    }
  }, [client]);

  useEffect(() => {
    load();
  }, [load]);

  const articles = data?.articles || [];
  const clusters = data?.clusters || [];
  const settings = data?.settings || {};

  return (
    <section className="kw-registry" aria-label="Keyword registry">
      <div className="kw-registry-head">
        <div>
          <h2 className="kw-registry-title">Keyword registry</h2>
          <p className="kw-registry-sub">
            Published and finished articles for this workspace. Used to block
            same-intent near-duplicates and to feed real internal-link
            candidates into the brief.
          </p>
        </div>
        <button type="button" className="btn btn-secondary" onClick={load} disabled={loading}>
          {loading ? "Refreshing…" : "Refresh"}
        </button>
      </div>

      {error ? (
        <p className="kw-registry-error" role="alert">
          {error}
        </p>
      ) : null}

      <p className="kw-registry-meta">
        Cap/week:{" "}
        {settings.max_new_articles_per_week
          ? settings.max_new_articles_per_week
          : "unlimited"}
        {" · "}
        Duplicate ≥ {settings.duplicate_jaccard ?? "—"}
        {" · "}
        Similar ≥ {settings.similar_jaccard ?? "—"}
        {" · "}
        {articles.length} article{articles.length === 1 ? "" : "s"}
      </p>

      {clusters.length > 0 ? (
        <div className="kw-registry-clusters">
          <h3 className="kw-registry-h3">Clusters (pillar vs supporting)</h3>
          <ul className="kw-registry-cluster-list">
            {clusters.map((c, idx) => (
              <li key={c.pillar?.id || c.label || idx} className="kw-registry-cluster">
                <div className="kw-registry-pillar">
                  <span className="kw-badge">Pillar</span>{" "}
                  <strong>{c.pillar?.primary_keyword || c.label}</strong>
                  {c.pillar?.intent ? (
                    <span className="kw-muted"> · {c.pillar.intent}</span>
                  ) : null}
                  {c.pillar?.title ? (
                    <div className="kw-muted">{c.pillar.title}</div>
                  ) : null}
                </div>
                {(c.supporting || []).length > 0 ? (
                  <ul className="kw-registry-supporting">
                    {c.supporting.map((s) => (
                      <li key={s.id || s.run_id}>
                        <span className="kw-badge kw-badge--soft">Supporting</span>{" "}
                        {s.primary_keyword || s.title || s.run_id}
                        {s.intent ? <span className="kw-muted"> · {s.intent}</span> : null}
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="kw-muted">No supporting pages in this cluster.</p>
                )}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      <div className="kw-registry-table-wrap">
        <h3 className="kw-registry-h3">All registered articles</h3>
        {loading && !data ? (
          <p className="kw-muted">Loading…</p>
        ) : articles.length === 0 ? (
          <p className="kw-muted">
            No articles registered yet. Rows appear after Final Output (and
            update when Content to CMS succeeds).
          </p>
        ) : (
          <table className="kw-registry-table">
            <thead>
              <tr>
                <th>Keyword</th>
                <th>Intent</th>
                <th>Title</th>
                <th>Status</th>
                <th>URL / slug</th>
              </tr>
            </thead>
            <tbody>
              {articles.map((a) => (
                <tr key={a.id || a.run_id}>
                  <td>{a.primary_keyword || "—"}</td>
                  <td>{a.intent || "—"}</td>
                  <td>{a.title || "—"}</td>
                  <td>{a.status || "—"}</td>
                  <td>
                    {a.url ? (
                      <a href={a.url} target="_blank" rel="noreferrer">
                        {a.url}
                      </a>
                    ) : (
                      a.slug || "—"
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </section>
  );
}
