import csv
from datetime import datetime, timedelta, timezone
from functools import wraps
import io
import secrets
from flask import (
    Blueprint,
    Response,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from app.models import (
    CRITERIA,
    CRITERIA_KEYS,
    get_db,
    get_event_settings,
    get_teams_with_members,
    hash_mobile,
    mask_mobile,
    normalize_mobile,
    reset_event_data,
    utc_now_iso,
)
from app.scoring import calculate_event_results
from app.sms import is_sms_configured, send_otp_sms


bp = Blueprint("main", __name__)


def _wants_json() -> bool:
    return request.path.startswith("/api/") or request.is_json


def organiser_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        org_id = session.get("organiser_id")
        if not org_id:
            if _wants_json():
                return jsonify({"error": "Organiser authentication required."}), 401
            flash("Please sign in as the event organiser.", "warning")
            return redirect(url_for("main.organiser_login"))
        db = get_db()
        org = db.execute("SELECT id FROM organisers WHERE id = ?", (org_id,)).fetchone()
        if not org:
            session.pop("organiser_id", None)
            if _wants_json():
                return jsonify({"error": "Invalid organiser session."}), 401
            return redirect(url_for("main.organiser_login"))
        return view(*args, **kwargs)

    return wrapped


def audience_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        aud_id = session.get("audience_id")
        if not aud_id:
            if _wants_json():
                return jsonify({"error": "Audience login required."}), 401
            flash("Please log in with your mobile number to vote.", "info")
            return redirect(url_for("main.audience_login"))
        db = get_db()
        aud = db.execute(
            "SELECT id, verified FROM audience_accounts WHERE id = ?", (aud_id,)
        ).fetchone()
        if not aud or aud["verified"] != 1:
            session.pop("audience_id", None)
            if _wants_json():
                return jsonify({"error": "Audience verification required."}), 401
            return redirect(url_for("main.audience_login"))
        return view(*args, **kwargs)

    return wrapped


# ---------------------------------------------------------------------------
# PAGE 1: HOME & PAGE 2: TEAM DIRECTORY
# ---------------------------------------------------------------------------

@bp.route("/")
def index():
    db = get_db()
    settings = get_event_settings(db)
    teams = get_teams_with_members(db, order_by="presentation_order")
    submitted_count = db.execute(
        "SELECT COUNT(*) FROM ballots WHERE status = 'submitted'"
    ).fetchone()[0]
    registered_count = db.execute(
        "SELECT COUNT(*) FROM audience_accounts WHERE verified = 1"
    ).fetchone()[0]
    current_team = next(
        (t for t in teams if t["id"] == settings.get("current_team_id")),
        teams[0] if teams else None,
    )
    return render_template(
        "index.html",
        teams=teams,
        current_team=current_team,
        submitted_count=submitted_count,
        registered_count=registered_count,
    )


@bp.route("/teams")
def team_directory():
    db = get_db()
    teams = get_teams_with_members(db, order_by="presentation_order")
    settings = get_event_settings(db)
    return render_template("teams.html", teams=teams, settings=settings)


# ---------------------------------------------------------------------------
# PAGE 3: AUDIENCE LOGIN (MOBILE NUMBER + OPTIONAL OTP / DEMO MODE)
# ---------------------------------------------------------------------------

@bp.route("/login", methods=["GET", "POST"])
def audience_login():
    if session.get("audience_id"):
        return redirect(url_for("main.vote_page"))

    sms_active = is_sms_configured()

    if request.method == "POST":
        raw_mobile = request.form.get("mobile", "")
        display_label = (request.form.get("display_label", "") or "").strip()[:40]
        normalized = normalize_mobile(raw_mobile)
        if not normalized:
            flash("Please enter a valid 10 to 15 digit mobile number.", "error")
            return render_template("login.html", sms_active=sms_active), 400

        m_hash = hash_mobile(normalized)
        m_masked = mask_mobile(normalized)
        now = utc_now_iso()
        db = get_db()

        existing = db.execute(
            "SELECT * FROM audience_accounts WHERE mobile_hash = ?", (m_hash,)
        ).fetchone()

        if not sms_active:
            # Demo Login Mode (explicitly labelled; prevents duplicates via mobile_hash)
            if existing:
                account_id = existing["id"]
                new_label = display_label or existing["display_label"]
                db.execute(
                    """
                    UPDATE audience_accounts
                    SET display_label = ?, verified = 1, last_login_at = ?
                    WHERE id = ?
                    """,
                    (new_label, now, account_id),
                )
            else:
                total_aud = db.execute("SELECT COUNT(*) FROM audience_accounts").fetchone()[0]
                label = display_label or f"Audience #{total_aud + 1}"
                cur = db.execute(
                    """
                    INSERT INTO audience_accounts (
                        mobile_hash, mobile_masked, display_label, auth_mode,
                        verified, created_at, last_login_at
                    ) VALUES (?, ?, ?, 'demo', 1, ?, ?)
                    """,
                    (m_hash, m_masked, label, now, now),
                )
                account_id = cur.lastrowid

            # Ensure single ballot exists for this audience account
            db.execute(
                """
                INSERT OR IGNORE INTO ballots (audience_id, status, updated_at)
                VALUES (?, 'draft', ?)
                """,
                (account_id, now),
            )
            db.commit()

            session.pop("pending_audience_id", None)
            session["audience_id"] = account_id
            flash("Signed in under Demo Login Mode. Your ballot is private and linked to this number.", "success")
            return redirect(url_for("main.vote_page"))

        # Real SMS OTP Mode
        otp_code = f"{secrets.randbelow(1000000):06d}"
        otp_hash = generate_password_hash(otp_code)
        expires_at = (datetime.now(timezone.utc) + timedelta(minutes=5)).replace(microsecond=0).isoformat()

        if existing:
            account_id = existing["id"]
            new_label = display_label or existing["display_label"]
            db.execute(
                """
                UPDATE audience_accounts
                SET display_label = ?, auth_mode = 'otp', otp_code_hash = ?,
                    otp_expires_at = ?, otp_attempts = 0
                WHERE id = ?
                """,
                (new_label, otp_hash, expires_at, account_id),
            )
        else:
            total_aud = db.execute("SELECT COUNT(*) FROM audience_accounts").fetchone()[0]
            label = display_label or f"Audience #{total_aud + 1}"
            cur = db.execute(
                """
                INSERT INTO audience_accounts (
                    mobile_hash, mobile_masked, display_label, auth_mode,
                    verified, otp_code_hash, otp_expires_at, otp_attempts, created_at
                ) VALUES (?, ?, ?, 'otp', 0, ?, ?, 0, ?)
                """,
                (m_hash, m_masked, label, otp_hash, expires_at, now),
            )
            account_id = cur.lastrowid

        db.commit()

        sent_ok, sent_msg = send_otp_sms(normalized, otp_code)
        if not sent_ok:
            flash(f"Could not send OTP SMS: {sent_msg}", "error")
            return render_template("login.html", sms_active=sms_active), 502

        session["pending_audience_id"] = account_id
        flash(f"A 6-digit verification code has been sent to {m_masked}.", "info")
        return redirect(url_for("main.audience_verify_otp"))

    return render_template("login.html", sms_active=sms_active)


@bp.route("/login/verify", methods=["GET", "POST"])
def audience_verify_otp():
    if not is_sms_configured():
        return redirect(url_for("main.audience_login"))

    pending_id = session.get("pending_audience_id")
    if not pending_id:
        flash("Please enter your mobile number first.", "warning")
        return redirect(url_for("main.audience_login"))

    db = get_db()
    account = db.execute(
        "SELECT * FROM audience_accounts WHERE id = ?", (pending_id,)
    ).fetchone()
    if not account:
        session.pop("pending_audience_id", None)
        return redirect(url_for("main.audience_login"))

    if request.method == "POST":
        code = (request.form.get("otp_code") or "").strip()
        if account["otp_attempts"] >= 5:
            flash("Too many failed attempts. Please request a new OTP.", "error")
            session.pop("pending_audience_id", None)
            return redirect(url_for("main.audience_login"))

        expires_at = account["otp_expires_at"]
        if not expires_at or datetime.fromisoformat(expires_at) < datetime.now(timezone.utc):
            flash("Verification code expired. Please request a new OTP.", "error")
            session.pop("pending_audience_id", None)
            return redirect(url_for("main.audience_login"))

        if not code or not account["otp_code_hash"] or not check_password_hash(account["otp_code_hash"], code):
            db.execute(
                "UPDATE audience_accounts SET otp_attempts = otp_attempts + 1 WHERE id = ?",
                (pending_id,),
            )
            db.commit()
            flash("Invalid verification code. Please try again.", "error")
            return render_template("verify_otp.html", masked_mobile=account["mobile_masked"]), 400

        now = utc_now_iso()
        db.execute(
            """
            UPDATE audience_accounts
            SET verified = 1, otp_code_hash = NULL, otp_expires_at = NULL,
                otp_attempts = 0, last_login_at = ?
            WHERE id = ?
            """,
            (now, pending_id),
        )
        db.execute(
            """
            INSERT OR IGNORE INTO ballots (audience_id, status, updated_at)
            VALUES (?, 'draft', ?)
            """,
            (pending_id, now),
        )
        db.commit()

        session.pop("pending_audience_id", None)
        session["audience_id"] = pending_id
        flash("Mobile number verified! Welcome to CLASS ARENA.", "success")
        return redirect(url_for("main.vote_page"))

    return render_template("verify_otp.html", masked_mobile=account["mobile_masked"])


@bp.route("/logout", methods=["POST"])
def audience_logout():
    session.pop("audience_id", None)
    session.pop("pending_audience_id", None)
    flash("You have been signed out.", "info")
    return redirect(url_for("main.index"))


# ---------------------------------------------------------------------------
# PAGE 4: AUDIENCE VOTING (ALL 36 MEMBERS x 5 CRITERIA = 180 STAR RATINGS)
# ---------------------------------------------------------------------------

def _get_or_create_ballot(db, audience_id: int) -> dict:
    ballot = db.execute(
        "SELECT * FROM ballots WHERE audience_id = ?", (audience_id,)
    ).fetchone()
    if not ballot:
        now = utc_now_iso()
        cur = db.execute(
            "INSERT INTO ballots (audience_id, status, updated_at) VALUES (?, 'draft', ?)",
            (audience_id, now),
        )
        db.commit()
        ballot = db.execute("SELECT * FROM ballots WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(ballot)


def _get_ratings_map(db, ballot_id: int) -> dict[int, dict]:
    rows = db.execute("SELECT * FROM ratings WHERE ballot_id = ?", (ballot_id,)).fetchall()
    result = {}
    for r in rows:
        result[r["member_id"]] = {key: r[key] for key in CRITERIA_KEYS}
    return result


def _compute_ballot_progress(db, ballot_id: int) -> dict:
    total_members = db.execute("SELECT COUNT(*) FROM team_members").fetchone()[0]
    rows = db.execute("SELECT * FROM ratings WHERE ballot_id = ?", (ballot_id,)).fetchall()
    rated_members = 0
    rated_criteria = 0
    for r in rows:
        vals = [r[k] for k in CRITERIA_KEYS]
        non_null = sum(1 for v in vals if v is not None)
        rated_criteria += non_null
        if non_null == len(CRITERIA_KEYS):
            rated_members += 1
    return {
        "rated_members": rated_members,
        "total_members": total_members,
        "rated_criteria": rated_criteria,
        "total_criteria": total_members * len(CRITERIA_KEYS),
    }


def _apply_ratings_payload(
    db, ballot_id: int, ratings_payload: dict
) -> tuple[bool, str | None, int]:
    if not isinstance(ratings_payload, dict):
        return False, "Ratings payload must be an object keyed by member ID.", 400

    member_rows = db.execute(
        """
        SELECT tm.id, tm.team_id, t.name AS team_name, t.voting_enabled
        FROM team_members tm
        INNER JOIN teams t ON t.id = tm.team_id
        """
    ).fetchall()
    member_meta = {row["id"]: dict(row) for row in member_rows}
    existing_map = _get_ratings_map(db, ballot_id)
    now = utc_now_iso()

    for raw_member_id, criteria_dict in ratings_payload.items():
        try:
            member_id = int(raw_member_id)
        except (TypeError, ValueError):
            return False, f"Invalid member ID: {raw_member_id}", 400

        if member_id not in member_meta:
            return False, f"Unknown member ID: {member_id}", 400

        if not isinstance(criteria_dict, dict):
            return False, f"Invalid criteria format for member {member_id}", 400

        cleaned = {}
        for key in CRITERIA_KEYS:
            val = criteria_dict.get(key)
            if val is None or val == "":
                cleaned[key] = None
            else:
                if isinstance(val, bool):
                    return False, f"Invalid rating value for {key}", 400
                try:
                    ival = int(val)
                except (TypeError, ValueError):
                    return False, f"Invalid rating value for {key}", 400
                if ival < 1 or ival > 5:
                    return False, f"Rating for {key} must be between 1 and 5.", 400
                cleaned[key] = ival

        meta = member_meta[member_id]
        existing_vals = existing_map.get(member_id) or {k: None for k in CRITERIA_KEYS}
        if meta["voting_enabled"] != 1:
            if any(cleaned[k] != existing_vals.get(k) for k in CRITERIA_KEYS):
                return (
                    False,
                    f"Voting is currently OFF for {meta['team_name']}. Ratings for this team cannot be added or modified.",
                    403,
                )
            continue

        db.execute(
            """
            INSERT INTO ratings (
                ballot_id, member_id, confidence, communication,
                content_knowledge, presentation_skills, overall_performance, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(ballot_id, member_id) DO UPDATE SET
                confidence = excluded.confidence,
                communication = excluded.communication,
                content_knowledge = excluded.content_knowledge,
                presentation_skills = excluded.presentation_skills,
                overall_performance = excluded.overall_performance,
                updated_at = excluded.updated_at
            """,
            (
                ballot_id,
                member_id,
                cleaned["confidence"],
                cleaned["communication"],
                cleaned["content_knowledge"],
                cleaned["presentation_skills"],
                cleaned["overall_performance"],
                now,
            ),
        )

    db.execute("UPDATE ballots SET updated_at = ? WHERE id = ?", (now, ballot_id))
    return True, None, 200


@bp.route("/vote")
@audience_required
def vote_page():
    db = get_db()
    settings = get_event_settings(db)
    teams = get_teams_with_members(db, order_by="presentation_order")
    ballot = _get_or_create_ballot(db, session["audience_id"])
    ratings_map = _get_ratings_map(db, ballot["id"])
    progress = _compute_ballot_progress(db, ballot["id"])

    is_editable = (
        settings["voting_status"] == "open" and ballot["status"] == "draft"
    )

    return render_template(
        "vote.html",
        teams=teams,
        criteria=CRITERIA,
        ballot=ballot,
        ratings_map=ratings_map,
        progress=progress,
        settings=settings,
        is_editable=is_editable,
    )


@bp.route("/api/vote/draft", methods=["POST"])
@audience_required
def api_save_draft():
    db = get_db()
    settings = get_event_settings(db)
    if settings["voting_status"] != "open":
        return jsonify({"error": "Voting is not currently open."}), 403

    ballot = _get_or_create_ballot(db, session["audience_id"])
    if ballot["status"] == "submitted":
        return jsonify({"error": "Your ballot has already been submitted and locked."}), 409

    data = request.get_json(silent=True) or {}
    ratings_payload = data.get("ratings", {})
    ok, err, code = _apply_ratings_payload(db, ballot["id"], ratings_payload)
    if not ok:
        db.rollback()
        return jsonify({"error": err}), code

    db.commit()
    progress = _compute_ballot_progress(db, ballot["id"])
    return jsonify({"ok": True, "status": "draft", "progress": progress})


@bp.route("/api/vote/submit", methods=["POST"])
@audience_required
def api_submit_ballot():
    db = get_db()
    settings = get_event_settings(db)
    if settings["voting_status"] != "open":
        return jsonify({"error": "Voting is closed or has not started yet."}), 403

    ballot = _get_or_create_ballot(db, session["audience_id"])
    if ballot["status"] == "submitted":
        return jsonify({"error": "Duplicate submission blocked: your ballot is already submitted."}), 409

    data = request.get_json(silent=True) or {}
    if "ratings" in data and isinstance(data["ratings"], dict):
        ok, err, code = _apply_ratings_payload(db, ballot["id"], data["ratings"])
        if not ok:
            db.rollback()
            return jsonify({"error": err}), code
        db.commit()

    # Strictly enforce all 36 members x 5 criteria = 180 ratings
    all_members = db.execute(
        """
        SELECT tm.id, tm.name, t.name AS team_name
        FROM team_members tm
        INNER JOIN teams t ON t.id = tm.team_id
        ORDER BY t.presentation_order ASC, tm.member_slot ASC
        """
    ).fetchall()
    ratings_map = _get_ratings_map(db, ballot["id"])

    missing_members = []
    for m in all_members:
        r = ratings_map.get(m["id"])
        if not r or any(r.get(k) not in (1, 2, 3, 4, 5) for k in CRITERIA_KEYS):
            missing_members.append(
                {
                    "member_id": m["id"],
                    "member_name": m["name"],
                    "team_name": m["team_name"],
                }
            )

    if missing_members:
        return (
            jsonify(
                {
                    "error": f"Please rate all {len(all_members)} members across all 5 criteria before submitting ({len(missing_members)} incomplete).",
                    "missing_count": len(missing_members),
                    "missing_members": missing_members[:10],
                }
            ),
            400,
        )

    now = utc_now_iso()
    cur = db.execute(
        """
        UPDATE ballots
        SET status = 'submitted', submitted_at = ?, updated_at = ?
        WHERE id = ? AND status = 'draft'
        """,
        (now, now, ballot["id"]),
    )
    if cur.rowcount != 1:
        db.rollback()
        return jsonify({"error": "Ballot was already submitted."}), 409

    db.commit()
    progress = _compute_ballot_progress(db, ballot["id"])
    return jsonify(
        {
            "ok": True,
            "status": "submitted",
            "submitted_at": now,
            "progress": progress,
        }
    )


# ---------------------------------------------------------------------------
# PAGE 6: LIVE PRESENTATION MODE
# ---------------------------------------------------------------------------

def _build_live_payload(db) -> dict:
    settings = get_event_settings(db)
    teams = get_teams_with_members(db, order_by="presentation_order")
    current_team = next(
        (t for t in teams if t["id"] == settings.get("current_team_id")),
        teams[0] if teams else None,
    )
    current_index = 1
    if current_team:
        for idx, t in enumerate(teams, start=1):
            if t["id"] == current_team["id"]:
                current_index = idx
                break

    submitted_count = db.execute(
        "SELECT COUNT(*) FROM ballots WHERE status = 'submitted'"
    ).fetchone()[0]

    return {
        "event_title": settings["event_title"],
        "event_subtitle": settings["event_subtitle"],
        "event_date": settings["event_date"],
        "event_venue": settings["event_venue"],
        "voting_status": settings["voting_status"],
        "results_published": bool(settings["results_published"]),
        "winner_announced": bool(settings["winner_announced"]),
        "current_team": current_team,
        "current_position": current_index,
        "total_teams": len(teams),
        "submitted_ballots": submitted_count,
    }


@bp.route("/live")
def live_presentation():
    db = get_db()
    live_data = _build_live_payload(db)
    teams = get_teams_with_members(db, order_by="presentation_order")
    return render_template("live.html", live=live_data, teams=teams)


@bp.route("/api/live-status")
def api_live_status():
    db = get_db()
    return jsonify(_build_live_payload(db))


@bp.route("/api/voting-status")
def api_voting_status():
    db = get_db()
    settings = get_event_settings(db)
    teams = db.execute(
        "SELECT id, team_number, name, voting_enabled FROM teams ORDER BY presentation_order ASC"
    ).fetchall()
    return jsonify(
        {
            "voting_status": settings["voting_status"],
            "teams": [
                {
                    "id": t["id"],
                    "team_number": t["team_number"],
                    "name": t["name"],
                    "voting_enabled": bool(t["voting_enabled"]),
                }
                for t in teams
            ],
        }
    )


# ---------------------------------------------------------------------------
# PAGE 7 & 8: RESULTS AND LEADERBOARD
# ---------------------------------------------------------------------------

@bp.route("/results")
def results_page():
    db = get_db()
    settings = get_event_settings(db)
    is_published = (
        settings["results_published"] == 1 and settings["voting_status"] == "closed"
    )
    results = calculate_event_results(db) if is_published else None
    return render_template(
        "results.html",
        is_published=is_published,
        results=results,
        settings=settings,
    )


@bp.route("/api/results")
def api_results():
    db = get_db()
    settings = get_event_settings(db)
    if settings["voting_status"] != "closed" or settings["results_published"] != 1:
        return (
            jsonify(
                {
                    "error": "Results are locked until voting closes and the organiser publishes them."
                }
            ),
            403,
        )
    return jsonify(calculate_event_results(db))


# ---------------------------------------------------------------------------
# PAGE 9: WINNER ANNOUNCEMENT (CINEMATIC REVEAL)
# ---------------------------------------------------------------------------

@bp.route("/winner")
def winner_page():
    db = get_db()
    settings = get_event_settings(db)
    is_revealed = (
        settings["winner_announced"] == 1
        and settings["results_published"] == 1
        and settings["voting_status"] == "closed"
    )
    results = calculate_event_results(db) if is_revealed else None
    valid_ballots = db.execute(
        "SELECT COUNT(*) FROM ballots WHERE status = 'submitted'"
    ).fetchone()[0]
    can_organiser_reveal = (
        bool(session.get("organiser_id"))
        and settings["voting_status"] == "closed"
        and valid_ballots > 0
    )
    return render_template(
        "winner.html",
        is_revealed=is_revealed,
        results=results,
        settings=settings,
        valid_ballots=valid_ballots,
        can_organiser_reveal=can_organiser_reveal,
    )


@bp.route("/api/winner-status")
def api_winner_status():
    db = get_db()
    settings = get_event_settings(db)
    is_revealed = (
        settings["winner_announced"] == 1
        and settings["results_published"] == 1
        and settings["voting_status"] == "closed"
    )
    payload = {
        "winner_announced": is_revealed,
        "results_published": bool(settings["results_published"]),
        "voting_status": settings["voting_status"],
    }
    if is_revealed:
        results = calculate_event_results(db)
        payload["winners"] = results["winners"]
        payload["has_tie_for_first"] = results["has_tie_for_first"]
        payload["valid_ballots"] = results["valid_ballots"]
    return jsonify(payload)


@bp.route("/organiser/announce-winner", methods=["POST"])
@organiser_required
def organiser_announce_winner():
    db = get_db()
    settings = get_event_settings(db)
    valid_ballots = db.execute(
        "SELECT COUNT(*) FROM ballots WHERE status = 'submitted'"
    ).fetchone()[0]

    if settings["voting_status"] != "closed":
        msg = "Close voting before revealing the winner."
        if _wants_json():
            return jsonify({"error": msg}), 400
        flash(msg, "error")
        return redirect(url_for("main.organiser_dashboard"))

    if valid_ballots == 0:
        msg = "Cannot announce a winner with 0 submitted ballots."
        if _wants_json():
            return jsonify({"error": msg}), 400
        flash(msg, "error")
        return redirect(url_for("main.organiser_dashboard"))

    now = utc_now_iso()
    db.execute(
        """
        UPDATE event_settings
        SET results_published = 1, winner_announced = 1, updated_at = ?
        WHERE id = 1
        """,
        (now,),
    )
    db.commit()

    if _wants_json():
        results = calculate_event_results(db)
        return jsonify(
            {
                "ok": True,
                "winners": results["winners"],
                "has_tie_for_first": results["has_tie_for_first"],
                "valid_ballots": results["valid_ballots"],
                "redirect": url_for("main.winner_page"),
            }
        )
    return redirect(url_for("main.winner_page"))


# ---------------------------------------------------------------------------
# PAGE 5: ORGANISER DASHBOARD & ADMIN CONTROLS
# ---------------------------------------------------------------------------

@bp.route("/organiser/login", methods=["GET", "POST"])
def organiser_login():
    if session.get("organiser_id"):
        return redirect(url_for("main.organiser_dashboard"))

    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        db = get_db()
        org = db.execute(
            "SELECT * FROM organisers WHERE username = ?", (username,)
        ).fetchone()
        if not org or not check_password_hash(org["password_hash"], password):
            flash("Invalid organiser username or password.", "error")
            return render_template("organiser_login.html"), 401

        session["organiser_id"] = org["id"]
        session["organiser_name"] = org["display_name"]
        flash("Welcome to the Organiser Command Center.", "success")
        return redirect(url_for("main.organiser_dashboard"))

    return render_template("organiser_login.html")


@bp.route("/organiser/logout", methods=["POST"])
def organiser_logout():
    session.pop("organiser_id", None)
    session.pop("organiser_name", None)
    flash("Organiser session closed.", "info")
    return redirect(url_for("main.index"))


@bp.route("/organiser")
@organiser_required
def organiser_dashboard():
    db = get_db()
    settings = get_event_settings(db)
    teams = get_teams_with_members(db, order_by="team_number")
    teams_by_order = sorted(teams, key=lambda t: t["presentation_order"])

    audience_rows = db.execute(
        """
        SELECT
            a.id AS audience_id,
            a.mobile_masked,
            a.display_label,
            a.auth_mode,
            a.verified,
            a.created_at,
            a.last_login_at,
            b.id AS ballot_id,
            b.status AS ballot_status,
            b.submitted_at,
            b.updated_at AS ballot_updated_at,
            (
                SELECT COUNT(*)
                FROM ratings r
                WHERE r.ballot_id = b.id
                  AND r.confidence IS NOT NULL
                  AND r.communication IS NOT NULL
                  AND r.content_knowledge IS NOT NULL
                  AND r.presentation_skills IS NOT NULL
                  AND r.overall_performance IS NOT NULL
            ) AS rated_members_count
        FROM audience_accounts a
        LEFT JOIN ballots b ON b.audience_id = a.id
        ORDER BY a.created_at DESC
        """
    ).fetchall()

    audience_list = [dict(row) for row in audience_rows]
    submitted_ballots = sum(1 for a in audience_list if a["ballot_status"] == "submitted")
    draft_ballots = sum(1 for a in audience_list if a["ballot_status"] == "draft")

    # Never expose live scores during voting; only compute preview after voting is closed
    results_preview = (
        calculate_event_results(db) if settings["voting_status"] == "closed" else None
    )

    return render_template(
        "organiser.html",
        settings=settings,
        teams=teams,
        teams_by_order=teams_by_order,
        audience_list=audience_list,
        submitted_ballots=submitted_ballots,
        draft_ballots=draft_ballots,
        results_preview=results_preview,
    )


@bp.route("/organiser/event", methods=["POST"])
@organiser_required
def organiser_update_event():
    title = (request.form.get("event_title") or "").strip()
    subtitle = (request.form.get("event_subtitle") or "").strip()
    date = (request.form.get("event_date") or "").strip()
    venue = (request.form.get("event_venue") or "").strip()

    if not title or not subtitle or not date or not venue:
        flash("All event metadata fields are required.", "error")
        return redirect(url_for("main.organiser_dashboard"))

    db = get_db()
    db.execute(
        """
        UPDATE event_settings
        SET event_title = ?, event_subtitle = ?, event_date = ?, event_venue = ?, updated_at = ?
        WHERE id = 1
        """,
        (title[:120], subtitle[:180], date[:120], venue[:120], utc_now_iso()),
    )
    db.commit()
    flash("Event details updated successfully.", "success")
    return redirect(url_for("main.organiser_dashboard"))


@bp.route("/organiser/teams", methods=["POST"])
@organiser_required
def organiser_update_teams():
    db = get_db()
    teams = db.execute("SELECT id, team_number FROM teams ORDER BY team_number ASC").fetchall()

    parsed_teams = []
    orders = []
    for t in teams:
        tid = t["id"]
        name = (request.form.get(f"team_name_{tid}") or "").strip()
        topic = (request.form.get(f"team_topic_{tid}") or "").strip()
        tagline = (request.form.get(f"team_tagline_{tid}") or "").strip()
        order_raw = request.form.get(f"team_order_{tid}")

        if not name or not topic:
            flash(f"Team {t['team_number']} name and presentation topic cannot be empty.", "error")
            return redirect(url_for("main.organiser_dashboard"))

        try:
            order = int(order_raw)
        except (TypeError, ValueError):
            flash(f"Invalid presentation order for Team {t['team_number']}.", "error")
            return redirect(url_for("main.organiser_dashboard"))

        orders.append(order)

        members = db.execute(
            "SELECT id, member_slot FROM team_members WHERE team_id = ? ORDER BY member_slot ASC",
            (tid,),
        ).fetchall()
        parsed_members = []
        for m in members:
            mid = m["id"]
            m_name = (request.form.get(f"member_name_{mid}") or "").strip()
            m_role = (request.form.get(f"member_role_{mid}") or "").strip()
            if not m_name:
                flash(
                    f"Member {m['member_slot']} of Team {t['team_number']} must have a name.",
                    "error",
                )
                return redirect(url_for("main.organiser_dashboard"))
            parsed_members.append((mid, m_name[:80], m_role[:80]))

        parsed_teams.append((tid, name[:100], topic[:160], tagline[:160], order, parsed_members))

    if sorted(orders) != [1, 2, 3, 4, 5, 6]:
        flash(
            "Presentation orders must assign each position 1 through 6 exactly once (no duplicates).",
            "error",
        )
        return redirect(url_for("main.organiser_dashboard"))

    now = utc_now_iso()
    for tid, name, topic, tagline, order, parsed_members in parsed_teams:
        db.execute(
            """
            UPDATE teams
            SET name = ?, topic = ?, tagline = ?, presentation_order = ?, updated_at = ?
            WHERE id = ?
            """,
            (name, topic, tagline, order, now, tid),
        )
        for mid, m_name, m_role in parsed_members:
            db.execute(
                """
                UPDATE team_members
                SET name = ?, role = ?, updated_at = ?
                WHERE id = ?
                """,
                (m_name, m_role, now, mid),
            )

    db.commit()
    flash("All 6 teams, presentation order, and 36 members have been saved.", "success")
    return redirect(url_for("main.organiser_dashboard"))


@bp.route("/organiser/live-team", methods=["POST"])
@organiser_required
def organiser_set_live_team():
    raw_team_id = request.form.get("current_team_id")
    try:
        team_id = int(raw_team_id)
    except (TypeError, ValueError):
        flash("Invalid team selection.", "error")
        return redirect(url_for("main.organiser_dashboard"))

    db = get_db()
    team = db.execute("SELECT id, name FROM teams WHERE id = ?", (team_id,)).fetchone()
    if not team:
        flash("Selected team not found.", "error")
        return redirect(url_for("main.organiser_dashboard"))

    db.execute(
        "UPDATE event_settings SET current_team_id = ?, updated_at = ? WHERE id = 1",
        (team_id, utc_now_iso()),
    )
    db.commit()
    flash(f"Live Presentation Mode switched to: {team['name']}", "success")
    return redirect(url_for("main.organiser_dashboard"))


@bp.route("/organiser/teams/<int:team_id>/voting", methods=["POST"])
@organiser_required
def organiser_toggle_team_voting(team_id: int):
    db = get_db()
    team = db.execute(
        "SELECT id, team_number, name, voting_enabled FROM teams WHERE id = ?",
        (team_id,),
    ).fetchone()
    if not team:
        if _wants_json():
            return jsonify({"error": "Team not found."}), 404
        flash("Team not found.", "error")
        return redirect(url_for("main.organiser_dashboard"))

    data = request.get_json(silent=True) or {}
    if "voting_enabled" in data:
        new_val = 1 if bool(data["voting_enabled"]) else 0
    elif "voting_enabled" in request.form:
        new_val = 1 if request.form.get("voting_enabled") in ("1", "true", "on") else 0
    else:
        new_val = 0 if team["voting_enabled"] == 1 else 1

    db.execute(
        "UPDATE teams SET voting_enabled = ?, updated_at = ? WHERE id = ?",
        (new_val, utc_now_iso(), team_id),
    )
    db.commit()

    state_label = "ON" if new_val == 1 else "OFF"
    if _wants_json():
        return jsonify(
            {
                "ok": True,
                "team_id": team_id,
                "team_number": team["team_number"],
                "team_name": team["name"],
                "voting_enabled": bool(new_val),
                "label": state_label,
            }
        )

    flash(f"TEAM {team['team_number']} ({team['name']}) voting turned {state_label}.", "success")
    return redirect(url_for("main.organiser_dashboard") + "#team-voting-control")


@bp.route("/organiser/teams/voting-all", methods=["POST"])
@organiser_required
def organiser_set_all_teams_voting():
    raw_state = request.form.get("voting_enabled", "1")
    new_val = 1 if raw_state in ("1", "true", "on") else 0
    db = get_db()
    db.execute(
        "UPDATE teams SET voting_enabled = ?, updated_at = ?",
        (new_val, utc_now_iso()),
    )
    db.commit()
    state_label = "ON" if new_val == 1 else "OFF"
    flash(f"Voting turned {state_label} for all 6 teams.", "success")
    return redirect(url_for("main.organiser_dashboard") + "#team-voting-control")


@bp.route("/organiser/lifecycle", methods=["POST"])
@organiser_required
def organiser_lifecycle():
    action = request.form.get("action", "")
    db = get_db()
    settings = get_event_settings(db)
    now = utc_now_iso()

    if action == "start_voting":
        db.execute(
            """
            UPDATE event_settings
            SET voting_status = 'open', results_published = 0, winner_announced = 0, updated_at = ?
            WHERE id = 1
            """,
            (now,),
        )
        db.commit()
        flash("Voting is now LIVE! Audience members can submit ratings.", "success")

    elif action == "stop_voting":
        db.execute(
            "UPDATE event_settings SET voting_status = 'closed', updated_at = ? WHERE id = 1",
            (now,),
        )
        db.commit()
        flash("Voting has been CLOSED. All ballots are locked.", "info")

    elif action == "reopen_voting":
        db.execute(
            """
            UPDATE event_settings
            SET voting_status = 'open', results_published = 0, winner_announced = 0, updated_at = ?
            WHERE id = 1
            """,
            (now,),
        )
        db.commit()
        flash("Voting has been REOPENED (existing submitted ballots remain locked unless unlocked).", "success")

    elif action == "reopen_and_unlock":
        db.execute(
            """
            UPDATE event_settings
            SET voting_status = 'open', results_published = 0, winner_announced = 0, updated_at = ?
            WHERE id = 1
            """,
            (now,),
        )
        db.execute(
            """
            UPDATE ballots
            SET status = 'draft', submitted_at = NULL, updated_at = ?
            WHERE status = 'submitted'
            """,
            (now,),
        )
        db.commit()
        flash("Voting reopened and all submitted ballots unlocked for editing.", "success")

    elif action == "publish_results":
        if settings["voting_status"] != "closed":
            flash("Close voting before publishing final results.", "error")
            return redirect(url_for("main.organiser_dashboard"))
        valid_ballots = db.execute(
            "SELECT COUNT(*) FROM ballots WHERE status = 'submitted'"
        ).fetchone()[0]
        if valid_ballots == 0:
            flash("Cannot publish results with 0 submitted ballots.", "error")
            return redirect(url_for("main.organiser_dashboard"))
        db.execute(
            "UPDATE event_settings SET results_published = 1, updated_at = ? WHERE id = 1",
            (now,),
        )
        db.commit()
        flash("Official results & leaderboard are now PUBLISHED!", "success")

    elif action == "unpublish_results":
        db.execute(
            """
            UPDATE event_settings
            SET results_published = 0, winner_announced = 0, updated_at = ?
            WHERE id = 1
            """,
            (now,),
        )
        db.commit()
        flash("Results have been hidden from public view.", "info")

    else:
        flash("Unknown lifecycle action.", "error")

    return redirect(url_for("main.organiser_dashboard"))


@bp.route("/organiser/ballots/<int:ballot_id>/unlock", methods=["POST"])
@organiser_required
def organiser_unlock_ballot(ballot_id: int):
    db = get_db()
    settings = get_event_settings(db)
    if settings["voting_status"] != "open":
        flash("Voting must be open to unlock an individual ballot for editing.", "error")
        return redirect(url_for("main.organiser_dashboard"))

    cur = db.execute(
        """
        UPDATE ballots
        SET status = 'draft', submitted_at = NULL, updated_at = ?
        WHERE id = ? AND status = 'submitted'
        """,
        (utc_now_iso(), ballot_id),
    )
    db.commit()
    if cur.rowcount == 1:
        flash("Ballot unlocked. The audience member can revise and resubmit.", "success")
    else:
        flash("Ballot was not found or is already in draft state.", "info")
    return redirect(url_for("main.organiser_dashboard"))


@bp.route("/organiser/export-csv")
@organiser_required
def organiser_export_csv():
    db = get_db()
    settings = get_event_settings(db)
    if settings["voting_status"] != "closed":
        flash("Close voting before exporting official score results.", "error")
        return redirect(url_for("main.organiser_dashboard"))

    results = calculate_event_results(db)
    output = io.StringIO()
    writer = csv.writer(output)

    writer.writerow(["CLASS ARENA — OFFICIAL RESULTS EXPORT"])
    writer.writerow(["Event Title", settings["event_title"]])
    writer.writerow(["Event Date", settings["event_date"]])
    writer.writerow(["Valid Submitted Ballots", results["valid_ballots"]])
    writer.writerow([])

    writer.writerow(["TEAM LEADERBOARD"])
    writer.writerow(
        [
            "Rank",
            "Tie",
            "Team Number",
            "Team Name",
            "Presentation Topic",
            "Presentation Order",
            "Confidence Avg",
            "Communication Avg",
            "Content & Knowledge Avg",
            "Presentation Skills Avg",
            "Overall Performance Avg",
            "Team Average (/5)",
            "Team Percentage (%)",
        ]
    )
    for t in results["teams"]:
        ca = t["criteria_averages"]
        writer.writerow(
            [
                t["rank"],
                "Yes" if t["is_tied"] else "No",
                t["team_number"],
                t["name"],
                t["topic"],
                t["presentation_order"],
                f"{ca['confidence']:.4f}",
                f"{ca['communication']:.4f}",
                f"{ca['content_knowledge']:.4f}",
                f"{ca['presentation_skills']:.4f}",
                f"{ca['overall_performance']:.4f}",
                f"{t['team_average']:.4f}",
                f"{t['team_percentage']:.2f}",
            ]
        )

    writer.writerow([])
    writer.writerow(["MEMBER BREAKDOWN (36 PARTICIPANTS)"])
    writer.writerow(
        [
            "Team Rank",
            "Team Name",
            "Member Slot",
            "Member Name",
            "Role",
            "Confidence",
            "Communication",
            "Content & Knowledge",
            "Presentation Skills",
            "Overall Performance",
            "Member Average (/5)",
            "Member Percentage (%)",
        ]
    )
    for t in results["teams"]:
        for m in t["members"]:
            mc = m["criteria_averages"]
            writer.writerow(
                [
                    t["rank"],
                    t["name"],
                    m["member_slot"],
                    m["name"],
                    m["role"],
                    f"{mc['confidence']:.4f}",
                    f"{mc['communication']:.4f}",
                    f"{mc['content_knowledge']:.4f}",
                    f"{mc['presentation_skills']:.4f}",
                    f"{mc['overall_performance']:.4f}",
                    f"{m['member_average']:.4f}",
                    f"{m['member_percentage']:.2f}",
                ]
            )

    csv_bytes = output.getvalue()
    return Response(
        csv_bytes,
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=class_arena_results.csv"},
    )


@bp.route("/organiser/reset", methods=["POST"])
@organiser_required
def organiser_reset_event():
    confirm_text = (request.form.get("confirm_text") or "").strip()
    clear_audience = request.form.get("clear_audience") == "1"
    reset_mode = request.form.get("reset_mode", "standby")
    if confirm_text != "RESET":
        flash("Type RESET in the confirmation box to erase event data.", "error")
        return redirect(url_for("main.organiser_dashboard"))

    start_revoting = reset_mode == "revote"
    db = get_db()
    reset_event_data(
        db,
        clear_audience=True if start_revoting else clear_audience,
        start_revoting=start_revoting,
    )
    if start_revoting:
        flash(
            "All previous votes, ballots, and audience registrations have been erased. Revoting is now OPEN!",
            "success",
        )
    else:
        flash(
            "Event votes, ballots, and status have been reset to standby. Team & member names were preserved.",
            "success",
        )
    return redirect(url_for("main.organiser_dashboard"))


@bp.route("/organiser/password", methods=["POST"])
@organiser_required
def organiser_change_password():
    current_pw = request.form.get("current_password") or ""
    new_pw = request.form.get("new_password") or ""
    if len(new_pw) < 8:
        flash("New password must be at least 8 characters.", "error")
        return redirect(url_for("main.organiser_dashboard"))

    db = get_db()
    org = db.execute(
        "SELECT * FROM organisers WHERE id = ?", (session["organiser_id"],)
    ).fetchone()
    if not org or not check_password_hash(org["password_hash"], current_pw):
        flash("Current password is incorrect.", "error")
        return redirect(url_for("main.organiser_dashboard"))

    db.execute(
        "UPDATE organisers SET password_hash = ? WHERE id = ?",
        (generate_password_hash(new_pw), org["id"]),
    )
    db.commit()
    flash("Organiser password updated.", "success")
    return redirect(url_for("main.organiser_dashboard"))
