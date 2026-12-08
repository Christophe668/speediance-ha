# Speediance Home Assistant Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A HACS-installable Home Assistant custom integration (`speediance`) that polls the unofficial Speediance cloud API for a Gym Monster 3 account and exposes workout/health sensors, a `speediance_workout_completed` event and read-only services.

**Architecture:** A pure-Python async API client (`api.py`, no HA imports) is built and validated first against the real account via a throwaway spike script (hard gate). The HA layer then wraps it: config flow → two `DataUpdateCoordinator`s (workouts 15 min, health 1 h) → sensors, event, services. Derived numbers (weekly counts, 7-day sums) live in pure functions in `stats.py`.

**Tech Stack:** Python (version pinned by the HA release, see Task 4), aiohttp, Home Assistant custom component APIs, pytest + pytest-asyncio + aioresponses, pytest-homeassistant-custom-component, uv.

**Spec:** `docs/superpowers/specs/2026-12-08-speediance-ha-design.md`

## Global Constraints

- Domain `speediance`; package `custom_components/speediance/`.
- Login **only** with `App_type: NANO` (default) or `BIKE` (option). Never `SOFTWARE` or `HARDWARE` — no code path may send those values. Non-SOFTWARE logins send `Versioncode: 1`.
- Base URLs: Global `https://api2.speediance.com/api`, EU `https://euapi.speediance.com/api`. Region `Auto` tries EU then Global (first one where `verifyIdentity` returns `isExist: true`).
- Envelope `{"code", "message", "data"}`; `code` 0 = success, 90 = slot taken by another client, 91 = expired.
- Code 90 policy: one re-login; if 90 recurs, pause until next cycle; after 3 consecutive 90s stop re-logging-in and raise an HA repair issue `session_conflict`. Never loop.
- Code 91: immediate re-login, retry the request once.
- Weights are labelled with the configured unit (`kg`/`lb`), **never converted**.
- Polling: workouts every 15 min (option, min 5), health every 60 min.
- Read-only in v1: no POST other than the two login routes.
- Never log password or token; diagnostics redact `email`, `password`, `token`, `app_user_id`.
- Long workout lists are never stored in entity attributes; they're only returned by services.
- Event `speediance_workout_completed`: none on first setup; one per new workout, chronological; last seen id persisted via `homeassistant.helpers.storage.Store`.
- Licence MIT. User-facing strings in `en` and `fr`.

## Review Focus

1. **Workout with missing fields** (no `startTimestamp`, null `totalCapacity`, empty title) → parsed with defaults, never crashes the coordinator. Test in Task 2.
2. **Week boundary / timezone**: a workout at Sunday 23:30 local must count in that week, not the next; "days since" uses local dates. Test in Task 5.
3. **HA restart after workouts happened while down** → events fire for those workouts (stored last id older than newest), not duplicated for already-seen ones. Test in Task 5.
4. **Health endpoints return `code` ≠ 0 or empty data** (stats routes unsupported for GM3) → health sensors become `unavailable`/`unknown`, workout sensors unaffected. Test in Task 5.
5. **Password changed in the Speediance app** → reauth flow starts, no retry storm. Test in Task 4.

---

### Task 1: Project scaffold + API client core (auth, headers, envelope, errors)

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `LICENSE`, `custom_components/speediance/__init__.py` (empty for now), `custom_components/speediance/const.py`, `custom_components/speediance/api.py`
- Test: `tests/api/test_client.py`, `tests/api/conftest.py`

**Interfaces:**
- Produces (`api.py`):
  - `class SpeedianceError(Exception)`, `class SpeedianceAuthError(SpeedianceError)`, `class SpeedianceSessionTakenError(SpeedianceError)`, `class SpeedianceApiError(SpeedianceError)` (carries `.code: int`)
  - `class SpeedianceClient(session: aiohttp.ClientSession, email: str, password: str, region: str = "Auto", app_type: str = "NANO")`
  - `async login() -> None` (sets `.region` to the resolved region, `.user_id: str`)
  - `async request(method: str, path: str, params: dict | None = None) -> Any` — returns `data`; applies the 91/90 rules (91 → re-login + retry once; 90 → re-login + retry once, second 90 raises `SpeedianceSessionTakenError`); other non-zero codes raise `SpeedianceApiError`.
