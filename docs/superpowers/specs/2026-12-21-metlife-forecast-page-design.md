# MetLife live forecast on clear25.xyz: design

Date: 2026-12-21. Branch: `feature/metlife-forecast-page` (off `main` at 28c3b92).

## Why

The CLEAR 2.0 MetLife ST-GNN now makes a forecast automatically on the Proxmox VM every 6 hours (issue times 04, 10, 16, 22 UTC).
Today those forecasts only exist as files on the VM. Ryan wants them on the public site so anyone can see them without SSH.

## Goals

- A public page `/metlife/` showing the newest forecast for the four places.
- The VM sends each new forecast to the site by itself, right after making it.
- Nobody but the VM can change what the page shows.

## Non-goals

- No forecast is computed on Vercel. The model needs torch and 38 GB of inputs; it stays on the VM.
- No history or archive of past forecasts on the site (the VM keeps them).
- No alerts, emails or push notices. This is a forecast to look at, not an alert system, and it never touches the Toronto
  alert engine (`evaluate.py`, `CachedResult(key="latest")`).

## Anti-goals (a failure even if it works)

- Showing a result of `--test-without-model` or any forecast with `"test": true`.
- Hiding the caveats (trained April to October only, PurpleAir off) or making the forecast look more certain than it is.
- An old forecast that looks current.
- A secret printed in a log, a commit or the chat.

## Approaches considered

- **A. The VM posts the forecast to a secret-protected endpoint; the site stores it in its existing `CachedResult` table. (chosen)**
  Same pattern as the Toronto forecast in `views/forecast.py`. No new service, package or storage. If the site is down when the VM
  posts, the VM retries; the page shows the forecast's age.
- B. The VM uploads to Vercel Blob. Adds a second storage system next to Supabase for no gain.
- C. The VM commits the JSON to the repo and Vercel redeploys. Four rebuilds a day, forecast commits in the git history, and repo
  write access on the VM.

Ryan picked A on 2026-12-21.

## What the VM sends

`/srv/clear_live/forecasts/latest.json`, as written by `predict_live.py` (about 15 KB, written with `allow_nan=False`). It is only
updated for forecasts that were collected on time and are the newest; late catch-up forecasts never reach `latest.json` and so never
reach the site. Fields used: `issue_time` (`"2026-12-21T22:00Z"`), `created`, `test`, `model`, `notes` (list of strings),
`problems_while_reading` (list of strings), `targets` (per place: `hours_with_a_monitor`, `newest_value_hours_ago`), `city`
(`p30_within3/6/12`, `p60_within3/6/12`, fractions 0 to 1) and `forecast`: 52 rows = 4 places x hours 0..12, each with `station`, `h`,
`valid_utc`, `valid_new_york`, `q05 q25 q50 q75 q95` (ug/m3), `p30 p60` (0 to 1), `call30 call60` (bool). `inputs` is not shown.

## Site side

**`POST /api/refresh/metlife/`** (new `views/metlife.py`; under `/api/refresh/`, so already exempt from the per-IP rate limit, like the
other secret-gated ingests).
- Auth: `Authorization: Bearer <METLIFE_PUBLISH_SECRET>`, checked with the existing `timing_safe_token_compare`. Its own secret, not
  `CRON_SECRET`, so the VM's key cannot trigger any other endpoint. Unset secret = every request refused (401). POST only; csrf-exempt
  like the other secret-gated endpoints.
- Validation, all or nothing (400 on any failure, nothing stored): body at most 64 KB; JSON that rejects `NaN`/`Infinity`;
  `test` must be exactly `false`; `issue_time` must match `YYYY-MM-DDTHH:00Z` with hour 04, 10, 16 or 22; exactly 52 forecast rows,
  4 places x h 0..12, each `valid_utc` equal to `issue_time` + h hours, each number finite and the quantiles in order
  (q05 <= q25 <= q50 <= q75 <= q95); probabilities in 0..1; strings length-capped. `notes` are caveats and are never cut: at most
  30 of at most 300 characters each, or the body is refused. `problems_while_reading` are diagnostics, and a degraded day makes many
  long ones, so they are cut instead: each to 300 characters ending in "…", the first 20 kept, then "… and N more". Only the fields listed above are kept (a whitelist); anything else in the body is dropped.
- An `issue_time` older than the stored one is refused (409), so a delayed retry can never replace a newer forecast. The same
  `issue_time` again replaces it (safe retry).
- Stored as `CachedResult(key="metlife_forecast")`, `readings` = the cleaned forecast plus `received` (server time).

