import os
import uuid
from datetime import datetime

import requests
from flask import Blueprint, Response, current_app, jsonify, request, session
from sqlalchemy import asc, desc, func, or_
from sqlalchemy.exc import IntegrityError
from werkzeug.utils import secure_filename

from backend.extensions import db
from backend.models.community_asset import CommunityAsset
from backend.models.community_favourite import CommunityFavourite
from backend.models.user import User

community_bp = Blueprint("community", __name__, url_prefix="/api/community")

ALLOWED_EXTENSIONS = {"obj", "glb", "gltf", "fbx", "stl", "ply", "3mf", "usdz"}
MAX_UPLOAD_BYTES = 50 * 1024 * 1024
SIGNED_URL_SECONDS = 300


def _storage_config():
    project_url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    service_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    bucket = os.getenv("SUPABASE_BUCKET", "community-assets").strip()
    if not project_url or not service_key:
        return None
    return project_url, service_key, bucket


def _storage_headers(service_key, content_type=None):
    headers = {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
    }
    if content_type:
        headers["Content-Type"] = content_type
    return headers

DEFAULT_STORAGE_LIMIT_MB = 100


def _storage_limit_bytes():
    """Per-user storage limit. Set STORAGE_LIMIT_MB on the server to change it."""
    try:
        megabytes = float(os.getenv("STORAGE_LIMIT_MB", DEFAULT_STORAGE_LIMIT_MB))
    except ValueError:
        megabytes = DEFAULT_STORAGE_LIMIT_MB
    if megabytes <= 0:
        megabytes = DEFAULT_STORAGE_LIMIT_MB
    return int(megabytes * 1024 * 1024)


def _storage_used_bytes(user_id):
    """Total size of all of this user's uploads (public and private)."""
    total = db.session.query(
        func.coalesce(func.sum(CommunityAsset.file_size), 0)
    ).filter(CommunityAsset.user_id == user_id).scalar()
    return int(total or 0)


def _megabytes(size_bytes):
    return f"{size_bytes / (1024 * 1024):.1f} MB"

def _storage_error(response):
    try:
        payload = response.json()
        message = payload.get("message") or payload.get("error") or payload.get("statusCode")
    except (ValueError, AttributeError):
        message = None
    return str(message or f"Storage request failed ({response.status_code}).")


# ---------------------------------------------------------------
# 3D preview images (thumbnails)
# The visitor's browser draws the preview with Three.js and sends a small
# PNG. It is stored next to the model file in the same private bucket.
# ---------------------------------------------------------------
MAX_THUMBNAIL_BYTES = 400 * 1024
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _thumbnail_path(asset):
    return asset.storage_path.rsplit("/", 1)[0] + "/thumbnail.png"


def _asset_storage_paths(asset):
    """Every object in the bucket that belongs to this asset."""
    paths = [asset.storage_path]
    if asset.thumbnail_updated_at:
        paths.append(_thumbnail_path(asset))
    return paths


def _read_thumbnail_upload():
    """PNG bytes sent in the 'thumbnail' form field, or None if unusable."""
    uploaded = request.files.get("thumbnail")
    if not uploaded:
        return None
    data = uploaded.read(MAX_THUMBNAIL_BYTES + 1)
    if not data or len(data) > MAX_THUMBNAIL_BYTES:
        return None
    if not data.startswith(PNG_SIGNATURE):
        return None
    return data


def _store_thumbnail(asset, png_bytes):
    """Upload the preview image. Returns True when it was stored."""
    config = _storage_config()
    if not config:
        return False
    project_url, service_key, bucket = config
    try:
        response = requests.post(
            f"{project_url}/storage/v1/object/{bucket}/{_thumbnail_path(asset)}",
            headers={
                **_storage_headers(service_key, "image/png"),
                "x-upsert": "true",
            },
            data=png_bytes,
            timeout=30,
        )
    except requests.RequestException:
        current_app.logger.exception("Thumbnail upload request failed.")
        return False
    if response.status_code not in (200, 201):
        current_app.logger.error(
            "Thumbnail upload rejected: %s", _storage_error(response)
        )
        return False
    asset.thumbnail_updated_at = datetime.utcnow()
    return True