- Produces (`const.py`): `DOMAIN`, `BASE_URLS`, `REGION_AUTO/EU/GLOBAL`, `APP_TYPES = ("NANO", "BIKE")`, `CODE_OK=0`, `CODE_SESSION_TAKEN=90`, `CODE_EXPIRED=91`, `MOBILE_DEVICES` (JSON string, same shape as ha-speediance).

- [ ] **Step 1:** `uv init --no-workspace`, add dev deps `pytest pytest-asyncio aioresponses aiohttp`; `pyproject.toml` sets `asyncio_mode = "auto"`. MIT `LICENSE`, `.gitignore` (venv, `__pycache__`, `.env`, `spike_output*`).
- [ ] **Step 2: Write failing tests** in `tests/api/test_client.py` with `aioresponses`:
  - `test_login_uses_nano_slot`: both login POSTs carry header `App_type == "NANO"` and `Versioncode == "1"`; after login `client.user_id == "123"`.
  - `test_never_sends_software_or_hardware`: constructing with `app_type="SOFTWARE"` or `"HARDWARE"` raises `ValueError`.
  - `test_auto_region_falls_back_to_global`: EU `verifyIdentity` returns `isExist: false`, Global returns true → `client.region == "Global"`.
  - `test_bad_password_raises_auth_error`: `byPass` returns `code` 1 → `SpeedianceAuthError`.
  - `test_expired_token_relogs_once`: GET returns 91 then 0 → returns data, exactly 2 login sequences total.
  - `test_session_taken_twice_raises`: GET returns 90, re-login, GET returns 90 → `SpeedianceSessionTakenError`; no third login.
  - `test_other_code_raises_api_error`: code 10 → `SpeedianceApiError` with `.code == 10`.
  - `test_token_not_in_logs(caplog)`: after login + request, token and password strings absent from `caplog.text`.
- [ ] **Step 3:** Run `uv run pytest tests/api -v` → FAIL (import errors).
- [ ] **Step 4:** Implement `const.py` and `api.py` per Interfaces. Headers per spec (`Timestamp` ms, `Timezone` IANA name of local tz with ASCII only, `Utc_offset` `+0100` form, `Mobiledevices`, `Accept-Language: en`, `Content-Type: application/json`). 30 s timeout; `aiohttp.ClientError`/timeout → `SpeedianceError`. An `asyncio.Lock` guards login.
- [ ] **Step 5:** `uv run pytest tests/api -v` → all PASS.
- [ ] **Step 6:** Commit `feat(api): client core with NANO slot auth and session rules`.

### Task 2: API read methods + parsing

**Files:**
- Modify: `custom_components/speediance/api.py`
- Create: `custom_components/speediance/models.py`
- Test: `tests/api/test_reads.py`, `tests/fixtures/*.json`

**Interfaces:**
- Produces (`models.py`): `@dataclass(frozen=True) Workout(training_id: int, title: str, kind: str, start: datetime | None, duration_s: int, calories: int, volume: float, raw_type: int)` with `as_dict() -> dict`; `parse_workouts(data: Any) -> list[Workout]` (newest first; tolerant of missing/None fields).
- Produces (`api.py` methods on `SpeedianceClient`):
  - `async fetch_workouts(start: date, end: date) -> list[Workout]` — `GET /mobile/v2/report/userTrainingDataRecord?startDate=&endDate=`
  - `async fetch_workout_detail(training_id: int, raw_type: int) -> dict` — tries `/app/trainingInfo/{cttTrainingInfo|courseTrainingInfo|freeTraining}/{id}` (+ matching `...Detail`) in the order raw_type 5 → ctt first; 2/6 → course first; else free first; returns `{"kind", "info", "detail"}`; raises `SpeedianceApiError` if none returns data.
  - `async fetch_training_load(start: date, end: date) -> list[dict]` — `/mobile/userHealth/trainingLoad/dateRange`
  - `async fetch_physical_condition(day: date) -> dict | None` — `/mobile/userHealth/physicalCondition/detailByDate?dateStr=`
  - `async fetch_muscle_fatigue() -> list[dict]` — `/app/userDataStat/trainingPartFatigueInfo`
  - `async fetch_strength_score() -> dict | None` — `/app/strengthScore/summary`

- [ ] **Step 1: Write failing tests** (fixtures hand-written from field names in the spec sources):
  - `test_parse_workouts_sorted_newest_first`
  - `test_parse_workouts_ms_and_s_timestamps` (`startTimestamp` 1733680000000 and 1733680000 both → same datetime)
  - `test_parse_workouts_missing_fields`: record `{"trainingId": 7}` → `Workout(title="Workout", start=None, volume=0.0, ...)`; non-dict items skipped.
  - `test_fetch_workouts_query_params`: URL contains `startDate=2026-12-01&endDate=2026-12-08`.
  - `test_fetch_workout_detail_order_for_program`: raw_type 5 hits `cttTrainingInfo` first.
  - `test_fetch_physical_condition_empty_returns_none`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `uv run pytest tests/api -v` → PASS.
