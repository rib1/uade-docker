# Code Quality Automation

This project has a unified code-quality runner for the main repo checks. Use the runner for day-to-day work and use `--help` / `-Help` for the exact per-check switches instead of relying on this document as a flag reference.

## Core Principle

Keep quality checks and their development environment as minimal as possible. The quality workflow is Docker-first so tool versions and execution environment stay consistent across machines and CI, without requiring a heavy local setup. For full-suite runs, the prebuilt Compose quality container is preferred because one environment with all tools installed is usually faster and simpler than spinning up separate tool containers. The local scripts are still useful for quick iteration and targeted checks, even though outside the quality container they may use Docker under the hood for individual tools.

## Recommended Workflow

Use the Docker Compose quality service for the most consistent results:

```bash
docker compose -f docker-compose.yml -f test/docker-compose.quality.yml run --rm --build quality-check
```

Use the local scripts when you want a local entrypoint for quick iteration or targeted checks:

```bash
./test/check-code-quality.sh
./test/check-code-quality.sh --fix
./test/check-code-quality.sh --help
```

```powershell
.\test\check-code-quality.ps1
.\test\check-code-quality.ps1 -Fix
.\test\check-code-quality.ps1 -Help
```

## CI Readiness and Test Network Limits

The web build and deployment checks poll `/health` until it responds successfully,
with a 60-second wall-clock deadline. Each attempt has a two-second connection
timeout and a five-second request timeout, with two seconds between retries.
An already healthy service proceeds immediately. The endpoint test runner uses
the same bounded readiness check.

Endpoint test HTTP calls default to a five-second connection timeout and a
600-second request timeout, allowing headroom for the application's default
300-second conversion limit. Override these test-client limits with
`TEST_CONNECT_TIMEOUT_SECONDS` and `TEST_REQUEST_TIMEOUT_SECONDS` when needed.
Failed application assertions are not retried. These settings do not change
application timeouts or request handling.

The web build, deployment, and endpoint integration jobs each have a 20-minute
job limit. The separate `/examples` smoke request has a 15-second request limit.

Endpoint tests exercise Gunicorn's HTTP parser directly: malformed transfer
encoding, header whitespace, and content lengths must be rejected, and two
pipelined keep-alive requests must complete even when the first body is unread.
These wire checks require a direct HTTP target and skip HTTPS proxy targets.

Ruff also checks `pyproject.toml` for renamed rule selectors (`RUF202`). Preview
checks for redirected suppressions (`RUF101`) and missing method receivers
(`PLE0211`) are explicitly enabled in the shared configuration.
The Bash wrapper uses a local Ruff only when its version matches the pinned
version; otherwise, both linting and formatting use the pinned Docker image.

The benchmark image enables k6 HTTP debug redaction for these headers only:
`Authorization`, `Proxy-Authorization`, `Cookie`, `Set-Cookie`, `X-API-Key`,
`X-Auth-Token`, and `X-Amz-Security-Token`. Other headers (including
`X-Access-Token`), query parameters, and full debug bodies remain visible.

## Endpoint Fixture Image Cache

Endpoint CI caches the test image with Docker BuildKit's GitHub Actions cache.
Fixtures are prepared in an image layer before application and test code is
copied in, so ordinary code changes reuse the downloaded inputs. Changes to
`test/fixtures/`, `test/prepare-endpoint-fixtures.sh`, or earlier Dockerfile
instructions rebuild that layer. To refresh upstream content at an unchanged
URL, update the preparation script.

The fixture preparer copies the image's inputs into the working volume on each
run, overwriting existing files so local volumes also receive updated inputs.
Application conversion caches are separate. Tests that explicitly check live
external URLs still contact those hosts.

All shell test runners and the fixture preparer share `uade-endpoint-tests:local`
(override with `ENDPOINT_TEST_IMAGE`). Both benchmark runners share
`uade-benchmarks:local` (override with `BENCHMARK_TEST_IMAGE`). Build these images
once, then omit `--build` while their inputs are unchanged. Rebuild the shared
test/fixture image after changing shell tests or fixtures, and rebuild the
benchmark image after changing benchmark code. Dockerfile changes also require
a rebuild; Docker reuses unaffected layers. ZAP uses its own scanner image and
consumes the same prepared fixture volume.

All four ZAP scans load `test/zap-config.properties`, which sets media requests
under `/play/` and `/download/` to `Range: bytes=0-65535`. This samples 64 KiB of
audio while retaining those URLs and their parameters in scan scope. Other
responses are unchanged. Full downloads and range-header variations are covered
by the endpoint suite; ZAP replaces range headers during its own media requests.
This avoids both per-response and total history-database limits from repeatedly
storing large audio files.

## What Gets Checked

The quality suite covers:

