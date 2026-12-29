import hmac
import os
import time

import requests
from flask import Blueprint, current_app, jsonify, request
from sqlalchemy import text

from backend.extensions import db
from backend.routes.community import _storage_config, _storage_headers


health_bp = Blueprint("health", __name__, url_prefix="/api/health")

# Supabase is only asked at most once every 6 hours while it keeps answering
# "ok", so a scheduler that calls this often does not hammer it.
STORAGE_CHECK_SECONDS = 6 * 60 * 60

_last_storage_ok = 0.0


@health_bp.get("/keepalive")
def keepalive():
    """Checks the database and Supabase storage.

    Call it on a schedule (for example once a day) from a free scheduler.
    It keeps the Supabase project active, and it fails (status 503) when
    something is down, so the scheduler can email you.

    The secret key stops strangers from calling it.
    """
    global _last_storage_ok

    secret = os.getenv("KEEPALIVE_KEY", "")
    provided = request.args.get("key", "")

    if not secret or not hmac.compare_digest(
        provided.encode("utf-8"), secret.encode("utf-8")
    ):
        # Look like any other missing page, so nobody learns this exists
        return jsonify({"message": "Not found."}), 404

    result = {}

    # --- main database (Neon) ---------------------------------------
    try:
        db.session.execute(text("SELECT 1"))
        result["database"] = "ok"
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Keep-alive: database check failed.")
        result["database"] = "error"

    # --- file storage (Supabase) ------------------------------------
    now = time.time()

    if now - _last_storage_ok < STORAGE_CHECK_SECONDS:
        result["storage"] = "ok (checked recently)"
    else:
        config = _storage_config()

        if not config:
            result["storage"] = "not configured"
        else:
            project_url, service_key, bucket = config
            try:
                response = requests.post(
                    f"{project_url}/storage/v1/object/list/{bucket}",
                    headers=_storage_headers(service_key, "application/json"),
                    json={"prefix": "", "limit": 1},
                    timeout=15,
                )
                if response.status_code == 200:
                    _last_storage_ok = now
                    result["storage"] = "ok"
                else:
                    current_app.logger.error(
                        "Keep-alive: storage answered %s", response.status_code
                    )
                    result["storage"] = "error"
            except requests.RequestException:
                current_app.logger.exception("Keep-alive: storage unreachable.")
                result["storage"] = "unreachable"

    healthy = result["database"] == "ok" and result["storage"].startswith("ok")
    return jsonify(result), (200 if healthy else 503)
