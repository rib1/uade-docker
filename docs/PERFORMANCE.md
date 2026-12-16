# Performance Engineering

This repo now has a Docker-first benchmark harness for the web player. It follows the same pattern as the other test stacks: keep the application under Docker Compose, then run a dedicated one-off runner container against it.

The benchmark stack reuses the same fixture data as the endpoint test suite. Both flows prepare the shared `test-tmp` fixture volume through the same `test/prepare-endpoint-fixtures.sh` script.

The benchmark runner version pin lives in `test/docker-compose.tooling.yml`, alongside the other repo-managed test and quality tool image pins, so Dependabot can track it through the same `/test` Docker update flow.

## Cloud Run Startup Measurements

On 2026-11-03, replacing the GCS filesystem integration with the synchronous
Google Cloud Storage SDK reduced startup time in a controlled Cloud Run test.
The local backend now uses the Python standard library. The default image
supports local storage and GCS; S3 is an optional backend for custom images.

Three fresh revisions per implementation were invoked in alternating order,
using zero-traffic tagged URLs and `--no-deploy-health-check`. Runtime logs
confirmed that all six accepted instances started through autoscaling. Both
implementations used `us-central1`, 1 CPU, 2Gi memory, concurrency 8, CPU boost
disabled, and a 1-second HTTP `/health` startup probe with a 240-second allowance.
The test used an isolated, initially empty GCS cache prefix, test mode, disabled
rate limiting, and enabled cache timing debug output. Production was unchanged
during the comparison.

| Measurement | Previous backend | Storage SDK |
| --- | --- | --- |
| Cold first-page samples | 10.82s, 8.21s, 9.75s | 4.23s, 10.29s, 6.61s |
| Median cold first page | 9.75s | 6.61s |
| Mean cold first page | 9.60s | 7.04s |
| Median worker boot to successful startup probe | 8.26s | 3.66s |

Median first-page latency improved by approximately 32%, and median worker boot
to readiness improved by approximately 56%. The slow SDK request is included:
three samples do not establish tail latency or a production SLO. A populated
cache can also add cleanup work beyond this initially empty-cache comparison.
Earlier diagnostics confirmed that importing the previous provider's dependency
graph (4.41s median) was the main bottleneck, while SDK client construction
after import took 16ms.

### Deferred GCS Initialization

A second comparison on 2026-11-03 measured deferring SDK import, client creation,
and startup GCS cleanup. Three fresh revisions per variant were invoked in
alternating eager/deferred order through zero-traffic tagged URLs with deployment
health checks disabled. Logs confirmed that every instance started through
autoscaling after its cold request began. Both variants used the same region,
1 CPU, 2Gi memory, concurrency 8, CPU boost off, and a 1-second HTTP startup probe.
Each trial had an isolated, initially empty GCS cache prefix; test mode was on,
rate limiting and health cache debug were off. After HTML, health, and static
requests, each instance converted the same uploaded `space_debris.mod` fixture.

| Measurement | Eager SDK | Deferred SDK |
| --- | --- | --- |
| Cold HTML samples | 6.760s, 6.024s, 6.109s | 4.514s, 4.274s, 3.724s |
| Median cold HTML | 6.109s | 4.274s |
| Median instance start to successful startup probe | 5.756s | 3.922s |
| Median worker boot to successful startup probe | 4.639s | 2.766s |
| First conversion samples | 10.563s, 11.593s, 11.720s | 14.670s, 12.534s, 14.499s |
| Median first conversion | 11.593s | 14.499s |
| Median per-trial HTML + first conversion duration | 17.616s | 18.222s |

Median cold HTML improved by 1.835s (30%). First conversion was 2.906s slower
at the median. The sum above excludes intervening health/static checks and is
not a browser time-to-play measurement. These three-sample results confirm
earlier UI readiness, without establishing faster first playback or tail latency.
The experiment combines SDK/client deferral with moving cleanup; it does not
isolate bucket construction. Conversion and storage I/O variability also affect
the observed first-conversion difference.

