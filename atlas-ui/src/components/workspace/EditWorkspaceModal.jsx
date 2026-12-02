import { useEffect, useRef, useState } from "react";
import * as api from "../../services/api";
import { useToast } from "../../context/ToastContext";
import { isImageFile, readImageFileAsBase64, LOGO_ACCEPT } from "../../utils/readImageFile";
import WorkspaceLogo from "./WorkspaceLogo";
import LogoFitImage from "./LogoFitImage";
import "./ManualArticleForm.css";
import "./EditWorkspaceModal.css";

const MAX_LOGO_BYTES = 2 * 1024 * 1024;

const EMPTY_CMS = {
  provider: "none",
  collection_id: "",
  site_short_name: "",
  field_body: "",
  field_run_id: "",
  field_meta_title: "",
  field_meta_description: "",
  field_published_date: "",
  token: "",
  token_set: false,
  token_hint: "",
};

const EMPTY_TRUST = {
  enabled: false,
  author_name: "",
  author_bio: "",
  author_credentials: "",
  reviewer_name: "",
  reviewer_credentials: "",
  organisation_name: "",
  organisation_logo_url: "",
  field_author: "authour",
  field_reviewer: "",
  field_organisation: "",
  field_json_ld: "",
  inject_visible_bylines: true,
  inject_json_ld_in_body: true,
};