- JavaScript: `ESLint`
- CSS: `Stylelint`
- CSS dead selector audit: `PurgeCSS`
- HTML: `HTMLHint`
- JavaScript dead code: `knip`
- Runtime JavaScript dead code: `knip --production`
- JavaScript circular dependencies: Knip's namespace audit includes `cycles` and fails when it finds a cycle.
- Playwright tooling alignment: package/image sync check
- Python formatting: `Black`
- Python linting and formatting: `Ruff`
- Python type checking: `mypy`
- Python dead code: `Vulture`
- Alpine apk package-family pins: current package-index sync check
- Dockerfiles: `Hadolint`
- Docker Compose files: compose validation
- GitHub Actions workflows: `ActionLint`
- Shell scripts: `ShellCheck`
- YAML files: `Yamllint`
- Repo instruction markdown: instruction-file checks
- Project documentation markdown: documentation-file checks

## Manual Modern Web Guidance Scan

The quality image includes the pinned
[`modern-web-guidance`](https://github.com/GoogleChrome/modern-web-guidance-src)
CLI for manual frontend scans. It is not run automatically by the quality suite
or GitHub workflow. Its `legacy-scan` findings are advisory modernization
candidates covering a subset of the guidance corpus, and do not replace linting
or browser/accessibility tests. No API credentials or installed agent skills are
required. The following command disables CLI telemetry.

Run a scan manually:

```powershell
.\test\check-code-quality.ps1 -ModernWebGuidance
```

```bash
./test/check-code-quality.sh --modern-web-guidance
```

Or invoke the Docker CLI directly:

```bash
docker compose -f docker-compose.yml -f test/docker-compose.quality.yml run --rm --build --no-deps -e DISABLE_TELEMETRY=1 --entrypoint modern-web-guidance quality-check legacy-scan web --json
```

## Source Of Truth

Versions and behavior are intentionally centralized:

- JavaScript/CSS/HTML tooling versions: [`test/package.json`](../test/package.json)
- Python tooling versions: [`test/requirements-quality.txt`](../test/requirements-quality.txt)
- Pinned Docker-based tooling images: [`test/docker-compose.tooling.yml`](../test/docker-compose.tooling.yml)
- Alpine apk pin sync helper: [`test/check-alpine-apk-pins.mjs`](../test/check-alpine-apk-pins.mjs)
- Main Bash runner: [`test/check-code-quality.sh`](../test/check-code-quality.sh)
- Main PowerShell runner: [`test/check-code-quality.ps1`](../test/check-code-quality.ps1)
- Docker Compose quality service: [`test/docker-compose.quality.yml`](../test/docker-compose.quality.yml)

## Config Files

The per-tool rules live in the normal project config files:

- ESLint: [`web/static/eslint.config.js`](../web/static/eslint.config.js)
- Stylelint: [`.stylelintrc.json`](../.stylelintrc.json)
- HTMLHint: [`.htmlhintrc`](../.htmlhintrc)
- PurgeCSS: [`test/purgecss.config.js`](../test/purgecss.config.js)
- knip: [`test/knip.config.js`](../test/knip.config.js)
- Black, Ruff, mypy, Vulture: [`pyproject.toml`](../pyproject.toml)
  Vulture is configured conservatively there with explicit paths, `min_confidence = 100`, and decorator ignores for Flask-style runtime entrypoints so the dead-code audit stays stable.
- Hadolint: [`.hadolint.yaml`](../.hadolint.yaml)
- Yamllint: [`.yamllint.yml`](../.yamllint.yml)
- GitHub Actions CI entrypoint: [`.github/workflows/code-quality.yml`](../.github/workflows/code-quality.yml)
- Instruction checks: [`test/check-instructions.mjs`](../test/check-instructions.mjs)
- Documentation checks: [`test/check-documentation.mjs`](../test/check-documentation.mjs)

## Running Targeted Checks

For a single check or the current list of switches, ask the scripts directly:

```bash
./test/check-code-quality.sh --help
```

```powershell
.\test\check-code-quality.ps1 -Help
```

If you prefer to stay inside Docker, pass the same help request through the quality container:

```bash
docker compose -f docker-compose.yml -f test/docker-compose.quality.yml run --rm quality-check --help
```

For Alpine package-family pin drift in Dockerfiles, run the sync helper directly:

```bash
node test/check-alpine-apk-pins.mjs
node test/check-alpine-apk-pins.mjs --fix
```

## CI Behavior

Code quality runs automatically in GitHub Actions through [`code-quality.yml`](../.github/workflows/code-quality.yml).

The CI job:

- checks Alpine apk package-family pins before building the quality image
- builds the quality-check environment
- runs the full suite
- fails the workflow if any check fails

Before opening or updating a PR, the usual flow is:

1. Run the full suite locally.
2. Run with `--fix` / `-Fix` when available.
3. Resolve any remaining manual issues.
4. Commit the result.

## Notes

- Docker Compose validation is part of the local script workflow and checks the base file together with relevant override files.
- The quality container avoids most local tool-install differences and Windows volume-mount quirks.
- Instruction-file and documentation-file checks are repo-specific checks, not off-the-shelf linters.

## Troubleshooting

Common issues:

- Docker is not running: start Docker Desktop or your Docker daemon.
- Script permission errors on Unix-like systems: run `chmod +x ./test/check-code-quality.sh`.
- Windows path or mount issues: prefer [check-code-quality.ps1](../test/check-code-quality.ps1) or the Compose workflow.

## Exit Codes

- `0`: all requested checks passed
- `1`: one or more requested checks failed
