# UADE Web Player

Play Amiga music modules directly in your web browser! No desktop software required.

## Features

- 🎵 **Play in Browser** - Upload or download modules, hear them instantly
- 🕹️ **Example Modules** - Try famous Amiga classics with one click
- 🌐 **URL Support** - Download directly from Modland, ModArchive, etc.
- 📋 **Queue Support** - Build a temporary queue from examples, URLs, uploaded files, or drag-drop local files directly into the queue
- 📁 **Local File Queue** - Drop files into the queue panel or use the file picker; files are probed instantly, converted on-demand when played
- 🔗 **Shareable URLs** - Share direct links to modules that auto-play for recipients
- 📦 **LHA & ZIP Archive Support** - Automatically extracts classic Amiga LHA archives (and ZIP)
- 🗂️ **Dual-File Module Support** - Handles dual-file modules (e.g., TFMX, RJP) automatically
- 💿 **Smart Compression** - Canonical FLAC conversion output keeps playback artifacts small and consistent
- ⬇️ **Download Audio** - Save converted FLAC for offline playback
- 🚀 **Cloud Ready & Stateless Caching** - Designed for cloud platforms with stateless, shareable server-side cache support (S3/GCS/local).
- 💻 **Client-Side Caching** - Converted audio is cached in your browser for one month for instant repeat playback.
- ✅ **Cache Indicator** - The UI indicates when audio is served from the server-side cache.
- 📱 **Mobile Friendly** - Works on phones and tablets
- 🎵 **Media Session Integration** - Control playback from your phone's lock screen, with track and format information.
- ⚡ **Performance** - MD5-based module file and URL caching for instant replay and computing and bandwidth savings

## Quick Start

### Using Docker Compose (Recommended)

The easiest way to run the UADE Web Player locally:

```powershell
# Clone the repository
git clone https://github.com/rib1/uade-docker.git
cd uade-docker

# Start the web player
docker compose up -d uade-web

# Access at: http://localhost:5000
```

**What Docker Compose provides:**

- Automatic build and startup
- Health checks with auto-restart
- Persistent storage for uploads/conversions
- Web runtime environment configuration
- Production-like image-backed app filesystem by default
- Cleanup of old files on write-oriented requests (1 hour interval)

**Managing the service:**

```powershell
# View logs
docker compose logs -f uade-web

# Stop the service
docker compose down uade-web # or docker compose down for all services

# Rebuild after code changes (for web player only)
docker compose up -d --build uade-web
# To inject the current git commit hash into the container, run:
$env:GIT_COMMIT = (git rev-parse HEAD); docker compose up -d --build uade-web

# View service status
docker compose ps
```

**Configuration:**

The `docker-compose.yml` includes these environment variables:

```yaml
FLASK_ENV: production # Production-like local mode (does not enable reload by itself)
MAX_UPLOAD_SIZE: 10485760 # 10MB max upload
MAX_DOWNLOAD_SIZE: 10485760 # 10MB max download from URLs
CLEANUP_INTERVAL: 3600 # Local files deleted after 1 hour
CACHE_CLEANUP_INTERVAL: 86400 # Cache purged after 24 hours
RATE_LIMIT_DISABLED: 1  # disable rate limiting for local testing
DISABLE_SSL_VERIFY: 1 # disable SSL verification for corporate proxies (Zscaler)
```

`FLASK_DEBUG` is intentionally not part of the base compose configuration. It is a development-only flag used by `docker-compose.dev.yml` to enable Flask reload behavior.

To customize the production-like local stack, edit `docker-compose.yml` or add a local override file such as `docker-compose.override.yml`:

```yaml
# docker-compose.override.yml
services:
  uade-web:
    environment:
      - MAX_UPLOAD_SIZE=20971520 # 20MB
      - CLEANUP_INTERVAL=7200 # 2 hours
    ports:
      - "8080:5000" # Use port 8080 instead
```

