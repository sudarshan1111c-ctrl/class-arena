import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import Config
from app import create_app
from app.models import CRITERIA_KEYS, get_db


def extract_csrf(html_bytes: bytes) -> str:
    text = html_bytes.decode("utf-8")
    m = re.search(r'<meta name="csrf-token" content="([^"]+)"', text)
    if m:
        return m.group(1)
    m2 = re.search(r'name="csrf_token" value="([^"]+)"', text)
    return m2.group(1) if m2 else ""


class ClassArenaLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.db_fd, self.db_path = tempfile.mkstemp(suffix=".db")

        class TestConfig(Config):
            TESTING = True
            DATABASE_PATH = self.db_path
            SECRET_KEY = "test-secret-key"
            MOBILE_HASH_PEPPER = "test-pepper"
            SMS_PROVIDER = ""

        self.app = create_app(TestConfig)
        self.org_client = self.app.test_client()
        self.aud1_client = self.app.test_client()
        self.aud2_client = self.app.test_client()

    def tearDown(self):
        os.close(self.db_fd)
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def _get_csrf(self, client, path="/"):
        resp = client.get(path)
        self.assertEqual(resp.status_code, 200)
        return extract_csrf(resp.data)

    def _login_organiser(self):
        csrf = self._get_csrf(self.org_client, "/organiser/login")
        resp = self.org_client.post(
            "/organiser/login",
            data={
                "csrf_token": csrf,
                "username": Config.DEFAULT_ORGANISER_USERNAME,
                "password": Config.DEFAULT_ORGANISER_PASSWORD,
            },
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"Event Control", resp.data)
        return extract_csrf(resp.data)

    def _login_audience(self, client, mobile, label="Tester"):
        csrf = self._get_csrf(client, "/login")
        self.assertIn(b"Demo Login Mode", client.get("/login").data)
        resp = client.post(
            "/login",
            data={"csrf_token": csrf, "mobile": mobile, "display_label": label},
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"Rate All 37 Presenters", resp.data)
        return extract_csrf(resp.data)

    def _get_all_member_ids_by_team(self):
        with self.app.app_context():
            db = get_db()
            rows = db.execute(
                """
                SELECT tm.id, tm.team_id, t.team_number
                FROM team_members tm
                JOIN teams t ON t.id = tm.team_id
                ORDER BY t.team_number ASC, tm.member_slot ASC
                """
            ).fetchall()
            by_team = {}
            for r in rows:
                by_team.setdefault(r["team_number"], []).append(r["id"])
            return by_team

    def test_full_event_lifecycle(self):
        # 0. Public pages render and organiser route is protected
        self.assertEqual(self.org_client.get("/").status_code, 200)
        self.assertEqual(self.org_client.get("/teams").status_code, 200)
        self.assertEqual(self.org_client.get("/live").status_code, 200)
        unauth_org = self.org_client.get("/organiser", follow_redirects=False)
        self.assertEqual(unauth_org.status_code, 302)

        # Invalid organiser login rejected
        bad_csrf = self._get_csrf(self.org_client, "/organiser/login")
        bad_login = self.org_client.post(
            "/organiser/login",
            data={"csrf_token": bad_csrf, "username": "organiser", "password": "wrong"},
        )
        self.assertEqual(bad_login.status_code, 401)

        # 1. Organiser login
        org_csrf = self._login_organiser()

        # 2. Edit event details, 6 team names, presentation orders, and 36 member names
        ev_resp = self.org_client.post(
            "/organiser/event",
            data={
                "csrf_token": org_csrf,
                "event_title": "CLASS ARENA 2030",
                "event_subtitle": "Grand Department Finals",
                "event_date": "Dec 20, 2026 • 2:00 PM",
                "event_venue": "Auditorium X",
            },
            follow_redirects=True,
        )
        self.assertEqual(ev_resp.status_code, 200)
        self.assertIn(b"CLASS ARENA 2030", ev_resp.data)

        with self.app.app_context():
            db = get_db()
            teams = db.execute("SELECT id, team_number FROM teams ORDER BY team_number ASC").fetchall()
            members = db.execute("SELECT id, team_id, member_slot FROM team_members").fetchall()

        team_form = {"csrf_token": org_csrf}
        # Swap presentation orders: Team 1 -> 2, Team 2 -> 1, others 3..6
        order_map = {1: 2, 2: 1, 3: 3, 4: 4, 5: 5, 6: 6}
        for t in teams:
            tid = t["id"]
            tn = t["team_number"]
            team_form[f"team_name_{tid}"] = f"Phoenix Squad {tn}"
            team_form[f"team_topic_{tid}"] = f"Future Topic {tn}"
            team_form[f"team_tagline_{tid}"] = f"Tagline {tn}"
            team_form[f"team_order_{tid}"] = str(order_map[tn])
        for m in members:
            mid = m["id"]
            team_form[f"member_name_{mid}"] = f"Presenter_{mid}"
            team_form[f"member_role_{mid}"] = "Lead"

        t_resp = self.org_client.post("/organiser/teams", data=team_form, follow_redirects=True)
        self.assertEqual(t_resp.status_code, 200)
        self.assertIn(b"Phoenix Squad 1", t_resp.data)

        # Verify Team Directory reflects edited names and does not hardcode
        dir_resp = self.aud1_client.get("/teams")
        self.assertIn(b"Phoenix Squad 6", dir_resp.data)
        self.assertIn(b"Presenter_", dir_resp.data)

        # Update live presenting team & verify /api/live-status
        live_team_id = teams[2]["id"]
        self.org_client.post(
            "/organiser/live-team",
            data={"csrf_token": org_csrf, "current_team_id": str(live_team_id)},
            follow_redirects=True,
        )
        live_json = self.aud1_client.get("/api/live-status").get_json()
        self.assertEqual(live_json["current_team"]["id"], live_team_id)
        self.assertEqual(live_json["current_team"]["name"], "Phoenix Squad 3")

        # 3. Audience login & attempt voting before voting starts (must fail 403)
        aud1_csrf = self._login_audience(self.aud1_client, "9876543210", "Voter One")
        members_by_team = self._get_all_member_ids_by_team()
        first_member = members_by_team[1][0]

        pre_open_draft = self.aud1_client.post(
            "/api/vote/draft",
            json={"ratings": {str(first_member): {k: 5 for k in CRITERIA_KEYS}}},
            headers={"X-CSRF-Token": aud1_csrf},
        )
        self.assertEqual(pre_open_draft.status_code, 403)

        # Start voting
        self.org_client.post(
            "/organiser/lifecycle",
            data={"csrf_token": org_csrf, "action": "start_voting"},
            follow_redirects=True,
        )

        # Verify /vote now renders interactive stars (isEditable: true)
        open_vote_html = self.aud1_client.get("/vote").data.decode("utf-8")
        self.assertIn("isEditable: true", open_vote_html)

        # Results must remain locked (403) while voting is open
        self.assertEqual(self.aud1_client.get("/api/results").status_code, 403)

        # 4. Partial draft saving & rejecting incomplete submission
        partial_resp = self.aud1_client.post(
            "/api/vote/draft",
            json={"ratings": {str(first_member): {"confidence": 5, "communication": 4}}},
            headers={"X-CSRF-Token": aud1_csrf},
        )
        self.assertEqual(partial_resp.status_code, 200)
        self.assertEqual(partial_resp.get_json()["progress"]["rated_criteria"], 2)

        total_members = sum(len(m_ids) for m_ids in members_by_team.values())
        self.assertEqual(total_members, 37)

        incomplete_submit = self.aud1_client.post(
            "/api/vote/submit",
            json={},
            headers={"X-CSRF-Token": aud1_csrf},
        )
        self.assertEqual(incomplete_submit.status_code, 400)
        self.assertEqual(incomplete_submit.get_json()["missing_count"], total_members)

        # 5. Rate all members (total_members * 5 criteria) and submit ballot
        # Give Team 2 all 5s, Team 1 all 4s, Teams 3..6 all 3s
        full_ratings_aud1 = {}
        for team_num, m_ids in members_by_team.items():
            score = 5 if team_num == 2 else (4 if team_num == 1 else 3)
            for mid in m_ids:
                full_ratings_aud1[str(mid)] = {k: score for k in CRITERIA_KEYS}

        submit_resp = self.aud1_client.post(
            "/api/vote/submit",
            json={"ratings": full_ratings_aud1},
            headers={"X-CSRF-Token": aud1_csrf},
        )
        self.assertEqual(submit_resp.status_code, 200)
        self.assertEqual(submit_resp.get_json()["progress"]["rated_criteria"], total_members * 5)

        # 6. Block duplicate ballot submission (same session & re-login with formatted same mobile)
        dup_resp = self.aud1_client.post(
            "/api/vote/submit",
            json={"ratings": full_ratings_aud1},
            headers={"X-CSRF-Token": aud1_csrf},
        )
        self.assertEqual(dup_resp.status_code, 409)

        dup_client = self.app.test_client()
        dup_csrf = self._login_audience(dup_client, "+91 98765-43210", "Voter One Again")
        dup_login_submit = dup_client.post(
            "/api/vote/submit",
            json={"ratings": full_ratings_aud1},
            headers={"X-CSRF-Token": dup_csrf},
        )
        self.assertEqual(dup_login_submit.status_code, 409)

        dup_zero_client = self.app.test_client()
        dup_zero_csrf = self._login_audience(dup_zero_client, "09876543210", "Voter One Leading Zero")
        dup_zero_submit = dup_zero_client.post(
            "/api/vote/submit",
            json={"ratings": full_ratings_aud1},
            headers={"X-CSRF-Token": dup_zero_csrf},
        )
        self.assertEqual(dup_zero_submit.status_code, 409)

        # Second audience voter submits ratings: Team 1 = 5s, Team 2 = 4s, Teams 3..6 = 3s
        # This creates an exact tie for 1st place between Team 1 and Team 2 (avg = 4.50, 90.00%)!
        aud2_csrf = self._login_audience(self.aud2_client, "9123456789", "Voter Two")
        full_ratings_aud2 = {}
        for team_num, m_ids in members_by_team.items():
            score = 5 if team_num == 1 else (4 if team_num == 2 else 3)
            for mid in m_ids:
                full_ratings_aud2[str(mid)] = {k: score for k in CRITERIA_KEYS}

        submit2 = self.aud2_client.post(
            "/api/vote/submit",
            json={"ratings": full_ratings_aud2},
            headers={"X-CSRF-Token": aud2_csrf},
        )
        self.assertEqual(submit2.status_code, 200)

        # Verify mobile numbers are masked in organiser dashboard & never leaked
        org_html = self.org_client.get("/organiser").data
        self.assertNotIn(b"9876543210", org_html)
        self.assertNotIn(b"9123456789", org_html)
        self.assertIn(b"3210", org_html)

        # 7. Close voting & verify audience cannot submit or edit drafts after close
        self.org_client.post(
            "/organiser/lifecycle",
            data={"csrf_token": org_csrf, "action": "stop_voting"},
            follow_redirects=True,
        )
        aud3_client = self.app.test_client()
        aud3_csrf = self._login_audience(aud3_client, "9000011111", "Late Voter")
        late_draft = aud3_client.post(
            "/api/vote/draft",
            json={"ratings": {str(first_member): {k: 5 for k in CRITERIA_KEYS}}},
            headers={"X-CSRF-Token": aud3_csrf},
        )
        self.assertEqual(late_draft.status_code, 403)

        # Results still locked until published
        self.assertEqual(self.aud1_client.get("/api/results").status_code, 403)

        # 8 & 9. Publish results, verify automatic scoring, tie detection, and leaderboard
        pub_resp = self.org_client.post(
            "/organiser/lifecycle",
            data={"csrf_token": org_csrf, "action": "publish_results"},
            follow_redirects=True,
        )
        self.assertEqual(pub_resp.status_code, 200)

        results_data = self.aud1_client.get("/api/results").get_json()
        self.assertEqual(results_data["valid_ballots"], 2)
        self.assertTrue(results_data["has_tie_for_first"])
        top_two = results_data["teams"][:2]
        self.assertEqual(top_two[0]["rank"], 1)
        self.assertEqual(top_two[1]["rank"], 1)
        self.assertTrue(top_two[0]["is_tied"])
        self.assertAlmostEqual(top_two[0]["team_average"], 4.5, places=4)
        self.assertAlmostEqual(top_two[0]["team_percentage"], 90.0, places=2)
        self.assertEqual(results_data["teams"][2]["rank"], 3)
        self.assertAlmostEqual(results_data["teams"][2]["team_average"], 3.0, places=4)

        leaderboard_html = self.aud1_client.get("/results").data
        self.assertIn(b"Shared Rank (Tie)", leaderboard_html)
        self.assertIn(b"90.00%", leaderboard_html)

        # Verify CSV export works and contains no mobile numbers
        csv_resp = self.org_client.get("/organiser/export-csv")
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn(b"Phoenix Squad 1", csv_resp.data)
        self.assertNotIn(b"9876543210", csv_resp.data)

        # 10. Non-organiser cannot trigger winner reveal; organiser can
        unauth_reveal = self.aud1_client.post(
            "/organiser/announce-winner",
            json={},
            headers={"X-CSRF-Token": aud1_csrf},
        )
        self.assertEqual(unauth_reveal.status_code, 401)

        reveal_resp = self.org_client.post(
            "/organiser/announce-winner",
            json={},
            headers={"X-CSRF-Token": org_csrf},
        )
        self.assertEqual(reveal_resp.status_code, 200)
        reveal_json = reveal_resp.get_json()
        self.assertTrue(reveal_json["ok"])
        self.assertEqual(len(reveal_json["winners"]), 2)

        winner_html = self.aud1_client.get("/winner").data
        self.assertIn(b"CHAMPIONS OF CLASS ARENA", winner_html)
        self.assertIn(b"Phoenix Squad 2", winner_html)

        # Verify Reset Event requires RESET and clears ballots while keeping teams
        reset_resp = self.org_client.post(
            "/organiser/reset",
            data={"csrf_token": org_csrf, "confirm_text": "RESET", "clear_audience": "1"},
            follow_redirects=True,
        )
        self.assertEqual(reset_resp.status_code, 200)
        self.assertEqual(self.aud1_client.get("/api/results").status_code, 403)
        self.assertIn(b"Phoenix Squad 1", self.org_client.get("/teams").data)

    def test_reopen_unlock_and_single_winner(self):
        org_csrf = self._login_organiser()
        self.org_client.post(
            "/organiser/lifecycle",
            data={"csrf_token": org_csrf, "action": "start_voting"},
            follow_redirects=True,
        )

        aud_csrf = self._login_audience(self.aud1_client, "9988776655", "Solo Voter")
        members_by_team = self._get_all_member_ids_by_team()

        # Submit initial ratings: Team 4 = 5s, others = 2s
        ratings = {}
        for team_num, m_ids in members_by_team.items():
            val = 5 if team_num == 4 else 2
            for mid in m_ids:
                ratings[str(mid)] = {k: val for k in CRITERIA_KEYS}

        res1 = self.aud1_client.post(
            "/api/vote/submit",
            json={"ratings": ratings},
            headers={"X-CSRF-Token": aud_csrf},
        )
        self.assertEqual(res1.status_code, 200)

        # Close voting
        self.org_client.post(
            "/organiser/lifecycle",
            data={"csrf_token": org_csrf, "action": "stop_voting"},
            follow_redirects=True,
        )

        # Reopen & unlock ballots
        self.org_client.post(
            "/organiser/lifecycle",
            data={"csrf_token": org_csrf, "action": "reopen_and_unlock"},
            follow_redirects=True,
        )

        # Voter revises ratings: Team 6 = 5s, Team 4 = 3s, others = 1..2s
        revised = {}
        for team_num, m_ids in members_by_team.items():
            val = 5 if team_num == 6 else (3 if team_num == 4 else 2)
            for mid in m_ids:
                revised[str(mid)] = {k: val for k in CRITERIA_KEYS}

        res2 = self.aud1_client.post(
            "/api/vote/submit",
            json={"ratings": revised},
            headers={"X-CSRF-Token": aud_csrf},
        )
        self.assertEqual(res2.status_code, 200)

        # Close, publish, announce winner -> Team 6 wins alone, still only 1 ballot total
        self.org_client.post(
            "/organiser/lifecycle",
            data={"csrf_token": org_csrf, "action": "stop_voting"},
            follow_redirects=True,
        )
        self.org_client.post(
            "/organiser/lifecycle",
            data={"csrf_token": org_csrf, "action": "publish_results"},
            follow_redirects=True,
        )
        results_json = self.aud1_client.get("/api/results").get_json()
        self.assertEqual(results_json["valid_ballots"], 1)
        self.assertFalse(results_json["has_tie_for_first"])
        self.assertEqual(results_json["winners"][0]["team_number"], 6)
        self.assertAlmostEqual(results_json["winners"][0]["team_average"], 5.0, places=4)
        self.assertAlmostEqual(results_json["winners"][0]["team_percentage"], 100.0, places=2)

        # Organiser erases all data and starts revoting immediately
        revote_reset = self.org_client.post(
            "/organiser/reset",
            data={
                "csrf_token": org_csrf,
                "confirm_text": "RESET",
                "clear_audience": "1",
                "reset_mode": "revote",
            },
            follow_redirects=True,
        )
        self.assertEqual(revote_reset.status_code, 200)
        self.assertIn(b"Revoting is now OPEN", revote_reset.data)
        self.assertEqual(self.aud1_client.get("/api/results").status_code, 403)

        # Previous voter must re-check-in fresh and can vote once in the new round
        new_client = self.app.test_client()
        new_csrf = self._login_audience(new_client, "9988776655", "Solo Voter Revote")
        res3 = new_client.post(
            "/api/vote/submit",
            json={"ratings": revised},
            headers={"X-CSRF-Token": new_csrf},
        )
        self.assertEqual(res3.status_code, 200)
        res3_dup = new_client.post(
            "/api/vote/submit",
            json={"ratings": revised},
            headers={"X-CSRF-Token": new_csrf},
        )
        self.assertEqual(res3_dup.status_code, 409)

    def test_team_wise_voting_control(self):
        org_csrf = self._login_organiser()
        self.org_client.post(
            "/organiser/lifecycle",
            data={"csrf_token": org_csrf, "action": "start_voting"},
            follow_redirects=True,
        )

        # Organiser dashboard shows Team Voting Control section
        org_html = self.org_client.get("/organiser").data.decode("utf-8")
        self.assertIn("Team Voting Control", org_html)
        self.assertIn("Voting: ON", org_html)

        aud_csrf = self._login_audience(self.aud1_client, "9777766666", "Team Toggle Tester")
        members_by_team = self._get_all_member_ids_by_team()

        with self.app.app_context():
            db = get_db()
            t2_id = db.execute("SELECT id FROM teams WHERE team_number = 2").fetchone()[0]

        # Organiser turns OFF voting for Team 2 via JSON toggle endpoint
        toggle_off = self.org_client.post(
            f"/organiser/teams/{t2_id}/voting",
            json={"voting_enabled": False},
            headers={"X-CSRF-Token": org_csrf},
        )
        self.assertEqual(toggle_off.status_code, 200)
        self.assertFalse(toggle_off.get_json()["voting_enabled"])

        # Audience /api/voting-status and /vote reflect Team 2 OFF and Team 1 ON
        vstatus = self.aud1_client.get("/api/voting-status").get_json()
        by_num = {t["team_number"]: t["voting_enabled"] for t in vstatus["teams"]}
        self.assertTrue(by_num[1])
        self.assertFalse(by_num[2])

        vote_html = self.aud1_client.get("/vote").data.decode("utf-8")
        self.assertIn("Voting Open", vote_html)
        self.assertIn("Voting Closed", vote_html)
        self.assertIn("Voting Not Active", vote_html)

        # Audience cannot rate Team 2 while OFF (403)
        t2_member = members_by_team[2][0]
        blocked = self.aud1_client.post(
            "/api/vote/draft",
            json={"ratings": {str(t2_member): {k: 5 for k in CRITERIA_KEYS}}},
            headers={"X-CSRF-Token": aud_csrf},
        )
        self.assertEqual(blocked.status_code, 403)

        # Audience CAN rate Team 1 while Team 1 is ON
        t1_member = members_by_team[1][0]
        allowed = self.aud1_client.post(
            "/api/vote/draft",
            json={"ratings": {str(t1_member): {k: 4 for k in CRITERIA_KEYS}}},
            headers={"X-CSRF-Token": aud_csrf},
        )
        self.assertEqual(allowed.status_code, 200)

        # Organiser turns Team 2 back ON -> audience can now rate Team 2
        toggle_on = self.org_client.post(
            f"/organiser/teams/{t2_id}/voting",
            json={"voting_enabled": True},
            headers={"X-CSRF-Token": org_csrf},
        )
        self.assertEqual(toggle_on.status_code, 200)
        self.assertTrue(toggle_on.get_json()["voting_enabled"])

        allowed_t2 = self.aud1_client.post(
            "/api/vote/draft",
            json={"ratings": {str(t2_member): {k: 5 for k in CRITERIA_KEYS}}},
            headers={"X-CSRF-Token": aud_csrf},
        )
        self.assertEqual(allowed_t2.status_code, 200)

        # Turn Team 2 OFF again -> modifying Team 2 fails (403), but untouched Team 2 + updating Team 1 succeeds
        self.org_client.post(
            f"/organiser/teams/{t2_id}/voting",
            json={"voting_enabled": False},
            headers={"X-CSRF-Token": org_csrf},
        )
        modify_locked_t2 = self.aud1_client.post(
            "/api/vote/draft",
            json={"ratings": {str(t2_member): {k: 1 for k in CRITERIA_KEYS}}},
            headers={"X-CSRF-Token": aud_csrf},
        )
        self.assertEqual(modify_locked_t2.status_code, 403)

        # Turn All OFF and Turn All ON endpoints
        self.org_client.post(
            "/organiser/teams/voting-all",
            data={"csrf_token": org_csrf, "voting_enabled": "0"},
            follow_redirects=True,
        )
        all_off = self.aud1_client.get("/api/voting-status").get_json()["teams"]
        self.assertTrue(all(not t["voting_enabled"] for t in all_off))

        self.org_client.post(
            "/organiser/teams/voting-all",
            data={"csrf_token": org_csrf, "voting_enabled": "1"},
            follow_redirects=True,
        )
        all_on = self.aud1_client.get("/api/voting-status").get_json()["teams"]
        self.assertTrue(all(t["voting_enabled"] for t in all_on))


if __name__ == "__main__":
    unittest.main(verbosity=2)
