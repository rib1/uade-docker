# UADE Docker Project Notes

This document contains project-specific learnings and regression-avoidance notes. Review it before making significant changes to avoid repeating past mistakes.

## Table of Contents

- [Queue Feature Lessons](#queue-feature-lessons)
- [Local File Queue Lessons](#local-file-queue-lessons)
- [Always-Visible Launcher Lessons](#always-visible-launcher-lessons)
- [Queue Sharing and Save Lessons](#queue-sharing-and-save-lessons)
- [Queue Mobile UI Lessons](#queue-mobile-ui-lessons)
- [Backend Hardening Lessons](#backend-hardening-lessons)
- [Test Lessons](#test-lessons)
- [Code Quality Lessons](#code-quality-lessons)
- [UI State Management Lessons](#ui-state-management-lessons)
- [Development Mode Lessons](#development-mode-lessons)
- [Build Metadata Lessons](#build-metadata-lessons)
- [Docker Base Image (CLI) Release Lessons](#docker-base-image-cli-release-lessons)
- [Security Scan Lessons](#security-scan-lessons)
- [Local Cleanup Lessons](#local-cleanup-lessons)
- [Performance Lessons](#performance-lessons)

---

## Queue Feature Lessons

**Key Takeaways:** Treat the queue as a simple, single list. Reuse existing conversion logic and centralize UI state management to ensure consistency. Handle browser storage errors gracefully.

- **Data Model:** Treat the feature as a single `Queue`, not a multi-playlist system. The current UX and data model assume one ordered in-memory list.
- **UI Placement:** Keep the queue UI attached to the player area. A compact launcher/summary bar is less invasive than a full extra page section.
- **Reuse Logic:** Reuse the existing single-track conversion flow. Queue playback should wrap the current convert/play path instead of inventing a second playback pipeline.
- **State Management:** Only update queue playback state after conversion succeeds. Do not switch the active queue track or shareable source URL before the new track is actually playable.
- **Centralize UI Lock:** Keep UI lock state centralized. Queue item buttons, share/download, and queue controls should all disable consistently during probe/convert work.
- **Conversion Button Reset:** After first-item queue autoplay, reset the button that initiated conversion. Only re-resolve queue-row playlist-play-btn elements across rerenders; replacing an example/URL Add To Queue button with the active queue Play button leaves the original spinner running after the UI unlocks and copies the wrong label into the queue.
- **Consistent Rendering:** Queue controls must update on both lock and unlock through the same render path to avoid inconsistent UI states.
- **State Derivation:** The queue launcher state must always derive from actual queue contents, not generic playback state. Playing a module outside the queue must not make queue controls appear active.
- **Media Session Navigation:** Refresh browser media actions and playbackState on native audio play/pause and UI lock changes. Browser/lock-screen actions follow subtunes across queue module boundaries; Previous restarts after three seconds, otherwise going back to the preceding subtune or the previous module's last subtune. Keep HTML queue buttons on whole-module navigation. For backward module loads, wait for audio metadata before seeking and guard the callback with a per-load identifier as well as selection/source: replaying the same track and URL replaces the resource without necessarily emitting an error. Synchronize subtune indices on seeks and unregister unavailable actions with null. Browser seek tests need a real byte-range-capable audio fixture; a non-seekable mock kept currentTime at zero.
- **State Cleanup:** Clear stale `currentPlaylistTrackId` when normal non-queue playback starts to prevent highlighting and navigation artifacts.
- **Storage Resilience:** `localStorage` access can throw in restricted contexts. All `getItem`, `setItem`, and `removeItem` calls need `try/catch` wrappers.
- **Auto-Play Behavior:** Auto-play only the first queued track when the queue was empty and nothing is already playing. Never interrupt active playback just because a new item was queued.
- **Destructive Actions:** Reserve saved-queue removal for the explicit `Clear` action. Do not auto-delete from storage on per-item removal.
- **Accessibility:** Use a real full-bar hit target for opening the queue, with separate real action buttons, to ensure coherent accessibility and event handling.

## Local File Queue Lessons

**Key Takeaways:** Defer heavy work until it's needed. Keep the probe-then-convert pattern sharp. Cache conversion results on the track object so replay is instant.

- **Deferred Conversion:** Probe local files on queue add (`/probe-upload`), which returns a `module_hash` (content-addressed MD5). When playback is triggered, the client tries `/convert-probed` with the hash (avoiding re-upload); if 404, falls back to `/upload` with the full file. Treat `/convert-probed` as a best-effort optimization, not guaranteed shared state. It is a great fit for the primary single-container Docker Desktop path, but multi-container deployments should assume fallback may be needed after a container hop.
- **Track Object Mutation:** After a deferred track is converted, keep both `localFile` and `moduleHash` on the track and cache `playUrl`/`downloadUrl` on the track object. Subsequent plays use the cached URLs without re-uploading, but preserving `localFile` keeps `/upload` recovery available if cached audio later expires or `/convert-probed` is unavailable.
- **File Object Lifecycle:** `File` objects from drag-drop or file input remain valid as long as the page is alive, but cannot survive serialization. Exclude local tracks from share/bookmark URLs, but browser-local saved queues may serialize local tracks via `moduleHash` or cached conversion URLs.
- **Reload Boundary:** Distinguish "same page session" from "restored saved queue" when debugging local-file recovery. If the tab has not reloaded, local queue tracks still retain their in-memory `File` objects, so a cache miss can recover via `/upload` after `/convert-probed` fails. After a reload, restored saved local tracks only retain serialized metadata plus `moduleHash`/cached URLs, so they can try `/convert-probed` but cannot re-upload unless the module bytes were explicitly persisted in browser storage.
- **Future Durability Option:** If durable local queue replay across reloads becomes a requirement, IndexedDB is the realistic browser-side persistence option. It can store `Blob`/`File` data and later reconstruct uploadable file objects, unlike normal queue serialization. That path adds storage quota, cleanup/eviction, and privacy/UX tradeoffs, so keep it as an explicit product decision rather than assuming saved queues can silently retain local file bytes.
- **Three Playback Paths:** `playPlaylistTrack()` must handle three cases: (1) already-converted local track with cached URLs, (2) deferred local track with `localFile` + `moduleHash` (tries `/convert-probed` first, falls back to `/upload`), (3) URL-based track (uses `/convert-url`). Keep these paths explicit — collapsing them introduces subtle regressions.
- **Saved Queue Durability:** When serializing a converted local track for browser-local restore, preserve `moduleHash` alongside cached `playUrl`/`downloadUrl`. If the converted audio expires later, replay should fall back to `/convert-probed` before removing the queue item.
- **Cached Track Verification:** Do not treat every failed `HEAD` probe of cached local audio as permanent expiry. `404`/`410` are real cache-miss signals, but transient verification failures should preserve the queue item instead of removing it.
- **Recovery Priority:** If a cached local track still has `localFile`, `/upload` remains a valid recovery path even when `moduleHash` is missing or `/convert-probed` fails for non-404 reasons. Treat `/convert-probed` as an optimization, not the only recovery route.
- **Multi-Container Expectation:** Shared converted-audio cache is the important cross-instance guarantee. Probed local-file state is container-local by default, so queue playback must remain correct when `/convert-probed` fails and `/upload` is required instead.
- **Probe vs Upload:** `/probe-upload` returns metadata without conversion artifacts. Do not reuse the probe response as if it were a conversion result.
- **Batch Guardrails:** Queue add probes local files one-by-one, so `/probe-upload` may need a higher rate limit than normal conversion endpoints. Pair that with a client-side batch cap so one drop or file-picker action cannot enqueue an unbounded number of probes.
- **Dev Mode Guardrails:** When rate limiting is disabled for local/dev use, disable the browser-side queue batch cap too. Otherwise the UI still enforces a production guardrail even though the backend limiter is off.
- **Stable Queue Affordance:** Do not reuse the visible `+ Files` queue browse label as a per-file probe progress indicator. In Firefox multi-file drops, repeatedly mutating that label to `Checking...` proved brittle; batch progress belongs in status text, while the queue affordance should stay stable.
- **Queue Picker Semantics:** Preserve the native `label[for="queue-file-input"]` association and overlay hitbox behavior. Put the accessible name on the file input, not `aria-label` on the label. Verify label activation by touch and Enter/Space in the accessibility preflight.
- **Accept Attribute Sync:** `loadSupportedExtensions()` fetches formats from `/supported-extensions` and dynamically sets `accept` on all file inputs (`fileInput` and `queueFileInput`). No hardcoded `accept` attributes in HTML.
- **Auto-Play on Queue Add:** Only auto-play when the queue was empty and nothing is playing. Never interrupt active playback just because a file was dropped onto the queue.
- **Autoplay Recovery:** Queue autoplay can hit browser-policy or playback-start failures during local batch adds, especially in Firefox. Any `audioPlayer.play()` failure path must release the global UI lock, not just the explicit `NotAllowedError` branch.

## Always-Visible Launcher Lessons

**Key Takeaways:** Separate player content visibility from the queue launcher. Use HTML `hidden` attribute for content gating, not CSS `display: none` on the section.

- **Section vs Content:** The `#player-section` should always be visible (it contains the launcher bar). Player content (heading, audio controls) lives in a `#player-content` div with `hidden` attribute, toggled by `updatePlayerSectionVisibility()` when audio loads.
- **CSS Cleanup:** When switching from JS-driven `style.display` to HTML `hidden`, remove the corresponding `display: none` CSS rule on `#player-section`. Leaving it causes the section to be invisible even though JS no longer touches its display property.
- **Dead Code:** After removing visibility gating from `syncUiLockState()` and `renderPlaylistLauncherBar()`, grep for orphaned `playerSection.style.display` assignments in other functions (e.g., `playFile`).
- **Hitbox Overlay Punch-Through:** Interactive elements inside a parent with `pointer-events: none` need explicit `pointer-events: auto` and `z-index` to receive clicks. The `+ Files` label uses `z-index: 2` to punch through the `.playlist-launcher-hitbox` overlay.
- **HTML Restructuring Risk:** Moving elements between wrapper divs in a deeply nested HTML structure is error-prone with string-based editing. Verify closing `</div>` counts after restructuring and run HTMLHint before committing.
- **Toggle Button State:** The queue Open/Hide toggle is disabled via `data-content-disabled` when the queue is empty. This means the empty-panel state is unreachable via the UI — Pa11y cannot exercise it.
- **Accessibility Coverage:** The always-visible launcher bar and `+ Files` label are scanned by the `desktop-home` and `iphone15-home` Pa11y scenarios. No dedicated empty-queue accessibility scenario is needed because the panel toggle is disabled when empty.

## Queue Sharing and Save Lessons

**Key Takeaways:** Use compact URL parameters for shareable queues. Prioritize queue URLs over single-track params at startup.

- **URL Schema:** Use short keys (`v`, `t`, `n`, `u`, `s`, `f`, `o`) to keep `?queue=` URLs compact.
- **User Experience:** Warn when queue URLs get long, but do not block the share/bookmark action.
- **Startup Behavior:** Shared queue URLs should take precedence over single-track URL parameters at startup.
- **Idempotency:** Bookmark toggling should be idempotent, removing the queue parameter from the URL if pressed again.

## Queue Mobile UI Lessons

**Key Takeaways:** Scope mobile changes to queue controls. Use stable layouts and text labels. Ensure adequate tap targets.

- **Scoped Styling:** Keep mobile queue changes scoped to queue/playlist controls only.
- **Compact Queue Feedback:** Hide only the queue-row feedback text span at the mobile breakpoint, keeping its spinner/checkmark visible and its full action/track accessible name updated. Restore the original accessible name on success and failure. Let narrow action labels wrap at enlarged text sizes; geometry checks should include checking, converting, playing, and copied states.
- **Stable Labels:** Do not rely on transport-style emoji for navigation on all platforms. Use stable text labels like `Prev` and `Next`.
- **Layout:** Use a fixed one-row layout for mobile queue item actions to prevent unpredictable wrapping. If an action label overflows, shorten only the mobile-visible text (e.g., `Remove` becomes `Del`) while keeping the full `aria-label`.
- **Grid Stability:** Header actions (`Save`, `Bookmark`, `Share`, `Clear`) should use stable grid slots on mobile to prevent layout jumps during state changes.
- **Consistent Feedback:** Match queue share feedback (e.g., "Copied!") to the single-module share interaction.
- **Tap Targets:** Ensure queue-only mobile buttons have consistent tap targets of at least `44px` height.
- **Viewports:** Constrain the expanded queue panel height on small screens and let it scroll internally.
- **Initial State:** Use CSS to manage the initial visibility of UI elements that depend on runtime data. This prevents empty badges or placeholder controls from flashing on first paint.

## Backend Hardening Lessons

**Key Takeaways:** Validate remote URLs on the backend before use. Return consistent JSON errors and map upstream failures to appropriate client-facing error codes.

- **Input Validation:** `/probe-url` should validate remote module URLs before the frontend adds them to the queue.
- **Error Handling:** `/probe-url` and `/convert-url` must return JSON errors consistently. Use `request.get_json(silent=True)` and explicit JSON `400` responses for bad requests.
- **Error Mapping:** Map upstream `4xx` errors from user-supplied URLs to a client-facing `400`, not a `500` internal server error.
- **Remote Verification Pages:** Some archive hosts return a one-shot HTML browser-verification page before the real download. Detect that page before writing the URL cache, retry once with the session cookie, and never cache the HTML response as an invalid module.
- **Error Exposure:** Do not return raw exception text, stack traces, or subprocess stderr in JSON error payloads. Log detailed failure context on the server, but send stable generic error messages to clients.
- **Endpoint Responsibility:** Keep `/probe-url` for metadata only; it should never return conversion artifacts.
- **Concurrency:** The sample-file lock must be based on the actual cached sample path, not the module namespace, to serialize access correctly.
- **Concurrency:** Content-addressed `/probe-upload` dedup must tolerate concurrent uploads of the same bytes. Use an atomic replace/move into the hash-based path so one request winning the race does not cause the others to return 500.
- **Security:** Sanitize download filenames aggressively on the server and parse `Content-Disposition` safely on the client.

## Test Lessons

**Key Takeaways:** Use the local test server and Docker Compose workflows for reliable testing. Keep accessibility checks in sync with interactive scenarios.

- **Negative Cases:** Use the local test server for negative cases that require hitting a real fetch path. Use external-looking dummy URLs for validation-only reject cases.
- **Service Isolation:** If a scan or test flow needs app-side policy changes such as `UADE_TEST_MODE=1`, model it as a dedicated Compose service rather than relying on caller-managed environment setup.
- **Shell Scripts:** Avoid `sed` when shell parameter expansion is sufficient, as flagged by ShellCheck.
- **Expected Noise:** Expect some negative-path noise in Docker test logs, especially UADE metadata errors for intentionally unsupported files and test HTTP server `ConnectionResetError` when oversized downloads are aborted early.
- **Expected Browser Noise:** During mixed local queue drops, Firefox may log autoplay-block messages and `/probe-upload` `500` responses for unsupported files. Treat those as expected noise unless the UI remains locked or the queue stops advancing.
- **Test Environment:** Prefer the repo's Docker Compose flow for endpoint coverage over ad hoc local execution.
- **Compose Exit Behavior:** Prefer `docker compose ... run --rm --build uade-test-runner` for the one-off endpoint test job. Using `up` for `uade-web`, `uade-test-runner`, and `test-http-server` stays attached because the helper services are long-lived.
- **CI Readiness and Network Bounds:** Poll /health under a 60-second wall-clock deadline with bounded requests instead of fixed startup sleeps. Endpoint test curl calls have configurable connection/request limits; do not retry failed application assertions. CI web builds inherit the UADE base pin from Dockerfile.web, and instruction checks reject an override that could drift from Compose.
- **Branch Protection Gates:** For required test gates with path-sensitive behavior, keep the workflow trigger broad and do change detection inside the workflow. Use an always-present final gate job so branch protection has a stable check to require even when the expensive test job is intentionally skipped.
- **Compose Variant Switching:** When moving between Compose test variants that override the same `uade-web` service, bring the stack down first. Reusing a stale container can preserve the wrong env vars and make suites fail for configuration reasons instead of code regressions.
- **Compose Variant Parallelism:** Do not run Compose test variants in parallel when they override the same `uade-web` service. In this repo, running the rate-limit and accessibility stacks at the same time can recreate `uade-web` with the wrong environment and produce false failures such as `rate_limiting_enabled: false` in the rate-limit suite.
- **Runtime Config Contract:** If a static client limit is derived from backend config, expose it from the server and test the server-to-client contract directly. A tiny runtime config endpoint is easier to keep in sync than duplicated constants in backend code, frontend code, and docs.
- **Fixture Downloads:** Treat `test/test_endpoints.sh` fixture downloads as a flake risk. It currently uses `curl -s --insecure -o ...` without checking HTTP status or content, which can silently save an error page or truncated file as a module fixture.
- **Fixture URLs:** Keep Modland fixture URLs aligned with current directory listings. The Captain `space_debris.mod` fixture now uses an underscore in the remote filename; the older encoded-space URL returns 404 and blocks endpoint setup plus positive remote URL tests.
- **Fixture Availability:** Generate unsupported plain-text fixtures locally; the legacy gutenberg.txt fixture name is retained for test compatibility, but downloading an entire book made fresh CI setup fail on upstream HTTP 503. Bound retries and timeouts for real music fixture downloads, and print Compose service logs on failure before teardown.
- **Shared Fixtures:** Keep endpoint-test and benchmark fixture preparation in one script. In this repo, `test/prepare-endpoint-fixtures.sh` is the shared source of truth for the `test-tmp` fixture volume, which reduces drift between the end-to-end and performance stacks.
- **Version Pins:** Keep benchmark-tool version pins in the same `/test` manifest surfaces used by the rest of the repo. In this repo, `test/docker-compose.tooling.yml` is the right home for the `k6` image tag, even when the benchmark runner installs the binary into its own custom image. A k6 tag bump also requires the release archive checksum and `K6_CHECKSUM_VERSION` in `test/Dockerfile.benchmark` to change together; enforce the version alignment in the normal quality flow because Dependabot cannot update the checksum.
- **Alpine Test Images:** When a Dependabot bump changes an Alpine base image for a test-only Dockerfile, recheck every pinned `apk add` package version in that file. The base-image bump alone can make previously valid `curl` or `bash` pins uninstallable even though the Dockerfile diff looks trivial.
- **Alpine Tooling Images:** Quality and endpoint helper images can drift when their upstream Alpine-based bases move, even if Dependabot only changed a different test image. If `node:*-alpine`, `alpine:latest`, or `alpine:<version>` starts resolving newer package families, update all affected `apk add` pins together and rerun the Docker quality flow plus the touched runner build.
- **Alpine Pin Automation:** Use `node test/check-alpine-apk-pins.mjs --fix` to refresh stale Alpine `apk add` version-family pins. CI runs the same checker before Docker Compose builds so fresh runner package indexes fail with a precise updater command instead of a generic BuildKit solve error.
- **Hadolint Code Scanning:** `github/codeql-action/upload-sarif` reserves filenames ending in `.quality.sarif` for GitHub Code Quality. A generated name such as `hadolint-Dockerfile.quality.sarif` is routed to the wrong API and fails with a misleading token/permission error even when `security-events: write` is present. Append a neutral suffix such as `-results.sarif`, and keep uploading valid empty analyses so stale per-category alerts can close. Analysis categories are identity keys too, so preserve the historical root category `hadolint`; changing it to `hadolint-Dockerfile` leaves old alerts permanently open even after a clean scan.
- **Filesystem Pins:** `gcsfs==2026.5.0` rejects `fsspec==2026.4.0` because it requires `fsspec!=2026.4.0,>=2026.3.0`, while `s3fs==2026.4.0` requires `fsspec==2026.4.0`. Pinning `fsspec==2026.5.0`, `gcsfs==2026.5.0`, and `s3fs==2026.5.0` also fails as of 2026-05-25 because `fsspec==2026.5.0` and `s3fs==2026.5.0` are not published. Hold the filesystem trio at `2026.4.0` until a compatible release set is available.
- **Upload Debugging:** When `/convert-url` tests pass but `/upload` fails with `Unknown format`, inspect the uploaded fixture bytes first. That pattern points more strongly to a bad fixture payload than to a regression in upload handling.
- **Regression Coverage:** When local queue behavior depends on server-resident probed files, add endpoint regressions for both `/convert-probed` recovery after cached-audio deletion and concurrent same-content `/probe-upload` requests.
- **CI/CD:** A long-running attached `docker compose up` can hit agent timeouts. Check `docker compose ps` or rerun in detached mode before assuming failure.
- **Docker Flakes:** A transient missing-network error right after Compose teardown can be infrastructure noise rather than a code regression. Retry once from a clean stack before debugging the app.
- **Multi-Instance Validation:** When `/web` dependency bumps touch filesystem or cache-related packages such as `fsspec`, `gcsfs`, or `s3fs`, run the multi-instance Compose suite (`test/docker-compose.multiinstance.yml`) in addition to the normal endpoint tests. Shared-cache behavior across containers is an explicit compatibility surface for this repo.
- **Multi-Instance Duplicate Converts:** The per-hash conversion lock now lives in the shared cache backend (`/tmp/cache/conversion-locks` for the local multi-instance stack), so the short duplicate-convert `409 processing` contract applies across instances when they share the same cache backend. If this behavior regresses, rerun the multi-instance suite before assuming a frontend issue.
- **Accessibility:** Run accessibility checks within an integration test environment that has a real browser and running application. Run both `htmlcs` and `axe` in the generated Pa11y configuration so upgrades exercise the updated axe engine across every scenario.
- **Accessibility:** Use `test/accessibility-preflight.js` to verify the player reaches the intended interactive states before running `pa11y-ci`.
- **Accessibility:** Generate the Pa11y config on the fly from `test/accessibility-scenarios.js` rather than maintaining a static config file.
- **Accessibility:** Ensure every Pa11y scenario with `actions` has a corresponding Playwright preflight path to validate the same interactive state.
- **Accessibility:** If the accessibility runner installs `pa11y-ci` dynamically, print `pa11y-ci --version` in the logs so the exact runtime version is visible during test runs.
- **Accessibility:** When bumping `test/package.json` `playwright-core`, also update the Playwright image tag in `test/docker-compose.tooling.yml`.
- **Dependabot:** `playwright-core` and the Playwright Docker image are a coupled compatibility surface. Keep them in one Dependabot multi-ecosystem group so bot PRs update both files together instead of failing the enforced version-sync checks.
- **Accessibility:** Keep Playwright package/image alignment in the enforced quality loop via `test/check-playwright-version-sync.mjs`; that catches stale Dependabot bumps before the accessibility suite runs.
- **Accessibility:** Playwright image browser paths can change across versions; keep `test/test_accessibility.sh` compatible with both `chrome-linux/chrome` and `chrome-linux64/chrome`.
- **Motion and Status Accessibility:** Enable status slide-in and loader spin only for prefers-reduced-motion: no-preference, keeping static indicators visible otherwise. Keep the polite status live region in initial HTML; announce additions and text updates without replaying all messages or moving focus. Exercise reduced motion in both Playwright contexts and Pa11y Chrome launch flags. Pa11y CI 5 shares one browser launched from defaults.chromeLaunchConfig and ignores per-scenario launch overrides: run normal and reduced-motion scenarios separately, preserve the configured Chromium executable path, and verify launch preferences with Playwright media emulation cleared.
- **Accessibility:** The number of passing scenarios may change. Treat `test/test_accessibility.sh` and current test output as the source of truth instead of hardcoding counts in prose.
- **Accessibility:** Keep accessibility documentation tied to the actual scripts in `test/`. Script names and helper entry points can drift over time, so docs should be updated alongside the implementation.
- **Accessibility:** For queue accessibility, use a preloaded `?queue=` URL to create a deterministic starting state for scans.
- **Accessibility:** To verify the open-queue state in accessibility scans, trigger the explicit queue toggle and wait for the queue panel itself to become visible before auditing.

## Code Quality Lessons

**Key Takeaways:** Treat code quality as a repo-wide pipeline, not a Python-only concern. Keep tool-specific configuration in source-controlled manifests and make the quality flow validate the full supported stack.

- **Configuration:** Keep each tool's configuration in its canonical source-controlled file instead of duplicating active rules in prose.
- **Configuration:** For Ruff specifically, `pyproject.toml` is the source of truth for rule selection.
- **Best Practices:** When enabling stricter Ruff rules (e.g., `FBT`, `SLF`, `ARG`), prefer fixing code over adding ignores.
- **Toolchain:** If Ruff preview lint rules are enabled in this repo, keep Ruff's formatter on stable mode unless the team explicitly wants preview formatting too. In practice, `[tool.ruff] preview = true` can coexist with `[tool.ruff.format] preview = false` so new preview lint rules are active without fighting Black over formatting.
- **Toolchain:** The repo's quality flow should validate the full supported stack: frontend assets, Python, Dockerfiles, Compose files, workflows, shell scripts, YAML, and instruction files.
- **Documentation Checks:** Keep repo guidance validation and general documentation validation separate. `test/check-instructions.mjs` should stay focused on instruction/guidance contracts, while `test/check-documentation.mjs` should own markdown/doc integrity checks. If a new checker is added under `test/`, make sure the existing ESLint `/test/*.{js,mjs}` pass covers it, register it in `test/knip.config.js` if needed, and mount every file it needs in the quality-check container.
- **Toolchain:** `knip` is now part of the quality workflow for JavaScript dead-code auditing. Keep its scope defined through `test/knip.config.js` with explicit entry files and script-invoked dependency ignores, rather than relying on raw package-graph discovery.
- **Toolchain:** Keep Knip's default and production audits separate in the quality runners. The default pass catches the full configured graph, while `knip --production` is a runtime-focused check that should stay available as its own targeted switch.
- **Toolchain:** Keep Knip namespace-export auditing as a separate targeted pass. The `nsExports` and `nsTypes` issue types are not included in Knip's default report, and using `--include` in the main Knip command would narrow the report instead of adding those issue types to it.
- **Toolchain:** Because Knip runs with `--treat-config-hints-as-errors`, remove redundant `ignore` entries when a Knip upgrade starts resolving a config or entry file automatically (for example, `test/purgecss.config.js` in Knip 6.44+).
- **Toolchain:** The Ruff portion of the quality check should run both `ruff format --check` and `ruff check`.
- **Toolchain:** Include Markdown instruction files in Ruff format targets when they contain Python code blocks. Ruff can check fenced Python examples there, and keeping those examples formatted prevents instruction drift from bypassing the normal Python quality gate.
- **Toolchain:** Keep Ruff preview-rule enablement explicit and low-noise. In this repo, `LOG004` is a good fit because the app uses logging heavily and the stricter `logging.exception` guard passes cleanly on the current Python targets.
- **Toolchain:** For Python dead-code auditing, prefer `vulture` as the dedicated check and keep its scope plus `min_confidence` threshold in `pyproject.toml` so the runners and CI share the same source of truth.
- **Toolchain:** For mypy, keep optional strictness flags enabled when they pass cleanly: `strict_equality_for_none` and the `deprecated`, `explicit-override`, and `exhaustive-match` error codes add useful future-facing coverage without changing runtime dependencies.
- **Version Sync:** Dependabot does not understand cross-file Python toolchain contracts by itself. In this repo, keep `pyproject.toml`, `test/Dockerfile.codeql`, and Python fallback images in `test/check-code-quality.*` aligned through an enforced checker such as `test/check-python-version-sync.mjs`.
- **Python 3.14:** Keep the web image, fixture server, security workflow, formatter/type-checker targets, CodeQL image, and both quality wrappers aligned. Black and Ruff enforce Python 3.14 exception syntax; Ruff's `UP` rules and `B912` enforce applicable modernization and explicit `map(strict=...)` choices. Include preview pyupgrade rules explicitly because `explicit-preview-rules` is enabled.
- **Python 3.15 compatibility (2026-11-15):** Coordinate the web runtime, fixture server, formatter/linter/type-checker targets, quality fallback images, security workflow, and local CodeQL host when upgrading Python. Black 26.10.1, Ruff 0.17.4, and mypy 2.4.1 support 3.15. CodeQL 2.27.3 release notes explicitly add Python 3.15 extractor and library modeling support (https://codeql.github.com/docs/codeql-overview/codeql-changelog/codeql-cli-2.27.3/); do not infer incompatibility solely from the lagging language-summary matrix. The CodeQL Action 4.39.3 default bundle is 2.27.4. Verify actual extraction and run AST-based tools on the new interpreter as well as checking configured targets. Use the official Python Alpine base for quality and endpoint helper images instead of the distro Python package, and enforce both images in the Python sync checker. The quality image copies Node from its pinned stage and needs the Alpine libatomic runtime package.
- **Version Sync:** Keep the quality Node base image and wrapper helper images aligned through `test/check-node-quality-version-sync.mjs`. Dependabot can bump `test/Dockerfile.quality` without updating the fallback `node:*` helper containers in `test/check-code-quality.*`.
- **Version Sync:** Keep `test/docker-compose.tooling.yml` as the single Hadolint image source for local quality and GitHub Security, and monitor `/test` with Dependabot's `docker-compose` ecosystem. The security workflow should resolve and run that image directly instead of using a separately versioned Hadolint action, and it must upload valid empty SARIF results so resolved alerts are closed.
- **Version Sync:** Ignore Dependabot Docker minor/major updates for the `python` image in `/test`. Python runtime version bumps should be deliberate cross-file changes; otherwise Dependabot can update only one image tag and fail the enforced sync check.
- **Toolchain:** Harden `vulture` against framework-driven false positives. In this repo, Flask routes, limiter decorators, request hooks, and `@contextmanager` functions are live even when they are only referenced implicitly, so keep those decorators in `tool.vulture.ignore_decorators` rather than fighting recurring false alarms in the runners.
- **Toolchain:** Aggregate multi-file failures in PowerShell scripts to show all errors, not just the last one.
- **Toolchain:** Keep quality-tool versions in Dependabot-managed manifests where possible. Docker-based tools such as Hadolint, Actionlint, and ShellCheck should be pinned in `test/docker-compose.tooling.yml`, while supporting `apk` packages in test Dockerfiles remain manual pins and should not be treated as Dependabot-managed.
- **Validation Scope:** Explicitly include `docker-compose.dev.yml` in validation scripts and quality-check container mounts if it's part of the supported workflow.
- **Layer Caching:** In `Dockerfile.quality`, COPY each dependency manifest (`docker-compose.tooling.yml`, `package.json`, `requirements-quality.txt`) immediately before its install step. Bundling all COPYs together means a change to any one manifest invalidates every install layer.
- **COPY --chmod:** Use `COPY --chmod=755` instead of a separate `RUN chmod` to eliminate an extra layer.
- **Dead CSS:** Do not add dead-CSS auditing to the enforced quality loop until the selector analysis has a stable safelist for dynamic UI states. Simple audits mostly flag generated classes like `status-*` and dataset-driven selectors such as `data-drag-cue-active`, which creates more noise than signal.
- **Dead CSS:** Once dead-CSS auditing is enforced, treat dynamic selectors as first-class inputs. In this repo, `status-*` classes and `data-drag-cue-active` selectors are runtime-generated from JavaScript, so the PurgeCSS config must preserve them explicitly rather than relying on static HTML discovery.
- **Dead CSS:** For PurgeCSS in particular, protecting dynamic selectors via synthetic raw `content` entries is more reliable than relying on selector safelist encoding alone. Keep the protected-selector list in `test/purgecss.config.js` aligned with the runtime class and dataset usage in `web/static/app.js`.
- **Dead CSS:** The audit mode and fix mode must use the same PurgeCSS engine and inputs. If fix mode can remove selectors that audit mode did not report, the checker is wrong; compare generated CSS against the source CSS instead of trusting CLI text output alone.
- **Modern Web Guidance:** Install the published modern-web-guidance CLI from test/package.json into the quality image, rather than building its private source repository or installing agent skills in CI. Run legacy-scan against web/ manually with DISABLE_TELEMETRY=1; the user requested no automatic GitHub scan or artifact upload. Its deterministic rules cover only part of the guidance corpus; zero findings is not a complete web best-practices audit. Keep manually invoked CLI dependencies in the Knip ignore list.
- **Toolchain:** New Node-based quality helpers under `test/` should avoid top-level `await` unless the repo's ESLint parser settings explicitly support it. Wrapping async entrypoints in `async function main()` keeps them compatible with the current `/test/*.mjs` lint rules.

## UI State Management Lessons

**Key Takeaways:** Centralize UI state synchronization to prevent drift. Decouple lightweight state toggles from heavy DOM rendering. Use an internal sync path to manage global lock states while preserving complex per-item logic.

- **Internal Parameterized Sync:** Use a parameterized function (e.g., `syncUiLockState(locked)`) as the single source of truth for the global lock, and call it directly with explicit `true` or `false` values at each lock transition.
- **Explicit Selector Scope:** Within the internal sync path, use a bounded, explicit selector list (e.g., `.play-btn`, `.playlist-remove-btn`) to manage the primary lock state for generic controls.
- **Content-Disabled Pattern:** To preserve context-dependent `disabled` states (e.g., a "Next" button that should stay disabled at the end of a queue even when the UI is unlocked), use a `data-content-disabled="true"` attribute. The sync path must combine the global `locked` state with this attribute: `el.disabled = locked || el.dataset.contentDisabled === "true"`.
- **Decouple Rendering:** Avoid recommending or using heavy DOM-rebuild functions (like `renderPlaylist()`) as the primary path for simple lock toggles. Use the internal sync path with the content-disabled pattern to maintain performance and correct state.
- **Coherent Synchronization:** Always update `aria-busy` and `disabled` together in the same internal sync path to ensure a consistent and accessible UI experience.

## Development Mode Lessons

**Key Takeaways:** Isolate development configuration in `docker-compose.dev.yml`. Make Python hot reload opt-in.

- **Configuration:** Keep the base `docker-compose.yml` production-like. Use `docker-compose.dev.yml` for development-only overrides like hot reloading.
- **Environment Variables:** Note that `FLASK_ENV=development` is descriptive, while `FLASK_DEBUG=1` is the switch that enables the reloader.
- **Live Reload:** Bind-mount the `./web` directory to see HTML, CSS, and JS changes on browser refresh.
- **Live Reload:** Gate Flask's debug/reload mode on the `FLASK_DEBUG=1` environment variable in `server.py`.
- **Documentation:** Explicitly document the difference between static asset and backend reload behavior.
- **Documentation:** If dev mode is mentioned in the main compose comments or docs, keep the wording explicit that reload is enabled only through `docker-compose.dev.yml`, not in live or production deployments.

## Build Metadata Lessons

**Key Takeaways:** Keep image build time metadata generated at build time, not runtime. Use one source of truth when CI provides it, and keep a local fallback for developer builds.

- **Single Source of Truth:** If CI provides `IMAGE_CREATED`, use that same value for both `org.opencontainers.image.created` and the app-readable build-time file so image metadata and runtime health output stay aligned.
- **Local Fallback:** Keep the baked file fallback in the image for local builds. Requiring compose or runtime env-var injection for `image_build_time` adds avoidable complexity and is easy to forget.
- **Runtime Override:** `get_image_build_time()` should still honor `IMAGE_BUILD_TIME` when explicitly set so operators can override the reported value for exceptional deployments or debugging.
- **OCI vs Runtime:** OCI labels are the best-practice place for container image metadata, but the app still needs its own readable source at runtime because a running container cannot easily introspect its own image labels.
- **Health Test Coverage:** If `/health` exposes `image_build_time`, tests should verify it is non-null, parseable, and in the past rather than only checking that the field exists.
- **Layer Cache Optimization:** `ARG` values that change every build (e.g. `GIT_COMMIT`, `IMAGE_CREATED`) bust the Docker layer cache for all subsequent layers. Place these ARGs as late as possible — after expensive layers like `apt-get install`, `pip install`, and `COPY --from` stages.
- **Local Revision Injection:** Set `GIT_COMMIT` from `git rev-parse HEAD` immediately before every local Compose command that builds the web image. Do not reuse a pre-existing shell value: Compose will accept it even when it names an older checkout, leaving `/health` and image metadata stale despite building current source. Host-side test wrappers should override the value for their run and restore the caller's original environment afterward.
- **Label Grouping:** Group all OCI metadata labels (`image.source`, `image.created`, `image.revision`) together in the late metadata block for readability, even if static labels don't affect caching.

## Docker Base Image (CLI) Release Lessons

**Key Takeaways:** Treat CLI base image releases as explicit versioned artifacts. Bump versions and docs manually, then let CI publish exactly the version you set.

- **Build Numbers:** Increment `base.<BUILD_NUMBER>` for base image security fixes, dependency changes, and other Dockerfile changes that should produce a new published image, even if the effective package set appears unchanged.
- **Version Source:** Treat the version comment in `Dockerfile` as the source that the base-image publish workflow reads for automatic tagging on `main`.
- **Documentation:** Update `docs/UADE_VERSIONS.md` whenever cutting a new CLI base image so the published tag history and current stable version stay aligned.
- **Documentation Order:** Keep `docs/UADE_VERSIONS.md` in strict descending release order (`newest` to `oldest`) and sanity-check for duplicated or misplaced version headings after manual edits.
- **Stable Version Docs:** Update user-facing version references such as `README.md` when the stable CLI base image changes.
- **Package Pinning Scope:** Hadolint package pinning guidance applies to both build-stage and runtime `apt-get install` steps. Do not stop after pinning only the final runtime dependencies.
- **Debian Runtime Pins:** For Debian `apt-get install`, tilde constraints like `curl=~8.14` do not mean "latest patch in this family" and fail resolution. Wildcard pins such as `curl=8.14.1-2+deb13u*` and `rsync=3.4.1+ds1-5+deb13u*` keep Hadolint satisfied while allowing Debian security revision bumps.
- **CI Publish Model:** The CI workflow publishes the version you set in `Dockerfile`; it does not choose or auto-increment the next `base.<BUILD_NUMBER>` for you.
- **Release Trigger:** For automatic publish, the versioned `Dockerfile` change must be committed and pushed to `main`. Local validation alone does not publish anything.
- **Pin Drift:** `Dockerfile.web` can intentionally lag behind the latest stable CLI base image. If it does, document both the current stable CLI base image and the current `Dockerfile.web` pin explicitly so the mismatch is understood rather than accidental.
- **Validation:** Before releasing a new CLI base image version, run the repo quality flow, build the image locally, and exercise the documented examples in `docs/CLI-USAGE.md` to confirm the runtime dependencies still work.
- **Fresh Verification:** If a lint warning appears to contradict the current `Dockerfile`, rerun the repo quality suite before changing code again. Old Hadolint output can reflect a previous file state rather than the current tree.

## Security Scan Lessons

**Key Takeaways:** Understand common false positives from security scanners. Focus on cache integrity and safe handling of external inputs.

- **False Positives:** ZAP SQL injection findings on `/convert-url` were false positives caused by incorrect error classification, not evidence of a real SQL-backed issue.
- **False Positives:** Once `/convert-url` stopped surfacing hostile remote-fetch failures as `500`, the SQL injection findings disappeared in both quick and full ZAP scans.
- **Uploaded Invalid Content:** `/upload` and `/probe-upload` should return `400`, not `500`, when the uploaded bytes are not a supported module or archive. Keep local unsupported-fixture coverage on both endpoints so upload and queue-probe contracts stay aligned.
- **Remote Invalid Content:** `/convert-url` and `/probe-url` should return `400`, not `500`, when the remote URL is reachable but the fetched bytes are not a supported module or archive. Keep endpoint coverage on local unsupported remote fixtures so DAST regressions are caught before security scans.
- **Archive Classification:** The unsupported-content client-error policy only applies to known corrupt or unsupported archive outcomes like bad ZIP files or archives with no playable module. Extractor operational failures and ambiguous archive-tool failures must stay `500` even on `/upload`, `/probe-upload`, `/convert-url`, and `/probe-url`.
- **False Positives:** Remaining ZAP noise is mostly low-signal warnings like HTTP-only scanning context or suspicious comments, not active queue-related vulnerabilities.
- **Seed Fixtures:** Keep ZAP seed fixtures distinct from integration-test fixtures. Synthetic ZAP-only files should use unique names such as `zap-placeholder-*` so shared fixture volumes do not create confusing collisions.
- **Seeded Scans:** Keep plain ZAP services and seeded ZAP services separate. Seeded scans are useful for coverage and regression checks, but the default scan path should still run without fixture-only setup.
- **Seeded Scans:** When seeded scans need relaxed backend policy for internal fixture hosts, give them a dedicated app service instead of toggling shared runtime state.
- **Compose Design:** Avoid using Compose `extends` when the seeded service needs materially different runtime wiring, especially ports or target hostnames. A standalone service definition is more reliable.
- **Exit Codes:** Treat ZAP exit code `2` as "scan completed with warnings", not as an infrastructure failure.
- **Exit Codes:** In this repo's current Docker/ZAP flow, warning-only `docker compose run ... zap-scan` and `zap-full-scan-seeded` runs can surface to the caller as exit code `1`, not `2`. Treat the ZAP summary lines (`FAIL-NEW`, `WARN-NEW`, etc.) as the authoritative result and inspect whether ZAP itself crashed before assuming the app failed.
- **DAST Stability:** The plain `zap-full-scan` flow can fail inside ZAP itself with active-scan status polling errors before it finishes. If that happens, compare against `zap-full-scan-seeded`; a seeded full scan completing with only the expected HTTP-only warning is stronger evidence that the app is healthy than the plain full-scan wrapper exit code alone.
- **Cache Integrity:** Use a `HASH.cache-access.json` sidecar file for more reliable LRU cache management than `mtime`.
- **Cache Integrity:** Sidecar access-record updates must tolerate concurrent writers. Handle `ENOENT` on file replacement as an expected condition.
- **Cache Integrity:** Implement cleanup logic for orphaned `*.tmp` files to prevent cache pollution from failed sidecar updates.
- **Cache Integrity:** Remote cache cleanup must preserve managed cache subdirectories such as `/tmp/cache/conversion-locks`, while removing expired `*.lock` files inside them through stale-lock reclamation. Calling `rm_file` on a directory raises `IsADirectoryError` on local cache storage.
- **Cache Behavior:** Playback is read-only against already-prepared artifacts. Do not reintroduce lazy WAV-to-FLAC promotion on `/play/*` or `/download/*`; conversion endpoints produce the canonical FLAC artifact.
- **Cache Behavior:** Under scanner-style concurrent load, judge cache health by post-scan state rather than raw log warning count: zero `*.tmp` files in `/tmp/cache` and a matching `.cache-access.json` for every cached audio object.
- **Log Noise:** Reduce log noise during DAST scans by logging expected hostile-input rejections and DNS lookup failures at the `INFO` level without tracebacks.
- **Runtime Hardening Gate:** The DAST Compose flow includes an in-image check (`test/check-web-runtime-hardening.sh`) for deferred GCS storage SDK import on server startup, non-root execution, Docker-socket absence, setuid binaries, managed filesystem boundaries, and bounded format smoke tests. Both Dockerfiles explicitly remove the legacy `uade123` setuid workaround. Protracker, AHX, and TFMX `mdat` fixtures convert without privilege elevation; a TFMX `smpl` file is sample data and must not be tested as a standalone module.
- **Module Support Boundary:** Local standalone modules, the ZIP-contained Protracker module, and the HTML-listed Protracker/AHX/TFMX/Oktalyzer/SidMon/Hippel-COSO examples all converted with `no-new-privileges`. The local LHA archives extract successfully, but their `cust.*` and `mw.*` entries return UADE `Unknown format`, including with content detection and `-i`; this is a player-format limitation, not an audio-device or SUID failure.

## Local Cleanup Lessons

**Key Takeaways:** Keep local temp-file cleanup centralized, serialized, and explicit about which request paths may trigger it. Treat the raw file-removal helper as internal-only.

- **Read Path Safety:** Do not trigger local cleanup before `/play/*` or `/download/*`. Those read paths can legitimately need older local files and should not delete them immediately before serving.
- **Informational Fast Paths:** Do not trigger local cleanup from lightweight informational routes such as `/health`, `/`, `/examples`, `/supported-extensions`, `robots.txt`, and `sitemap.xml`. These endpoints should stay as cheap as possible.
- **Single Execution Path:** Route all local cleanup entrypoints through one lock-protected helper. Avoid direct calls to the raw file-removal routine from routes or tests.
- **Internal Primitive:** Keep the raw deletion helper private-ish (for example `_cleanup_old_files_impl`) so future changes naturally use the gated and locked wrappers instead of bypassing them.
- **Manual vs Request Cleanup:** Request-triggered cleanup should obey the interval gate, but explicit/manual cleanup paths such as `/test/run-cleanup` should still be able to force an immediate run while sharing the same lock.
- **Hook Interactions:** When cleanup moves into a global `before_request` hook, exclude the full `/test/` namespace, not just one maintenance route. Otherwise new test helpers can accidentally pick up an extra cleanup pass and skew status or timestamp expectations.
- **Fast Path Guard:** A lock-free fast-path check before acquiring the cleanup lock is fine as an optimization, but the actual interval decision must be re-checked inside the lock.
- **State Scope:** For this app, a lock is the real concurrency control. Extra cleanup state such as `in_progress` is optional observability, not a correctness requirement.
- **Directory Cleanup:** Do not remove a local temp directory based only on the parent directory mtime. Walk descendants, skip active lock/registry paths, remove stale children individually, and keep directories that still contain recent or in-flight entries.
- **UADE Child Permissions:** The child umask 0o002 originated in commit 989dded to allow cache mtime updates on WAVs created by legacy setuid-root UADE. The web image now removes setuid and runs both UADE and the web worker as UID 1000, with an inherited umask of 0022. Owner permissions allow cache timestamp updates on the resulting 0644 WAVs, including across app containers using the same UID. Run UADE directly without the obsolete shell/umask workaround; require evidence of a cross-user write requirement before reintroducing a child umask override.
- **Shared-Volume Test Helpers:** In Docker-based tests, cache artifacts may be owned by another container or an earlier run. Test-only helpers that mutate cache-file mtimes should handle `PermissionError` and can fall back to atomic rewrite plus `utime`.
- **Docs Accuracy:** If cleanup moves from route-local calls to a gated request hook, update docs to say it is request-triggered and not a background hourly job.

## Performance Lessons

- **Cloud Run Startup Probe:** Use HTTP `/health` rather than TCP readiness: Gunicorn opens its socket before Flask finishes loading. Premature startup completion can leave initialization subject to idle CPU throttling. On 2026-11-01, diagnostic revision `uade-web-player-00431-zn8` reached health in about 6.6 seconds with the HTTP probe, including 3.7 seconds for GCS filesystem construction. This is a diagnostic measurement, not a baseline for the restored main code.
- **Earlier Startup Optimization Evidence:** Early background cleanup, lazy initialization, and authentication experiments did not establish a Cloud Run improvement and were reverted; the later SDK deferral comparison below measured a UI startup gain. Measure deployed startup before adding concurrency or changing bucket clients.
- **Temporary Profiling:** Add startup markers and Python import profiling only when investigating. Verbose import logs can distort timings; remove instrumentation afterward and retain the finding here.
- **CPU Boost A/B (2026-11-02):** Three fresh revisions per setting, using the same deployed image and HTTP startup probe, gave cold-page times of 8.34–15.78 seconds with boost and 8.70–9.90 seconds without; warm pages took 0.28–0.34 seconds. This small sample did not demonstrate a boost benefit. Probe retries contributed to the spread, so compare server startup timestamps as well as client latency before drawing conclusions.
- **Startup Probe A/B (2026-11-03):** Three invocation-triggered cold boots per setting, using fresh tagged revisions of the same image with `--no-deploy-health-check`, unchanged 1 CPU / 2Gi / concurrency 8, and CPU boost enabled throughout: 5s period/timeout produced cold-page times of 10.30s, 15.51s, 9.54s (median 10.30s, mean 11.78s); 1s period/timeout produced 12.64s, 8.15s, 9.75s (median 9.75s, mean 10.18s). Failure thresholds 48 and 240 preserved the same 240s startup allowance. The small sample suggests a lower probe delay but does not establish a reliable overall startup improvement. One 5s trial finished initialization at 12:24:45.200Z and passed its startup probe at 12:24:50.172Z, demonstrating about 4.97s of detection delay. At the user's request, adopt a 1s period/timeout with failure threshold 240 to reduce probe detection delay; retain the small-sample caveat. Results and runtime logs are under ignored `reports/startup-probe-ab/`; test revision suffixes are `pab-1103142230-1` through `-6`. Production traffic stayed on `uade-web-player-00433-44z` throughout the comparison; the temporary tag was removed afterward. CPU boost was disabled afterward at the user's request based on the November 2 A/B findings; `.github/workflows/build-deploy-web-player.yml` now explicitly sets `--no-cpu-boost` and the 1s HTTP probe.

- **GCS initialization breakdown (2026-11-03):** Three fresh invocation-triggered GCS-only diagnostic revisions per setting, using the deployed image, same runtime service account, us-central1, 1 CPU / 2Gi, CPU boost off, and a 1s HTTP probe, separated provider import from construction. Default medians: fsspec import 731ms, GCS provider import 4413ms, client construction after import 16ms (credentials 13ms, nested), first cache glob 257ms. Setting `GCSFS_EXPERIMENTAL_ZB_HNS_SUPPORT=false` gave medians 707ms, 4055ms, 17ms (credentials 15ms), and 129ms respectively. This small GCS-only sample suggests about 358ms less provider import and 128ms less first-listing time, not a proven full-app startup improvement. The core provider still imports `zb_hns_utils`, which eagerly imports Google asynchronous storage readers/writers, so the flag does not remove the bulk of dependencies. Prior 3.7s filesystem-construction measurements included provider imports; do not attribute that time to credentials or the constructor itself. Dependencies already have bytecode in the local web image; server.py does not, but its measured local compilation median was only 16ms. Diagnostic services were deleted; production spec was verified unchanged. Raw measurements are in ignored `reports/startup-probe-ab/gcs-profile-logs.json`, `gcs-core-profile-logs.json`, and `gcs-comparison.json`. No lazy-init application change was retained; optimize initialization before reconsidering deferral, as requested.

- **Storage SDK adoption (2026-11-03):** Three accepted invocation-triggered cold starts per backend gave median first-page times of 9.75s (previous) versus 6.61s (SDK), and median worker-to-probe readiness of 8.26s versus 3.66s. SDK samples were 4.23s, 10.29s, and 6.61s: retain the slow sample and avoid claiming a tail-latency guarantee. Always use zero-traffic tagged revisions with deployment health checks disabled; moving normal service traffic can start instances during rollout and invalidate cold-request measurements. The default image now uses inline adapters in `web/server.py` for SDK-backed GCS and standard-library local cache operations, with no fsspec/gcsfs/s3fs installed. S3 retains only an optional lazy import and TODOs for packaging/testing. SDK GCS tests passed binary streaming, moves, metadata/JSON, missing-object mapping, eight-way exclusive lock contention, cross-instance/old-backend cache compatibility, stale locks, and cleanup. Initialization was eager in this comparison. See `docs/PERFORMANCE.md` for conditions, sample values, and validation.

- **Deferred SDK loading (2026-11-03):** Three alternating invocation-triggered cold starts per variant, CPU boost off and 1s HTTP probe, improved median cold HTML from 6.109s to 4.274s and worker-to-probe from 4.639s to 2.766s. Median first conversion increased from 11.593s to 14.499s; this is a UI readiness improvement, not evidence of faster first playback. The comparison combines SDK/client deferral and removal of startup GCS cleanup, so it does not isolate bucket construction. Keep initialization inside GoogleCacheFilesystem with one lock; publish the bucket only after success so failures retry. Request-triggered GCS cleanup must skip an uninitialized client and recheck its interval inside its own lock. Exclude static assets as well as HTML, health, and informational paths from cleanup; health debug must not list remote storage even after initialization. Cloud validation confirmed uninitialized GCS after UI checks, initialization on first conversion, later gated cleanup/cache reuse, and ranged playback. Production spec was unchanged. Raw measurements remain in ignored reports/deferred-cache/; all samples and conditions are preserved in docs/PERFORMANCE.md.

**Key Takeaways:** Benchmark semaphore limits against the deployed Cloud Run shape, not local intuition. For the current single-CPU service, `2` is the best default.

- **Cloud Run Semaphore Default:** For the current Cloud Run shape (`1 CPU`, `8` request concurrency, Gunicorn `1` worker / `8` threads), the mixed `/play/*` plus cold-convert sweep showed `MAX_CONCURRENT_CONVERSIONS=2` as the best balance. `1` kept playback even lower-latency but introduced large conversion queueing, while `3` did not improve throughput enough to justify the extra contention risk.
- **Decision Rule:** Treat `/play` latency as the primary guardrail and pick the highest semaphore value that still keeps stream latency comfortably inside the target SLO. In this repo's measured sweep, both `2` and `3` kept `/play` fast, but `2` slightly outperformed `3` on the conversion side and is the better default.

**Key Takeaways:** Benchmark the local app, not third-party content sources. Keep performance fixtures pinned and local so results are comparable across runs.

- **Fixture Stability:** Do not benchmark conversion or streaming through remote content hosts. Use a committed or otherwise pinned local module fixture so latency and throughput changes reflect this repo, not Modland or another third-party service.
- **Compose Consistency:** Model benchmark runs as a dedicated Compose overlay and one-off runner, matching the repo's existing test-stack pattern. That keeps performance work aligned with the Docker-first workflow and avoids hidden host-tool differences.
- **Rate-Limit Isolation:** Disable rate limiting in the benchmark overlay. Perf runs should measure application behavior, not limiter policy.
- **Cold Convert-Probed:** A `probe-upload` followed by `convert-probed` is not automatically a cold conversion in this repo. Converted audio is cached independently from probed-file state, so a benchmark that wants a real reconvert must follow the same pattern as the endpoint and multi-instance tests: first convert once, call `/test/remove-cache-artifact`, then measure the next `convert-probed`.
- **Race Tests:** Concurrency regressions that need `/test/*` helpers should target `uade-web-seeded`, not the default `uade-web` service. The plain app runs with `UADE_TEST_MODE=0`, so test-only cache reset or inspection endpoints will correctly return `404`.
- **Initial Page Delivery & Smoke Benchmarks:** Server-render static footer metadata (`#version-info`) in `index.html` via `render_template("index.html", ...)` (avoiding `render_template_string` Semgrep findings) and localize `<time datetime>` client-side instead of fetching `/health` on page load. Compare identical endpoint sets (or shared individual endpoints) across benchmark runs rather than aggregate averages from different workloads, and verify rendered footer content against `/health` while allowing an empty footer when all metadata is unknown.
- **Sidecar Throttle & Cache RPCs:** When throttling `HASH.cache-access.json` updates in memory, backdate the local monotonic timestamp by `max(0.0, age_seconds)` on fresh remote reads so the original refresh deadline is preserved, and evict only the single oldest entry at capacity (`CACHE_ACCESS_RECENT_MAX_ENTRIES`) instead of clearing the map. Cover nonzero `CACHE_ACCESS_UPDATE_INTERVAL_SECONDS` behavior in `test/check-web-runtime-hardening.sh`, since the endpoint and multi-instance Compose suites intentionally set it to `0` to exercise parallel sidecar writes. On GCS, direct overwrites are atomic on finalization and avoid temp/delete/rewrite RPCs.
- **Archive Cache-Hit Fast Path:** Cache `(archive_hash -> inner_module_hash, logical_filename)` in memory to skip ZIP/LHA re-extraction (and `lha` subprocesses) on warm convert/probe cache hits, falling back to normal extraction if the inner audio or metadata was evicted. Detect LHA/ZIP in a single header read instead of opening every non-archive module twice.
- **Streaming & Hashing Buffers:** Use `64 KiB` chunks (`AUDIO_STREAM_CHUNK_SIZE`) for audio streaming/range responses and `hashlib.file_digest(..., lambda: hashlib.md5(usedforsecurity=False))` for C-level file hashing.
- **Cold-Start Import Cost in Cloud Run gVisor (2026-12-10):** gVisor amplifies per-file `open`/`stat`/`read` syscalls and `fork+exec` overhead ~10× compared to local Docker. Deferring `requests`, baking `/opt/uade-web/uade-version`, precompiling `/app/server.py`, installing packages directly into `/usr/local` Python (so derived custom S3 images' `pip install` still targets the active interpreter), and replacing `Flask-Limiter` + its 6 transitive packages with stdlib `InMemoryRateLimiter` cut live Cloud Run worker boot from `2.27–2.65s` to `0.73–0.76s` (`00502-nk6` vs `00516-l9v`) and cold-start HTTP latency from `4.07s` to `2.05s`.
- **Gunicorn `--preload` & Optional S3 Fork Safety:** Do not enable Gunicorn `--preload` while optional `s3fs` remains supported; `S3FileSystem` raises `RuntimeError` when inherited across Gunicorn's worker fork.
- **Stdlib Rate Limiter Invariants:** Keep `default_limits` scoped per endpoint (`default:{endpoint}:{idx}`), let explicit `@limiter.limit(...)` decorators override defaults (including `exempt_when()` such as `Range` downloads), sample `time.monotonic()` inside `self._lock`, and bound expiry reclamation (`heapq` + `max_reclaim_steps`) with an explicit fail-closed (`429`) overflow policy that recounts required slots after reclamation and never evicts live quotas.
- **Early-Exit URL & `file_id` Validation (PRs #324, #328):** Enforce `MAX_REMOTE_URL_LENGTH` (`2048`) once in `_validated_raw_remote_url_length()` before decoding or log sanitization; reject raw whitespace, malformed `urlparse()`/`port` (`ValueError`), and literal `;` params (`parsed.params`) on both module and sample URLs before DNS (preserving `%3B` filenames and normalizing pasted browser URLs with `new URL(trimmed).href`); and short-circuit non-MD5 `file_id`s in `serve_audio_file()` via `validated_md5_hash()` before disk/GCS lookups. Under `zap-full-scan-seeded`, outbound downloads fell from `1.86` to `0.87` per 1,000 requests (`-53%`).
- **Non-Blocking Request Threads & Explicit Retry Phase (PRs #325–#327):** Acquire `LOCAL_CLEANUP_LOCK` non-blockingly for request-triggered cleanup, use split outbound HTTP timeouts `REMOTE_HTTP_TIMEOUT = (5, 20)` with `0.2s` local lock polling, and pair `DOWNLOAD_LOCK_WAIT_SECONDS = 5` with `phase: "download" | "conversion"` on retryable `409` responses so both `/probe-url` and `/convert-url` use `DOWNLOAD_PROCESSING_RETRY_DELAYS_MS = [12000, 15000]` (falling back to `"Download in progress."` only when `phase` is absent during rollbacks) without exhausting the `10/min` shared-IP quota.

## Python Refactoring Lessons

**Key Takeaways:** The applied `server.py` refactors paid off when they made core flows more linear and explicit without changing endpoint contracts.

- **Structured Results First:** Replacing long positional tuples with `ConversionResult` and `ModuleMetadataResult` was the biggest readability win. In this repo, structured result objects were more valuable than further helper splitting.
- **Share Preparation, Not Endpoints:** The good boundary was "prepare once, finish separately". Shared archive/module preparation improved both convert and probe paths, but the final convert/probe response stages should stay explicit instead of being collapsed into a generic mode-driven pipeline.
- **Duplicate-Convert Flow Simplification:** Short-wait duplicate handling became easier to reason about after routing pre-existing locks and lock-race `FileExistsError` paths through one shared in-flight conversion helper, while keeping the same `409 processing` contract.
- **Security-Sensitive Helpers Should Stay Narrow:** Conversion-lock validation stayed clearer after splitting local and remote path rules into separate helpers with one dispatcher. The same principle applied to managed-path and filename helpers used for CodeQL hardening.
- **Small Cleanup Passes Still Matter:** After the big flow refactors, the useful follow-ups were shared `409` responses, shared User-Agent logging, upload/test-route validation helpers, and consistent internal helper naming. Those passes were worthwhile because they removed repeated plumbing without hiding control flow.
- **Stop After the High-Value Passes:** Once conversion results, metadata results, shared preparation, semaphore handling, and duplicate-convert handling were cleaned up, additional abstraction stopped paying for itself. In this repo, further refactoring should require a behavioral reason, not just a readability preference.

## Local CodeQL Lessons

**Key Takeaways:** Keep local CodeQL as a separate Dockerized verification path, and fix the actual taint flows instead of guessing from GitHub alerts.

- **Separate Workflow:** Local CodeQL should stay opt-in and separate from the default Compose quality run. In this repo, `codeql-check` belongs in `test/docker-compose.quality.yml`, but `quality-check` should remain the fast default.
- **Bundle Version Sync:** Keep the local CodeQL bundle pin in `test/codeql-version.txt`. Dependabot can update the pinned `github/codeql-action` workflow action, and the quality sync check should resolve that tag's default bundle from the action changelog instead of maintaining a hand-written version table.
- **Docker-First Local Scan:** Use the same Compose pattern as other repo checks for local confirmation. The current local entrypoint is `docker compose -f docker-compose.yml -f test/docker-compose.quality.yml run --rm --build codeql-check`.
- **Debian Binary Rebuild Pins:** The local CodeQL image inherits Bookworm package pins from `python:*-slim-bookworm`. For Debian binary rebuild suffixes such as `bash=5.2.15-2+b10`, prefer a wildcard pin like `bash=5.2.15-2+b*` so a base-image bump to `+b13` does not break `apt-get install` while Hadolint still sees an explicit version family.
- **SARIF Confirmation:** When GitHub Advanced Security findings are unclear, re-run the local Dockerized scan and parse the generated SARIF under `reports/codeql/` before making more speculative changes.
- **Path Injection Fix Pattern:** CodeQL path-injection findings dropped cleanly only after path creation and file access were routed through explicit managed-root validators. In this repo, validating candidate paths against `MODULES_DIR` and `CONVERTED_DIR` worked better than ad hoc spot fixes at individual call sites.
- **Filename Flow Hardening:** Uploaded filenames should be normalized once into a stable safe subset and then reused for both path building and log output. Central helpers such as `safe_client_filename()`, `managed_modules_path()`, and `safe_log_name()` reduced both duplication and CodeQL noise.
- **Log/Response Hygiene:** Shared preparation helpers can reintroduce `log-injection` and reflective-XSS findings if they log raw filenames or return unsanitized names. In this repo, sanitizing before logging and using the safe filename contract consistently cleared those findings.
- **Real Findings vs Benchmark Noise:** A clean local CodeQL scan does not imply every benchmark race is fixed. During this refactor branch, the remaining real runtime issue was a cross-instance eviction/conversion race, not a static-analysis problem.


### Endpoint Fixture Image Cache

- Cache fixture preparation in Dockerfile.test before copying changing test scripts and web/server.py. Both the preparation script and test/fixtures directory must be copied before the preparation RUN so changes invalidate the layer.
- GitHub Actions must load the Buildx-cached image and run Compose without --build for the runner; both runner and preparer select the same image. Build the web service separately.
- Named volumes hide image contents at their mount point. Keep prepared inputs in fixture-seed and copy them into the working fixture volume each run, overwriting stale local inputs. Offline preparation verifies that cache hits need no external fixture downloads.

- ZAP 2.17 has both per-response and total history-database limits. Raising the response limit from 16 to 20 MiB fixes individual inserts but repeated media responses can still fill the database cache. Use the shared zap-config.properties Replacer rule to request bytes 0-65535 for /play/ and /download/, retaining route/parameter coverage. Endpoint tests cover full downloads and range variations separately. The -configfile option requires Java properties, not XML; verify the loaded rule and actual 206/65536-byte responses.

- **Retired FLAC Negotiation:** Conversion routes always request canonical FLAC. Remove obsolete browser-detection helpers and selection flags while preserving WAV fallback on compression failure and playback of older WAV artifacts. Compression counts are test-only instrumentation; gate updates on UADE_TEST_MODE to avoid retaining per-track counters in production. Supplied GIT_COMMIT metadata takes priority over the Git fallback used for local checkouts.

- **Gunicorn 27 Validation:** Exercise request framing and gthread keep-alive through a real HTTP socket; Flask's test client bypasses the server parser. Cover malformed Transfer-Encoding, whitespace before a header colon, non-digit Content-Length, and pipelined requests after an unread body. Use /health so an application-level upload error cannot falsely satisfy the expected 400. Keep the pipelined socket write side open; client EOF can hide buffered-request readiness bugs. Keep application payload validation in place.
- **Ruff Configuration Checks:** New preview rules require explicit selection when explicit-preview-rules is enabled. Include pyproject.toml in both wrappers' Ruff lint targets so RUF202 can catch redirected selectors; renamed-rule diagnostics can use descriptive names instead of numeric codes, so regression fixtures should inspect structured diagnostics. Use a local Ruff only when its version matches the pin, falling back to the pinned Docker image otherwise.
- **k6 Debug Redaction:** k6 2.4 supports opt-in HTTP debug credential-header redaction through K6_HTTP_DEBUG_REDACT. Enable it in the shared benchmark image. It masks only Authorization, Proxy-Authorization, Cookie, Set-Cookie, X-API-Key, X-Auth-Token, and X-Amz-Security-Token. Other headers, query parameters, and full request/response bodies remain visible.

- **Cloud Run rate limits:** On the direct run.app ingress, the rightmost X-Forwarded-For entry matched Cloud Run request-log remoteIp for both normal and caller-supplied forwarding headers. Gunicorn saw the internal proxy peer instead. Configure one trusted hop for that ingress only and recheck the chain before enabling it behind a different proxy.
