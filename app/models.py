from datetime import datetime, timezone
import hashlib
import hmac
import os
import sqlite3
from flask import current_app, g
from werkzeug.security import generate_password_hash


CRITERIA = [
    ("confidence", "Confidence"),
    ("communication", "Communication"),
    ("content_knowledge", "Content and Knowledge"),
    ("presentation_skills", "Presentation Skills"),
    ("overall_performance", "Overall Performance"),
]

CRITERIA_KEYS = [c[0] for c in CRITERIA]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        db_path = current_app.config["DATABASE_PATH"]
        db_dir = os.path.dirname(os.path.abspath(db_path))
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)
        conn = sqlite3.connect(
            db_path,
            detect_types=sqlite3.PARSE_DECLTYPES,
            timeout=15.0,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        g.db = conn
    return g.db


def close_db(e=None) -> None:
    db = g.pop("db", None)
    if db is not None:
        db.close()


def hash_mobile(normalized_mobile: str) -> str:
    pepper = current_app.config["MOBILE_HASH_PEPPER"].encode("utf-8")
    return hmac.new(pepper, normalized_mobile.encode("utf-8"), hashlib.sha256).hexdigest()


def mask_mobile(normalized_mobile: str) -> str:
    if len(normalized_mobile) <= 4:
        return "*" * len(normalized_mobile)
    return ("•" * (len(normalized_mobile) - 4)) + normalized_mobile[-4:]


def normalize_mobile(raw_mobile: str) -> str | None:
    if not raw_mobile:
        return None
    digits = "".join(ch for ch in raw_mobile.strip() if ch.isdigit())
    # Accept standard 10 to 15 digit phone numbers
    if len(digits) < 10 or len(digits) > 15:
        return None
    # Canonicalize common prefixes so 9876543210, 09876543210, +919876543210 map to one account
    if len(digits) == 14 and digits.startswith("0091"):
        digits = digits[4:]
    elif len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return digits


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS organisers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    display_name TEXT NOT NULL DEFAULT 'Event Organiser',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS teams (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    team_number INTEGER NOT NULL UNIQUE CHECK (team_number BETWEEN 1 AND 6),
    name TEXT NOT NULL,
    topic TEXT NOT NULL,
    presentation_order INTEGER NOT NULL CHECK (presentation_order BETWEEN 1 AND 6),
    tagline TEXT NOT NULL DEFAULT '',
    voting_enabled INTEGER NOT NULL DEFAULT 1 CHECK (voting_enabled IN (0, 1)),
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS team_members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    team_id INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    member_slot INTEGER NOT NULL CHECK (member_slot >= 1),
    name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    UNIQUE(team_id, member_slot)
);

CREATE TABLE IF NOT EXISTS event_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    event_title TEXT NOT NULL,
    event_subtitle TEXT NOT NULL,
    event_date TEXT NOT NULL,
    event_venue TEXT NOT NULL,
    voting_status TEXT NOT NULL DEFAULT 'not_started' CHECK (voting_status IN ('not_started', 'open', 'closed')),
    results_published INTEGER NOT NULL DEFAULT 0 CHECK (results_published IN (0, 1)),
    winner_announced INTEGER NOT NULL DEFAULT 0 CHECK (winner_announced IN (0, 1)),
    current_team_id INTEGER REFERENCES teams(id) ON DELETE SET NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audience_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mobile_hash TEXT NOT NULL UNIQUE,
    mobile_masked TEXT NOT NULL,
    display_label TEXT NOT NULL,
    auth_mode TEXT NOT NULL CHECK (auth_mode IN ('demo', 'otp')),
    verified INTEGER NOT NULL DEFAULT 0 CHECK (verified IN (0, 1)),
    otp_code_hash TEXT,
    otp_expires_at TEXT,
    otp_attempts INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    last_login_at TEXT
);

CREATE TABLE IF NOT EXISTS ballots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    audience_id INTEGER NOT NULL UNIQUE REFERENCES audience_accounts(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'submitted')),
    submitted_at TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ratings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ballot_id INTEGER NOT NULL REFERENCES ballots(id) ON DELETE CASCADE,
    member_id INTEGER NOT NULL REFERENCES team_members(id) ON DELETE CASCADE,
    confidence INTEGER CHECK (confidence IS NULL OR (confidence BETWEEN 1 AND 5)),
    communication INTEGER CHECK (communication IS NULL OR (communication BETWEEN 1 AND 5)),
    content_knowledge INTEGER CHECK (content_knowledge IS NULL OR (content_knowledge BETWEEN 1 AND 5)),
    presentation_skills INTEGER CHECK (presentation_skills IS NULL OR (presentation_skills BETWEEN 1 AND 5)),
    overall_performance INTEGER CHECK (overall_performance IS NULL OR (overall_performance BETWEEN 1 AND 5)),
    updated_at TEXT NOT NULL,
    UNIQUE(ballot_id, member_id)
);