export default function EditWorkspaceModal({
  clientId,
  displayName,
  logoVersion = 0,
  onClose,
  onSaved,
}) {
  const { toast } = useToast();
  const [name, setName] = useState(displayName || "");
  const [liveUrlBase, setLiveUrlBase] = useState("");
  const [cms, setCms] = useState(EMPTY_CMS);
  const [trust, setTrust] = useState(EMPTY_TRUST);
  const [costSettings, setCostSettings] = useState(null);
  const [cacheBusy, setCacheBusy] = useState(false);
  const [loadingSettings, setLoadingSettings] = useState(true);
  const [logoFile, setLogoFile] = useState(null);
  const [logoPreview, setLogoPreview] = useState(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const logoInputRef = useRef(null);
  const initialRef = useRef({
    name: displayName || "",
    liveUrlBase: "",
    cms: EMPTY_CMS,
    trust: EMPTY_TRUST,
  });

  function setTrustField(key, value) {
    setTrust((prev) => ({ ...prev, [key]: value }));
  }

  useEffect(() => {
    let alive = true;
    setName(displayName || "");
    setLiveUrlBase("");
    setCms(EMPTY_CMS);
    setTrust(EMPTY_TRUST);
    setLoadingSettings(true);
    setLogoFile(null);
    setLogoPreview((prev) => {
      if (prev) URL.revokeObjectURL(prev);
      return null;
    });
    if (logoInputRef.current) logoInputRef.current.value = "";
    setError(null);

    api
      .getClientSettings(clientId)
      .then((data) => {
        if (!alive) return;
        const nextName = data?.display_name || displayName || "";
        const nextLive = data?.live_url_base || "";
        const c = data?.cms || {};
        const nextCms = {
          ...EMPTY_CMS,
          provider: c.provider === "webflow" ? "webflow" : "none",
          collection_id: c.collection_id || "",
          site_short_name: c.site_short_name || "",
          field_body: c.field_body || "",
          field_run_id: c.field_run_id || "",
          field_meta_title: c.field_meta_title || "",
          field_meta_description: c.field_meta_description || "",
          field_published_date: c.field_published_date || "",
          token: "",
          token_set: Boolean(c.token_set),
          token_hint: c.token_hint || "",
        };
        const t = data?.trust || {};
        const nextTrust = {
          ...EMPTY_TRUST,
          enabled: Boolean(t.enabled),
          author_name: t.author_name || "",
          author_bio: t.author_bio || "",
          author_credentials: t.author_credentials || "",
          reviewer_name: t.reviewer_name || "",
          reviewer_credentials: t.reviewer_credentials || "",
          organisation_name: t.organisation_name || "",
          organisation_logo_url: t.organisation_logo_url || "",
          field_author: t.field_author || "authour",
          field_reviewer: t.field_reviewer || "",
          field_organisation: t.field_organisation || "",
          field_json_ld: t.field_json_ld || "",
          inject_visible_bylines: t.inject_visible_bylines !== false,
          inject_json_ld_in_body: t.inject_json_ld_in_body !== false,
        };
        setName(nextName);
        setLiveUrlBase(nextLive);
        setCms(nextCms);
        setTrust(nextTrust);
        setCostSettings(data?.cost_settings || null);
        initialRef.current = {
          name: nextName,
          liveUrlBase: nextLive,
          cms: { ...nextCms },
          trust: { ...nextTrust },
        };
      })
      .catch((err) => {
        if (!alive) return;
        setError(err?.message || String(err));
      })
      .finally(() => {
        if (alive) setLoadingSettings(false);
      });

    return () => {
      alive = false;
    };
  }, [clientId, displayName]);

  useEffect(() => {
    function onKey(e) {
      if (e.key === "Escape" && !saving) onClose?.();
    }
    window.addEventListener("keydown", onKey);
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", onKey);
      document.body.style.overflow = "";
    };
  }, [onClose, saving]);

  function clearLogo() {
    setLogoPreview((prev) => {
      if (prev) URL.revokeObjectURL(prev);
      return null;
    });
    setLogoFile(null);
    if (logoInputRef.current) logoInputRef.current.value = "";
  }

  function handleLogoChange(e) {
    const file = e.target.files?.[0];
    if (!file) {
      clearLogo();
      return;
    }
    if (!isImageFile(file)) {
      setError("Logo must be an image (PNG, JPG, WebP, GIF, or SVG).");
      clearLogo();
      return;
    }
    if (file.size > MAX_LOGO_BYTES) {
      setError("Logo must be 2 MB or smaller.");
      clearLogo();
      return;
    }
    setError(null);
    setLogoFile(file);
    setLogoPreview((prev) => {
      if (prev) URL.revokeObjectURL(prev);
      return URL.createObjectURL(file);
    });
  }

  function setCmsField(key, value) {
    setCms((prev) => ({ ...prev, [key]: value }));
  }

  async function handleSave(e) {
    e?.preventDefault();
    const trimmed = name.trim();
    if (!trimmed) {
      setError("Workspace name is required.");
      return;
    }
    setSaving(true);
    setError(null);
    let logoUpdated = false;
    try {
      const initial = initialRef.current;
      const nameChanged = trimmed !== (initial.name || "").trim();
      const liveChanged =
        liveUrlBase.trim().replace(/\/+$/, "") !==
        (initial.liveUrlBase || "").trim().replace(/\/+$/, "");
      const cmsChanged =
        cms.provider !== initial.cms.provider ||
        cms.collection_id !== initial.cms.collection_id ||
        cms.site_short_name !== initial.cms.site_short_name ||
        cms.field_body !== initial.cms.field_body ||
        cms.field_run_id !== initial.cms.field_run_id ||
        cms.field_meta_title !== initial.cms.field_meta_title ||
        cms.field_meta_description !== initial.cms.field_meta_description ||
        cms.field_published_date !== initial.cms.field_published_date ||
        Boolean(cms.token.trim());
      const trustChanged = JSON.stringify(trust) !== JSON.stringify(initial.trust);

      const settingsChanged =
        nameChanged || liveChanged || cmsChanged || trustChanged;
      const patch = {};
      // Always send display_name when saving settings so older backends
      // that still require it accept CMS-only updates.
      if (settingsChanged) patch.display_name = trimmed;
      if (liveChanged || cmsChanged) patch.live_url_base = liveUrlBase.trim();
      if (cmsChanged) {
        patch.cms = {
          provider: cms.provider === "webflow" ? "webflow" : "none",
        };
        if (cms.provider === "webflow") {
          patch.cms.collection_id = cms.collection_id.trim();
          patch.cms.site_short_name = cms.site_short_name.trim();
          patch.cms.field_body = cms.field_body.trim();
          patch.cms.field_run_id = cms.field_run_id.trim();
          patch.cms.field_meta_title = cms.field_meta_title.trim();
          patch.cms.field_meta_description = cms.field_meta_description.trim();
          patch.cms.field_published_date = cms.field_published_date.trim();
          if (cms.token.trim()) patch.cms.token = cms.token.trim();
        }
      }
      if (trustChanged) {
        patch.trust = {
          enabled: Boolean(trust.enabled),
          author_name: trust.author_name.trim(),
          author_bio: trust.author_bio.trim(),
          author_credentials: trust.author_credentials.trim(),
          reviewer_name: trust.reviewer_name.trim(),
          reviewer_credentials: trust.reviewer_credentials.trim(),
          organisation_name: trust.organisation_name.trim(),
          organisation_logo_url: trust.organisation_logo_url.trim(),
          field_author: trust.field_author.trim(),
          field_reviewer: trust.field_reviewer.trim(),
          field_organisation: trust.field_organisation.trim(),
          field_json_ld: trust.field_json_ld.trim(),
          inject_visible_bylines: Boolean(trust.inject_visible_bylines),
          inject_json_ld_in_body: Boolean(trust.inject_json_ld_in_body),
        };
      }

      if (Object.keys(patch).length) {
        await api.updateClient(clientId, patch);
      }
      if (logoFile) {
        const b64 = await readImageFileAsBase64(logoFile);
        await api.uploadClientLogo(clientId, b64, logoFile.name);
        logoUpdated = true;
      }
      if (!Object.keys(patch).length && !logoUpdated) {
        onClose?.();
        return;
      }
      toast("Workspace updated.", { variant: "success" });
      onSaved?.({ displayName: trimmed, logoUpdated });
    } catch (err) {
      const msg = err?.message || String(err);
      setError(msg);
      toast(msg, { variant: "error" });
    } finally {
      setSaving(false);
    }
  }

  const busy = saving || loadingSettings;

  return (
    <div className="ws-edit-overlay" onClick={() => !saving && onClose?.()}>
      <div
        className="ws-edit-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="ws-edit-title"
        onClick={(e) => e.stopPropagation()}
      >
        <header className="ws-edit-header">
          <h2 id="ws-edit-title" className="ws-edit-title">
            Edit workspace
          </h2>
          <button
            type="button"
            className="ws-edit-close"
            aria-label="Close"
            disabled={saving}
            onClick={onClose}
          >
            ×
          </button>
        </header>

        <form className="ws-edit-body" onSubmit={handleSave}>
          <div>
            <label className="label" htmlFor="ws-edit-name">
              Workspace name
            </label>
            <input
              id="ws-edit-name"
              className="input"
              value={name}
              onChange={(e) => setName(e.target.value)}
              autoFocus
              disabled={busy}
            />
          </div>

          <div className="manual-article-logo-row">
            <div className="manual-article-logo-preview">
              {logoPreview ? (
                <LogoFitImage src={logoPreview} size={48} />
              ) : (
                <WorkspaceLogo
                  clientId={clientId}
                  size={48}
                  cacheKey={logoVersion}
                />
              )}
            </div>
            <div className="manual-article-logo-fields">
              <span className="label">Workspace logo</span>
              <span className="manual-article-logo-hint">
                Optional — square favicon or logo (PNG/SVG, max 2 MB).
              </span>
              <div className="manual-article-logo-actions">
                <input
                  ref={logoInputRef}
                  id="ws-edit-logo"
                  type="file"
                  className="manual-article-logo-input"
                  accept={LOGO_ACCEPT}
                  onChange={handleLogoChange}
                  disabled={busy}
                />
                <label htmlFor="ws-edit-logo" className="btn btn-secondary btn-sm">
                  {logoFile ? "Change logo" : "Upload logo"}
                </label>
                {logoFile ? (
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    onClick={clearLogo}
                    disabled={busy}
                  >
                    Remove
                  </button>
                ) : null}
              </div>
            </div>
          </div>

          <fieldset className="ws-edit-cms" disabled={busy}>
            <legend className="ws-edit-cms-legend">Content to CMS</legend>
            <p className="manual-article-logo-hint ws-edit-cms-hint">
              Choose a CMS per workspace. Use <strong>None</strong> when this
              client has no CMS integration. Webflow fields fall back to global
              `.env` when left blank. Token is never shown; leave blank to keep
              the current token.
            </p>

            <div>
              <label className="label" htmlFor="ws-edit-cms-provider">
                CMS provider
              </label>
              <select
                id="ws-edit-cms-provider"
                className="input"
                value={cms.provider}
                onChange={(e) => setCmsField("provider", e.target.value)}
                disabled={busy}
              >
                <option value="none">None (disabled)</option>
                <option value="webflow">Webflow</option>
              </select>
            </div>

            {cms.provider === "webflow" ? (
              <>
                <div>
                  <label className="label" htmlFor="ws-edit-live-url">
                    Live URL base
                  </label>
                  <input
                    id="ws-edit-live-url"
                    className="input"
                    value={liveUrlBase}
                    onChange={(e) => setLiveUrlBase(e.target.value)}
                    placeholder="https://example.com/blog"
                    disabled={busy}
                  />
                </div>

                <div>
                  <label className="label" htmlFor="ws-edit-token">
                    Webflow token
                    {cms.token_set ? (
                      <span className="ws-edit-token-hint">
                        {" "}
                        (saved {cms.token_hint || "••••"})
                      </span>
                    ) : null}
                  </label>
                  <input
                    id="ws-edit-token"
                    className="input"
                    type="password"
                    autoComplete="off"
                    value={cms.token}
                    onChange={(e) => setCmsField("token", e.target.value)}
                    placeholder={
                      cms.token_set
                        ? "Leave blank to keep current token"
                        : "API token"
                    }
                    disabled={busy}
                  />
                </div>

                <div>
                  <label className="label" htmlFor="ws-edit-collection">
                    Collection ID
                  </label>
                  <input
                    id="ws-edit-collection"
                    className="input"
                    value={cms.collection_id}
                    onChange={(e) => setCmsField("collection_id", e.target.value)}
                    placeholder="Webflow collection ID"
                    disabled={busy}
                  />
                </div>

                <div>
                  <label className="label" htmlFor="ws-edit-site-short">
                    Designer site short name
                  </label>
                  <input
                    id="ws-edit-site-short"
                    className="input"
                    value={cms.site_short_name}
                    onChange={(e) =>
                      setCmsField("site_short_name", e.target.value)
                    }
                    placeholder="arsuno-site"
                    disabled={busy}
                  />
                  <p className="ws-edit-cms-hint">
                    From your Designer URL:{" "}
                    <code>https://arsuno-site.design.webflow.com/…</code> → use{" "}
                    <code>arsuno-site</code>. Used to open the CMS item after
                    Content to CMS.
                  </p>
                </div>

                <div className="ws-edit-cms-grid">
                  <div>
                    <label className="label" htmlFor="ws-edit-field-body">
                      Body field slug
                    </label>
                    <input
                      id="ws-edit-field-body"
                      className="input"
                      value={cms.field_body}
                      onChange={(e) => setCmsField("field_body", e.target.value)}
                      placeholder="content---1"
                      disabled={busy}
                    />
                  </div>
                  <div>
                    <label className="label" htmlFor="ws-edit-field-run">
                      Run ID field slug
                    </label>
                    <input
                      id="ws-edit-field-run"
                      className="input"
                      value={cms.field_run_id}
                      onChange={(e) => setCmsField("field_run_id", e.target.value)}
                      placeholder="(optional)"
                      disabled={busy}
                    />
                  </div>
                  <div>
                    <label className="label" htmlFor="ws-edit-field-meta-title">
                      Meta title field
                    </label>
                    <input
                      id="ws-edit-field-meta-title"
                      className="input"
                      value={cms.field_meta_title}
                      onChange={(e) =>
                        setCmsField("field_meta_title", e.target.value)
                      }
                      placeholder="(optional)"
                      disabled={busy}
                    />
                  </div>
                  <div>
                    <label className="label" htmlFor="ws-edit-field-meta-desc">
                      Meta description field
                    </label>
                    <input
                      id="ws-edit-field-meta-desc"
                      className="input"
                      value={cms.field_meta_description}
                      onChange={(e) =>
                        setCmsField("field_meta_description", e.target.value)
                      }
                      placeholder="description"
                      disabled={busy}
                    />
                  </div>
                  <div>
                    <label className="label" htmlFor="ws-edit-field-date">
                      Published date field
                    </label>
                    <input
                      id="ws-edit-field-date"
                      className="input"
                      value={cms.field_published_date}
                      onChange={(e) =>
                        setCmsField("field_published_date", e.target.value)
                      }
                      placeholder="published-date"
                      disabled={busy}
                    />
                  </div>
                </div>
              </>
            ) : (
              <p className="manual-article-logo-hint">
                Content to CMS is off for this workspace. Articles stop at Final
                Output.
              </p>
            )}
          </fieldset>

          <fieldset className="ws-edit-cms" disabled={busy}>
            <legend className="ws-edit-cms-legend">Trust & structured data</legend>
            <p className="manual-article-logo-hint ws-edit-cms-hint">
              Opt-in. When enabled, Content to CMS adds Published / Last updated /
              Reviewed by lines, BlogPosting JSON-LD (plus FAQPage only when a
              real FAQ exists), and maps author/org fields when configured.
              Existing workspaces stay unchanged until you turn this on.
            </p>
            <label className="label" htmlFor="ws-edit-trust-enabled">
              <input
                id="ws-edit-trust-enabled"
                type="checkbox"
                checked={Boolean(trust.enabled)}
                onChange={(e) => setTrustField("enabled", e.target.checked)}
                disabled={busy}
              />{" "}
              Enable trust signals & JSON-LD
            </label>
            {trust.enabled ? (
              <div className="ws-edit-cms-grid" style={{ marginTop: 12 }}>
                <div>
                  <label className="label" htmlFor="ws-trust-author">
                    Author name
                  </label>
                  <input
                    id="ws-trust-author"
                    className="input"
                    value={trust.author_name}
                    onChange={(e) => setTrustField("author_name", e.target.value)}
                    disabled={busy}
                  />
                </div>
                <div>
                  <label className="label" htmlFor="ws-trust-author-cred">
                    Author credentials
                  </label>
                  <input
                    id="ws-trust-author-cred"
                    className="input"
                    value={trust.author_credentials}
                    onChange={(e) =>
                      setTrustField("author_credentials", e.target.value)
                    }
                    disabled={busy}
                  />
                </div>
                <div className="manual-article-field--wide">
                  <label className="label" htmlFor="ws-trust-author-bio">
                    Author bio
                  </label>
                  <textarea
                    id="ws-trust-author-bio"
                    className="textarea"
                    rows={2}
                    value={trust.author_bio}
                    onChange={(e) => setTrustField("author_bio", e.target.value)}
                    disabled={busy}
                  />
                </div>
                <div>
                  <label className="label" htmlFor="ws-trust-reviewer">
                    Reviewer name (optional)
                  </label>
                  <input
                    id="ws-trust-reviewer"
                    className="input"
                    value={trust.reviewer_name}
                    onChange={(e) => setTrustField("reviewer_name", e.target.value)}
                    disabled={busy}
                  />
                </div>
                <div>
                  <label className="label" htmlFor="ws-trust-reviewer-cred">
                    Reviewer credentials
                  </label>
                  <input
                    id="ws-trust-reviewer-cred"
                    className="input"
                    value={trust.reviewer_credentials}
                    onChange={(e) =>
                      setTrustField("reviewer_credentials", e.target.value)
                    }
                    disabled={busy}
                  />
                </div>
                <div>
                  <label className="label" htmlFor="ws-trust-org">
                    Organisation name
                  </label>
                  <input
                    id="ws-trust-org"
                    className="input"
                    value={trust.organisation_name}
                    onChange={(e) =>
                      setTrustField("organisation_name", e.target.value)
                    }
                    disabled={busy}
                  />
                </div>
                <div>
                  <label className="label" htmlFor="ws-trust-org-logo">
                    Organisation logo URL
                  </label>
                  <input
                    id="ws-trust-org-logo"
                    className="input"
                    value={trust.organisation_logo_url}
                    onChange={(e) =>
                      setTrustField("organisation_logo_url", e.target.value)
                    }
                    placeholder="https://…"
                    disabled={busy}
                  />
                </div>
                <div>
                  <label className="label" htmlFor="ws-trust-field-author">
                    CMS author field slug
                  </label>
                  <input
                    id="ws-trust-field-author"
                    className="input"
                    value={trust.field_author}
                    onChange={(e) => setTrustField("field_author", e.target.value)}
                    placeholder="authour"
                    disabled={busy}
                  />
                </div>
                <div>
                  <label className="label" htmlFor="ws-trust-field-reviewer">
                    CMS reviewer field slug
                  </label>
                  <input
                    id="ws-trust-field-reviewer"
                    className="input"
                    value={trust.field_reviewer}
                    onChange={(e) =>
                      setTrustField("field_reviewer", e.target.value)
                    }
                    placeholder="(optional)"
                    disabled={busy}
                  />
                </div>
                <div>
                  <label className="label" htmlFor="ws-trust-field-org">
                    CMS organisation field slug
                  </label>
                  <input
                    id="ws-trust-field-org"
                    className="input"
                    value={trust.field_organisation}
                    onChange={(e) =>
                      setTrustField("field_organisation", e.target.value)
                    }
                    placeholder="(optional)"
                    disabled={busy}
                  />
                </div>
                <div>
                  <label className="label" htmlFor="ws-trust-field-jsonld">
                    CMS JSON-LD field slug
                  </label>
                  <input
                    id="ws-trust-field-jsonld"
                    className="input"
                    value={trust.field_json_ld}
                    onChange={(e) => setTrustField("field_json_ld", e.target.value)}
                    placeholder="(optional — else inject in body HTML)"
                    disabled={busy}
                  />
                </div>
              </div>
            ) : null}
          </fieldset>

          {costSettings ? (
            <fieldset className="ws-edit-cms">
              <legend className="ws-edit-cms-legend">Cost &amp; research cache</legend>
              <p className="manual-article-logo-hint">
                Budgets and model overrides are set in server env (
                <code>MAX_COST_PER_ARTICLE</code>, <code>STEP_MODELS</code>
                ). Optional model-heavy features stay off by default.
              </p>
              <ul className="muted" style={{ fontSize: 13, marginTop: 8 }}>
                <li>
                  USD cap:{" "}
                  {Number(costSettings.max_cost_per_article) > 0
                    ? `$${costSettings.max_cost_per_article}`
                    : "off"}
                  {" · "}
                  repair calls / run: {costSettings.max_repair_calls_per_run}
                </li>
                <li>
                  Research reuse: {costSettings.reuse_research_days} days · cache
                  entries: {costSettings.research_cache_entries ?? 0}
                </li>
                {(costSettings.optional_feature_costs || []).map((f) => (
                  <li key={f.feature}>
                    {f.feature}: ~${Number(f.estimated_usd || 0).toFixed(4)}{" "}
                    {f.enabled ? "(on)" : "(off)"}
                  </li>
                ))}
              </ul>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                style={{ marginTop: 8 }}
                disabled={busy || cacheBusy}
                onClick={async () => {
                  setCacheBusy(true);
                  try {
                    const res = await api.clearResearchCache({ all: true });
                    toast(
                      `Cleared ${res?.removed ?? 0} research cache entries.`,
                      { variant: "success" }
                    );
                    setCostSettings((prev) =>
                      prev ? { ...prev, research_cache_entries: 0 } : prev
                    );
                  } catch (err) {
                    toast(err?.message || String(err), { variant: "error" });
                  } finally {
                    setCacheBusy(false);
                  }
                }}
              >
                {cacheBusy ? "Clearing…" : "Invalidate research cache"}
              </button>
            </fieldset>
          ) : null}

          {error ? (
            <p className="manual-article-error" role="alert">
              {error}
            </p>
          ) : null}

          <footer className="ws-edit-footer">
            <button
              type="button"
              className="btn"
              disabled={saving}
              onClick={onClose}
            >
              Cancel
            </button>
            <button
              type="submit"
              className="btn btn-primary"
              disabled={!name.trim() || busy}
            >
              {saving ? "Saving…" : "Save changes"}
            </button>
          </footer>
        </form>
      </div>
    </div>
  );
}
