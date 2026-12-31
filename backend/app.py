import os
from pathlib import Path

from flask import Flask, send_from_directory
from flask_cors import CORS

from backend.extensions import db
from backend.routes.auth import auth_bp
from backend.models.project import Project
from backend.routes.project import projects_bp
from backend.models.user import User
from backend.models.community_asset import CommunityAsset
from backend.models.community_favourite import CommunityFavourite
from backend.models.email_change import EmailChangeRequest
from backend.routes.community import community_bp
from dotenv import load_dotenv
from backend.routes.profile import profile_bp
from backend.models.password_reset import PasswordResetToken
from backend.routes.password_reset import password_reset_bp
from backend.routes.health import health_bp


def create_app():
    app = Flask(__name__)

    # -----------------------------
    # Application configuration
    # -----------------------------

    app.config["SECRET_KEY"] = os.getenv(
        "SECRET_KEY",
        "dev-secret-key-change-this"
    )

    # -----------------------------
    # Neon PostgreSQL Database
    # -----------------------------
    load_dotenv()
    DATABASE_URL = os.getenv("DATABASE_URL")

    if not DATABASE_URL:
        raise RuntimeError(
            "DATABASE_URL environment variable is not configured."
        )

    # PostgreSQL URL compatibility
    if DATABASE_URL.startswith("postgres://"):
        DATABASE_URL = DATABASE_URL.replace(
            "postgres://",
            "postgresql://",
            1
        )

    app.config["SQLALCHEMY_DATABASE_URI"] = DATABASE_URL
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024

    # -----------------------------
    # Initialize extensions
    # -----------------------------

    db.init_app(app)

    CORS(
        app,
        supports_credentials=True
    )

    # -----------------------------
    # Register API routes
    # -----------------------------

    app.register_blueprint(auth_bp)
    app.register_blueprint(projects_bp)
    app.register_blueprint(community_bp)
    app.register_blueprint(profile_bp)
    app.register_blueprint(password_reset_bp)
    app.register_blueprint(health_bp)

    # -----------------------------
    # Frontend files
    # -----------------------------

    # app.py is located in the project root
    PROJECT_ROOT = Path(__file__).resolve().parent.parent

    @app.route("/")
    def home():
        return send_from_directory(
            PROJECT_ROOT,
            "index.html"
        )

    @app.route("/index.html")
    def index_page():
        return send_from_directory(
            PROJECT_ROOT,
            "index.html"
        )

    @app.route("/login.html")
    def login_page():
        return send_from_directory(
            PROJECT_ROOT,
            "login.html"
        )

    @app.route("/signup.html")
    def signup_page():
        return send_from_directory(
            PROJECT_ROOT,
            "signup.html"
        )

    @app.route("/forgot-password.html")
    def forgot_password_page():
        return send_from_directory(
            PROJECT_ROOT,
            "forgot-password.html"
        )

    @app.route("/reset-password.html")
    def reset_password_page():
        return send_from_directory(
            PROJECT_ROOT,
            "reset-password.html"
        )

    @app.route("/AetherForge.html")
    def aether_forge():
        return send_from_directory(
            PROJECT_ROOT,
            "AetherForge.html"
        )

    @app.route("/projects.html")
    def projects_page():
        return send_from_directory(
            PROJECT_ROOT,
            "projects.html"
    )

    @app.route("/contact.html")
    def contact_page():
        return send_from_directory(
            PROJECT_ROOT,
            "contact.html"
        )

    @app.route("/community.html")
    def community_page():
      return send_from_directory(
          PROJECT_ROOT,
          "community.html"
    )

    @app.route("/profile.html")
    def profile_page():
        return send_from_directory(
            PROJECT_ROOT,
            "profile.html"
        )

    @app.route("/logo.png")
    def logo():
        return send_from_directory(
            PROJECT_ROOT,
            "logo.png"
        )

    @app.route("/logo.svg")
    def logo_svg():
        return send_from_directory(
            PROJECT_ROOT,
            "logo.svg"
        )

    @app.route("/theme.css")
    def theme_css():
        return send_from_directory(
            PROJECT_ROOT,
            "theme.css"
        )

    @app.route("/theme.js")
    def theme_js():
        return send_from_directory(
            PROJECT_ROOT,
            "theme.js"
        )

    @app.route("/thumbnail.js")
    def thumbnail_js():
        return send_from_directory(
            PROJECT_ROOT,
            "thumbnail.js"
        )
    @app.route("/viewer.js")
    def viewer_js():
        return send_from_directory(
            PROJECT_ROOT,
            "viewer.js"
        )

    @app.route("/editor-theme.css")
    def editor_theme_css():
        return send_from_directory(
            PROJECT_ROOT,
            "editor-theme.css"
        )

    @app.route("/settings.html")
    def settings_page():
        return send_from_directory(
            PROJECT_ROOT,
            "settings.html"
        )

    @app.route("/settings.js")
    def settings_js():
        return send_from_directory(
            PROJECT_ROOT,
            "settings.js"
        )

    # -----------------------------
    # Create database tables
    # -----------------------------


    # -----------------------------
    # Create database tables
    # -----------------------------

    with app.app_context():

        db.create_all()

        from sqlalchemy import inspect, text

        inspector = inspect(db.engine)

        # Add project_data column if it does not exist
        if "projects" in inspector.get_table_names():

            columns = [
                column["name"]
                for column in inspector.get_columns("projects")
            ]

            if "project_data" not in columns:

                with db.engine.begin() as connection:
                    connection.execute(
                        text(
                            "ALTER TABLE projects "
                            "ADD COLUMN project_data JSON"
                        )
                    )

        # Add Google Login columns to existing users table
        inspector = inspect(db.engine)

        if "users" in inspector.get_table_names():

            user_columns = [
                column["name"]
                for column in inspector.get_columns("users")
            ]

            with db.engine.begin() as connection:

                if "email" not in user_columns:
                    connection.execute(
                        text(
                            "ALTER TABLE users "
                            "ADD COLUMN email VARCHAR(255)"
                        )
                    )

                if "google_id" not in user_columns:
                    connection.execute(
                        text(
                            "ALTER TABLE users "
                            "ADD COLUMN google_id VARCHAR(255)"
                        )
                    )

                # Optional profile fields
                if "display_name" not in user_columns:
                    connection.execute(
                        text(
                            "ALTER TABLE users "
                            "ADD COLUMN display_name VARCHAR(50)"
                        )
                    )

                if "bio" not in user_columns:
                    connection.execute(
                        text(
                            "ALTER TABLE users "
                            "ADD COLUMN bio VARCHAR(160)"
                        )
                    )

                # Member-since date for the profile page.
                # Existing accounts have no real signup date, so they are
                # backfilled with the moment this migration first runs.
                if "created_at" not in user_columns:
                    connection.execute(
                        text(
                            "ALTER TABLE users "
                            "ADD COLUMN created_at TIMESTAMP"
                        )
                    )

                connection.execute(
                    text(
                        "UPDATE users SET created_at = CURRENT_TIMESTAMP "
                        "WHERE created_at IS NULL"
                    )
                )

                # Ensure Google accounts and emails are unique
                connection.execute(
                    text(
                        "CREATE UNIQUE INDEX IF NOT EXISTS "
                        "ix_users_email_unique ON users (email)"
                    )
                )

                connection.execute(
                    text(
                        "CREATE UNIQUE INDEX IF NOT EXISTS "
                        "ix_users_google_id_unique ON users (google_id)"
                    )
                )
                        # Marker for 3D preview images on community models
        inspector = inspect(db.engine)

        if "community_assets" in inspector.get_table_names():

            asset_columns = [
                column["name"]
                for column in inspector.get_columns("community_assets")
            ]

            if "thumbnail_updated_at" not in asset_columns:
                with db.engine.begin() as connection:
                    connection.execute(
                        text(
                            "ALTER TABLE community_assets "
                            "ADD COLUMN thumbnail_updated_at TIMESTAMP"
                        )
                    )

    return app

# -----------------------------
# Create Flask application
# -----------------------------

app = create_app()


# -----------------------------
# Local development
# -----------------------------

if __name__ == "__main__":

    app.run(
        host="0.0.0.0",
        port=int(os.getenv("PORT", 5000)),
        debug=True
    )