def _signed_url(config, storage_path, seconds=SIGNED_URL_SECONDS):
    """Temporary link to a private object, or None if it could not be made."""
    project_url, service_key, bucket = config
    try:
        response = requests.post(
            f"{project_url}/storage/v1/object/sign/{bucket}/{storage_path}",
            headers=_storage_headers(service_key, "application/json"),
            json={"expiresIn": seconds},
            timeout=20,
        )
    except requests.RequestException:
        current_app.logger.exception("Supabase signed URL request failed.")
        return None
    if response.status_code not in (200, 201):
        current_app.logger.error(
            "Supabase signed URL failed: %s", _storage_error(response)
        )
        return None
    signed_path = (response.json() or {}).get("signedURL")
    if not signed_path:
        return None
    if signed_path.startswith(("http://", "https://")):
        return signed_path
    if not signed_path.startswith("/"):
        signed_path = "/" + signed_path
    return f"{project_url}/storage/v1{signed_path}"


def _asset_json(asset, owner_name=None, favourites_count=0, is_favourite=False):
    return {
        "id": asset.id,
        "title": asset.title,
        "description": asset.description or "",
        "category": asset.category or "Other",
        "file_format": asset.file_format,
        "visibility": asset.visibility,
        "file_size": asset.file_size,
        "downloads_count": asset.downloads_count,
        "creator": owner_name or (
            (asset.owner.display_name or asset.owner.username)
            if asset.owner else "Unknown"
        ),
        "creator_id": asset.user_id,
        "favourites_count": favourites_count,
        "is_favourite": is_favourite,
        "created_at": asset.created_at.isoformat() + "Z",
        "thumbnail_url": (
            f"/api/community/{asset.id}/thumbnail"
            f"?v={int(asset.thumbnail_updated_at.timestamp())}"
            if asset.thumbnail_updated_at else None
        ),
    }


def _favourite_info(asset_ids, user_id):
    """For a page of models: how many favourites each has, and which of
    them the logged-in user has favourited."""
    if not asset_ids:
        return {}, set()

    counts = dict(
        db.session.query(
            CommunityFavourite.asset_id,
            func.count(CommunityFavourite.id)
        )
        .filter(CommunityFavourite.asset_id.in_(asset_ids))
        .group_by(CommunityFavourite.asset_id)
        .all()
    )

    mine = set()
    if user_id:
        mine = {
            row[0]
            for row in db.session.query(CommunityFavourite.asset_id)
            .filter(
                CommunityFavourite.user_id == user_id,
                CommunityFavourite.asset_id.in_(asset_ids),
            )
            .all()
        }

    return counts, mine


def _sort_order(sort, like_count=None):
    """ORDER BY terms for the Community list. The final id term keeps the
    order stable, so "Load more" never repeats or skips a model."""
    title_lower = func.lower(CommunityAsset.title)

    if sort == "oldest":
        return (asc(CommunityAsset.created_at), asc(CommunityAsset.id))
    if sort == "downloads":
        return (
            desc(CommunityAsset.downloads_count),
            desc(CommunityAsset.created_at),
            desc(CommunityAsset.id),
        )
    if sort == "liked" and like_count is not None:
        return (
            desc(func.coalesce(like_count, 0)),
            desc(CommunityAsset.created_at),
            desc(CommunityAsset.id),
        )
    if sort == "title":
        return (asc(title_lower), asc(CommunityAsset.id))

    return (desc(CommunityAsset.created_at), desc(CommunityAsset.id))


