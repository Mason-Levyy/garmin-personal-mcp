# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Fixed

- `garmin_analyze_activity` times pauses from the watch's timer stops and
  restarts. It lost the seconds between the last sample and a stop, and counted
  paused time when a sample was recorded mid-pause. `timer_s`, zone times,
  best efforts and decoupling can change for activities with pauses.

## [0.7.0] - 2026-12-26

### Added

- `GARMIN_MCP_TOOLS` limits which tools the server offers, for clients where
  30 is too many. Set it to a comma-separated list of groups (`common`,
  `daily`, `sleep`, `activities`, `body`, `profile`, `cycle`) or tool names.
  Leave it unset to keep every tool, as before. With Docker Compose, add
  `- GARMIN_MCP_TOOLS` under `environment` in an existing `compose.yaml`. The
  server's instructions now tell every client's model that some tools may be
  turned off.

### Fixed

- `--http --host ::1` accepts requests addressed to `[::1]`, which were
  refused with "Invalid Host header". `localhost` already worked.
- Connection errors name the actual problem: an empty
  `GARMIN_PERSONAL_API_KEY` hiding the saved key, a web page from a proxy or
  captive portal in place of Garmin's reply, or a request Garmin refuses even
  though it accepts the key. `auth` no longer says a key was rejected when
  Garmin had an outage.
- A key file or token cache that can't be read or written is named as the
  problem, instead of a connection error or a crash.
- A key with a line break, curly quote or invisible space in it gets a message
  saying so, instead of a connection error or a crash.
- Errors from Garmin are cut to 500 characters, so a gateway's HTML
  page no longer fills the model's context.
- `garmin_analyze_activity` no longer invents fastest times across long gaps
  between recorded samples or past a sample without a distance, merges samples
  that share a second instead of dropping one, and says when an activity is too
  short for decoupling rather than claiming it has no speed or heart rate.
  `series` points inside a gap of over a minute no longer carry a made-up
  `distance_m`.
- Laps that leave out their sub-sport take it from the session, so pool swims
  recorded that way no longer get fastest distances.
- An empty FIT file is reported as unreadable instead of as having no laps.
- `garmin_analyze_activity` no longer joins separate legs of one sport in a
  multisport file, such as the two runs of a duathlon. The time between them
  counted toward `timer_s`, and best efforts and fastest times could span it.
  A leg's last sample now lasts until the leg ends, so `timer_s` can be higher
  for multisport files with widely spaced samples.
- `garmin_analyze_activity` no longer treats a timer stop and restart within
  the same second as a pause, which cut long efforts short.

## [0.6.0] - 2026-12-22

### Added