- [ ] **Step 5:** Commit `feat(api): workout and health read methods`.

### Task 3: GM3 spike script — HARD GATE

**Files:**
- Create: `scripts/spike_gm3.py`

**Interfaces:**
- Consumes: `SpeedianceClient` and fetch methods from Tasks 1–2 (imports `custom_components.speediance.api` by path; no HA needed).

- [ ] **Step 1:** Write `scripts/spike_gm3.py`: reads `SPEEDIANCE_EMAIL`, `SPEEDIANCE_PASSWORD`, optional `SPEEDIANCE_REGION` from env; logs in on NANO; calls every fetch method (workouts last 14 days, detail of the newest, training load last 7 days, physical condition today, muscle fatigue, strength score). For each call prints: OK/error code, record count, **field names and value types only** (no values), plus resolved region and any `deviceType`/`device_type` field values seen. Also prints `volume` and `title` of the newest workout so Christophe can compare against the app (unit check). Writes nothing to the API (GET only after login). Never calls logout (leave the NANO session alone).
- [ ] **Step 2:** Run locally with fake env to check it fails cleanly with an auth error (no traceback with secrets).
- [ ] **Step 3:** Commit `chore: GM3 validation spike`.
- [ ] **Step 4: STOP.** Ask Christophe to run `SPEEDIANCE_EMAIL=… SPEEDIANCE_PASSWORD=… uv run python scripts/spike_gm3.py` and paste the output. Confirm with him: phone and GM3 still signed in afterwards; newest workout's volume matches the app in kg.
  - Login or workouts fail → stop, report, return to design.
  - Only health routes fail → continue; drop the affected sensors in Task 6.
  - Field names differ from fixtures → update `models.py`/fixtures (Task 2 tests) first.

### Task 4: Integration skeleton + config flow (setup, reauth, options)

**Files:**
- Create: `custom_components/speediance/manifest.json`, `config_flow.py`, `strings.json`, `translations/en.json`, `translations/fr.json`; Modify: `__init__.py`, `const.py`
- Test: `tests/ha/conftest.py`, `tests/ha/test_config_flow.py`, `tests/ha/test_init.py`

**Interfaces:**
- Produces (`const.py`): `CONF_REGION`, `CONF_UNIT` (`"kg"|"lb"`), `CONF_APP_TYPE`, `CONF_SCAN_MINUTES` (default 15, min 5).
- Produces (`__init__.py`): `async_setup_entry(hass, entry) -> bool`, `async_unload_entry(hass, entry) -> bool`; `entry.runtime_data: SpeedianceRuntimeData(client, workouts: WorkoutsCoordinator, health: HealthCoordinator)` (coordinator classes come from Task 5; in this task `runtime_data` holds only `client`).
- `manifest.json`: `"iot_class": "cloud_polling"`, `"config_flow": true`, `"integration_type": "service"`, `"version": "0.1.0"`, `"requirements": []`.

- [ ] **Step 1:** Find Christophe's HA version via the Home Assistant connector (`ha_get_overview`); pin `pytest-homeassistant-custom-component` to the release matching it and the Python version it requires (`uv python pin`).
- [ ] **Step 2: Failing tests:**
  - `test_user_flow_creates_entry`: valid creds → entry title = email, `unique_id == "123"` (appUserId), data has `region` resolved (not `Auto`).
  - `test_user_flow_invalid_auth`: `SpeedianceAuthError` → form error `invalid_auth`.
  - `test_user_flow_cannot_connect`: `SpeedianceError` → `cannot_connect`.
  - `test_duplicate_account_aborts`: same appUserId → abort `already_configured`.
  - `test_reauth_flow_updates_password`.
  - `test_setup_auth_failure_starts_reauth`: login raises `SpeedianceAuthError` at setup → `ConfigEntryAuthFailed` → a reauth flow is in progress, and the client was called once (no retry storm).
  - `test_options_flow_scan_minutes_min_5`: value 3 rejected.