@community_bp.get("")
def list_community_assets():
    search = (request.args.get("q") or "").strip()[:100]
    category = (request.args.get("category") or "").strip()[:60]
    sort = (request.args.get("sort") or "newest").strip()
    try:
        page = max(1, int(request.args.get("page", 1)))
        per_page = min(40, max(1, int(request.args.get("per_page", 20))))
    except ValueError:
        return jsonify({"message": "Page values must be whole numbers."}), 400

    query = db.session.query(
        CommunityAsset, User.username, User.display_name
    ).join(
        User, CommunityAsset.user_id == User.id
    )

    mine = request.args.get("mine") == "true"
    favourites = request.args.get("favourites") == "true"
    user_id = session.get("user_id")

    if favourites:
        if not user_id:
            return jsonify({"message": "Please log in to view your favourites."}), 401

        # Public models, plus your own private ones, that you favourited
        query = query.join(
            CommunityFavourite,
            CommunityFavourite.asset_id == CommunityAsset.id
        ).filter(
            CommunityFavourite.user_id == user_id,
            or_(
                CommunityAsset.visibility == "public",
                CommunityAsset.user_id == user_id,
            ),
        )
    elif mine:
        if not user_id:
            return jsonify({"message": "Please log in to view your uploads."}), 401

        query = query.filter(CommunityAsset.user_id == user_id)
    else:
        query = query.filter(CommunityAsset.visibility == "public")

    if search:
        pattern = f"%{search}%"
        query = query.filter(or_(
            CommunityAsset.title.ilike(pattern),
            CommunityAsset.description.ilike(pattern),
            CommunityAsset.category.ilike(pattern),
        ))
    if category:
        query = query.filter(CommunityAsset.category == category)

    like_counts = None
    if sort == "liked":
        like_counts = (
            db.session.query(
                CommunityFavourite.asset_id.label("asset_id"),
                func.count(CommunityFavourite.id).label("n"),
            )
            .group_by(CommunityFavourite.asset_id)
            .subquery()
        )
        query = query.outerjoin(
            like_counts, like_counts.c.asset_id == CommunityAsset.id
        )

    total = query.count()
    rows = query.order_by(
        *_sort_order(sort, like_counts.c.n if like_counts is not None else None)
    ).offset(
        (page - 1) * per_page
    ).limit(per_page).all()

    counts, my_favourites = _favourite_info(
        [asset.id for asset, _, _ in rows], user_id
    )

    return jsonify({
        "assets": [
            _asset_json(
                asset,
                display_name or username,
                counts.get(asset.id, 0),
                asset.id in my_favourites,
            )
            for asset, username, display_name in rows
        ],
        "page": page,
        "per_page": per_page,
        "total": total,
    }), 200