- `garmin_analyze_activity`: second-by-second analysis of an activity from
  its original FIT file, read in memory with the existing decoder: compact
  per-lap time in heart rate and power zones with shared `zone_boundaries`
  (from the watch's own zone messages, or counted from heart rate samples
  against another lap's watch zones or else the account's), best average
  power, pace and heart rate over 5 s, 1, 5, 20 and 60 min, fastest times
  over 400 m to the marathon (never spanning pauses, which come from the
  file's timer stop events, and left out for pool swims), aerobic decoupling
  (Pa:HR for runs, Pw:HR or Pa:HR for other sports) for efforts of 20 min or
  more after a skipped warmup (`decoupling_skip_s`, 10 min by default), and
  an optional downsampled time series (`include_series`,
  `series_interval_s`). `sport` selects one leg of a multisport activity
  (required when a file has multiple sports, as in a brick). No GPS
  positions are returned and nothing is saved on disk.

## [0.5.0] - 2026-12-18

### Added

- `garmin_get_activity_laps`: every lap of an activity (auto laps,
  lap-button presses, workout steps) with its sport, time, distance, pace,
  heart rate (including the heart rate when the lap ended), cadence, step
  length, power and normalized power, ascent, and for pool swims lengths and
  stroke. An optional `sport` keeps one leg of a multisport activity, whose
  legs Garmin serves the file of the whole event. It reads the activity's
  original FIT file in memory, with a small FIT decoder that needs no new
  dependency, and saves nothing on disk. `garmin_get_activity` now points to
  it for per-lap values.
- Server instructions, which MCP clients show the model before the tool
  list: which tool to pick for one day, one night, a trend, or a workout,
  how dates and empty results work, and to check the user's measurement
  system before converting units.

### Fixed

- `garmin_get_hrv_summaries` accepts ranges of any length. Garmin rejects more
  than 367 days in one request with HTTP 400 (the reference documents no
  limit), so longer ranges are now fetched 366 days at a time and their
  nights merged into one `hrvSummaries` list. Ranges up to a year return
  exactly what they did before. The descriptions of it and of
  `garmin_get_vo2_max`, which was already split this way, now say so.
- A response from Garmin that isn't JSON, such as an HTML maintenance page,
  is now reported as such by the tools, `auth` and `auth --check`, instead of
  as "Couldn't reach Garmin" with a hint to check the internet connection.

### Changed

- Tool descriptions now name the sibling tool to use instead where two
  overlap: day overview, daily summary, and daily summaries; one night and
  trends of sleep and HRV; heart rate, steps, stress, and hydration; weight
  and weight goals; activity workouts and laps; and the two menstrual cycle
  tools. `garmin_get_sleep` now says that fields the device doesn't record
  are null or missing. These tools' parameters and defaults are unchanged,
  but models read the descriptions, so they may pick tools differently.
- `garmin_get_sleep` for a night with no sleep recorded now returns
  `{"no_data": ...}`, like every other tool with nothing to report, and the
  `sleep` section of `garmin_get_day` is `null`. Before, Garmin's record of
  about 20 null or false fields came back as is. Nights with any recorded
  value are unchanged. **Migration:** if a script or prompt checks for a
  sleep record whose `id` is null, check for `no_data` (or a null `sleep`
  section in `garmin_get_day`) instead.
- `--host`, `--port` and `--allowed-host` without `--http`, and `--http` or
  those flags with `auth`, now log a warning on stderr saying they are
  ignored. Before, they were ignored silently. The server still starts as
  before.

## [0.4.0] - 2026-12-04

### Added

- `garmin_get_vo2_max`: daily VO2 Max across a date range, optionally filtered
  by sport (the `/metrics-service/metrics/maxmet/daily` endpoint, which had no
  tool yet). Ranges longer than 366 days, the most Garmin accepts per request,
  are split into several requests.
- `garmin_get_activity_types`: every activity type key and its parent key
  (the `/activity-service/activity/activityTypes/simple` endpoint, which had
  no tool yet), so a model can use valid `activity_type` and
  `activity_subtype` filters in `garmin_search_activities`, whose description
  now points to it.
- MCP clients now see the server's version, title, and website in
  `serverInfo` (the version was empty). The server name is still `garmin`.
- Docker: `compose.yaml` passes `TZ` through, and the Registry's Docker
  package lists it, so tools that default to today can use your date instead
  of UTC's. Set `TZ` (e.g. `TZ=America/Los_Angeles` in `.env`). Without it,
  the container stays on UTC as before.

### Changed

- `garmin_search_activities` describes how its dates default (neither: all
  dates; only `end`: the 7 days ending on it; only `start`: through today),
  and `garmin_get_day` says an empty section comes back as `null` or `[]`.
  Behavior is unchanged, but models read these descriptions, so they may
  pass dates differently.

### Fixed

- A `start` after today with no `end` no longer suggests swapping an `end`
  that wasn't passed.
- `garmin_download_activity` no longer saves a file when Garmin's response
  isn't a ZIP, which would have replaced an earlier good download. It now
  tells the model why nothing was saved instead of a bare "Error executing
  tool".

## [0.3.0] - 2026-11-02

### Added

- The Docker image is listed in the MCP Registry next to the PyPI package, so
  clients that install from the Registry can choose to run it in a container.

### Changed

- Require version 2 of the MCP Python SDK (`mcp>=2.3,<3`) instead of version 1.
  If another package in the same environment still needs MCP SDK 1.x, pin
  `garmin-personal-mcp==0.2.0` until it supports version 2. uvx, the Claude
  Code plugin, and the Docker image install into their own environments and
  aren't affected.
- A failed Garmin request still reaches the model with its reason under SDK 2,
  plus what to do next: wait and retry when rate limited, try later on a
  Garmin server error, check the connection when Garmin can't be reached.

## [0.2.0] - 2026-10-28

### Added

- A Docker image, `ghcr.io/mason-levyy/garmin-personal-mcp`, for amd64 and
  arm64, published with each release as `X.Y.Z` and `latest`, after the same
  version is on PyPI.
- A Docker Compose example for localhost HTTP with a persistent key and
  activity downloads in `./downloads`.

### Changed

- `garmin_download_activity` only saves inside the download folder
  (`GARMIN_MCP_DOWNLOAD_DIR`, else `~/Downloads/garmin`). Its `directory`
  argument now picks a subfolder of it, such as `races`, and a path that leads
  outside it (an absolute path elsewhere, `..`, or a symlink) is rejected, so a
  confused or prompt-injected model can't write files elsewhere on your
  machine. If you saved downloads somewhere else, set
  `GARMIN_MCP_DOWNLOAD_DIR` to that folder. To keep the old behavior for now,
  pin `garmin-personal-mcp==0.1.1`.
- The README opens with what the server is, who it's for, and that it's free,
  and the project is called Garmin Personal MCP everywhere, including the MCP
  Registry title (was "Garmin Connect"), so directories and search engines
  show one name.
- `server.json` adds a website link and the logo as an icon, and PyPI gets
  Homepage and Documentation links and more search keywords. These reach the
  Registry and PyPI with the next release.

## [0.1.1] - 2026-10-22

### Added

- A Claude Code plugin in `plugin/`, installable with
  `/plugin install garmin-personal-mcp --marketplace Mason-Levyy/garmin-personal-mcp`.
  It asks for the Personal API key at install, so no `auth` step is needed.
- One-click install buttons for Cursor, VS Code, and VS Code Insiders, and
  setup commands for Codex CLI and Gemini CLI.
- A logo in `assets/`, shown at the top of the README.

### Fixed

- `auth` and `auth --check` say Garmin couldn't be reached, instead of
  crashing with a traceback, when there's no connection or a proxy blocks it.

## [0.1.0] - 2026-10-22

### Added

- First release: an MCP server for Garmin Connect on Garmin's official
  Personal API, with a tool for every working endpoint in Garmin's reference
  (26 tools): daily summaries, steps, stress, hydration, Body Battery, heart
  rate, SpO2, wellness activities, sleep, HRV, weight, weight goals, the
  nutrition log, activity search with every documented filter, activity
  detail, workouts, and file download, profile settings, heart rate zones,
  fitness age, and menstrual cycle data, plus `garmin_get_day` for a one-day
  overview.
- `garmin-personal-mcp auth` saves a Personal API key after checking it with
  Garmin (or reads it from stdin when there's no terminal); `auth --check`
  reports whether the saved key still works.
- Ranges longer than an endpoint's documented limit are split into requests
  automatically.
- All-day sample arrays are left out by default (`include_samples` or `chunks`
  bring them back).
- Streamable HTTP transport (`--http`), with `--allowed-host` for running
  behind a reverse proxy.

[Unreleased]: https://github.com/Mason-Levyy/garmin-personal-mcp/compare/v0.7.0...HEAD
[0.7.0]: https://github.com/Mason-Levyy/garmin-personal-mcp/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/Mason-Levyy/garmin-personal-mcp/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/Mason-Levyy/garmin-personal-mcp/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/Mason-Levyy/garmin-personal-mcp/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/Mason-Levyy/garmin-personal-mcp/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/Mason-Levyy/garmin-personal-mcp/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/Mason-Levyy/garmin-personal-mcp/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/Mason-Levyy/garmin-personal-mcp/releases/tag/v0.1.0
