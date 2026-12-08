# CLASS ARENA — *The Ultimate Presentation Championship*

A full-stack Flask + SQLite web platform built for a live classroom presentation championship with **6 teams** and **36 individual presenters** (6 per team).

## Project Structure

```
class_arena/
├── run.py
├── config.py
├── requirements.txt
├── README.md
├── app/
│   ├── __init__.py
│   ├── models.py
│   ├── routes.py
│   ├── scoring.py
│   ├── sms.py
│   ├── static/
│   │   ├── css/style.css
│   │   └── js/
│   │       ├── voting.js
│   │       └── winner.js
│   └── templates/
│       ├── base.html
│       ├── index.html
│       ├── teams.html
│       ├── login.html
│       ├── verify_otp.html
│       ├── vote.html
│       ├── organiser_login.html
│       ├── organiser.html
│       ├── live.html
│       ├── results.html
│       └── winner.html
└── tests/
    └── test_event_lifecycle.py
```

## Quick Start

1. Activate the virtual environment (or create one and install `requirements.txt`):
   ```powershell
   cd class_arena
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
2. Run the application:
   ```powershell
   .\.venv\Scripts\python.exe run.py
   ```
3. Open `http://127.0.0.1:5000` in your browser (or use your computer's local Wi-Fi IPv4 address on port `5000` so classroom audience members can join from their phones).

## Default Organiser Credentials

- **URL:** `/organiser/login`
- **Username:** `organiser` (override with `ORGANISER_USERNAME`)
- **Password:** `ClassArena2030!` (override with `ORGANISER_PASSWORD`, and change immediately in the Organiser Dashboard after first login)

## Replacing Placeholder Team & Member Names

1. Open `/organiser/login` and sign in as the organiser.
2. Scroll to **Event Title, Date & Venue** to customize event details.
3. Scroll to **Edit All 6 Teams & 36 Members** (`#teams-editor`).
4. Replace each team's name, presentation topic, tagline, presentation order (`#1`–`#6`), and all 6 member names/roles.
5. Click **Save All 6 Teams & 36 Members**. The Home Page, Team Directory, Audience Voting Ballot, and Live Presentation Stage update immediately.

## Audience Login Modes (Demo vs. Real SMS OTP)

- **Default (No SMS provider configured):** The platform runs in **Demo Login Mode** (clearly labelled on `/login`). Audience members enter their mobile number, which is normalized (e.g. `9876543210`, `09876543210`, and `+91 9876543210` resolve to the same account) and cryptographically hashed (`HMAC-SHA256`) so each member can vote **only once** while keeping raw mobile numbers private.
- **Live SMS OTP Mode:** Set `SMS_PROVIDER=twilio` (with `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER`) or `SMS_PROVIDER=webhook` (with `SMS_WEBHOOK_URL`) to enable real 6-digit SMS OTP verification.

## Erasing Votes & Starting Revoting

In the Organiser Dashboard (`/organiser`), under **Erase Data & Start Revoting**, type `RESET` and click **Erase All Data & Start Revoting** to clear all previous ratings, ballots, audience check-ins, and published results while preserving your teams and members—and immediately open voting for a fresh round.

## Deploying to Render

1. Push this directory (`class_arena/`) to a GitHub repository.
2. On [Render](https://render.com), either select **New → Blueprint** (uses `render.yaml`) or **New → Web Service** with:
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `gunicorn -c gunicorn.conf.py run:app`
3. Set production environment variables in Render:
   - `CLASS_ARENA_SECRET_KEY` (long random string)
   - `CLASS_ARENA_MOBILE_PEPPER` (long random string)
   - `SESSION_COOKIE_SECURE=true`
   - `ORGANISER_USERNAME` and `ORGANISER_PASSWORD`
   - *(Optional)* Attach a Render Persistent Disk and set `CLASS_ARENA_DB_PATH=/var/data/class_arena.db` so SQLite data persists across restarts.

## Scoring Formula

- Only **submitted** ballots (all 36 members × 5 criteria = 180 ratings) are included.
- **Member Criterion Average:** Mean of submitted ratings for each criterion.
- **Member Average:** Mean of the 5 criterion averages.
- **Team Average:** Mean of its 6 member averages.
- **Team Percentage:** `(Team Average / 5) × 100`.
- Ties share the same rank (standard competition ranking).