@community_bp.post("")
def upload_community_asset():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"message": "Please log in to upload a community asset."}), 401

    config = _storage_config()
    if not config:
        current_app.logger.error("Supabase Storage environment variables are missing.")
        return jsonify({"message": "Community storage is not configured on the server."}), 503

    uploaded_file = request.files.get("file")
    if not uploaded_file or not uploaded_file.filename:
        return jsonify({"message": "Choose a 3D model file to upload."}), 400

    original_filename = secure_filename(uploaded_file.filename)
    if not original_filename or "." not in original_filename:
        return jsonify({"message": "The selected filename is invalid."}), 400

    extension = original_filename.rsplit(".", 1)[1].lower()
    if extension not in ALLOWED_EXTENSIONS:
        return jsonify({
            "message": "Unsupported format. Allowed formats: " + ", ".join(sorted(ALLOWED_EXTENSIONS))
        }), 400

    file_bytes = uploaded_file.read(MAX_UPLOAD_BYTES + 1)
    if not file_bytes:
        return jsonify({"message": "The selected file is empty."}), 400
    if len(file_bytes) > MAX_UPLOAD_BYTES:
        return jsonify({"message": "File is too large. Maximum upload size is 50 MB."}), 413
    
    limit = _storage_limit_bytes()
    used = _storage_used_bytes(user_id)
    if used + len(file_bytes) > limit:
        return jsonify({
            "message": (
                f"Not enough storage. You are using {_megabytes(used)} of "
                f"{_megabytes(limit)} and this file is "
                f"{_megabytes(len(file_bytes))}. Delete a model or "
                "upload a smaller file."
            )
        }), 413
    
    title = (request.form.get("title") or original_filename.rsplit(".", 1)[0]).strip()[:160]
    description = (request.form.get("description") or "").strip()[:1000]
    category = (request.form.get("category") or "Other").strip()[:60] or "Other"
    if not title:
        return jsonify({"message": "Asset title is required."}), 400

    project_url, service_key, bucket = config
    storage_path = f"users/{user_id}/{uuid.uuid4().hex}/{original_filename}"
    content_type = uploaded_file.mimetype or "application/octet-stream"
    upload_url = f"{project_url}/storage/v1/object/{bucket}/{storage_path}"

    visibility = (request.form.get("visibility") or "public").strip().lower()
    
    if visibility not in ("public", "private"):
        return jsonify({"message": "Invalid visibility selection."}), 400

    try:
        response = requests.post(
            upload_url,
            headers={**_storage_headers(service_key, content_type), "x-upsert": "false"},
            data=file_bytes,
            timeout=60,
        )
    except requests.RequestException:
        current_app.logger.exception("Supabase upload request failed.")
        return jsonify({"message": "Could not reach cloud storage. Please try again."}), 502

    if response.status_code not in (200, 201):
        current_app.logger.error("Supabase upload failed: %s", _storage_error(response))
        return jsonify({"message": "Cloud storage rejected the upload. Check bucket configuration."}), 502

    

    asset = CommunityAsset(
        user_id=user_id,
        title=title,
        description=description or None,
        category=category,
        original_filename=original_filename,
        file_format=extension,
        storage_path=storage_path,
        file_size=len(file_bytes),
        visibility=visibility,
    )
    try:
        db.session.add(asset)
        db.session.commit()
    except Exception:
        db.session.rollback()
        # Avoid leaving an unlisted object in the bucket if the database insert fails.
        try:
            requests.delete(
                f"{project_url}/storage/v1/object/{bucket}",
                headers=_storage_headers(service_key, "application/json"),
                json={"prefixes": [storage_path]},
                timeout=30,
            )
        except requests.RequestException:
            current_app.logger.exception("Could not clean up an orphaned Supabase object.")
        current_app.logger.exception("Could not save community asset metadata.")
        return jsonify({"message": "Upload reached storage, but its details could not be saved."}), 500

    # Optional 3D preview made by the browser. It never blocks the upload.
    png_bytes = _read_thumbnail_upload()
    if png_bytes and _store_thumbnail(asset, png_bytes):
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            current_app.logger.exception("Could not save the preview marker.")

    return jsonify({
        "message": "Community asset uploaded successfully.",
        "asset": _asset_json(asset),
    }), 201


@community_bp.get("/<int:asset_id>/download")
def get_asset_download_url(asset_id):
    config = _storage_config()
    if not config:
        return jsonify({"message": "Community storage is not configured on the server."}), 503

    asset = db.session.get(CommunityAsset, asset_id)
    if not asset:
        return jsonify({"message": "Community asset not found."}), 404

    if asset.visibility == "private":
         if session.get("user_id") != asset.user_id:
            return jsonify({"message": "This is a private model."}), 403

    project_url, service_key, bucket = config
    sign_url = f"{project_url}/storage/v1/object/sign/{bucket}/{asset.storage_path}"
    try:
        response = requests.post(
            sign_url,
            headers=_storage_headers(service_key, "application/json"),
            json={"expiresIn": SIGNED_URL_SECONDS},
            timeout=20,
        )
    except requests.RequestException:
        current_app.logger.exception("Supabase signed URL request failed.")
        return jsonify({"message": "Could not create a download link. Please try again."}), 502

    if response.status_code not in (200, 201):
        current_app.logger.error("Supabase signed URL failed: %s", _storage_error(response))
        return jsonify({"message": "Could not create a download link for this asset."}), 502

    signed_path = (response.json() or {}).get("signedURL")
    if not signed_path:
        return jsonify({"message": "Storage did not return a download link."}), 502
    if signed_path.startswith("http://") or signed_path.startswith("https://"):
        download_url = signed_path
    else:
        download_url = f"{project_url}/storage/v1{signed_path if signed_path.startswith('/') else '/' + signed_path}"

    asset.downloads_count += 1
    db.session.commit()
    return jsonify({"download_url": download_url, "expires_in": SIGNED_URL_SECONDS}), 200