For hot reload during development, use the dedicated `docker-compose.dev.yml` flow described in [Hot Reload with Docker](#hot-reload-with-docker) instead of changing the base service command.

### Manual Docker Build

For manual control without Docker Compose:

```powershell
# Build the image
docker build -f Dockerfile.web -t uade-web-player .

# Run the container
docker run -d \
  --name uade-web-player \
  -p 5000:5000 \
  -e FLASK_ENV=production \
  -e MAX_UPLOAD_SIZE=10485760 \
  -e CLEANUP_INTERVAL=3600 \
  uade-web-player

# Access at: http://localhost:5000
```

**Managing the container:**

```powershell
# View logs
docker logs -f uade-web-player

# Stop the container
docker stop uade-web-player

# Remove the container
docker rm uade-web-player

# Restart the container
docker restart uade-web-player
```

## Usage

### 1. Try Example Modules

Click any example module on the homepage to instantly hear classic Amiga music:

- Captain - "Space Debris" (Protracker)
- Lizardking - "Doskpop" (Protracker)
- Pink - "Stormlord" (AHX chiptune)
- Chris Huelsbeck - "Turrican 2" (TFMX)

### 2. Upload Your Files

Drag and drop .mod, .ahx, or other module files directly into the browser.

> **Tip:** If the module has been converted before, the player will instantly serve it from cache and display a "From cache" message.

**Supported formats:**

- Individual modules (mod., .ahx, .tfmx, .okta, .sid, etc.)
- Full list of supported formats: click **200+ Amiga music formats** in the footer, visit `/supported-formats` (plain text or `?format=json`), or browse <https://gitlab.com/uade-music-player/uade/-/tree/master/players>
- Modules inside LHA (.lha) and ZIP (.zip) archives are automatically extracted and played.

### 3. Download from URL

Paste a Modland, ModArchive or other URL to download and convert automatically. This section also supports dual-file modules.

For dual-file modules (e.g., TFMX `mdat.*`/`smpl.*`, Richard Joseph Player `rjp.*`/`smp.*`, `*.sng`/`*.ins`), pasting the primary URL automatically guesses the companion sample URL and expands the optional sample URL field so you can review, edit, or clear it before converting. If a download fails, the error identifies whether the module file or sample file could not be fetched.

> **Tip:** If the module has been converted before, the player will instantly serve it from cache and display a "From cache" message.

**Example URLs:**

```url
https://modland.com/pub/modules/Protracker/Captain/space_debris.mod
https://modland.com/pub/modules/AHX/Pink/stormlord.ahx
https://ftp.modland.com/pub/modules/Delitracker%20Custom/Tim%20Follin/led%20storm.cus
https://example.com/amiga-collection.zip
```

**LHA & ZIP Archive Support:**

The web player automatically detects and extracts classic Amiga LHA archives from uploaded files and HTTP/HTTPS URLs. Many music collections from sites like Exotica.org.uk are distributed as LHA files, and ZIP archives are also supported:

- Upload an .lha or .zip file, or provide its URL
- Player lists and validates archive members before extraction
- Archives are not fully exploded: a playable module candidate is selected deterministically, and only it plus any required companion data are extracted
- LHA members whose names contain `*` or `?` are not supported; they are rejected because the Lhasa command-line extractor interprets those characters as wildcards rather than literal filename characters
- Archives without a playable module are rejected with HTTP `400`
- Supports all common Amiga module formats inside archives
- No manual extraction needed!

The web player does not fetch FTP URLs. Exotica's HTTP download endpoint currently returns a browser-verification page, so use the FTP-based extraction workflow in [CLI-USAGE.md](CLI-USAGE.md) for Exotica archives. Modland and Aminet HTTP/HTTPS URLs are suitable for the web player.

### 4. Share Music with Friends

After converting a module from URL or playing an example, click the **🔗 Share** button to copy a shareable link:

- The link auto-plays when opened by recipients
- If the module is cached, playback starts instantly
- Supports dual-file modules (TFMX, RJP) with both URLs included
- URL parameters are cleared after conversion to prevent accidental bookmarking

**Shareable URL format:**

```url
# Single file
https://your-uade-instance.com/?url=https://modland.com/pub/modules/Protracker/Captain/space_debris.mod

# Dual-file (TFMX with sample)
https://your-uade-instance.com/?url=https://modland.com/.../mdat.turrican&sample=https://modland.com/.../smpl.turrican
```

> **Note:** File uploads cannot be shared (no public URL). Only URL-based conversions and examples have shareable links.

## Queue

The web player includes a lightweight queue. The queue launcher bar is always visible at the bottom of the player section, giving quick access to queue controls and the file drop target.

- Add tracks from **Try These Classics**
- Add tracks from **Download from URL**
- Add the currently playing URL/example track back into the queue
- **Drop local files** onto the launcher bar or open queue panel, or use the **+ Files** picker
- Dropped/picked local files are probed instantly; conversion is deferred until playback
- Play queue items directly
- Auto-advance to the next queued item
- Reorder items with `↑` and `↓`
- Save the current queue locally in the browser
- Restore a previously saved queue on reload
- Copy a shareable queue link with `?queue=...`
- Remove individual items or clear the whole queue

Current queue limitations:

- Only one queue exists at a time
- Saved queues are browser-local only (no account/server sync)
- Shared queue links include URL/example/current-source tracks only (local files are excluded from serialization)

Behavior notes:

- The queue launcher bar is always visible; the panel starts collapsed
- Player content (heading, audio controls) is hidden until a track loads
- The first queued track auto-plays only when the queue was empty and no track is currently loaded/playing
- Adding a URL to the queue clears the URL and sample URL fields on success
- A shared `?queue=...` link is loaded before any single-track `?url=...` link
- Local tracks show a `📁 local` badge in the queue UI
- On mobile, queue Play buttons show a spinner while checking/converting and a
  checkmark briefly when playback starts. Full progress stays available in status
  messages and accessible button names; desktop buttons retain their text labels.
- After a deferred local track is played, its converted audio is cached on the track object for instant replay
- Reloading the page restores saved local queue tracks from serialized metadata only. They can retry `/convert-probed` via `moduleHash`, but they cannot re-upload the original local file after reload unless the browser has explicitly persisted the file bytes.
- If durable local-file restore is needed later, browser storage such as IndexedDB is the realistic implementation path because it can persist the actual module bytes across reloads. That would be a deliberate feature with storage and cleanup tradeoffs, not something normal queue serialization provides automatically.

### Browser and lock-screen controls

Chrome's music controls and compatible lock-screen controls follow the listening
order through subtunes (subsongs) and then through queued modules:
`A1 → A2 → A3 → B1 → B2`.

- **Next** advances to the next subtune. After a module's last subtune, it starts
  the next queued module at its beginning. Next is disabled at the final subtune
  when there is no next queued module.
- **Previous** restarts the current subtune if more than three seconds have
  elapsed within it. Within its first three seconds, Previous returns to the
  preceding subtune. From a module's first subtune, it loads the previous queued
  module at its last subtune. At the start of the queue, it restarts playback.
- Without a queue, the same controls navigate the current module's subtunes.
  When subtune timing is unavailable, navigation uses whole modules instead.
- Track navigation is disabled while a queued module is being loaded or converted.

The HTML queue's **Prev/Next** buttons continue to skip whole modules. The
numbered subtune buttons continue to jump directly to the selected subtune.

## API Reference

Open `/cli` for plain-text curl examples for listing tracks, probing and converting modules, and downloading the resulting audio. The guide fills in the base URL from the request. The examples pipe JSON to curl and work in Bash and PowerShell. Use `curl.exe` if PowerShell maps `curl` to an alias.

The web player provides a REST API for programmatic access:

### Health Check

```http
GET /health
```

Returns comprehensive server health status, including:

- **Service Status**: "healthy" status, versions (UADE, Git commit), image build time, timestamp, and mode. In development mode, `image_build_time` uses the `server.py` file modification time.
- **Runtime Stats**: Process startup time (`started_at`), uptime, Python version, OS platform, and the web server.
- **System Resources**: Memory and disk usage statistics (Linux only for memory).
- **Dependency Check**: Availability verification for `uade123`, `flac`, `lha`, and `unzip` binaries.
- **Configuration**: Redacted cache URI/protocol, cache initialization state, and public operational limits (`config`, shared with startup logs: size limits, conversion/lock limits, rate limits, and cleanup/cache intervals; internal settings such as proxy hops, TLS verification, debug/logging, and test-mode flags stay in startup logs only). Health checks do not initialize GCS or inspect bucket contents.
- **Optional Cache Debug Times**: For local storage only, when `HEALTH_INCLUDE_CACHE_DEBUG=1`, includes cache timing
  summaries for `oldest_entry_at`, `newest_entry_at`, `oldest_accessed_at`, and `newest_accessed_at`.

### Upload File

```http
POST /upload
Content-Type: multipart/form-data

file: <module file>
```

Like the URL conversion endpoints, this endpoint returns a `409 Conflict` response with `status: "processing"` if another request is currently converting the exact same module hash.

If the uploaded content is not a supported module or archive, the endpoint returns HTTP `400`
with the stable error message `Could not detect module metadata. The file may be corrupt or not a
supported module.`.

### Convert from URL

```http
POST /convert-url
Content-Type: application/json

{
  "url": "https://modland.com/pub/modules/...",
  "sample_url": "https://..." // Optional; auto-guessed for known dual-file formats when omitted
}
```

When `sample_url` is omitted for a recognized dual-file pattern (such as `mdat.*` → `smpl.*` or `*.sng` → `*.ins`), the server attempts a best-effort download of the guessed companion sample file and falls back to the primary module if unavailable. Download error responses include `failed_role` (`"module"` or `"sample"`) and sanitized `failed_file` so callers know which file failed.

If another request is currently converting the exact same module (based on content hash) and it takes longer than the brief duplicate-wait budget (typically 2 seconds), the server returns an HTTP `409 Conflict` response instead of blocking the request:

```json
{
  "error": "Conversion in progress.",
  "status": "processing",
  "retryable": true
}
```

Clients should treat this as a short, retryable state.

If the fetched remote content is reachable but not a supported module or archive, the endpoint
returns HTTP `400` with the stable error message `Could not detect module metadata. The file may
be corrupt or not a supported module.`.

### Probe URL Metadata

Validate a remote module and return lightweight metadata without converting audio.

```http
POST /probe-url
Content-Type: application/json

{
  "url": "https://modland.com/pub/modules/...",
  "sample_url": "https://..." // Optional; auto-guessed for known dual-file formats when omitted
}
```

When `sample_url` is omitted for a recognized dual-file pattern (such as `mdat.*` → `smpl.*` or `*.sng` → `*.ins`), the server attempts a best-effort download of the guessed companion sample file and falls back to the primary module if unavailable. Download error responses include `failed_role` (`"module"` or `"sample"`) and sanitized `failed_file` so callers know which file failed.

Typical response:

```json
{
  "ok": true,
  "playable": true,
  "module_name": "space_debris",
  "module_format": "Protracker",
  "player_format": "Protracker and family"
}
```

This endpoint is used by the queue UI to confirm that a remote module is playable before adding it.
If another request is already downloading the exact same remote URL and exceeds the brief wait budget, the endpoint returns a retryable HTTP `409 Conflict` (`status: "processing"`, `retryable: true`) just like `/convert-url`.
If the fetched remote content is reachable but not a supported module or archive, the endpoint
returns HTTP `400` with `ok: false`, `playable: false`, and the same stable invalid-module error
message used by `/convert-url`.

### Probe Uploaded File Metadata

Validate a local uploaded module and return lightweight metadata without converting audio.

```http
POST /probe-upload
Content-Type: multipart/form-data

file: <binary module file>
```

Typical response:

```json
{
  "ok": true,
  "playable": true,
  "module_name": "space_debris",
  "module_format": "Protracker",
  "player_format": "Protracker and family",
  "module_hash": "cc7d1ae43d10dddfca6d411bc484a489"
}
```

Rate-limited to 40 requests/minute. Used by the queue UI to validate local files before adding them to the queue. Files dropped into the queue panel or selected via the "+ Files" button are probed with this endpoint; conversion is deferred until playback. Queue adds are capped at 20 files per drop or picker selection, and the `module_hash` (content-addressed MD5) is stored on the track object for later use by `/convert-probed`.

If the uploaded content is not a supported module or archive, the endpoint returns HTTP `400`
with `ok: false`, `playable: false`, and the same stable invalid-module error message used by
`/upload`.

### Convert from Probed Module

Convert a previously probed file by its content hash without re-uploading.

```http
POST /convert-probed
Content-Type: application/json

{
  "module_hash": "cc7d1ae43d10dddfca6d411bc484a489",
  "filename": "space_debris.mod"
}
```

Returns the same response format as `/upload`. Returns 400 for invalid hash format and 404 if the probed module is no longer available on the serving instance. The client treats 404 as a fallback trigger to upload and convert with `/upload` instead.

Like `/upload` and `/convert-url`, this endpoint can also return a `409 Conflict` response with `status: "processing"` when another request is already converting the same module hash and the short duplicate-wait budget expires.

This endpoint is a best-effort optimization for the queue flow described in [Queue](#queue). For the multi-instance and cache-model caveats behind that behavior, see [`ARCHITECTURE.md`](ARCHITECTURE.md).

Rate-limited to 10 requests/minute.

### Get Examples

```http
GET /examples
```

### Example Playback Workflow

The server renders the built-in example cards in the homepage HTML. API clients can still use `GET /examples` to discover the catalog. Playing an example uses the same conversion flow as other URL-backed modules:

1. `POST /convert-url` with the example `url` and optional `sample_url`
2. Use the returned `play_url` to stream audio through `GET /play/{file_id}`

Example:

```http
POST /convert-url
Content-Type: application/json

{
  "url": "https://modland.com/pub/modules/Protracker/Captain/space_debris.mod"
}
```

### Supported Formats & Extensions

```http
GET /supported-formats             # Grouped plain-text list (EaglePlayer, Packed Protracker, Dual-File, Archives)
GET /supported-formats?format=json # Structured JSON map and grouped format lists
GET /supported-extensions          # JSON array of supported file extensions for <input accept>
```

Supported prefixes and postfixes are loaded directly from UADE's `/usr/local/share/uade/eagleplayer.conf` at startup so they stay aligned with the installed UADE base image, with distinct human-friendly names preserved for `PTK-Prowiz` packed Protracker formats.

### Stream/Download Converted Audio

```http
GET /play/{file_id}      # Stream in browser
GET /download/{file_id}  # Download file
```

## Configuration

Environment variables for customization:

```yaml
FLASK_ENV: production # Runtime mode label; does not enable reload by itself
FLASK_DEBUG: 0 # Development-only; set to 1 in docker-compose.dev.yml to enable Flask reloader
PORT: 5000 # Server port
MAX_UPLOAD_SIZE: 10485760 # Max upload (10MB)
MAX_DOWNLOAD_SIZE: 10485760 # Max download from URLs (10MB)
# Archive member and total expansion limits use MAX_DOWNLOAD_SIZE too
CLEANUP_INTERVAL: 3600 # Local file age threshold and request-triggered cleanup gate (1 hour)
CACHE_CLEANUP_INTERVAL: 86400 # Cache entry age threshold (24 hours)
CACHE_URI: file:///tmp/cache # Remote cache URI (default: file:///tmp/cache)
CACHE_ACCESS_UPDATE_INTERVAL_SECONDS: 300 # Minimum seconds between cache access sidecar rewrites
RATE_LIMIT: 200 # Default max requests/hour per IP per endpoint (for routes without an explicit limit)
RATE_LIMIT_DISABLED: 1 # Disabled by default; set to 0 where enforcement is needed
RATE_LIMIT_TRUSTED_PROXY_HOPS: 0 # Use the connection IP unless a trusted ingress is configured
CONVERSION_RATE_LIMIT_PER_MINUTE: 10 # Standard conversion/probe rate for most POST endpoints
DOWNLOAD_RATE_LIMIT: 6 # Max file downloads per minute per IP
PROBE_UPLOAD_RATE_LIMIT_PER_MINUTE: 40 # Higher queue probe rate for local multi-file adds
QUEUE_DROP_FILE_LIMIT: 20 # Max files accepted per queue drop or picker batch when rate limiting is enabled
CONVERSION_TIMEOUT_SECONDS: 300 # Max seconds to wait for a conversion to complete
DUPLICATE_CONVERSION_WAIT_SECONDS: 2 # Max seconds to wait for an in-flight same-hash conversion before returning 409 processing
MAX_CONCURRENT_CONVERSIONS: 2 # Max concurrent heavy UADE/FLAC conversions per process
DISABLE_SSL_VERIFY: 0 # Set to 1 to disable SSL verification for corporate proxies (Zscaler)
GIT_COMMIT: unknown # Git commit hash (set automatically at build time)
UADE_TEST_MODE: 0 # Set to 1 to enable test mode (allows internal test server access)
LOG_PLAY_ORIGIN: 0 # Optional: log method, Origin, whether Range is present, and User-Agent on /play requests
HEALTH_INCLUDE_CACHE_DEBUG: 1 # Optional: add local-cache timing summaries to /health
```

## Caching

UADE Web Player uses two layers of caching to optimize performance, reduce bandwidth, and provide instant playback.

### 1. Client-Side (Browser) Caching

When you play an audio file, it is stored in your browser's cache for **one month**. The server sends a `Cache-Control` header that tells your browser to store the audio file. Because converted files have unique, content-based IDs, they are marked as `immutable`.

### 2. Server-Side Caching

The server maintains its own cache of converted audio files. This is primarily for efficiency in multi-instance or cloud-native deployments.

- **Stateless & Shared:** All server instances can connect to a shared cache (e.g., AWS S3, GCS, or a shared disk), allowing them to share converted files.
- **Load-Balancing Requirement:** A shared cache is mandatory when more than one web container or pod can receive requests. Without it, a conversion response and its later `/play/{file_id}` request may be handled by different instances, causing a cache miss and `404`.
- **Single-Instance Exception:** The default local `file:///tmp/cache` configuration is suitable only when one container handles the workflow end to end.
- **Deduplication:** If one user converts a module, it becomes available instantly to all other users without needing to be converted again.
- **Queue Probe Caveat:** Shared cache applies to converted audio and metadata. Probed local-file state used by `/convert-probed` is still a container-local optimization by default, so cross-container queue handoff should expect `/upload` fallback.
- **Backend Options:** The default image supports a local directory or a Google Cloud Storage bucket. S3 requires a custom image with optional backend dependencies; packaging and verification remain TODOs.
- **LRU Access Tracking:** Remote cache entries store access time in a sidecar file
  `HASH.cache-access.json`. This avoids relying on object mtime updates that are not portable
  across `file`, `s3`, and `gcs` backends.
- **Cleanup:** This cache is periodically cleaned of old files (default is 24 hours). Cleanup
  prefers sidecar `last_accessed_at` timestamps and falls back to object mtime when a sidecar is
  missing.
- **Write Throttling:** Cache-hit access sidecars are not rewritten on every request by default.
  `CACHE_ACCESS_UPDATE_INTERVAL_SECONDS` controls the minimum interval between updates for the same entry.

For the cache read-path details and multi-instance matrix, see [`ARCHITECTURE.md`](ARCHITECTURE.md).

**Configuration:**

Set the `CACHE_URI` environment variable to your desired cache location:

```yaml
CACHE_URI: file:///tmp/cache        # Local cache (default)
CACHE_URI: s3://your-bucket/cache   # Optional: requires a custom image with S3 support
CACHE_URI: gcs://your-bucket/cache  # Google Cloud Storage remote cache
CACHE_ACCESS_UPDATE_INTERVAL_SECONDS: 300 # Update sidecar access time at most once every 5 min
```

The Cloud Run deployment uses a regional GCS bucket for this setting. Create a
Standard bucket in `us-central1`, grant
`uade-web-player-sa@PROJECT_ID.iam.gserviceaccount.com` the
`roles/storage.objectAdmin` role on that bucket, and store its name in the
`GCS_CACHE_BUCKET` GitHub Actions secret. The deployment workflow validates the
bucket and configures every Cloud Run instance with
`gcs://BUCKET_NAME/cache`. Keep the local `file:///tmp/cache` default for
single-container development only.

The deployment also sets `GOOGLE_CLOUD_PROJECT` to the configured GCP project ID.
For other GCS deployments, set this variable when credentials do not identify a
project. This is required even when access is limited to an existing bucket;
otherwise the SDK client cannot initialize.

GCS uses the synchronous Google Cloud Storage SDK, while local cache access uses
the Python standard library. Existing GCS object names, JSON metadata, access sidecars, and exclusive
conversion locks remain compatible with the previous backend. See
[`PERFORMANCE.md`](PERFORMANCE.md#cloud-run-startup-measurements) for the measured
startup improvements and test conditions. GCS SDK import and client construction
are deferred until the first cache operation, normally during conversion.
Concurrent callers wait for the same initialization; failed initialization can
be retried on a later call. This makes the UI ready sooner but adds work to the
first conversion.

GCS cleanup starts on a later eligible request after initialization and runs at
most once per `CLEANUP_INTERVAL` per process. Entries expire according to
`CACHE_CLEANUP_INTERVAL`. HTML, static assets, health, informational routes,
playback, and downloads skip request-triggered cleanup. Local and optional S3
backends retain startup cache cleanup.

## Browser Compatibility

### FLAC Support (Automatic)

Modern browsers receive FLAC-compressed audio automatically:

- ✅ **Chrome/Chromium** - Full FLAC support
- ✅ **Microsoft Edge** - Full FLAC support
- ✅ **Firefox** - Full FLAC support
- ✅ **Safari** - Full FLAC support (macOS/iOS)
- ✅ **Opera** - Full FLAC support

The current app contract uses canonical FLAC output for converted artifacts, so modern browsers and downloads both use the same converted format by default.

## Architecture

This document focuses on user-visible behavior and deployment knobs. For the full system view, diagrams, cache matrix, and multi-instance behavior, see [`ARCHITECTURE.md`](ARCHITECTURE.md) and [`COMPONENT-DIAGRAM.md`](COMPONENT-DIAGRAM.md).

Architecture highlights:

- Multi-stage build: the web image runs on `python:3.15-slim` and copies UADE components from the Debian-based `uade-cli` image
- Production serving uses Gunicorn
- Converted artifacts use canonical FLAC output
- Cleanup is request-triggered and skips `/play/*` and `/download/*`
- Converted audio can be cached on local disk or shared remote storage (`file`, `s3`, `gcs`)

## Security

Key protections:

- File size limits and filename sanitization
- Subprocess calls without shell injection
- Image-backed, read-only app filesystem in local Docker Compose by default
- Per-endpoint rate limiting

For CI security automation, DAST workflow, and deployment-level security notes, see [`CODE-QUALITY.md`](CODE-QUALITY.md) and [`ARCHITECTURE.md`](ARCHITECTURE.md).

## Rate Limiting

UADE Web Player uses an in-memory per-endpoint sliding-window rate limiter to prevent abuse and ensure fair usage:

- **Conversion endpoints** (`/upload`, `/convert-probed`, `/convert-url`, `/probe-url`): 10 requests per minute per IP
- **Queue probe endpoint** (`/probe-upload`): 40 requests per minute per IP
- **Play endpoint** (`/play`): 50 requests per minute per IP
- **Download endpoint** (`/download`): 6 requests per minute per IP (Range requests are exempt)
- **Default per-endpoint limit**: 200 requests per hour per IP for non-exempt routes without an explicit `@limiter.limit(...)` decorator (explicit route limits override the default)

At startup, when rate limiting is enabled, the server logs a warning if `PROBE_UPLOAD_RATE_LIMIT_PER_MINUTE` is less than double `QUEUE_DROP_FILE_LIMIT`, because repeated queue drops can otherwise hit the probe rate limiter within a minute.

Local deployments default to `RATE_LIMIT_DISABLED=1`, which also disables the browser queue drop cap. The rate-limit test overlay and Cloud Run explicitly enable the limiter.

`RATE_LIMIT_TRUSTED_PROXY_HOPS` selects an entry from the right of `X-Forwarded-For` for the rate-limit key. The direct Cloud Run deployment uses `1` for the rightmost entry. With a value of `0`, or if the selected address is missing or invalid, the limiter uses the connection IP. Verify the header chain before configuring another ingress, such as a load balancer or AWS function endpoint.

> **Note:**
> Rate limits are enforced in memory per instance/pod with bounded bucket storage (`10,000` live buckets per process). Expired buckets are reclaimed in bounded steps without evicting active quotas; if all buckets are simultaneously live, new client keys fail closed with HTTP `429` until a bucket expires. In multi-instance/cloud deployments, quotas are not shared across instances.

You can adjust limits via the `RATE_LIMIT` and `RATE_LIMIT_DISABLED` environment variables and endpoint decorators in `server.py`.

## Accessibility (WCAG Compliance)

The UADE Web Player strives to meet Web Content Accessibility Guidelines (WCAG) 2.1 AA standards to ensure a usable experience for all. Key accessibility features include:

### Color Contrast

UI elements maintain a minimum contrast ratio of 4.5:1 for normal text, complying with WCAG AA requirements. This applies to:

- **Format Badges:** Background colors for badges in example cards and the player section ensure sufficient contrast with white text.
- **Primary Buttons:** Default and hover states for primary buttons meet contrast guidelines.
- **Warning and Status Messages:** Text color for messages have sufficient contrast against their background.

### Semantic Structure and Landmark Roles

The HTML structure includes appropriate landmark roles, aiding navigation for users of assistive technologies:

- **Header:** The top section of each page, containing introductory content or navigational links, is semantically marked with a `<header>` tag.
- **Main Content Landmark:** Primary content sections of the application are enclosed within a `<main>` tag, allowing screen readers to easily navigate to the main content area.
- **Footer:** The bottom section of each page, typically containing copyright information, navigation, or contact details, is semantically marked with a `<footer>` tag.

### Form Field Labels

Interactive input fields have associated accessible names to ensure they are properly identified by assistive technologies:

- **`aria-label` Attributes:** Input fields for URL entry utilize `aria-label` attributes, providing clear programmatic labels for screen reader users.

## Troubleshooting

**Build fails:**

- Ensure Docker Desktop is running
- Check internet connection (downloads UADE from GitLab)
- Try: `docker compose build --no-cache`

**"502 Bad Gateway" or health check fails:**

- Check logs: `docker compose logs -f`
- Verify port 5000 is not in use
- Wait 30s for container initialization

**Conversion errors:**

- Check file format is supported by UADE
- For TFMX, ensure both URLs are correct
- Large files may timeout (5 min limit)

**Cleanup not working:**

- Check container has write access to `/tmp`
- Verify CLEANUP_INTERVAL environment variable

**Server-Side Cache Issues (S3/GCS/local):**

- **Permission denied / Access errors:**
  - Ensure your IAM/user/role has read/write access to the bucket/prefix.
  - For S3, check bucket policy and credentials (AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY).
  - For GCS, check service account permissions and `GOOGLE_APPLICATION_CREDENTIALS`.
  - If GCS credentials do not include a project, set `GOOGLE_CLOUD_PROJECT` to your configured GCP project ID. An unset project can prevent the worker from starting.
- **File not found / cache misses:**
  - Confirm `CACHE_URI` is set correctly (e.g., `s3://your-bucket/cache`).
  - Supported URI schemes are `file://`, `gcs://`, and optional `s3://`. Other schemes, including `gs://`, are rejected; plain local paths remain supported.
  - Make sure the cache prefix exists and is writable.
  - Check for typos in bucket or path names.
- **Performance issues:**
  - Remote cache may be slower than local disk; use local cache for development/testing.
  - For S3/GCS, frequent small writes can be expensive; `CACHE_ACCESS_UPDATE_INTERVAL_SECONDS`
    reduces sidecar rewrite frequency on hot cache entries.
- **Storage backend errors:**
  - GCS requires the Google Cloud Storage SDK, which is included in the default image. Local cache access needs no storage library.
  - An S3 cache requires a custom image with optional backend dependencies installed. The default image reports this requirement explicitly.
  - Check Python logs for detailed error messages.
- **Multi-instance consistency:**
  - All instances must use the same `CACHE_URI` value.
  - Remote cache should be globally accessible and not ephemeral.

If issues persist, run with debug logging enabled and check cloud provider logs for more details.

## Development

### Running Tests

To run the integration tests using Docker Compose:

1. **Run the repository code-quality checks first:**

    ```bash
    ./test/check-code-quality.sh
    ```

    ```powershell
    .\test\check-code-quality.ps1
    ```

    Run the platform-appropriate script before the Docker test stacks so the repo-mandated quality gate always executes as part of the test workflow.

2. **Build and run the endpoint tests:**

    ```powershell
    $env:GIT_COMMIT = (git rev-parse HEAD); docker compose -f docker-compose.yml -f test/docker-compose.endpoints.yml run --rm --build uade-test-runner
    ```

    This builds the test image, starts any required dependencies, runs the endpoint tests, and removes the one-off `uade-test-runner` container when it exits.

3. **To run tests again (after initial setup):**

    ```powershell
    docker compose -f docker-compose.yml -f test/docker-compose.endpoints.yml run --rm uade-test-runner
    ```

    This reruns the same one-off test container without rebuilding it first.

    If ModArchive is having an outage or returning unstable responses, you can skip the ModArchive-backed filename extraction test:

    ```powershell
    docker compose -f docker-compose.yml -f test/docker-compose.endpoints.yml run --rm -e SKIP_MODARCHIVE_TESTS=1 uade-test-runner
    ```

    Use this only for known upstream flakiness. The default test run still includes ModArchive coverage.

4. **To run the accessibility test:**

    ```powershell
    docker compose -f docker-compose.yml -f test/docker-compose.accessibility.yml run --rm --build uade-test-accessibility-runner
    ```

    This starts the web app, then runs `pa11y-ci` with both HTML_CodeSniffer and axe in a Playwright/Chromium-capable container against `http://uade-web:5000`.

### Security Testing (DAST)

UADE Web Player supports manual Dynamic Application Security Testing (DAST) using OWASP ZAP. To run a security scan against the running web service:

- Baseline scan: `docker compose run --rm --build zap-scan`
- Full scan: `docker compose run --rm --build zap-full-scan`
- Seeded baseline scan: `docker compose run --rm --build zap-scan-seeded`
- Seeded full scan: `docker compose run --rm --build zap-full-scan-seeded`
- The HTML report will be generated in the `./reports` directory.

Seeded scans use a dedicated `uade-web-seeded` service with internal fixture-host access enabled so ZAP can hit non-crawlable POST endpoints and backend error-mapping paths.

ZAP exit code `2` means the scan completed with warnings. Treat it as a completed scan with findings, not as a broken Docker run.

DAST scans are not automated in CI/CD and must be run manually by developers.

### Local Development

```powershell
# Install Python dependencies
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt

# Run development server (requires UADE installed)
cd web
python server.py
```

### Hot Reload with Docker

Use the dedicated development override file so production and live deployments stay on Gunicorn without reload mode:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build uade-web
```

`docker-compose.dev.yml` switches the web container to:

- a read-write `./web:/app` mount for live code changes
- `python3 server.py` instead of Gunicorn
- `FLASK_ENV=development` to label the container as development mode
- `FLASK_DEBUG=1` to actually enable Flask's reloader
- HTML, CSS, and JavaScript changes are served from the bind mount on browser refresh
- Python changes reload automatically through Flask's reloader

The base `docker-compose.yml` remains production-like:

- `FLASK_ENV=production`
- Gunicorn as the container command
- no `FLASK_DEBUG` flag

## Performance

- **Conversion time:** 5-30 seconds (depends on module length)
- **FLAC compression:** Adds 1-2 seconds but reduces download by 50-70% for bandwidth savings
- **Cache Performance:** Subsequent plays are instant, served from either the client-side (browser) or server-side cache.
- **Memory usage:** ~256MB per instance
- **CPU usage:** Spikes during conversion/compression, idle otherwise
- **Concurrent requests:** Handled by Gunicorn `gthread` with `1` worker and `8` threads by default

### Example File Sizes

| Format              | Approx. decoded size | FLAC Size | Reduction |
| ------------------- | -------------------- | --------- | --------- |
| Protracker (3min)   | 25MB                 | 10-12MB   | ~55%      |
| TFMX (5min)         | 50MB                 | 25-30MB   | ~45%      |
| AHX Chiptune (2min) | 20MB                 | 8-10MB    | ~60%      |

## Limitations

- Max file size: 10MB (configurable)
- Conversion timeout: 5 minutes
- No real-time streaming during conversion
- Files auto-delete after 1 hour

## Links

- **UADE Home:** <https://zakalwe.fi/uade/>
- **UADE Repository:** <https://gitlab.com/uade-music-player/uade>
- **GitHub Project:** <https://github.com/rib1/uade-docker>
- **Modland Archive:** <https://modland.com/pub/modules/>
- **Module Archive:** <https://modarchive.org>
- **Exotica:** <https://www.exotica.org.uk/> (Demoscene music archive)
- **scene.org:** <https://files.scene.org/browse/music> (Demoscene file archive)

## License

GPL v2 (same as UADE)

## Contributing

Contributions welcome!

```bash
git checkout -b feature/my-feature main
# Make changes
git push origin feature/my-feature
```
