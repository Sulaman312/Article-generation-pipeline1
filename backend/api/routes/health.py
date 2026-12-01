from flask import Response, jsonify, request

from backend import config
from backend import mongo_storage
from backend.api.blueprint import api_bp
from backend.pipeline_metadata import (
    article_pipeline_steps,
    known_pipeline_ids,
    pipeline_steps_for,
)


@api_bp.get("/context-files/catalog")
def context_files_catalog():
    """Single source of truth for allowed context filenames + UI labels."""
    return jsonify(files=config.CONTEXT_FILES_CATALOG)


@api_bp.get("/pipeline/steps")
def pipeline_steps():
    """Canonical pipeline step order + UI labels (article default; ?pipeline_id=refresh)."""
    pid = (request.args.get("pipeline_id") or "article").strip().lower()
    if pid not in known_pipeline_ids():
        pid = "article"
    return jsonify(pipeline_id=pid, steps=pipeline_steps_for(pid))


@api_bp.get("/health")
def health():
    hydration = mongo_storage.startup_status()
    return jsonify(
        ok=True,
        service="ContentFlow API",
        persistence="mongodb" if mongo_storage.enabled() else "filesystem",
        database=config.MONGODB_DB if mongo_storage.enabled() else None,
        hydration=hydration,
    )


@api_bp.get("/ready")
def ready():
    """Readiness probe — 503 while MongoDB workspace hydration is incomplete."""
    hydration = mongo_storage.startup_status()
    if mongo_storage.runtime_ready():
        return jsonify(
            ok=True,
            service="ContentFlow API",
            hydration=hydration,
            jobs="in_process",
            workers_required=1,
        )
    return (
        jsonify(
            ok=False,
            detail="Waiting for MongoDB hydration to complete.",
            hydration=hydration,
        ),
        503,
    )


@api_bp.get("/api")
def api_root():
    """Browser-friendly hint — the React UI runs on port 3000, not here."""
    accept = (request.headers.get("Accept") or "").lower()
    if "text/html" in accept and "application/json" not in accept:
        return Response(
            """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"/>
<title>ContentFlow API</title>
<style>
  body{font-family:system-ui,sans-serif;max-width:520px;margin:48px auto;padding:0 20px;color:#111}
  h1{font-size:1.35rem} code{background:#f3f4f6;padding:2px 6px;border-radius:4px}
  ol{line-height:1.7} a{color:#0d9488}
</style></head><body>
  <h1>ContentFlow API is running</h1>
  <p>This port (<code>8000</code>) is the <strong>backend API</strong> only — not the workspace UI.</p>
  <ol>
    <li>Keep this terminal running: <code>python main.py</code></li>
    <li>In a <strong>second</strong> terminal: <code>cd atlas-ui</code> then <code>npm start</code></li>
    <li>Open the app: <a href="http://localhost:3000">http://localhost:3000</a></li>
  </ol>
  <p>API check: <a href="/clients">/clients</a> (JSON)</p>
</body></html>""",
            mimetype="text/html; charset=utf-8",
        )
    return jsonify(
        ok=True,
        service="ContentFlow API",
        ui="http://localhost:3000 (run npm start in atlas-ui/)",
        health="/health",
        clients="/clients",
        pipeline_steps="/pipeline/steps",
    )