- [ ] **Step 3:** Run `uv run pytest tests/ha -v` → FAIL.
- [ ] **Step 4:** Implement. Form fields: email, password, region (`Auto`/`EU`/`Global`), unit (`kg`/`lb`); options: scan minutes, app_type (`NANO`/`BIKE`). Client uses `async_get_clientsession(hass)`. French strings in `translations/fr.json`.
- [ ] **Step 5:** Run → PASS.
- [ ] **Step 6:** Commit `feat: config flow, reauth and options`.

### Task 5: Stats, coordinators, session-conflict policy, workout event

**Files:**
- Create: `custom_components/speediance/stats.py`, `coordinator.py`
- Modify: `__init__.py`
- Test: `tests/test_stats.py`, `tests/ha/test_coordinator.py`

**Interfaces:**
- Produces (`stats.py`, pure, all take `now: datetime` tz-aware local):
  - `days_since_last(workouts: list[Workout], now) -> int | None`
  - `workouts_this_week(workouts, now) -> int` (ISO week, Monday 00:00 local)
  - `rolling_7d(workouts, now) -> Rolling(volume: float, minutes: float, calories: int)`
  - `new_workouts(workouts, last_seen_id: int | None, last_seen_start: datetime | None) -> list[Workout]` (oldest first)
- Produces (`coordinator.py`):
  - `WorkoutsCoordinator(DataUpdateCoordinator[WorkoutsData])`; `WorkoutsData(workouts: list[Workout], latest: Workout | None, days_since: int | None, week_count: int, rolling: Rolling)`; fetch window 35 days; interval from options.
  - `HealthCoordinator(DataUpdateCoordinator[HealthData])`, 60 min; `HealthData(training_load: dict | None, condition: dict | None, muscle_fatigue: list[dict] | None, strength: dict | None)` — each fetch independent; a failing one yields `None` for that field only.
  - `EVENT_WORKOUT_COMPLETED = "speediance_workout_completed"`, payload keys `training_id, title, start, duration_min, volume, calories, unit`.
  - Session-conflict counter shared via `SpeedianceRuntimeData.conflicts: int`.

- [ ] **Step 1: Failing tests (`test_stats.py`):**
  - `test_sunday_late_workout_counts_in_its_week` (Europe/Brussels, workout Sun 2026-12-06 23:30, now Mon 2026-12-07 08:00 → `workouts_this_week == 0`; now Sun 23:59 → 1).
  - `test_days_since_uses_local_dates` (workout 23:50 yesterday, now 00:10 → 1).
  - `test_rolling_7d_excludes_8_days_ago`.
  - `test_new_workouts_after_restart`: last seen = id 5; list has ids 7,6,5,4 → returns [6,7].
  - `test_new_workouts_first_run_is_empty`: `last_seen_id=None` → `[]`.
- [ ] **Step 2: Failing tests (`test_coordinator.py`)** with a mocked client:
  - `test_no_event_on_first_refresh`
  - `test_one_event_per_new_workout_chronological` (two new → two events, older first)
  - `test_last_seen_persisted_across_reload` (reload entry → no duplicate event)
  - `test_health_partial_failure` (`fetch_strength_score` raises `SpeedianceApiError` → `health.data.strength is None`, other fields set, coordinator `last_update_success` True)
  - `test_session_taken_three_times_creates_repair_issue`: `SpeedianceSessionTakenError` on 3 consecutive refreshes → `UpdateFailed` each time, issue `session_conflict` exists in issue registry after the 3rd, and the 4th refresh does **not** call the client; issue cleared and counter reset after a successful options-flow save or HA reload.
  - `test_success_resets_conflict_counter`.
- [ ] **Step 3:** Run → FAIL.
- [ ] **Step 4:** Implement. Store key `speediance.<entry_id>` holds `{"last_id", "last_start"}`. Add `strings.json` issue text (en/fr) explaining another client is using the NANO/BIKE slot.
- [ ] **Step 5:** Run `uv run pytest -v` → PASS.
- [ ] **Step 6:** Commit `feat: coordinators, stats and workout-completed event`.

### Task 6: Sensors and device

**Files:**
- Create: `custom_components/speediance/sensor.py`, `entity.py`
- Modify: `__init__.py` (forward `Platform.SENSOR`), translations
- Test: `tests/ha/test_sensor.py`

**Interfaces:**
- Consumes: `WorkoutsData`, `HealthData` (Task 5).
- Produces: one device `identifiers={(DOMAIN, user_id)}`, name "Gym Monster 3", manufacturer "Speediance". `SensorEntityDescription`s with `value_fn` / `attrs_fn`, `translation_key`s:

| key | value | unit / class |
|---|---|---|
| `last_workout` | title; attrs start, duration_min, volume, calories, training_id | — |
| `last_workout_time` | start | `device_class=timestamp` |
| `days_since_last_workout` | int | `d`, measurement |
| `workouts_this_week` | int | measurement |
| `volume_7d` | float | configured unit, measurement |
| `training_time_7d` | float | `min`, `device_class=duration` |
| `calories_7d` | int | `kcal`, measurement |
| `training_load_today` | TRIMP; attrs recommend_min/max | `TRIMP`, measurement |
| `physical_condition` | score 0–100; attrs fitness, fatigue, status | measurement |
| `strength_score` | totalScore; attrs per region | measurement |
| `most_fatigued_muscle` | group name (via `trainingPartId2` map; unknown → id); attrs all groups | — |

  Health sensors report `available = False` when their `HealthData` field is `None`. Drop any sensor Task 3 showed unsupported.

- [ ] **Step 1: Failing tests:** `test_sensors_created_with_device`, `test_volume_unit_is_configured_unit_not_converted` (unit `lb`, API volume 1000 → state `1000`, unit `lb`), `test_health_sensor_unavailable_when_field_none`, `test_no_workout_list_in_attributes` (no attribute value is a list longer than 20).
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: sensors`.

### Task 7: Read-only services

**Files:**
- Create: `custom_components/speediance/services.py`, `services.yaml`
- Modify: `__init__.py` (`async_setup` registers services once), translations
- Test: `tests/ha/test_services.py`

**Interfaces:**
- `speediance.get_workouts(config_entry_id?: str, days: int = 14 [1–90], details: bool = false)` → response `{"unit", "workouts": [Workout.as_dict() (+ "detail" compacted when details)]}`; `SupportsResponse.ONLY`.
- `speediance.get_workout(config_entry_id?: str, training_id: int)` → `{"unit", "workout": {...}, "detail": {...}}`.
- Single entry → `config_entry_id` optional. Compaction: numeric lists > 8 items → `{n,min,max,avg}` (same rule as ha-speediance `compact`).

- [ ] **Step 1: Failing tests:** `test_get_workouts_response`, `test_get_workouts_days_out_of_range_rejected`, `test_get_workout_unknown_id_raises_service_validation_error`, `test_details_are_compacted`.
- [ ] **Step 2–4:** FAIL → implement → PASS.
- [ ] **Step 5:** Commit `feat: read-only services`.

### Task 8: Diagnostics, HACS packaging, README

**Files:**
- Create: `custom_components/speediance/diagnostics.py`, `hacs.json`, `README.md`, `README.fr.md`
- Test: `tests/ha/test_diagnostics.py`

- [ ] **Step 1: Failing test** `test_diagnostics_redacts_secrets`: output contains no email, password, token or user id string.
- [ ] **Step 2–4:** FAIL → implement with `async_redact_data` → PASS.
- [ ] **Step 5:** `hacs.json` `{"name": "Speediance Gym Monster", "homeassistant": "<min version from Task 4>"}`. READMEs: install via HACS custom repo, unofficial-API warning, explanation of NANO/BIKE slot and why never SOFTWARE/HARDWARE, entity list, services, event example.
- [ ] **Step 6:** Run full suite `uv run pytest -v` → PASS; `uv run python -m compileall custom_components` clean.
- [ ] **Step 7:** Commit `docs: README, HACS and diagnostics`.

### Task 9: Install in Christophe's HA + dashboard + example automations

Requires Christophe's go-ahead at each write (uses the Home Assistant connector; load `ha_get_skill_guide` first).

- [ ] **Step 1:** Ask Christophe to push the repo to his GitHub (or confirm the name) and add it as a HACS custom repository; install and add the integration via UI (he types the password in HA, not in chat).
- [ ] **Step 2:** Verify with `ha_search`/`ha_get_state` that all sensors exist and have values; check `ha_get_logs` for `speediance` errors.
- [ ] **Step 3:** Propose and, on approval, create:
  - automation "Rappel entraînement": trigger `days_since_last_workout` ≥ 3 at 18:00, notify phone.
  - automation "Résumé de séance": trigger event `speediance_workout_completed`, notify with title, duration, volume.
  - dashboard view "Gym" with the sensors (tile/entities + statistics graph for `volume_7d`).
- [ ] **Step 4:** Ask Christophe to do one workout and confirm the summary notification arrives.