CREATE INDEX IF NOT EXISTS idx_members_team ON team_members(team_id, member_slot);
CREATE INDEX IF NOT EXISTS idx_ratings_ballot ON ratings(ballot_id);
CREATE INDEX IF NOT EXISTS idx_ratings_member ON ratings(member_id);
"""


DEFAULT_TEAMS = [
    (
        1,
        "SIX UNDER PRSSURE",
        "Presentation Topic 1",
        "Team 1 Presentation",
        1,
        ["AASTHA", "ADITHYAN", "ASTHIK", "CHAITHRA", "CHAITHRA D", "CHAMEEKSHA"],
    ),
    (
        2,
        "LADY LEGENDS",
        "Presentation Topic 2",
        "Team 2 Presentation",
        2,
        ["NISHA", "RASIGA", "SAHANA", "SANJANA", "SUCHITHRA", "UMA", "VINDHYA"],
    ),
    (
        3,
        "SIX STARS",
        "Presentation Topic 3",
        "Team 3 Presentation",
        3,
        ["MANU", "MANOJ", "KRISHNANANDANA", "LIKITH", "HARSHA", "GAYTHRI"],
    ),
    (
        4,
        "INNOVATORS",
        "Presentation Topic 4",
        "Team 4 Presentation",
        4,
        ["SHRAVYA", "SHASHNAK", "SHARATH", "SPOORTHI", "RAHUL", "SAHRUDA"],
    ),
    (
        5,
        "VINTAGE VISSION",
        "Presentation Topic 5",
        "Team 5 Presentation",
        5,
        ["KSHAMA", "KIRAN V", "HITHAISHI", "HEZWIN", "HEMANTH", "DEEPTHI"],
    ),
    (
        6,
        "REVIVE SQUAD",
        "Presentation Topic 6",
        "Team 6 Presentation",
        6,
        ["VINISHA", "THANUSHREE", "VISHAL", "VISMITHA", "ANAGHA", "BHASKAR"],
    ),
]


def _ensure_migrations(db: sqlite3.Connection) -> None:
    cols = {row[1] for row in db.execute("PRAGMA table_info(teams)").fetchall()}
    if "voting_enabled" not in cols:
        db.execute(
            "ALTER TABLE teams ADD COLUMN voting_enabled INTEGER NOT NULL DEFAULT 1 CHECK (voting_enabled IN (0, 1))"
        )


def init_db(app) -> None:
    with app.app_context():
        db = get_db()
        db.executescript(SCHEMA_SQL)
        _ensure_migrations(db)
        seed_defaults(db, app)
        db.commit()


def seed_defaults(db: sqlite3.Connection, app) -> None:
    now = utc_now_iso()

    # Ensure default organiser exists
    org_count = db.execute("SELECT COUNT(*) FROM organisers").fetchone()[0]
    if org_count == 0:
        db.execute(
            """
            INSERT INTO organisers (username, password_hash, display_name, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (
                app.config["DEFAULT_ORGANISER_USERNAME"],
                generate_password_hash(app.config["DEFAULT_ORGANISER_PASSWORD"]),
                "Lead Organiser",
                now,
            ),
        )

    # Ensure 6 teams & all presenters exist
    team_count = db.execute("SELECT COUNT(*) FROM teams").fetchone()[0]
    if team_count == 0:
        for team_num, name, topic, tagline, order, member_names in DEFAULT_TEAMS:
            cur = db.execute(
                """
                INSERT INTO teams (team_number, name, topic, presentation_order, tagline, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (team_num, name, topic, order, tagline, now),
            )
            team_id = cur.lastrowid
            for slot, member_name in enumerate(member_names, start=1):
                db.execute(
                    """
                    INSERT INTO team_members (team_id, member_slot, name, role, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (team_id, slot, member_name, f"Presenter {slot}", now),
                )

    # Ensure event settings singleton exists
    settings_row = db.execute("SELECT id FROM event_settings WHERE id = 1").fetchone()
    if settings_row is None:
        first_team = db.execute(
            "SELECT id FROM teams ORDER BY presentation_order ASC LIMIT 1"
        ).fetchone()
        first_team_id = first_team["id"] if first_team else None
        db.execute(
            """
            INSERT INTO event_settings (
                id, event_title, event_subtitle, event_date, event_venue,
                voting_status, results_published, winner_announced, current_team_id, updated_at
            ) VALUES (1, ?, ?, ?, ?, 'not_started', 0, 0, ?, ?)
            """,
            (
                "CLASS ARENA",
                "The Ultimate Presentation Championship",
                "December 15, 2026 • 10:00 AM",
                "Grand Innovation Auditorium",
                first_team_id,
                now,
            ),
        )


def reset_event_data(
    db: sqlite3.Connection,
    clear_audience: bool = True,
    start_revoting: bool = False,
) -> None:
    """Reset votes, ballots, and publication state while preserving teams, members, and organiser accounts."""
    now = utc_now_iso()
    db.execute("DELETE FROM ratings")
    db.execute("DELETE FROM ballots")
    if clear_audience:
        db.execute("DELETE FROM audience_accounts")

    first_team = db.execute(
        "SELECT id FROM teams ORDER BY presentation_order ASC LIMIT 1"
    ).fetchone()
    first_team_id = first_team["id"] if first_team else None
    new_voting_status = "open" if start_revoting else "not_started"

    db.execute(
        """
        UPDATE event_settings
        SET voting_status = ?,
            results_published = 0,
            winner_announced = 0,
            current_team_id = ?,
            updated_at = ?
        WHERE id = 1
        """,
        (new_voting_status, first_team_id, now),
    )
    db.commit()


def get_event_settings(db: sqlite3.Connection) -> dict:
    row = db.execute("SELECT * FROM event_settings WHERE id = 1").fetchone()
    return dict(row) if row else {}


def get_teams_with_members(db: sqlite3.Connection, order_by: str = "presentation_order") -> list[dict]:
    order_col = "presentation_order" if order_by == "presentation_order" else "team_number"
    teams = db.execute(f"SELECT * FROM teams ORDER BY {order_col} ASC").fetchall()
    members = db.execute(
        "SELECT * FROM team_members ORDER BY team_id ASC, member_slot ASC"
    ).fetchall()

    members_by_team: dict[int, list[dict]] = {}
    for m in members:
        members_by_team.setdefault(m["team_id"], []).append(dict(m))

    result = []
    for t in teams:
        td = dict(t)
        td["members"] = members_by_team.get(t["id"], [])
        result.append(td)
    return result