**`GET /api/metlife/`**: public read of the stored forecast plus `age_hours` (now minus `issue_time`). Before the first forecast it
returns `{"available": false}`. This and the page also answer `HEAD`.

**`GET /metlife/`**: public page, server-rendered Django template, same dark style as `plan.html`.
```
CLEAR MetLife smoke forecast · issued Mon 21 Dec 5 PM New York · 2 h ago
[banner, only when issue_time is more than 8 h old: "This forecast is out of date. The newest one has not arrived."]
┌ Jersey City ─────┐ ┌ Union City ──────┐ ┌ Upper Manhattan ─┐ ┌ Paterson ────────┐
│ now about 4      │ │ ...              │ │ ...              │ │ ...              │
│ highest 7 at 7 PM│                     (one card per place; stack on phones)
│ likely 4 to 10   │
│ [12-hour chart]  │   median line, 25-75 band darker, 5-95 band lighter, time axis in New York time
│ no smoke alert   │   or "Smoke alert: 30 ug/m3 likely at 9 PM" when call30/call60 is true
└──────────────────┘
Chance at least one place reaches 30 ug/m3: 1% within 3 h · 2% within 6 h · 3% within 12 h   (same for 60)
Please note: [every string in notes, always shown] · ug/m3 are hourly means · research forecast, not an official air-quality alert
Details (folded): model name, created time, monitor coverage per place ("monitor values in N of the last 22 hours used, newest H h ago"), problems_while_reading
```
- "now about" = q50 at h 0; "highest" = largest q50 over h 0..12 and its hour; "likely" = q25..q75 of that hour, all rounded to whole
  numbers. This matches the VM's `summary.txt`.
- A stale forecast (more than 8 h old) must not read as current: each card adds an "Out of date" line, says "at issue time about"
  instead of "now about", and words the alert or no-alert line as what was forecast when issued. Past 12 h the banner also says the
  forecast's 12-hour window has passed.
- Charts are inline SVG drawn in the template from the stored numbers. No chart library and no new JavaScript; the page works with
  JavaScript off. All text goes through Django's auto-escaping.
- No forecast stored yet: the page says the first forecast has not arrived.
- A link to `/metlife/` from the site's navigation (my call; easy to drop).

## VM side

- New `/srv/clear_live/launch/forecast_and_publish.sh <slot>`: runs `predict_live.py <slot>` exactly as now, then, only if it ended with
  0 and `latest.json`'s `issue_time` is this slot (so a late catch-up slot posts nothing), runs a small stdlib-only Python publisher
  that POSTs `latest.json`. The script exits with `predict_live.py`'s code, so the
  collector's log line "prediction ended with code N" still means the forecast.
- Publisher: reads the secret from `/srv/clear_live/keys/site_publish_key.txt` (never printed or logged), sends to
  `https://clear25.xyz/api/refresh/metlife/` (the custom domain is not behind Vercel's login protection), timeout 30 s, up to 4 tries
  with 1, 2 and 4 minutes between them. Retries on network errors and 5xx; stops on 4xx (a 409 means the site already has a newer one,
  which is fine). Each attempt's time and HTTP status (never the body or the key) is appended to
  `/srv/clear_live/manual_logs/publish.log`. On an HTTP error the site's `error` text is added, cut to 80 characters. A URL that
  is not `https://` is refused without a request.
- `config.json` `after_collection` changes from `predict_live.py` to the wrapper. Backup kept first. The publish adds at most about
  8 minutes to the collector's existing 3000 s hook timeout.
- `--test-without-model` writes elsewhere and never updates `latest.json`; the site also refuses `test: true`. Two locks on that door.

## Secret handling (Ryan does these steps)

1. On the VM, Ryan makes the key file with a random value (a command I give him that writes it straight to the file without showing it),
   and sets it to mode 600.
2. Ryan adds the same value to the Vercel project as `METLIFE_PUBLISH_SECRET` (Production), then redeploys.
I never see, print or pass the value.

## Deploying

Work happens on `feature/metlife-forecast-page`; Ryan reviews and merges the PR. Production deploys from `main`. Until the env var is
set, the endpoint refuses everything and the page says no forecast yet, so merging first is harmless.

## Tests

New Django tests for the endpoint (no secret set, wrong secret, good forecast, `test: true`, NaN, bad row count, unordered quantiles,
older `issue_time`, same `issue_time` again, oversized body), the read API and the page (no forecast, fresh, stale over 8 h, alert
text, notes always shown). A local test of the publisher against a throwaway local server for the retry and stop-on-4xx rules. One
real end-to-end post from the VM after deploy, checked on the live page.

## Left to the builder

File layout inside `views/` and `templates/`, CSS details, the exact SVG drawing, test file location.
