import hmac
import secrets
from flask import Flask, abort, request, session
from werkzeug.middleware.proxy_fix import ProxyFix
from config import Config
from app.models import close_db, get_db, get_event_settings, init_db
from app.sms import is_sms_configured


def generate_csrf_token() -> str:
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def create_app(config_class=Config) -> Flask:
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config.from_object(config_class)
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    app.teardown_appcontext(close_db)
    init_db(app)

    app.jinja_env.globals["csrf_token"] = generate_csrf_token

    @app.before_request
    def csrf_protect():
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            session_token = session.get("_csrf_token")
            submitted_token = (
                request.headers.get("X-CSRF-Token")
                or request.form.get("csrf_token")
                or (request.get_json(silent=True) or {}).get("csrf_token")
            )
            if not session_token or not submitted_token or not hmac.compare_digest(
                str(session_token), str(submitted_token)
            ):
                abort(403, description="Invalid or missing CSRF token.")

    @app.context_processor
    def inject_global_context():
        db = get_db()
        settings = get_event_settings(db)
        audience_id = session.get("audience_id")
        audience_account = None
        if audience_id:
            row = db.execute(
                "SELECT id, mobile_masked, display_label, auth_mode FROM audience_accounts WHERE id = ?",
                (audience_id,),
            ).fetchone()
            if row:
                audience_account = dict(row)
            else:
                session.pop("audience_id", None)

        total_teams = db.execute("SELECT COUNT(*) FROM teams").fetchone()[0]
        total_members = db.execute("SELECT COUNT(*) FROM team_members").fetchone()[0]

        return {
            "event_settings": settings,
            "is_organiser": bool(session.get("organiser_id")),
            "audience_account": audience_account,
            "sms_configured": is_sms_configured(),
            "total_teams": total_teams,
            "total_members": total_members,
            "total_criteria": total_members * 5,
        }

    from app.routes import bp

    app.register_blueprint(bp)

    return app
