# WISH TRAIL

Every wish has a way forward.

## Local development

```
pip install -r requirements.txt -r requirements-dev.txt
copy .env.example .env      # fill in values; never commit .env
flask --app app db upgrade  # creates the local SQLite database
flask --app app run
```

With `DATABASE_URL` blank, the app uses a local SQLite file. SQLite allows one
writer at a time, so run a single Gunicorn worker locally if you use Gunicorn:
`gunicorn --workers 1 --bind 0.0.0.0:5001 "app:create_app()"` (Gunicorn does
not run on Windows; use `flask run` there). `GET /health` returns 200.

## Deployment (Render free web service + Neon free PostgreSQL)

Only free tiers are used; no credit card is needed. `render.yaml` and
`Procfile` hold the configuration. Equivalent dashboard settings:

| Setting | Value |
|---|---|
| Runtime | Python |
| Plan | Free |
| Build command | `pip install -r requirements.txt && flask db upgrade` |
| Start command | `gunicorn --workers 2 --bind 0.0.0.0:$PORT "app:create_app()"` (same as `Procfile`) |
| Health check path | `/health` |

Render's free plan has no separate release/pre-deploy command, so
`flask db upgrade` runs at the end of the build step. On a paid plan you can
move it to the pre-deploy command instead.

### Environment variables (names only; set values in the Render dashboard)

| Name | Required in production | Notes |
|---|---|---|
| `FLASK_APP` | yes | `app` (lets `flask db upgrade` find the factory) |
| `FLASK_ENV` | yes | `production` |
| `FLASK_SECRET_KEY` | yes | long random string |
| `DATABASE_URL` | yes | Neon `postgresql://` connection string |
| `GEMINI_API_KEY` | yes | Google AI Studio free-tier key |
| `GEMINI_MODEL` | yes in practice | a model ID available to your free-tier key (check Google AI Studio); the built-in default `gemini-3.8-flash` is unverified, so set this explicitly |
| `AI_CALLS_PER_SESSION_MAX` | no | default 50 |
| `AI_CALLS_PER_HOUR_MAX` | no | default 20 |

In production the app refuses to start if `FLASK_SECRET_KEY`, `DATABASE_URL`
or `GEMINI_API_KEY` is missing. Free Render services sleep after 15 minutes
idle, so the first request after that can take about 50 seconds.
