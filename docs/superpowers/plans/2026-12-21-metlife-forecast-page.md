# MetLife Forecast Page Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show the newest MetLife ST-GNN forecast, sent automatically from the Proxmox VM, on a public page `/metlife/` of clear25.xyz.

**Architecture:** The VM POSTs `latest.json` to a secret-gated endpoint; a pure-Python cleaner validates it and keeps a whitelist of fields;
it is stored in `CachedResult(key="metlife_forecast")`; a public read API and a server-rendered page (inline SVG charts, no JS) show it.
A stdlib-only publisher plus a bash wrapper on the VM replace the collector's `after_collection` hook.

**Tech Stack:** Django (existing `webapp/`), Django test runner on SQLite (`DEBUG=true`, no `DATABASE_URL`), Python 3.12 stdlib on the VM.

**Spec:** `docs/superpowers/specs/2026-12-21-metlife-forecast-page-design.md`

## Global Constraints

- Work only in `C:\Users\rybot\CLEAR25-metlife` (branch `feature/metlife-forecast-page`). Never touch `C:\Users\rybot\CLEAR25` (branch `feature/ui-polish`, uncommitted CLAUDE.md).
- Commit after each task. No AI attribution or `Co-Authored-By` lines in commits. Never the word "cursor" in commit messages.
- No new Python package on the site (`requirements-vercel.txt` unchanged). No chart library, no new JavaScript on the page.
- Secret env var name `METLIFE_PUBLISH_SECRET`; VM key file `/srv/clear_live/keys/site_publish_key.txt`. Never print, log or commit a secret value.
- Never touch `evaluate.py` or `CachedResult(key="latest")`. Store key is `metlife_forecast` (<= 20 chars).
- Body limit 65536 bytes. Issue hours 04, 10, 16, 22 UTC only. Exactly 52 rows = 4 places x h 0..12. Stale when issue time is more than 8 h ago.
- Refuse `test` unless it is exactly `false`. Refuse NaN/Infinity. Refuse an issue time older than the stored one (409); same issue time replaces.
- VM: publisher URL `https://clear25.xyz/api/refresh/metlife/`, timeout 30 s, 4 tries, waits 60/120/240 s, retry only on network errors and 5xx.
- VM rules from the collector package still hold: PurpleAir stays off, do not edit `rules.py`, `reference/` or the model folders.
- Local tests: `cd webapp; $env:DEBUG="true"; ..\venv\Scripts\python manage.py test dashboard.tests` (the venv is `venv\` at the worktree root, already gitignored).
- One rule added beyond the spec (from Review Focus): an `issue_time` more than 1 h ahead of server time is refused.

## Review Focus

1. A place name containing `<script>` or quotes in an accepted forecast: the page must show it as text (auto-escape). Test in Task 3.
2. A forecast whose `issue_time` is in the future (VM clock wrong): refuse it if more than 1 h ahead of server time. Test in Task 1.
3. A body that is not UTF-8 or not JSON at all: 400, never 500. Test in Task 2.
4. All values tiny or zero (a clean winter day): charts must still draw (y-axis top at least 20). Test in Task 3.
5. `latest.json` missing or unreadable on the VM: publisher logs it and returns without crashing; the forecast's exit code is unchanged. Test in Task 4.

---

### Task 1: Forecast cleaner (validation + whitelist)

**Files:**
- Create: `webapp/dashboard/services/metlife_forecast.py`
- Create: `webapp/dashboard/tests/__init__.py` (empty), `webapp/dashboard/tests/test_metlife_cleaner.py`
- Create: `webapp/dashboard/tests/metlife_sample.py` (fixture builder)

**Interfaces:**
- Produces: `class ForecastRejected(ValueError)`; `clean_forecast(raw: bytes, now: datetime) -> dict` (aware UTC `now`); constants `MAX_BODY = 65536`, `ISSUE_HOURS = (4, 10, 16, 22)`.
- Produces (test helper): `sample_forecast(issue_time="2026-12-21T22:00Z", **overrides) -> dict` returning a valid forecast dict shaped like the VM's `forecast.json` (4 places named as on the VM, 13 rows each, rising q50).
- Output dict keys exactly: `issue_time, created, model, notes, problems_while_reading, targets, city, places, forecast`. `places` = station names in first-appearance order; `forecast` rows sorted by place order then `h`, each with exactly `station, h, valid_utc, valid_new_york, q05, q25, q50, q75, q95, p30, p60, call30, call60`.

- [ ] **Step 0: Dev environment.** `python -m venv venv` at the worktree root, `venv\Scripts\pip install -r webapp\requirements.txt`. Check `git status` shows no `venv/`.
- [ ] **Step 1: Write failing tests** in `test_metlife_cleaner.py` (`SimpleTestCase`), `now = 2026-12-21 23:20 UTC`:
  - `test_accepts_sample` – result keys as above, `len(forecast) == 52`, `places[0] == "Jersey City"`, `inputs` not in result.
  - `test_drops_unknown_fields` – extra top-level key and extra row key are absent from the result.
  - `test_rejects_test_true` and `test_rejects_test_missing` – `ForecastRejected`.
  - `test_rejects_nan` – raw bytes with `"q50": NaN` → `ForecastRejected`.
  - `test_rejects_oversize` – 65537 bytes → `ForecastRejected`.
  - `test_rejects_bad_issue_hour` – `"2026-12-21T21:00Z"`; `test_rejects_future_issue` – issue 2026-12-22T04:00Z with the `now` above (more than 1 h ahead).
  - `test_rejects_row_count` – 51 rows; `test_rejects_missing_hour` – 52 rows but one place lacks h 12 and has h 11 twice.
  - `test_rejects_unordered_quantiles` – q25 > q50 in one row; `test_rejects_prob_out_of_range` – `p30 = 1.2`; `test_rejects_bool_as_number` – `q50 = true`.
  - `test_rejects_long_string` – a note of 301 chars; `test_targets_allow_null` – `newest_value_hours_ago: null` accepted.
- [ ] **Step 2: Run** `manage.py test dashboard.tests.test_metlife_cleaner` – expect ImportError/failures.
- [ ] **Step 3: Implement** `clean_forecast`. `json.loads(raw.decode("utf-8"), parse_constant=<raise>)`; any decode/JSON error → `ForecastRejected`. Numbers = `int`/`float` but not `bool`, finite. Quantiles in `[-50, 2000]` and ordered; probabilities and `city` values in `[0, 1]`; `city` must have exactly the six keys `p30_within3/6/12, p60_within3/6/12`. Strings: station <= 60, `valid_new_york` <= 30, `created` <= 40, `model` <= 120, each note/problem <= 300, at most 10 of each. `valid_utc` matches `^\d{4}-\d{2}-\d{2}T\d{2}:00Z$`. `targets`: only keys that are places; values keep `hours_with_a_monitor` and `newest_value_hours_ago`, each int 0..10000 or `None`. Exactly 4 places, each with h set `{0..12}`.
- [ ] **Step 4: Run** the tests – all PASS.
- [ ] **Step 5: Commit** `feat: validate and clean MetLife forecasts`.

### Task 2: Ingest and read endpoints

**Files:**
- Create: `webapp/dashboard/views/metlife.py`
- Modify: `webapp/dashboard/views/__init__.py` (export the three views), `webapp/dashboard/urls.py` (next to the forecast routes)
- Create: `webapp/dashboard/tests/test_metlife_api.py`

**Interfaces:**
- Consumes: `clean_forecast`, `ForecastRejected`, `MAX_BODY` (Task 1); `timing_safe_token_compare` (`views/utils.py`); `CachedResult`.
- Produces: `api_refresh_metlife(request)` at `api/refresh/metlife/` (POST only, `csrf_exempt`); `api_metlife(request)` at `api/metlife/` (GET only); `METLIFE_KEY = "metlife_forecast"`; `age_hours(issue_time: str, now: datetime) -> float` and `STALE_HOURS = 8` in `services/metlife_forecast.py`.

- [ ] **Step 1: Write failing tests** (`TestCase`, `override_settings`/`mock.patch.dict(os.environ, {"METLIFE_PUBLISH_SECRET": "s3cret-for-tests"})`, freeze now with `mock.patch("django.utils.timezone.now")`):
  - `test_no_secret_configured_refuses` (401 even with any bearer); `test_wrong_secret_401`; `test_get_on_refresh_405`.
  - `test_good_post_stores` – 200, `{"ok": true, "issue_time": ...}`, `CachedResult(key="metlife_forecast").readings["issue_time"]` set and `received` present.
  - `test_rejected_body_400_stores_nothing` – `test: true`; and `test_non_utf8_body_400` – `b"\xff\xfe"`; `test_not_json_400`.
  - `test_older_issue_409_keeps_newer` – store 22Z, post 16Z → 409, stored still 22Z. `test_same_issue_replaces` – 200.
  - `test_read_before_any` – `{"available": false}`; `test_read_after_post` – `available: true`, `age_hours` 1.3 for now = 23:20 and issue 22:00, `stale: false`; with now 2026-12-22 06:01 → `stale: true`.
  - `test_cron_secret_does_not_work` – `CRON_SECRET` set and sent as bearer, `METLIFE_PUBLISH_SECRET` different → 401.
- [ ] **Step 2: Run** `manage.py test dashboard.tests.test_metlife_api` – FAIL.
- [ ] **Step 3: Implement.** Auth exactly like `api_refresh_forecast` but with `METLIFE_PUBLISH_SECRET`. Read `request.body`; length > `MAX_BODY` → 400. Clean, then in `transaction.atomic()` with `select_for_update()` on the row: if stored `issue_time` > new → 409; else `update_or_create(key=METLIFE_KEY, defaults={"readings": {**clean, "received": now.isoformat()}, "results": [], "city_alerts": {}})`. Error bodies are `{"error": "<short reason>"}` and never echo the request. `logger.info` the issue time and outcome only. `api_metlife` returns stored readings plus `available`, `age_hours` (1 decimal), `stale`.
- [ ] **Step 4: Run** both test files – PASS.
- [ ] **Step 5: Commit** `feat: MetLife forecast ingest and read endpoints`.

### Task 3: Public page and nav link

**Files:**
- Modify: `webapp/dashboard/services/metlife_forecast.py` (page context builder)
- Modify: `webapp/dashboard/views/metlife.py` (`metlife_page`), `views/__init__.py`, `urls.py` (`path("metlife/", views.metlife_page, name="metlife")`)
- Create: `webapp/dashboard/templates/dashboard/metlife.html` (extends `dashboard/base_app.html`, blocks `title`, `extra_head`, `main`)
- Modify: `webapp/dashboard/templates/dashboard/base_app.html` (sidebar link after "Plume Tracker", `active_nav == 'metlife'`, label "MetLife Forecast")
- Create: `webapp/dashboard/tests/test_metlife_page.py`

**Interfaces:**
- Consumes: Task 2 storage and `age_hours`, `STALE_HOURS`.
- Produces: `page_context(readings: dict | None, now: datetime) -> dict` with keys `available, issued_new_york, age_text, stale, cards, chance30, chance60, notes, details`. Each card: `name, now, peak, peak_at, low, high, alert, monitor_hours, newest_hours_ago, svg` where `svg` = `{"band90": str, "band50": str, "line": str, "ymax": int, "ticks": [(x, label)]}` (polygon/polyline point strings, numbers only).

- [ ] **Step 1: Write failing tests:**
  - `test_page_without_forecast` – 200, contains "The first forecast has not arrived yet".
  - `test_page_fresh` – contains each place name, "now about 4" (from sample values chosen to match), "Please note", every note string, "not an official air-quality alert"; no stale banner text "This forecast is out of date".
  - `test_page_stale` – now = issue + 8 h 1 min → banner shown.
  - `test_alert_text` – one row with `call30: true` at h 3 → card shows "Smoke alert" and that row's `valid_new_york` hour; others "No smoke alert in the next 12 hours".
  - `test_place_name_escaped` – stored station `<script>x</script>` → response has `&lt;script&gt;` and no raw `<script>x`.
  - `test_chart_all_zero` – every quantile 0 → `ymax == 20`, `svg.line` has 13 points, no exception.
  - `test_peak_and_range` – `peak`/`peak_at` = max q50 and its `valid_new_york`; `low`/`high` = rounded q25/q75 of that hour; `now` = rounded q50 at h 0.
  - `test_nav_link` – `/metlife/` response contains `href="/metlife/"` with `aria-current="page"`.
- [ ] **Step 2: Run** `manage.py test dashboard.tests.test_metlife_page` – FAIL.
- [ ] **Step 3: Implement** `page_context` and the template. One shared `ymax = max(20, ceil(max q95 over all rows / 5) * 5)` so cards compare. SVG viewBox `0 0 300 120`, x = 10 + h*(280/12), y = 110 - v/ymax*100. `issued_new_york` = h-0 row's `valid_new_york` (equals the issue hour). `chance30/60` = list of `(window, percent)` for 3/6/12 h, percent rounded to whole numbers. Alert: first row with `call60` true wins over `call30`; text "Smoke alert: at least a 1 in 4 chance of reaching {30|60} µg/m³ by {time}". Details block uses `<details>`; it lists model, created, monitor coverage per place (`—` when a place has no targets entry), problems_while_reading. Style: reuse base_app look; cards in a CSS grid, one column under 700 px. No `|safe` filter anywhere.
- [ ] **Step 4: Run** all three test files – PASS. Then run the dev server (`manage.py runserver`), seed with a POST of `sample_forecast()`, and look at `/metlife/` in the browser pane at desktop and mobile widths.
- [ ] **Step 5: Commit** `feat: public MetLife forecast page`.

### Task 4: VM publisher and wrapper

**Files (outside the repo, beside the other launch files):**
- Create: `C:\Users\rybot\Desktop\clear_live_proxmox\launch\publish_forecast.py`
- Create: `C:\Users\rybot\Desktop\clear_live_proxmox\launch\forecast_and_publish.sh`
- Create: `C:\Users\rybot\Desktop\clear_live_proxmox\launch\test_publish_forecast.py`

**Interfaces:**
- Produces: `publish(slot: str, latest: Path, key_file: Path, url: str, log: Path, sleep=time.sleep, tries=4, waits=(60, 120, 240), timeout=30) -> int` returning 0 sent or nothing to send, 1 refused by site (4xx other than 409), 2 gave up after retries, 3 local problem (no key / unreadable latest.json). `main(argv) -> int` with `slot` positional and `--url` (default `https://clear25.xyz/api/refresh/metlife/`).
- Wrapper: `forecast_and_publish.sh <slot>` runs `/srv/clear_live/venv/bin/python /srv/clear_live/program/code/predict_live.py "$slot"`, then, only on exit 0, `/srv/clear_live/venv/bin/python /srv/clear_live/launch/publish_forecast.py "$slot" || true`, and exits with predict's code.

- [ ] **Step 1: Write failing tests** (`unittest`, a `http.server` in a thread that returns scripted status codes and records headers/bodies; `sleep` replaced by a recorder):
  - `test_sends_when_slot_matches` – 200 → returns 0, one request, `Authorization: Bearer <key from tmp file>`, body equals the file bytes.
  - `test_skips_other_slot` – `latest.json` issue `2026-12-21T16:00Z`, slot `2026-12-21T22` → 0, no request.
  - `test_retries_5xx_then_ok` – 500, 503, 200 → 0, waits `[60, 120]`.
  - `test_gives_up` – four 502 → 2, waits `[60, 120, 240]`.
  - `test_stops_on_400` → 1 after one request; `test_409_is_fine` → 0 after one request.
  - `test_missing_latest` and `test_empty_key` → 3, no request, a log line.
  - `test_log_never_contains_key` – after every scenario, the key string is not in the log file.
- [ ] **Step 2: Run** `python -m unittest test_publish_forecast -v` in the launch folder – FAIL.
- [ ] **Step 3: Implement** with `urllib.request`. Log line per attempt: UTC time, slot, attempt number, `HTTP <code>` or `network error <ExceptionClassName>` – no bodies, no headers, no key. Wrapper uses `set -u`, not `set -e`.
- [ ] **Step 4: Run** the tests – PASS. `bash -n forecast_and_publish.sh`.
- [ ] **Step 5:** Copy both files to `/srv/clear_live/launch/` (`scp`), `chmod +x` the wrapper. Do **not** change `config.json` yet (Task 6).

### Task 5: Repo notes and PR

**Files:**
- Modify: `CLAUDE.md` (repo root of the worktree; a short "MetLife forecast page" entry at the end: endpoints, env var name, store key, that the VM is the only writer, where the publisher lives)

- [ ] **Step 1:** Run the full site suite `manage.py test dashboard.tests` – PASS. `manage.py check` – no issues.
- [ ] **Step 2: Commit** `docs: note the MetLife forecast page in CLAUDE.md`.
- [ ] **Step 3:** Push `feature/metlife-forecast-page` and open a short PR into `main` (what changed, what was checked, what Ryan must do: set `METLIFE_PUBLISH_SECRET`, merge). Bind it with the ccd_pr tools.

### Task 6: Go live (with Ryan)

- [ ] **Step 1 (Ryan):** On the VM: `umask 077; python3 -c "import secrets; print(secrets.token_urlsafe(32))" > /srv/clear_live/keys/site_publish_key.txt`. Check only that the file exists and is not empty (`test -s`).
- [ ] **Step 2 (Ryan):** Add the same value to Vercel project clear-prediction-app as `METLIFE_PUBLISH_SECRET` (Production), merge the PR, wait for the production deploy.
- [ ] **Step 3:** Check `https://clear25.xyz/metlife/` shows "The first forecast has not arrived yet" and `GET /api/metlife/` returns `{"available": false}`; a POST without a key returns 401.
- [ ] **Step 4:** On the VM, back up `config.json` to `manual_logs/config.before_publish.json`, set `"after_collection": ["/bin/bash", "/srv/clear_live/launch/forecast_and_publish.sh"]`, check the JSON parses and `purpleair.enabled` is still false.
- [ ] **Step 5:** Publish the current forecast once by hand: `/srv/clear_live/venv/bin/python /srv/clear_live/launch/publish_forecast.py <issue slot of latest.json>`; check `publish.log` shows HTTP 200 and the live page shows that issue time with the same numbers as its `summary.txt`.
- [ ] **Step 6:** After the next scheduled slot, check the journal has "prediction ended with code 0", `publish.log` has a 200 for that slot, and the page moved to the new issue time.