@community_bp.get("/<int:asset_id>/thumbnail")
def get_asset_thumbnail(asset_id):
    asset = db.session.get(CommunityAsset, asset_id)
    if not asset or not asset.thumbnail_updated_at:
        return jsonify({"message": "No preview available."}), 404

    is_owner = session.get("user_id") == asset.user_id
    if asset.visibility == "private" and not is_owner:
        return jsonify({"message": "This is a private model."}), 403

    config = _storage_config()
    if not config:
        return jsonify({"message": "Community storage is not configured on the server."}), 503

    url = _signed_url(config, _thumbnail_path(asset), 60)
    if not url:
        return jsonify({"message": "Could not load the preview."}), 502

    try:
        image = requests.get(url, timeout=20)
    except requests.RequestException:
        return jsonify({"message": "Could not load the preview."}), 502
    if image.status_code != 200:
        return jsonify({"message": "Preview not found."}), 404

    result = Response(image.content, mimetype="image/png")
    result.headers["X-Content-Type-Options"] = "nosniff"
    # The address changes (?v=...) whenever the preview changes
    result.headers["Cache-Control"] = (
        "private, max-age=3600"
        if asset.visibility == "private"
        else "public, max-age=86400"
    )
    return result


@community_bp.put("/<int:asset_id>/thumbnail")
def update_asset_thumbnail(asset_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"message": "Please log in first."}), 401

    asset = CommunityAsset.query.filter_by(id=asset_id, user_id=user_id).first()
    if not asset:
        return jsonify({"message": "Asset not found or you do not own it."}), 404

    png_bytes = _read_thumbnail_upload()
    if not png_bytes:
        return jsonify({"message": "Send a PNG preview image under 400 KB."}), 400

    if not _storage_config():
        return jsonify({"message": "Community storage is not configured on the server."}), 503

    if not _store_thumbnail(asset, png_bytes):
        return jsonify({"message": "Could not store the preview image."}), 502

    db.session.commit()
    return jsonify({"thumbnail_url": _asset_json(asset)["thumbnail_url"]}), 200


def _favourite_response(asset_id, favourited):
    count = CommunityFavourite.query.filter_by(asset_id=asset_id).count()
    return jsonify({"favourited": favourited, "favourites_count": count}), 200


@community_bp.put("/<int:asset_id>/favourite")
def add_favourite(asset_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"message": "Please log in to save favourites."}), 401

    asset = db.session.get(CommunityAsset, asset_id)
    # Private models can only be seen (and saved) by their owner
    if not asset or (asset.visibility == "private" and asset.user_id != user_id):
        return jsonify({"message": "Model not found."}), 404

    already = CommunityFavourite.query.filter_by(
        user_id=user_id, asset_id=asset_id
    ).first()

    if not already:
        db.session.add(CommunityFavourite(user_id=user_id, asset_id=asset_id))
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()  # a double click: it is already saved

    return _favourite_response(asset_id, True)


@community_bp.delete("/<int:asset_id>/favourite")
def remove_favourite(asset_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"message": "Please log in to manage favourites."}), 401

    CommunityFavourite.query.filter_by(
        user_id=user_id, asset_id=asset_id
    ).delete(synchronize_session=False)
    db.session.commit()

    return _favourite_response(asset_id, False)


@community_bp.get("/<int:asset_id>/view-url")
def get_asset_view_url(asset_id):
    """Temporary link used by the 3D viewer pop-up. Public models are open
    to everyone and private ones to their owner. Viewing does not count as
    a download."""
    asset = db.session.get(CommunityAsset, asset_id)
    if not asset:
        return jsonify({"message": "Asset not found."}), 404

    if asset.visibility == "private" and session.get("user_id") != asset.user_id:
        return jsonify({"message": "This is a private model."}), 403

    config = _storage_config()
    if not config:
        return jsonify({"message": "Community storage is not configured on the server."}), 503

    url = _signed_url(config, asset.storage_path)
    if not url:
        return jsonify({"message": "Could not prepare the model file."}), 502

    return jsonify({
        "url": url,
        "title": asset.title,
        "file_format": asset.file_format,
        "file_size": asset.file_size,
    }), 200


