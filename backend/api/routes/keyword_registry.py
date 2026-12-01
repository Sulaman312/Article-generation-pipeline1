"""Keyword registry API — cannibalisation / internal-link candidates."""

from __future__ import annotations

from flask import jsonify

from backend import keyword_registry
from backend.api.blueprint import api_bp
from backend.api.helpers import reject_client


@api_bp.get("/clients/<client_id>/keyword-registry")
def get_keyword_registry(client_id: str):
    bad = reject_client(client_id)
    if bad:
        return bad
    return jsonify(keyword_registry.registry_payload_for_api(client_id))
