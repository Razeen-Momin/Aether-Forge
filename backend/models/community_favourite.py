from datetime import datetime

from backend.extensions import db


class CommunityFavourite(db.Model):
    """One row means: this user saved this model to their favourites."""

    __tablename__ = "community_favourites"

    id = db.Column(db.Integer, primary_key=True)

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False,
        index=True
    )

    asset_id = db.Column(
        db.Integer,
        db.ForeignKey("community_assets.id"),
        nullable=False,
        index=True
    )

    created_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow
    )

    # A user can favourite a model only once
    __table_args__ = (
        db.UniqueConstraint(
            "user_id",
            "asset_id",
            name="uq_favourite_user_asset"
        ),
    )