@community_bp.get("/<int:asset_id>/source-url")
def get_asset_source_url(asset_id):
    """Owner-only link to the model file, used to draw its preview.
    Unlike /download, this does not add to the download counter."""
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"message": "Please log in first."}), 401

    asset = CommunityAsset.query.filter_by(id=asset_id, user_id=user_id).first()
    if not asset:
        return jsonify({"message": "Asset not found or you do not own it."}), 404

    config = _storage_config()
    if not config:
        return jsonify({"message": "Community storage is not configured on the server."}), 503

    url = _signed_url(config, asset.storage_path)
    if not url:
        return jsonify({"message": "Could not prepare the model file."}), 502

    return jsonify({
        "url": url,
        "file_format": asset.file_format,
        "file_size": asset.file_size,
    }), 200


@community_bp.get("/<int:asset_id>/edit")
def get_asset_edit_url(asset_id):
    user_id = session.get("user_id")

    if not user_id:
        return jsonify({"message": "Please log in first."}), 401

    asset = CommunityAsset.query.filter_by(
        id=asset_id,
        user_id=user_id
    ).first()

    if not asset:
        return jsonify({
            "message": "Asset not found or you do not own it."
        }), 404

    if asset.file_format.lower() != "obj":
        return jsonify({
            "message": "Direct Constructor editing currently supports OBJ files only."
        }), 400

    supabase_url = os.getenv("SUPABASE_URL")
    service_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    bucket = os.getenv("SUPABASE_BUCKET", "community-assets")

    if not supabase_url or not service_key:
        return jsonify({"message": "Storage configuration is missing."}), 500

    try:
        response = requests.post(
            f"{supabase_url}/storage/v1/object/sign/{bucket}/{asset.storage_path}",
            headers={
                "apikey": service_key,
                "Authorization": f"Bearer {service_key}",
                "Content-Type": "application/json"
            },
            json={"expiresIn": 300},
            timeout=20
        )

        if response.status_code not in (200, 201):
            return jsonify({
                "message": "Could not prepare the model for editing."
            }), 502

        result = response.json()
        signed_path = result.get("signedURL") or result.get("signedUrl")

        if not signed_path:
            return jsonify({
                "message": "Storage did not return an edit URL."
            }), 502

        if signed_path.startswith("http"):
            edit_url = signed_path
        else:
            edit_url = f"{supabase_url}/storage/v1{signed_path}"

        return jsonify({
            "edit_url": edit_url,
            "asset_id": asset.id,
            "title": asset.title,
            "file_format": asset.file_format
        }), 200

    except requests.RequestException:
        return jsonify({
            "message": "Unable to connect to model storage."
        }), 502

@community_bp.put("/<int:asset_id>/file")
def update_community_asset_file(asset_id):
    user_id = session.get("user_id")

    if not user_id:
        return jsonify({"message": "Please log in first."}), 401

    asset = CommunityAsset.query.filter_by(
        id=asset_id,
        user_id=user_id
    ).first()

    if not asset:
        return jsonify({"message": "Asset not found or you do not own it."}), 404

    if asset.file_format.lower() != "obj":
        return jsonify({"message": "Only OBJ models can be edited in Constructor."}), 400

    uploaded_file = request.files.get("file")

    if not uploaded_file or not uploaded_file.filename:
        return jsonify({"message": "Please select an OBJ file."}), 400

    filename = secure_filename(uploaded_file.filename)

    if not filename.lower().endswith(".obj"):
        return jsonify({"message": "Please upload an OBJ file."}), 400

    file_data = uploaded_file.read(50 * 1024 * 1024 + 1)

    if not file_data:
        return jsonify({"message": "The selected file is empty."}), 400

    if len(file_data) > 50 * 1024 * 1024:
        return jsonify({"message": "File exceeds the 50 MB limit."}), 400

    # Only block when the new version is BIGGER and would pass the limit,
    # so a user at the limit can still save a same-size or smaller edit.
    old_size = asset.file_size or 0
    if len(file_data) > old_size:
        limit = _storage_limit_bytes()
        used_by_others = _storage_used_bytes(user_id) - old_size
        if used_by_others + len(file_data) > limit:
            return jsonify({
                "message": (
                    f"Not enough storage to save this version. The limit is "
                    f"{_megabytes(limit)}. Delete a model or reduce the "
                    "model size."
                )
            }), 413

    supabase_url = os.getenv("SUPABASE_URL")
    service_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    bucket = os.getenv("SUPABASE_BUCKET", "community-assets")

    if not supabase_url or not service_key:
        return jsonify({"message": "Storage configuration is missing."}), 500

    try:
        response = requests.put(
            f"{supabase_url}/storage/v1/object/{bucket}/{asset.storage_path}",
            headers={
                "apikey": service_key,
                "Authorization": f"Bearer {service_key}",
                "Content-Type": "application/octet-stream",
                "x-upsert": "true"
            },
            data=file_data,
            timeout=60
        )

        if response.status_code not in (200, 201):
            current_app.logger.error(
                "Community model replacement failed: %s",
                response.text
            )
            return jsonify({
                "message": "Could not replace the model in cloud storage."
            }), 502

        asset.file_size = len(file_data)
        asset.original_filename = filename
        # The old preview no longer matches the model. It is redrawn the
        # next time the owner opens the Community page.
        asset.thumbnail_updated_at = None

        db.session.commit()

        return jsonify({
            "message": "Community model updated successfully.",
            "asset_id": asset.id,
            "file_size": asset.file_size,
            "original_filename": asset.original_filename
        }), 200

    except requests.RequestException:
        return jsonify({
            "message": "Unable to connect to cloud storage."
        }), 502

    except Exception:
        db.session.rollback()
        current_app.logger.exception("Community model update failed")
        return jsonify({
            "message": "Could not save the updated model details."
        }), 500