### Cold-Start Import & Runtime Optimizations (2026-12-10)

On 2026-12-10, PRs #318–#323 combined server-rendered footer metadata (removing
the startup `GET /health` fetch), deferred `requests` import, baked
`/opt/uade-web/uade-version`, precompiled `/app/server.py`, direct `/usr/local`
Python package installation (removing the `/opt/venv` duplicate layer while
preserving derived-image `pip install` compatibility), and replacing
`Flask-Limiter` with a stdlib `InMemoryRateLimiter` (dropping 6 transitive
packages).

Live Cloud Run measurements from Cloud Logging (`us-central1`, 1 CPU, 2Gi
memory, concurrency 8, CPU boost off, 1s HTTP `/health` startup probe) compared
baseline revision `uade-web-player-00502-nk6` (`b3a0778`) against post-merge
revision `uade-web-player-00516-l9v` (`f025689`), with intermediate revision
`uade-web-player-00515-mfj` (`6a85f2d`, before PR #323):

| Measurement (Cloud Run gVisor) | Baseline (`00502-nk6`) | After PR #322 (`00515-mfj`) | After PR #323 (`00516-l9v`) |
| --- | ---: | ---: | ---: |
| Cold-start HTTP request (`AUTOSCALING`) | `4.067s` (`GET /`) | — | `2.051s` (`GET /health`) |
| Worker boot (`Booting worker` → `Starting UADE Web Player`) | `2.268s` – `2.652s` | `1.036s` (autoscale) / `1.638s` (rollout) | `0.733s` (autoscale) / `0.757s` (rollout) |
| Total instance boot (`Starting new instance` → `Starting UADE Web Player`) | `3.518s` (autoscale) / `3.748s` (rollout) | `2.139s` (autoscale) / `3.671s` (rollout) | `2.125s` (autoscale) / `2.153s` (rollout) |

These are single-revision production rollout/autoscale observations rather than
a multi-trial tail-latency A/B, so treat them as directional production
evidence rather than an SLO. The gVisor savings (`-1.54s` to `-1.92s` on worker
boot, `-2.02s` on cold-start request latency) were much larger than local
Docker timings because gVisor amplifies per-file syscall (`open`/`stat`/`read`)
and `fork+exec` overhead during Python imports and startup subprocesses.

## Benchmark Entry Point

Use the benchmark Compose overlay:

```powershell
$env:GIT_COMMIT = (git rev-parse HEAD); docker compose -f docker-compose.yml -f test/docker-compose.benchmark.yml run --rm --build uade-benchmark-runner
```

Or from Bash:

```bash
GIT_COMMIT=$(git rev-parse HEAD) docker compose -f docker-compose.yml -f test/docker-compose.benchmark.yml run --rm --build uade-benchmark-runner
```

The runner writes benchmark summaries to `reports/benchmarks/`.

## Current Benchmark Suites

- `test/bench/smoke.js`: lightweight HTTP benchmarks for `/health`, `/`, versioned `/static/style.css`, `/static/app.js`, and `/client-config.js` (verifying gzip on `/`, CSS, and app JS, and immutable cache headers on the three versioned assets), plus `/supported-extensions`
- `test/bench/conversion.js`: upload and probe-to-convert benchmarks for `fixtures/modules/space_debris.mod`
- `test/bench/cache.js`: repeated `/convert-url` cache-hit benchmarking through the local fixture HTTP server
- `test/bench/streaming.js`: full-file and byte-range playback benchmarking after converting the TFMX fixture pair served by the local fixture HTTP server
- `test/bench/dast-patterns.js`: DAST-inspired contention and burst scenarios using local fixtures
- `test/bench/semaphore-balance.js`: Cloud Run sweep-only mixed workload for `/play/*` plus cold conversion contention
- `test/bench/cross-instance-scaleout.js`: cross-instance scale-out benchmark where one app instance handles conversion-heavy traffic and another serves playback from the shared cache

The default benchmark runner executes the suites in this order: smoke, conversion, cache, streaming, DAST-patterns. `test/bench/semaphore-balance.js` and `test/bench/cross-instance-scaleout.js` run only through their dedicated wrappers/overlays.

`test/bench/dast-patterns.js` currently covers:

- same-hash duplicate cold `convert-url` waiters
- mixed-hash contention between cold `convert-url` and cold `convert-probed`
- cold-to-warm playback burst after a cold TFMX convert

Contract notes for the contention-oriented suites:

- Contention suites (`dast-patterns.js`, `semaphore-balance.js`, `cross-instance-scaleout.js`) accept both `200` and `409 processing` on conversion legs under same-hash pressure, matching the short duplicate-convert contract.
- `semaphore-balance.js` and `cross-instance-scaleout.js` keep a dedicated warm playback artifact (`stormlord.ahx`) separate from the evicted cold `convert-url` target so playback stays read-only while conversion exercises reconversion.

## Benchmark Scheduling Notes

The benchmark `startTime` offsets prevent warm-stage runs from overlapping cold owner conversions (TFMX `convert-url` takes `~14–15s` locally; cold `convert-probed` takes `~4–5s`):

- `test/bench/conversion.js`: `warm_convert_probed` at `40s`, `warm_upload` at `46s` (tighter windows caused overlap on cold-cache reruns)
- `test/bench/dast-patterns.js`: `multi_hash_convert_url` at `30s`, `multi_hash_convert_probed` at `55s`, `cold_to_warm_playback_burst` at `1m15s`

## Latest Local Benchmark Extract

Latest local benchmark run on December 16, 2026 (`be2cec8`, after streaming `uade123` → `flac` pipe, FLAC-only endpoints, `requests.Session()` pooling, `256 KiB` stream chunking, and cached `/health` metadata):

| Flow | Source | Avg | Median | P95 | Max | Apr 2026 Avg |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Smoke endpoints overall | `smoke-summary.json` | `1.44ms` | `1.15ms` | `3.66ms` | `9.12ms` | `1.49ms` |
| `GET /health` | `smoke-summary.json` | `1.56ms` | `1.29ms` | `3.75ms` | `5.31ms` | `2.21ms` |
| `GET /` | `smoke-summary.json` | `1.56ms` | `1.19ms` | `3.87ms` | `5.88ms` | `1.78ms` |
| `GET /client-config.js` | `smoke-summary.json` | `0.99ms` | `0.84ms` | `2.01ms` | `3.66ms` | `1.03ms` |
| `GET /supported-extensions` | `smoke-summary.json` | `1.12ms` | `0.87ms` | `2.71ms` | `5.08ms` | `0.95ms` |
| Warm upload | `conversion-summary.json` | `3.37ms` | `3.24ms` | `3.68ms` | `3.69ms` | `5.36ms` |
| Cold `convert-probed` (`space_debris.mod`) | `conversion-summary.json` | `2.47s` | `2.08s` | `3.49s` | `3.74s` | `4.48s` |
| Warm `convert-probed` | `conversion-summary.json` | `2.36ms` | `2.11ms` | `3.03ms` | `3.21ms` | `3.40ms` |
| Cache-hit `convert-url` | `cache-summary.json` | `3.59ms` | `3.57ms` | `4.05ms` | `4.13ms` | — |
| Streaming `play-full` (TFMX FLAC) | `streaming-summary.json` | `45.57ms` | `44.51ms` | `51.83ms` | `57.82ms` | — |
| Streaming `play-range` | `streaming-summary.json` | `2.20ms` | `2.16ms` | `3.08ms` | `3.54ms` | — |
| Multi-hash `convert-probed` | `dast-patterns-summary.json` | `2.11s` | `2.11s` | `2.11s` | `2.11s` | `4.40s` |
| Multi-hash `convert-url` TFMX | `dast-patterns-summary.json` | `7.17s` | `7.17s` | `7.17s` | `7.17s` | `13.76s` |
| Play burst full | `dast-patterns-summary.json` | `18.28ms` | `18.56ms` | `19.15ms` | `19.22ms` | `0.79ms` |
| Play burst range | `dast-patterns-summary.json` | `0.67ms` | `0.65ms` | `0.75ms` | `0.76ms` | `0.78ms` |

Timing notes from the same run:

- all 5 benchmark suites (`smoke`, `conversion`, `cache`, `streaming`, `dast-patterns`) passed with `0.00%` failed requests
- cold `convert-probed` median dropped to `2.08s` (`2.11s` single-run in `dast-patterns`) and cold TFMX `convert-url` dropped to `7.17s` (combining the streaming `uade123` → `flac` pipe with host/runtime improvements since April; see the controlled same-container `wav-5` vs. `pipe-5` A/B below for the isolated `-12.2%` pipe delta)
- the duplicate `409 processing` responses in `dast-patterns` matched the `2s` short duplicate-convert contract (`med=2.01s`, `max=8.80s`)

## Cloud Run Semaphore Sweep

The repo also includes a host-side sweep wrapper for tuning `MAX_CONCURRENT_CONVERSIONS`
against the current Cloud Run shape:

- `1 CPU`
- `8` request concurrency
- Gunicorn `1` worker, `8` threads

Run it from PowerShell:

```powershell
.\test\run-cloudrun-semaphore-sweep.ps1
```

The wrapper replaces any inherited `GIT_COMMIT` with the current checkout's HEAD for the sweep, then restores the caller's original environment value during cleanup.

Default 8-VU sweep (`1`, `2`, `3`; `4` full-play, `2` range-play, `1` cold `convert-probed`, `1` cold `convert-url` VUs; `8m` per limit):

| `MAX_CONCURRENT_CONVERSIONS` | Play full p95 | Play range p95 | Cold `convert-probed` p95 | Cold `convert-url` p95 | Semaphore wait p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| `1` | `2.86ms` | `3.13ms` | `17.93s` | `17.95s` | `13.33s` |
| `2` (deployed default) | `2.58ms` | `3.05ms` | `4.74s` | `15.12s` | `0.01ms` |
| `3` | `2.79ms` | `3.52ms` | `6.49s` | `19.97s` | `0.01ms` |

Oversubscribed 10-VU comparison (`3` full-play, `1` range-play, `3` cold `convert-probed`, `3` cold `convert-url` VUs; `5m` per limit):

| `MAX_CONCURRENT_CONVERSIONS` | Play full p95 | Play range p95 | Cold `convert-probed` p95 | Cold `convert-url` p95 | Lock wait p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| `3` | `1.64ms` | `1.79ms` | `5.00s` | `15.00s` | `15.00s` |
| `6` | `2.14ms` | `2.80ms` | `4.04s` | `14.01s` | `13.01s` |

Conclusions:

- **`MAX_CONCURRENT_CONVERSIONS=2` remains the deployed Cloud Run default:** `1` reintroduces heavy semaphore queueing (`13.33s` p95 wait), while `2` removes queueing without hurting playback latency and outperforms `3` on the default-shape rerun.
- **Under oversubscription (`10` VUs):** `6` improves cold conversion latency slightly (`4.04s` / `14.01s`), while `3` better protects `/play` latency (`1.64ms` / `1.79ms`). Keep `2` as the conservative default and `3` as the safer high-load candidate.

Artifacts written by the sweep wrapper (which also scrapes `Conversion semaphore wait` and `Conversion lock wait` from `uade-web-player` logs):

- Per-run: `reports/benchmarks/semaphore-sweep/limit-<n>/{k6-summary,summary}.json`
- Cross-run rollup: `reports/benchmarks/semaphore-sweep/summary.{json,md}`

## Cross-Instance Scale-Out

The repo also includes a dedicated cross-instance benchmark overlay (`uade-web-a` handles conversion-heavy traffic, `uade-web-b` handles playback-only traffic, both sharing the same cache backend):

- Playback on `uade-web-b` while `uade-web-a` was busy converting: `play full` p95 `8.28ms`, `play range` p95 `17.81ms`
- Queueing stayed on `uade-web-a`: `Conversion lock wait` avg `11.02s` (p95 `18.03s`), `UADE audio render` avg `9.66s`, `Full audio conversion pipeline` avg `9.86s`
- Bottleneck under this pattern is duplicate-work locking on the conversion-heavy instance, not the global semaphore or playback instance.

## Fixture Policy

Benchmark fixtures must match the endpoint test fixtures.

Why:

- conversion, cache, and playback benchmarks should exercise the same bytes the end-to-end suite validates
- the local fixture HTTP server removes third-party latency noise from `/convert-url` benchmarking
- one fixture-prep path reduces drift between test and benchmark coverage

The shared fixture-prep script downloads these files into the shared `test-tmp` volume:

```bash
fixtures/modules/space_debris.mod
fixtures/modules/gutenberg.txt
fixtures/modules/mdat.turrican_2_level_0-intro
fixtures/modules/smpl.turrican_2_level_0-intro
```

The benchmark runner uses those same fixture paths directly, and the cache and playback suites access them through `http://uade-test-http-server:8000/fixtures/...`.

## Environment Behavior

The benchmark overlay changes the app runtime in two ways:

- `UADE_TEST_MODE=1`
- `RATE_LIMIT_DISABLED=1`

The benchmark suite is measuring app performance, not rate-limit enforcement.

## Suggested Workflow

Use two benchmark passes when investigating performance work:

1. Cold-ish run:
   Start from a clean stack and run the benchmark suite once.
2. Warm-cache run:
   Run the benchmark suite again without clearing containers or temp volumes.

That split helps separate startup or cache-fill cost from steady-state behavior.

## Interpreting Results

The current thresholds are intentionally conservative. They are meant to catch obvious regressions first, not to declare strict production SLOs.

Treat these summaries as the baseline inputs for later work such as:

- tighter endpoint-specific latency thresholds
- cache-hit versus cache-miss comparisons
- concurrency sweeps
- multi-instance performance comparisons

## Current Findings

The most valuable performance changes so far have been app-side overhead reduction and contention control, not UADE flag tuning.

Implemented fixes and outcomes:

- Streaming chunk size & `/health` metadata caching (PR #346, `fed0a2d`, 2026-12-15)
  - raised `AUDIO_STREAM_CHUNK_SIZE` from `64 KiB` to `256 KiB`, reducing `play-full` average latency by `47.7%` and p95 by `43.8%`
  - cached immutable `/health` metadata (`HEALTH_BINARIES`, `PYTHON_VERSION`, `OS_PLATFORM`) at startup, reducing `/health` p95 latency by `37.8%`
- 2-stage CLI base image build (PR #353, `b5ee48d`, 2026-12-15)
  - converted `Dockerfile` (`uade-cli:3.05-base.6`) to a 2-stage build, cutting compressed registry pull size by `~85%` (`305.6 MB` / 19 layers → `~44 MB` / 6 layers; `171 MB` local image size)
- Persistent thread-local `requests.Session()` pooling for outbound downloads
  - `open_safe_remote_stream()` reuses a thread-local `requests.Session` (clearing cookies around each fetch) instead of opening and closing a fresh session per file, preserving TCP/TLS keep-alive across dual-file module fetches (`mdat`/`smpl`, RJP `.sng`/`.ins`) and sequential remote downloads while keeping `import requests` deferred
- Cloud Run `--no-cpu-boost` decision (2026-11-02 A/B)
  - three fresh revisions per setting produced `8.34–15.78s` cold-page times with CPU boost vs. `8.70–9.90s` without (warm pages `0.28–0.34s`); no boost benefit was demonstrated, so `.github/workflows/build-deploy-web-player.yml` explicitly keeps `--no-cpu-boost`
- Streaming `uade123` → `flac` pipe & compression-level spot check (2026-12-16)
  - implemented `_render_uade_to_flac_pipe()` (`uade123 -c -f -` \| `flac -5 --ignore-chunk-sizes`) and removed intermediate WAV writing, WAV fallback, and legacy `.wav` endpoint lookups (`flac` is pinned in `Dockerfile.web` and takes less space than WAV)
  - measured inside `uade-web-player` on `space_debris.mod` (`52 MiB` WAV, 1 warm-up + 3 measured runs) comparing temp-WAV (`uade123 -c -f temp.wav` + `flac`) vs. streaming pipe:

    | Variant | Avg wall time | Runs | FLAC size | vs. `wav-5` |
    | --- | ---: | --- | ---: | ---: |
    | `wav-5` (current) | `2.320s` | `2.168s, 2.388s, 2.404s` | `29.47 MiB` | baseline |
    | `pipe-5` | `2.036s` | `2.094s, 2.031s, 1.983s` | `29.47 MiB` | `-12.2%`, no temp WAV |
    | `wav-1` | `2.248s` | `2.257s, 2.364s, 2.123s` | `30.65 MiB` | `-3.1%`, `+4.0%` size |
    | `pipe-1` | `1.988s` | `2.038s, 1.961s, 1.965s` | `30.65 MiB` | `-14.3%`, `+4.0%` size |

  - conclusions:
    - `pipe-5` saves `~12.2%` locally with identical `29.47 MiB` output and eliminates the `52–129 MiB` temp WAV in Cloud Run's in-memory `/tmp` tmpfs
    - `flac -5` remains the right compression level (`flac -1` saved only `48ms` on the pipe path while growing output by `+4.0%`)
    - caveat: on 1-vCPU Cloud Run, `uade123` and `flac` cannot parallelize across two cores as on a multi-core host, so Cloud Run wall-time savings will be smaller than `12.2%`, though the tmpfs I/O and peak RAM reduction still apply
- Lower-overhead UADE subprocess handling in `web/server.py`
  - switched the long UADE render path away from full in-memory stderr capture
  - true cold `convert-url` improved from `7183.76ms` to `5261.69ms`
  - net gain: about `1.92s`, or `~26.8%`
- Global conversion semaphore plus timing logs
  - added `Conversion semaphore wait` and `Conversion lock wait` timings
  - this made queueing visible and allowed Cloud Run tuning from measured data instead of guesswork
- Read-only playback race fix
  - playback requests no longer perform lazy WAV-to-FLAC promotion on the hot path
  - the race-condition regression now verifies that parallel `/play/<file_id>` requests do not trigger FLAC compression and keep cached playback read-only
- Faster request-time FLAC compression
  - `compress_to_flac()` now uses `flac -5` instead of `--best`
  - this keeps compression broadly effective while cutting CPU cost on heavy artifacts
- Canonical FLAC conversion output
  - conversion endpoints now produce `flac` by default instead of choosing between WAV and FLAC per user agent
  - successful FLAC conversion removes the intermediate local WAV artifact instead of keeping both siblings around
  - reasoning:
    - this simplifies cache state to one normal playback artifact instead of a mixed WAV/FLAC lifecycle
    - it removes playback-side WAV-to-FLAC promotion as a performance concern on the steady-state path
    - it makes cross-instance cache behavior easier to reason about because conversion and playback both converge on the same artifact format
- Frontend example playback now uses `/convert-url`
  - the legacy `/play-example/<example_id>` route was removed. Example playback uses `/convert-url` and `/play/<file_id>` like other URL-backed playback
  - the homepage renders example metadata in the initial HTML to prevent the cards from shifting the upload section after paint. `/examples` remains available to API clients
  - reasoning:
    - this keeps the main playback path conceptually read-only: prepare audio through conversion, then serve it through `/play/<file_id>`
    - it removes one special backend route from the hot user flow and makes example playback follow the same conversion contract as shared URLs and queued tracks
    - it reduces architectural duplication by keeping example selection in the frontend and conversion in the conversion endpoint
- Short duplicate-convert wait contract
  - same-hash follower requests now wait up to `2s` for the owner conversion and then return HTTP `409` with `status: "processing"` and `retryable: true`
  - the frontend treats that as a retryable state instead of surfacing a hard conversion error immediately
  - the frontend retry window now totals `63s` (`1s + 2s + 4s + 8s + 16s + 32s`), which covers the current worst known heavy owner conversion class
  - the per-hash conversion lock now lives in the shared cache backend, so the same `409 processing` contract applies across instances when they share the same cache storage
  - the local multi-instance stack uses `/tmp/cache/conversion-locks` for this shared lock path
  - reasoning:
    - this avoids holding duplicate requests open for the full cold-convert duration
    - it protects Cloud Run request capacity better than long synchronous follower waits
    - it keeps the app simple: no queue product, no extra service, just a clearer duplicate-work contract
- Targeted `led-storm` FLAC-heavy cold-path recheck
  - earlier baseline on `571dca...` (`L_E_D_Storm`) was:
    - UADE render: `44038.08ms`
    - FLAC: `21807.33ms`
    - full pipeline: `66947.04ms`
  - targeted rerun after the `flac -5` change measured:
    - UADE render: `24179.37ms`
    - FLAC: `3908.71ms`
    - full pipeline: `28512.54ms`
  - net gain on the FLAC stage: about `17.90s` faster, or `~82.1%`
  - net gain on the full pipeline: about `38.43s` faster, or `~57.4%`
  - caveat: the FLAC-stage reduction is attributable to the compression-level change; the full-pipeline gain also includes run-to-run UADE variance on this very heavy module
- Direct `uade123` runtime-flag spot check on April 24, 2026
  - purpose:
    - check whether simple UADE CLI flags are worth changing before touching the app render path
    - use local fixture modules only, outside the web stack, to isolate UADE render cost
  - method:
    - `uade123 3.05`
    - local fixtures: `space_debris.mod`, `stormlord.ahx`, `mdat.turrican_2_level_0-intro`
    - `1` warm-up run plus `3` measured runs per flag/module pair
    - measured wall-clock render time only; not a quality judgment
  - average wall time by option:

    | Variant | `space_debris.mod` | `stormlord.ahx` | `mdat.turrican_2_level_0-intro` | Read |
    | --- | ---: | ---: | ---: | --- |
    | `default` | `4.91s` | `8.16s` | `15.39s` | baseline |
    | `--frequency=32000` | `3.86s` | `6.93s` | `14.22s` | decent middle ground |
    | `--frequency=22050` | `3.24s` | `5.65s` | `13.52s` | strongest single flag |
    | `--resampler=none` | `4.24s` | `7.63s` | `16.59s` | mixed; slower on TFMX |
    | `--filter=NONE` | `4.36s` | `7.80s` | `15.51s` | small and inconsistent |
    | `--frequency=22050 --resampler=none --filter=NONE` | `2.88s` | `5.30s` | `11.32s` | fastest; biggest quality tradeoff |

  - conclusions:
    - `--speed-hack` was also tested separately and was slower on the same local fixtures, while changing the rendered WAV output
    - sample-rate reduction is the only simple flag change that showed consistent, material wins across all tested formats
    - `--resampler=none` and `--filter=NONE` are not good default candidates on their own
    - the aggressive combo is an upper-bound speed test, not a safe default recommendation
    - every non-default flag set changed the rendered WAV hash, so these are audio-behavior changes, not free render optimizations
    - keep the current app defaults unless product requirements explicitly accept lower fidelity
  - implementation note:
    - if a non-default UADE render profile is ever adopted, the cache key must incorporate that profile because the current cache hash is based on input bytes only

Remaining dominant spikes:

- large cold owner conversions are still dominated by UADE render time for some modules
- request-time FLAC compression is smaller than before, but still a meaningful secondary tail on heavy artifacts
- duplicate same-hash owner/follower contention is now clearer and better bounded, but it still shows up as `409 processing` plus short lock waits under bursty load
