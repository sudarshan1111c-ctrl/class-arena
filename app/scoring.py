import sqlite3
from app.models import CRITERIA, CRITERIA_KEYS


def calculate_event_results(db: sqlite3.Connection) -> dict:
    """
    Compute member-level and team-level scores exclusively from submitted ballots.
    Never exposes or includes draft ballots.
    """
    valid_ballots = db.execute(
        "SELECT COUNT(*) FROM ballots WHERE status = 'submitted'"
    ).fetchone()[0]

    teams_rows = db.execute(
        "SELECT * FROM teams ORDER BY presentation_order ASC"
    ).fetchall()
    members_rows = db.execute(
        "SELECT * FROM team_members ORDER BY team_id ASC, member_slot ASC"
    ).fetchall()

    # Aggregate submitted ratings per member in SQL for accuracy and speed
    agg_rows = db.execute(
        """
        SELECT
            r.member_id,
            COUNT(*) AS rating_count,
            AVG(CAST(r.confidence AS REAL)) AS avg_confidence,
            AVG(CAST(r.communication AS REAL)) AS avg_communication,
            AVG(CAST(r.content_knowledge AS REAL)) AS avg_content_knowledge,
            AVG(CAST(r.presentation_skills AS REAL)) AS avg_presentation_skills,
            AVG(CAST(r.overall_performance AS REAL)) AS avg_overall_performance
        FROM ratings r
        INNER JOIN ballots b ON b.id = r.ballot_id
        WHERE b.status = 'submitted'
        GROUP BY r.member_id
        """
    ).fetchall()

    agg_by_member = {row["member_id"]: dict(row) for row in agg_rows}

    members_by_team: dict[int, list[dict]] = {}
    for m in members_rows:
        agg = agg_by_member.get(m["id"])
        criteria_avgs: dict[str, float] = {}
        if agg and valid_ballots > 0:
            for key in CRITERIA_KEYS:
                val = agg.get(f"avg_{key}")
                criteria_avgs[key] = round(float(val), 4) if val is not None else 0.0
            member_avg = round(sum(criteria_avgs.values()) / len(CRITERIA_KEYS), 4)
        else:
            for key in CRITERIA_KEYS:
                criteria_avgs[key] = 0.0
            member_avg = 0.0

        member_pct = round((member_avg / 5.0) * 100.0, 2)
        member_data = {
            "id": m["id"],
            "team_id": m["team_id"],
            "member_slot": m["member_slot"],
            "name": m["name"],
            "role": m["role"],
            "criteria_averages": criteria_avgs,
            "member_average": member_avg,
            "member_percentage": member_pct,
            "rating_count": agg["rating_count"] if agg else 0,
        }
        members_by_team.setdefault(m["team_id"], []).append(member_data)

    team_results = []
    for t in teams_rows:
        team_members = members_by_team.get(t["id"], [])
        if team_members and valid_ballots > 0:
            team_avg = round(
                sum(m["member_average"] for m in team_members) / len(team_members), 4
            )
            team_criteria_avgs = {
                key: round(
                    sum(m["criteria_averages"][key] for m in team_members) / len(team_members),
                    4,
                )
                for key in CRITERIA_KEYS
            }
        else:
            team_avg = 0.0
            team_criteria_avgs = {key: 0.0 for key in CRITERIA_KEYS}

        team_pct = round((team_avg / 5.0) * 100.0, 2)
        team_results.append(
            {
                "id": t["id"],
                "team_number": t["team_number"],
                "name": t["name"],
                "topic": t["topic"],
                "tagline": t["tagline"],
                "presentation_order": t["presentation_order"],
                "members": team_members,
                "criteria_averages": team_criteria_avgs,
                "team_average": team_avg,
                "team_percentage": team_pct,
            }
        )

    # Sort descending by team_average, then presentation_order as deterministic display order
    team_results.sort(key=lambda x: (-x["team_average"], x["presentation_order"]))

    # Assign standard competition ranking (1, 1, 3...) and detect ties
    score_counts: dict[float, int] = {}
    for tr in team_results:
        score_counts[tr["team_average"]] = score_counts.get(tr["team_average"], 0) + 1

    prev_score = None
    current_rank = 0
    for idx, tr in enumerate(team_results):
        score = tr["team_average"]
        if prev_score is None or score != prev_score:
            current_rank = idx + 1
            prev_score = score
        is_tied = score_counts[score] > 1 and valid_ballots > 0
        tr["rank"] = current_rank
        tr["is_tied"] = is_tied
        tr["rank_label"] = f"#{current_rank} (Tie)" if is_tied else f"#{current_rank}"

    winners = []
    if valid_ballots > 0 and team_results:
        top_score = team_results[0]["team_average"]
        winners = [tr for tr in team_results if tr["team_average"] == top_score]

    return {
        "valid_ballots": valid_ballots,
        "criteria": [{"key": k, "label": lbl} for k, lbl in CRITERIA],
        "teams": team_results,
        "winners": winners,
        "has_tie_for_first": len(winners) > 1,
    }