@community_bp.delete("/<int:asset_id>")
def delete_community_asset(asset_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"message": "Please log in to delete a community asset."}), 401

    asset = CommunityAsset.query.filter_by(id=asset_id, user_id=user_id).first()
    if not asset:
        return jsonify({"message": "Asset not found or you do not own it."}), 404

    config = _storage_config()
    if not config:
        return jsonify({"message": "Community storage is not configured on the server."}), 503

    project_url, service_key, bucket = config
    try:
        response = requests.delete(
            f"{project_url}/storage/v1/object/{bucket}",
            headers=_storage_headers(service_key, "application/json"),
            json={"prefixes": _asset_storage_paths(asset)},
            timeout=30,
        )
    except requests.RequestException:
        current_app.logger.exception("Supabase delete request failed.")
        return jsonify({"message": "Could not reach cloud storage. Asset was not deleted."}), 502

    if response.status_code not in (200, 204):
        current_app.logger.error("Supabase delete failed: %s", _storage_error(response))
        return jsonify({"message": "Cloud storage could not delete this file."}), 502

    CommunityFavourite.query.filter_by(
        asset_id=asset.id
    ).delete(synchronize_session=False)

    db.session.delete(asset)
    db.session.commit()
    return jsonify({"message": "Community asset deleted successfully."}), 200


@community_bp.put("/<int:asset_id>")
def update_community_asset(asset_id):
    user_id = session.get("user_id")

    if not user_id:
        return jsonify({
            "message": "Please log in to edit a community asset."
        }), 401

    asset = CommunityAsset.query.filter_by(
        id=asset_id,
        user_id=user_id
    ).first()

    if not asset:
        return jsonify({
            "message": "Asset not found or you do not own it."
        }), 404

    data = request.get_json(silent=True) or {}

    title = str(data.get("title", asset.title)).strip()
    description = str(
        data.get("description", asset.description or "")
    ).strip()
    category = str(
        data.get("category", asset.category or "Other")
    ).strip()
    visibility = str(
        data.get("visibility", asset.visibility)
    ).strip().lower()

    if not title:
        return jsonify({"message": "Title is required."}), 400

    if len(title) > 160 or len(description) > 1000 or len(category) > 60:
        return jsonify({"message": "One or more fields are too long."}), 400

    if visibility not in ("public", "private"):
        return jsonify({"message": "Invalid visibility selection."}), 400

    asset.title = title
    asset.description = description or None
    asset.category = category or "Other"
    asset.visibility = visibility

    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Community asset update failed.")
        return jsonify({"message": "Could not update asset details."}), 500

    return jsonify({
        "message": "Community asset details updated successfully.",
        "asset": _asset_json(asset)
    }), 200

