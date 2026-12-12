# Speediance Gym Monster for Home Assistant

[Version française](README.fr.md)

A Home Assistant custom integration that reads your workout history and health metrics from the Speediance cloud and exposes them as sensors, two read-only services and a "workout completed" event. Tested with a **Gym Monster 3**.

> **Warning: unofficial integration.** It relies on the Speediance mobile-app API, which was reverse-engineered and is not documented or supported by Speediance. It can break at any time without notice, and using it may conflict with Speediance's Terms of Service. Use it only with your own account, at your own risk.

## Installation

### HACS (custom repository)

1. In HACS, open the menu, then **Custom repositories**.
2. Add `https://github.com/Christophe668/speediance-ha` with category **Integration**.
3. Install **Speediance Gym Monster** and restart Home Assistant.

### Manual

Copy `custom_components/speediance` into the `custom_components` folder of your Home Assistant configuration and restart.

Requires Home Assistant 2026.10.0 or newer.

## Setup

Go to **Settings > Devices & services > Add integration > Speediance** and enter:

- **Email and password** of your Speediance account. If you created the account with Google or Apple sign-in, first set a password in the Speediance app.
- **Region**: `Auto` (tries EU, then Global), `EU` or `Global`.
- **Unit**: `kg` or `lb`. This is only a label: no conversion is done. Pick the unit your Speediance app displays, so the volume values match.

### Session slots (important)

Speediance allows a single active session per client type. Logging in as a type kicks out whoever was using it. This integration therefore uses the **NANO** slot by default (or **BIKE**) and never the **SOFTWARE** (phone app) or **HARDWARE** (the machine) slots, so your phone and your Gym Monster stay signed in.

If you own a Speediance Nano or Bike that uses the NANO slot, open the integration **Options** and choose `BIKE` instead (or the reverse). Saving the options reloads the integration.

If another client keeps taking the slot, after three consecutive conflicts polling pauses and a **session_conflict** repair issue appears. To fix it: pick the other slot in the options (or sign the other client out) and reload the integration. The issue clears automatically once a refresh succeeds.

### Polling

- Workouts: every 15 minutes by default (configurable in the options, minimum 5). The last 35 days are fetched.
- Health metrics (training load, physical condition, muscle fatigue, strength): every 60 minutes.

## Entities

| Entity | Meaning |
| --- | --- |
| Last workout | Title of the most recent workout; attributes: start, duration_min, volume, unit, calories, training_id |
| Last workout time | Timestamp of the most recent workout |
| Days since last workout | Whole days since the latest workout |
| Workouts this week | Workouts done in the current week |
| Volume 7 days | Total lifted volume over the last 7 days, in kg or lb per your unit setting |
| Training time 7 days | Minutes trained over the last 7 days |
| Calories 7 days | Calories burned over the last 7 days (kcal) |
| Training load today | Today's training load (TRIMP); attributes: recommend_min, recommend_max |
| Physical condition | Physical condition score; attributes: fitness, fatigue, status |
| Strength score | Overall strength score; attributes: per-region score and one-rep max (chest, legs, back, shoulder), weak_side, imbalance |
| Most fatigued muscle group | Muscle group with the highest fatigue; attributes: fatigue per muscle group |
| Chest / Shoulders / Back / Glutes / Legs / Arms / Core / Full body fatigue | One sensor per muscle group reported by Speediance: fatigue level from 1 (low) to 3 (high); attributes: part_id, load_status. An unknown group shows as "Muscle N fatigue" |

Health sensors are unavailable when their data could not be fetched. A value that is simply absent (for example no muscle fatigue data yet) shows as unknown.

## Services

These services return data (use "response variable" in scripts, or Developer tools > Actions). `config_entry_id` is optional when only one account is configured.

### `speediance.get_workouts`

```yaml
action: speediance.get_workouts
data:
  days: 14        # 1 to 90, default 14
  details: true   # optional, default false
response_variable: result
```

Returns `unit` and `workouts` (training_id, title, kind, start, duration_s, calories, volume, raw_type). With `details: true`, each workout also gets a `detail` object, but only for the **first 10** workouts (one request per workout, spaced out to be gentle on the API). Beyond that `detail` is `null` and the response contains `details_truncated: true`. Long numeric series in details are compacted into `{n, min, max, avg}`.

### `speediance.get_workout`

```yaml
action: speediance.get_workout
data:
  training_id: 123456
response_variable: result
```

Returns `unit`, `workout` and the full `detail` of one workout.

## Export to openGym

Optional. Workouts can be copied to a self-hosted [openGym](https://github.com/DuarteSantos8/openGym) server, exercise by exercise and set by set.

1. On the openGym server, enable its MCP endpoint (`COMPOSE_PROFILES=mcp` and `MCP=on` in `.env`, then `docker compose up -d`). Give the `mcp` container the same `TZ` as Home Assistant, otherwise start times shift and a workout exported right after it ends can be refused as "in the future".
2. In openGym, **Settings → Integrations → API tokens**: create a token with **Workouts** set to **Change directly**.
3. In the Speediance integration options, fill in the openGym address and the token.

From then on each new workout detected while polling is sent automatically. To send one by hand (or to preview it with `dry_run`):

```yaml
action: speediance.export_to_opengym
data:
  training_id: 123456   # optional, defaults to the latest workout
  dry_run: true         # optional, preview without saving
response_variable: result
```

How workouts are converted:

- Exercises are matched by name in openGym's library; those it does not know are created as your own exercises, under the Speediance muscle group (core when Speediance gives none).
- A set with counted reps becomes reps at the set's average load (its volume divided by its reps, both sides together), so the total volume matches Speediance. Sets without counted reps (warm-ups, stretches, ski intervals) become timed sets.
- Workouts for which Speediance returns no per-set data (most courses, some free lifts) are not exported.
- Sending the same workout twice does not duplicate it. Workouts completed while Home Assistant was stopped are not sent automatically; use the action.

## Event: `speediance_workout_completed`

Fired for each new workout detected while polling (not for existing history on first start).

| Field | Description |
| --- | --- |
| `training_id` | Workout identifier |
| `title` | Workout title |
| `start` | Local ISO start time |
| `duration_min` | Duration in minutes |
| `volume` | Total volume (in your configured unit) |
| `calories` | Calories burned |
| `unit` | `kg` or `lb` |

```yaml
automation:
  - alias: "Workout done"
    triggers:
      - trigger: event
        event_type: speediance_workout_completed
    actions:
      - action: notify.notify
        data:
          message: >-
            {{ trigger.event.data.title }}: {{ trigger.event.data.duration_min }} min,
            {{ trigger.event.data.volume }} {{ trigger.event.data.unit }},
            {{ trigger.event.data.calories }} kcal
```

## Diagnostics

Download diagnostics from the integration page when reporting an issue. Email, password, tokens and user identifiers are redacted. It includes the region, device slot, conflict count, coordinator status, workout count and which health fields are missing.

## Credits

Built with help from the API notes of [labatt/speediance-api](https://github.com/labatt/speediance-api), [stozo04/speediance-cli](https://github.com/stozo04/speediance-cli) and [xLuisx01x/ha-speediance](https://github.com/xLuisx01x/ha-speediance), all MIT licensed. Not affiliated with Speediance.

## License

MIT, see [LICENSE](LICENSE).
