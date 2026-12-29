#!/usr/bin/env python3
"""
UADE Web Player - Flask Server

Converts Amiga music modules to FLAC or WAV for browser playback
Cloud-ready with proper logging, error handling, stateless caching, and cleanup
"""

import errno
import fcntl
import fnmatch
import gzip
import hashlib
import heapq
import ipaddress
import json
import logging
import os
import platform
import posixpath
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.parse
import uuid
import zipfile
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from functools import lru_cache, wraps
from io import BytesIO
from pathlib import Path
from typing import Final

from flask import (
    Flask,
    Response,
    abort,
    current_app,
    jsonify,
    render_template,
    request,
    send_file,
    send_from_directory,
)
from werkzeug.exceptions import RequestEntityTooLarge  # type: ignore[import-not-found]
from werkzeug.utils import secure_filename

# Configure logging for cloud environments
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

app = Flask(__name__, static_folder="static", template_folder="static")
STATIC_DIRECTORY: Final = Path(app.root_path) / "static"
STYLESHEET: Final = STATIC_DIRECTORY / "style.css"
PLAYER_SCRIPT: Final = STATIC_DIRECTORY / "app.js"
VERSIONED_ASSET_CACHE_SECONDS: Final = 31_536_000
START_TIME: Final = time.time()
STARTED_AT: Final = datetime.fromtimestamp(START_TIME, UTC)
CLEANUP_TIMESTAMPS: dict[str, datetime | None] = {"local": None, "cache": None}
CLEANUP_STATUSES: dict[str, str] = {"local": "not_run_yet", "cache": "not_run_yet"}
LOCAL_CLEANUP_STATE = {"last_check_monotonic": 0.0}
LOCAL_CLEANUP_LOCK = threading.Lock()
CACHE_CLEANUP_STATE = {"last_check_monotonic": 0.0}
CACHE_CLEANUP_LOCK = threading.Lock()
ACTIVE_LOCAL_CLEANUP_PATHS: set[Path] = set()
ACTIVE_LOCAL_CLEANUP_PATHS_LOCK = threading.Lock()
FLAC_COMPRESSION_COUNTS: dict[str, int] = {}
FLAC_COMPRESSION_COUNTS_LOCK = threading.Lock()
ARCHIVE_RESOLUTION_CACHE: dict[str, tuple[str, str]] = {}
ARCHIVE_RESOLUTION_LOCK = threading.Lock()
ARCHIVE_RESOLUTION_CACHE_MAX_ENTRIES: Final = 512
_UNSET_ARCHIVE_TYPE: Final = object()
CACHE_ACCESS_RECENT_UPDATES: dict[str, float] = {}
CACHE_ACCESS_RECENT_LOCK = threading.Lock()
CACHE_ACCESS_RECENT_MAX_ENTRIES: Final = 1024
UADE_VERSION_TOKEN_PARTS_MIN: Final = 2
MEMINFO_LINE_PARTS_EXPECTED: Final = 2
LHA_HEADER_MIN_BYTES: Final = 7
LHA_GENERIC_LISTING_MIN_FIELDS: Final = 7
ASCII_PRINTABLE_MIN: Final = 0x20
ASCII_PRINTABLE_MAX: Final = 0x7E
SANITIZED_URL_LOG_MAX_LEN: Final = 200
MAX_REMOTE_URL_LENGTH: Final = 2048
CACHE_ACCESS_RECORD_SUFFIX: Final = ".cache-access.json"
ENOENT_ERRNO: Final = 2
MAX_REMOTE_REDIRECTS: Final = 5
REMOTE_BROWSER_VERIFICATION_RETRIES: Final = 1
REMOTE_BROWSER_VERIFICATION_RETRY_DELAY_SECONDS: Final = 1
MAX_ARCHIVE_MEMBERS: Final = 256
MAX_ARCHIVE_PATH_DEPTH: Final = 16
WINDOWS_DRIVE_PREFIX_LENGTH: Final = 2
ZIP_FILE_TYPE_MASK: Final = 0o170000
ZIP_SYMLINK_TYPE: Final = 0o120000
GIT_BIN: Final = "/usr/bin/git"
UADE123_BIN: Final = "/usr/local/bin/uade123"
UADE_EAGLEPLAYER_CONF: Final = Path("/usr/local/share/uade/eagleplayer.conf")
FLAC_BIN: Final = "/usr/bin/flac"
LHA_BIN: Final = "/usr/bin/lha"
AUDIO_STREAM_CHUNK_SIZE: Final = 256 * 1024
MAX_RANGE_CHUNK_BYTES: Final = 20 * 1024 * 1024

# ---------- Regex for validating MD5 hex hashes ----------
_MD5_HEX_RE = re.compile(r"^[a-f0-9]{32}$")


# Get git commit hash for version tracking
def get_git_commit():
    """Get current git commit hash"""
    if commit := os.getenv("GIT_COMMIT"):
        return commit
    try:
        # Local development fallback when no build commit was supplied.
        result = subprocess.run(  # ruff:ignore[subprocess-without-shell-equals-true]
            [GIT_BIN, "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
            timeout=2,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except OSError, subprocess.SubprocessError:
        logger.info("Could not get git commit from a local checkout")
    return "unknown"


UADE_VERSION_FILE: Final = Path("/opt/uade-web/uade-version")


def _parse_uade_version(output: str) -> str:
    """Extract the UADE version number from `uade123 --version` output."""
    stripped = output.strip()
    if not stripped:
        return "unknown"
    for line in stripped.splitlines():
        if "uade123" in line.lower():
            parts = line.split()
            if len(parts) >= UADE_VERSION_TOKEN_PARTS_MIN:
                return parts[1]  # e.g., "3.05"
    return stripped.split()[0]


def get_uade_version():
    """Get UADE version from env/baked image metadata, falling back to uade123 --version."""
    if env_version := os.getenv("UADE_VERSION"):
        return _parse_uade_version(env_version)
    try:
        baked_version = UADE_VERSION_FILE.read_text(encoding="utf-8")
        parsed = _parse_uade_version(baked_version)
        if parsed != "unknown":
            return parsed
    except OSError:
        logger.debug("Baked UADE version file unavailable; falling back to uade123 --version")
    try:
        # Trusted fixed binary path and static args.
        result = subprocess.run(  # ruff:ignore[subprocess-without-shell-equals-true]
            [UADE123_BIN, "--version"],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        # Parse version from output like "uade123 3.05"
        if result.returncode == 0:
            return _parse_uade_version(result.stdout)
        return "unknown"
    except OSError, subprocess.SubprocessError:
        return "unknown"


def get_image_build_time():
    """Get image build timestamp recorded in the built image."""
    app_mode = get_app_mode()
    if app_mode == "development":
        try:
            source_mtime = Path(__file__).stat().st_mtime
            return datetime.fromtimestamp(source_mtime, UTC).isoformat().replace("+00:00", "Z")
        except OSError:
            logger.warning(
                "Could not read source timestamp for development build time fallback",
                exc_info=True,
            )

    image_build_time = os.getenv("IMAGE_BUILD_TIME")
    if image_build_time and image_build_time != "unknown":
        return image_build_time

    image_build_time_file = Path("/opt/uade-web/image-build-time")
    try:
        value = image_build_time_file.read_text(encoding="utf-8").strip()
        if value:
            return value
    except OSError:
        logger.warning("Could not read image build timestamp file", exc_info=True)

    return "unknown"


def get_app_mode():
    """Return the current application mode."""
    hot_reload_enabled = os.getenv("FLASK_DEBUG", "0") == "1"
    development_mode = os.getenv("FLASK_ENV") == "development"
    if hot_reload_enabled or development_mode:
        return "development"
    return "production"


def get_web_server_name():
    """Return the current HTTP server name when available."""
    server_software = request.environ.get("SERVER_SOFTWARE") or os.getenv("SERVER_SOFTWARE")
    if server_software:
        return server_software
    return "unknown"


def get_memory_usage():
    """Get system memory usage from /proc/meminfo (Linux only)"""
    try:
        if platform.system() != "Linux":
            return None
        with Path("/proc/meminfo").open() as f:
            lines = f.readlines()
        mem_info = {}
        for line in lines:
            parts = line.split(":")
            if len(parts) == MEMINFO_LINE_PARTS_EXPECTED:
                name = parts[0].strip()
                # Extract value and convert to KB
                value_parts = parts[1].strip().split()
                if value_parts:
                    mem_info[name] = int(value_parts[0])

        total = mem_info.get("MemTotal", 0)
        available = mem_info.get("MemAvailable", 0)
        if total > 0:
            used = total - available
            return {
                "total_mb": round(total / 1024, 2),
                "available_mb": round(available / 1024, 2),
                "percent_used": round((used / total) * 100, 1),
            }
    except Exception:
        logger.warning("Could not get memory usage", exc_info=True)
    return None


def get_disk_usage(path):
    """Get disk usage for a specific path"""
    try:
        usage = shutil.disk_usage(path)
        return {
            "total_gb": round(usage.total / (1024**3), 2),
            "used_gb": round(usage.used / (1024**3), 2),
            "free_gb": round(usage.free / (1024**3), 2),
            "percent_used": round((usage.used / usage.total) * 100, 1),
        }
    except Exception:
        logger.warning(f"Could not get disk usage for {path}", exc_info=True)
    return None


GIT_COMMIT: Final = get_git_commit()
IMAGE_BUILD_TIME: Final = get_image_build_time()
UADE_VERSION: Final = get_uade_version()

# Configuration from environment variables (cloud-ready)
MAX_UPLOAD_SIZE: Final = int(os.getenv("MAX_UPLOAD_SIZE", "10485760"))  # 10MB
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_SIZE
MAX_DOWNLOAD_SIZE: Final = int(os.getenv("MAX_DOWNLOAD_SIZE", "10485760"))  # 10MB
app.config["MAX_DOWNLOAD_SIZE"] = MAX_DOWNLOAD_SIZE
# Archive expansion uses the same cap as remote downloads. This prevents a
# compressed archive from bypassing the application's download-size boundary.
MAX_ARCHIVE_SIZE: Final = MAX_DOWNLOAD_SIZE
MAX_ARCHIVE_MEMBER_SIZE: Final = MAX_ARCHIVE_SIZE
MAX_ARCHIVE_TOTAL_SIZE: Final = MAX_ARCHIVE_SIZE
CLEANUP_INTERVAL: Final = int(os.getenv("CLEANUP_INTERVAL", "3600"))  # 1 hour
CACHE_CLEANUP_INTERVAL: Final = int(os.getenv("CACHE_CLEANUP_INTERVAL", "86400"))  # 24 hours
RATE_LIMIT: Final = int(os.getenv("RATE_LIMIT", "200"))  # requests per hour
DOWNLOAD_RATE_LIMIT: Final = int(os.getenv("DOWNLOAD_RATE_LIMIT", "6"))  # downloads per minute
CONVERSION_RATE_LIMIT_PER_MINUTE: Final = int(os.getenv("CONVERSION_RATE_LIMIT_PER_MINUTE", "10"))
CONVERSION_TIMEOUT_SECONDS: Final = int(os.getenv("CONVERSION_TIMEOUT_SECONDS", "300"))
CONVERSION_LOCK_POLL_SECONDS: Final = 1
LOCAL_LOCK_POLL_SECONDS: Final = 0.2
REMOTE_HTTP_CONNECT_TIMEOUT_SECONDS: Final = 15
REMOTE_HTTP_READ_TIMEOUT_SECONDS: Final = 20
REMOTE_HTTP_TIMEOUT: Final = (
    REMOTE_HTTP_CONNECT_TIMEOUT_SECONDS,
    REMOTE_HTTP_READ_TIMEOUT_SECONDS,
)
DUPLICATE_CONVERSION_WAIT_SECONDS: Final = int(os.getenv("DUPLICATE_CONVERSION_WAIT_SECONDS", "2"))
DOWNLOAD_LOCK_WAIT_SECONDS: Final = 5
MAX_CONCURRENT_CONVERSIONS: Final = max(1, int(os.getenv("MAX_CONCURRENT_CONVERSIONS", "2")))
PROBE_UPLOAD_RATE_LIMIT_PER_MINUTE: Final = int(
    os.getenv("PROBE_UPLOAD_RATE_LIMIT_PER_MINUTE", "40")
)
QUEUE_DROP_FILE_LIMIT: Final = int(os.getenv("QUEUE_DROP_FILE_LIMIT", "20"))
PORT: Final = int(os.getenv("PORT", "5000"))
DISABLE_SSL_VERIFY: Final = os.getenv("DISABLE_SSL_VERIFY", "0") == "1"  # For corporate proxies
HTTP_CLIENT_ERROR_MIN: Final = 400
HTTP_CONFLICT: Final = 409
HTTP_SERVER_ERROR_MIN: Final = 500
HTTP_BAD_GATEWAY: Final = 502
INVALID_MODULE_ERROR: Final = (
    "Could not detect module metadata. The file may be corrupt or not a supported module."
)


class UnsupportedContentPolicy(Enum):
    """How unsupported or invalid user-supplied content should be classified."""

    SERVER_ERROR = HTTP_SERVER_ERROR_MIN
    CLIENT_ERROR = HTTP_CLIENT_ERROR_MIN

    @property
    def status_code(self) -> int:
        return int(self.value)


# Local directories for processing
TEMP_BASE: Final = tempfile.gettempdir()
MODULES_DIR: Final = Path(TEMP_BASE) / "modules"
CONVERTED_DIR: Final = Path(TEMP_BASE) / "converted"

# Ensure local directories exist
for directory in [MODULES_DIR, CONVERTED_DIR]:
    directory.mkdir(parents=True, exist_ok=True)

GLOBAL_CONVERSION_SEMAPHORE = threading.BoundedSemaphore(MAX_CONCURRENT_CONVERSIONS)


class LocalCacheFilesystem:
    """Local cache operations without loading a cloud filesystem library."""

    protocol = ("file", "local")

    @staticmethod
    def exists(path):
        """Return whether a local cache path exists."""
        return Path(path).exists()

    @staticmethod
    def isdir(path):
        """Return whether a local cache path is a directory."""
        return Path(path).is_dir()

    @staticmethod
    def info(path):
        """Return the size, modification time, and type of a local cache path."""
        target = Path(path)
        stat = target.stat()
        return {
            "name": str(path),
            "size": stat.st_size,
            "mtime": stat.st_mtime,
            "type": "directory" if target.is_dir() else "file",
        }

    @staticmethod
    def size(path):
        """Return the size of a local cache file in bytes."""
        return Path(path).stat().st_size

    @staticmethod
    def glob(pattern):
        """List local cache paths matching the final component of a pattern."""
        pattern_path = Path(pattern)
        return sorted(str(path) for path in pattern_path.parent.glob(pattern_path.name))

    @staticmethod
    def open(path, mode):
        """Open a local cache file using the requested text or binary mode."""
        return Path(path).open(mode)

    @staticmethod
    def rm_file(path):
        """Delete a local cache file, raising FileNotFoundError if absent."""
        Path(path).unlink()

    @staticmethod
    def mv(source, destination):
        """Replace the destination with the source using a filesystem rename."""
        Path(source).replace(destination)


class GoogleCacheFilesystem:
    """GCS object operations needed by the app, backed by Google's storage SDK."""

    protocol = ("gs", "gcs")
    CHUNK_SIZE = 1024 * 1024

    def __init__(self, bucket_name, **client_kwargs):
        """Save configuration and defer SDK loading until the first cache operation.

        Projectless credentials require GOOGLE_CLOUD_PROJECT or a project keyword.
        """
        self._bucket_name = bucket_name
        self._client_kwargs = client_kwargs
        self._bucket = None
        self._initialization_lock = threading.Lock()

    @property
    def initialized(self):
        """Whether initialization has completed, without loading the SDK or contacting GCS."""
        return self._bucket is not None

    @property
    def bucket(self):
        """The bucket, initialized once while concurrent callers wait."""
        if self._bucket is None:
            with self._initialization_lock:
                if self._bucket is None:
                    from google.cloud import storage

                    client = storage.Client(**self._client_kwargs)
                    self._bucket = client.bucket(self._bucket_name)
        return self._bucket

    @property
    def client(self):
        """The shared client, initialized on first use."""
        return self.bucket.client

    def _key(self, path):
        """Extract an object key, rejecting paths belonging to another bucket."""
        bucket, _, key = str(path).partition("/")
        if bucket != self._bucket_name:
            raise ValueError("Cache path belongs to a different bucket")
        return key

    def _blob(self, path):
        """Load object metadata or raise FileNotFoundError for a missing object."""
        blob = self.bucket.get_blob(self._key(path))
        if blob is None:
            raise FileNotFoundError(errno.ENOENT, "Cache object not found", path)
        return blob

    def exists(self, path):
        """Return whether the cache object exists in GCS."""
        return self.bucket.blob(self._key(path)).exists()

    def isdir(self, path):
        """Return whether any GCS objects exist below this directory prefix."""
        prefix = self._key(path).rstrip("/") + "/"
        return (
            next(iter(self.client.list_blobs(self.bucket, prefix=prefix, max_results=1)), None)
            is not None
        )

    def info(self, path):
        """Return object size, modification time, and generation for cache helpers."""
        blob = self._blob(path)
        modified = blob.updated or blob.time_created
        return {
            "name": str(path),
            "size": int(blob.size or 0),
            "mtime": modified.timestamp() if modified else 0,
            "type": "file",
            "generation": blob.generation,
        }

    def size(self, path):
        """Return the size of a GCS cache object in bytes."""
        return int(self._blob(path).size or 0)

    def glob(self, pattern):
        """List cache objects matching a single-level name pattern."""
        # Cache cleanup uses one-level patterns, including conversion-locks/*.lock.
        key_pattern = self._key(pattern)
        parent, _, name_pattern = key_pattern.rpartition("/")
        prefix = parent + "/" if parent else ""
        return sorted(
            f"{self.bucket.name}/{blob.name}"
            for blob in self.client.list_blobs(self.bucket, prefix=prefix, delimiter="/")
            if fnmatch.fnmatchcase(blob.name.removeprefix(prefix), name_pattern)
        )

    @contextmanager
    def open(self, path, mode):
        """Stream an object, pinning reads to one generation and mapping missing objects."""
        from google.api_core.exceptions import NotFound

        try:
            # Pin a read to one generation, including across chunked downloads.
            blob = self._blob(path) if mode.startswith("r") else self.bucket.blob(self._key(path))
            encoding = {} if "b" in mode else {"encoding": "utf-8"}
            with blob.open(mode, chunk_size=self.CHUNK_SIZE, **encoding) as stream:
                yield stream
        except NotFound as exc:
            raise FileNotFoundError(errno.ENOENT, "Cache object not found", path) from exc

    def rm_file(self, path):
        """Delete a GCS object, mapping a missing object to FileNotFoundError."""
        from google.api_core.exceptions import NotFound

        try:
            self.bucket.blob(self._key(path)).delete()
        except NotFound as exc:
            raise FileNotFoundError(errno.ENOENT, "Cache object not found", path) from exc

    def mv(self, source, destination):
        """Copy one source generation to the destination, then delete that source."""
        from google.api_core.exceptions import NotFound

        blob = self._blob(source)
        target = self.bucket.blob(self._key(destination))
        try:
            token = None
            while True:
                token, _, _ = target.rewrite(
                    blob, token=token, if_source_generation_match=blob.generation
                )
                if token is None:
                    break
            blob.delete(if_generation_match=blob.generation)
        except NotFound as exc:
            raise FileNotFoundError(errno.ENOENT, "Cache object not found", source) from exc

    def pipe_file(self, path, data, *, if_generation_match=None):
        """Write bytes conditionally, mapping create-only conflicts to FileExistsError."""
        from google.api_core.exceptions import PreconditionFailed

        try:
            self.bucket.blob(self._key(path)).upload_from_string(
                data, if_generation_match=if_generation_match
            )
        except PreconditionFailed as exc:
            if if_generation_match == 0:
                raise FileExistsError(errno.EEXIST, "Cache object already exists", path) from exc
            raise


def get_fs_and_root(uri, fs_kwargs=None):
    """Select a supported cache backend, accepting plain paths for local storage."""
    fs_kwargs = fs_kwargs or {}
    # Detect S3 URI for remote storage support
    if uri.startswith("s3://"):
        # TODO: package and verify S3 as an optional backend. Keep s3fs/fsspec
        # out of the default image; custom S3 images can install s3fs separately.
        try:
            from s3fs import S3FileSystem
        except ImportError as exc:
            raise RuntimeError("S3 cache requires the optional s3fs dependency") from exc

        fs = S3FileSystem(**fs_kwargs)
        root = uri[5:]
    elif uri.startswith("gcs://"):
        root = uri[6:]
        fs = GoogleCacheFilesystem(root.split("/", maxsplit=1)[0], **fs_kwargs)
    elif uri.startswith("file://"):
        fs = LocalCacheFilesystem()
        root = uri[7:] or TEMP_BASE
    else:
        if "://" in uri:
            raise ValueError("Unsupported CACHE_URI scheme; use file://, s3://, or gcs://")
        fs = LocalCacheFilesystem()
        root = uri
    return fs, root


# Remote cache configuration (set your bucket URL here)
# Expected values for CACHE_URI:
#   - "file" or "file:///path/to/cache" for local filesystem
#   - "s3://bucket/path" for AWS S3
#   - "gcs://bucket/path" for Google Cloud Storage
CACHE_URI: Final = os.getenv("CACHE_URI", f"file://{TEMP_BASE}/cache")
fs_cache, root_cache = get_fs_and_root(CACHE_URI)
CACHE_PROTOCOLS: Final = (
    tuple(fs_cache.protocol)
    if isinstance(fs_cache.protocol, (list, tuple, set))
    else (fs_cache.protocol,)
)
CACHE_ACCESS_UPDATE_INTERVAL_SECONDS: Final = int(
    os.getenv("CACHE_ACCESS_UPDATE_INTERVAL_SECONDS", "300")
)
HEALTH_INCLUDE_CACHE_DEBUG: Final = os.getenv("HEALTH_INCLUDE_CACHE_DEBUG", "0") == "1"

# Ensure remote cache directory exists (if using local filesystem)
if "file" in CACHE_PROTOCOLS or "local" in CACHE_PROTOCOLS:
    Path(root_cache).mkdir(parents=True, exist_ok=True)

CONVERSION_LOCKS_ROOT_REMOTE: Final = f"{root_cache}/conversion-locks"
CONVERSION_LOCKS_ROOT_LOCAL: Final[Path | None] = (
    Path(root_cache) / "conversion-locks"
    if "file" in CACHE_PROTOCOLS or "local" in CACHE_PROTOCOLS
    else None
)
if CONVERSION_LOCKS_ROOT_LOCAL is not None:
    CONVERSION_LOCKS_ROOT_LOCAL.mkdir(parents=True, exist_ok=True)

# Forwarded addresses are trusted only for an explicitly configured ingress chain.
RATE_LIMIT_TRUSTED_PROXY_HOPS: Final = int(os.getenv("RATE_LIMIT_TRUSTED_PROXY_HOPS", "0"))
if RATE_LIMIT_TRUSTED_PROXY_HOPS < 0:
    raise ValueError("RATE_LIMIT_TRUSTED_PROXY_HOPS must be non-negative")


_RATE_LIMIT_SPEC_RE: Final = re.compile(
    r"^\s*(\d+)\s*(?:/|\s+per\s+)(second|minute|hour|day)s?\s*$",
    re.IGNORECASE,
)
_RATE_LIMIT_UNIT_SECONDS: Final[dict[str, float]] = {
    "second": 1.0,
    "minute": 60.0,
    "hour": 3600.0,
    "day": 86400.0,
}


def get_remote_address() -> str:
    """Return the direct peer address from the current Flask request."""
    return request.remote_addr or "127.0.0.1"


def _parse_rate_limit(spec: str) -> tuple[int, float]:
    """Parse a simple rate-limit string like '10 per minute' or '200/hour'."""
    match = _RATE_LIMIT_SPEC_RE.match(spec)
    if match is None:
        raise ValueError(f"Unsupported rate limit specification: {spec!r}")
    max_hits = int(match.group(1))
    window_seconds = _RATE_LIMIT_UNIT_SECONDS[match.group(2).lower()]
    if max_hits <= 0:
        raise ValueError(f"Rate limit count must be positive: {spec!r}")
    return max_hits, window_seconds


class InMemoryRateLimiter:
    """Lightweight thread-safe sliding-window rate limiter using only the Python stdlib."""

    MAX_BUCKETS: Final = 10_000
    MAX_RECLAIM_STEPS: Final = 64

    def __init__(
        self,
        key_func,
        *,
        app=None,
        default_limits=(),
        enabled=True,
        max_buckets: int = MAX_BUCKETS,
        max_reclaim_steps: int = MAX_RECLAIM_STEPS,
    ):
        if max_buckets <= 0:
            raise ValueError("max_buckets must be positive")
        if max_reclaim_steps <= 0:
            raise ValueError("max_reclaim_steps must be positive")
        self._key_func = key_func
        self.enabled = enabled
        self._max_buckets = max_buckets
        self._max_reclaim_steps = max_reclaim_steps
        self._default_limits = tuple(_parse_rate_limit(spec) for spec in default_limits)
        self._exempt_views: set[object] = set()
        self._route_limits: dict[object, list[tuple[int, float, object]]] = {}
        # Map (scope, client_key) -> (timestamps, expires_at).
        # _expiry_heap keeps one (expires_at, bucket_key) entry per stored bucket
        # and lazily refreshes entries whose expiry advanced on later hits.
        self._buckets: dict[tuple[str, str], tuple[deque[float], float]] = {}
        self._expiry_heap: list[tuple[float, tuple[str, str]]] = []
        self._lock = threading.Lock()
        if app is not None:
            app.before_request(self._check_request_limit)

    def exempt(self, view_func):
        """Mark a Flask view function as exempt from all rate limits."""
        self._exempt_views.add(view_func)
        return view_func

    def limit(self, limit_value: str, *, exempt_when=None):
        """Apply a route-specific rate limit to a Flask view function."""
        max_hits, window_seconds = _parse_rate_limit(limit_value)

        def decorator(view_func):
            self._route_limits.setdefault(view_func, []).append(
                (max_hits, window_seconds, exempt_when)
            )
            return view_func

        return decorator

    def _reclaim_expired_buckets(self, now: float, target_size: int) -> None:
        """Reclaim expired buckets in bounded steps without ever evicting live quotas."""
        steps = 0
        while (
            self._expiry_heap
            and len(self._buckets) > target_size
            and steps < self._max_reclaim_steps
            and self._expiry_heap[0][0] <= now
        ):
            steps += 1
            _, key = heapq.heappop(self._expiry_heap)
            entry = self._buckets.get(key)
            if entry is None:
                continue
            expires_at = entry[1]
            if expires_at <= now:
                del self._buckets[key]
            else:
                heapq.heappush(self._expiry_heap, (expires_at, key))

    def _check_request_limit(self):
        if not self.enabled:
            return
        endpoint = request.endpoint
        if not endpoint:
            return
        view_func = current_app.view_functions.get(endpoint)
        if view_func is None or view_func in self._exempt_views:
            return

        # Route-specific @limiter.limit() decorators override default_limits,
        # matching Flask-Limiter semantics (including exempt_when() overrides).
        route_rules = self._route_limits.get(view_func)
        active_rules: list[tuple[str, int, float]] = []
        if route_rules:
            for idx, (max_hits, window_seconds, exempt_when) in enumerate(route_rules):
                if callable(exempt_when) and exempt_when():
                    continue
                active_rules.append((f"route:{endpoint}:{idx}", max_hits, window_seconds))
        else:
            for idx, (max_hits, window_seconds) in enumerate(self._default_limits):
                active_rules.append((f"default:{endpoint}:{idx}", max_hits, window_seconds))

        if not active_rules:
            return

        client_key = self._key_func()
        with self._lock:
            now = time.monotonic()
            checked_buckets: list[tuple[tuple[str, str], deque[float], float]] = []
            needed_slots = 0
            for scope, max_hits, window_seconds in active_rules:
                bucket_key = (scope, client_key)
                entry = self._buckets.get(bucket_key)
                if entry is not None:
                    bucket = entry[0]
                    cutoff = now - window_seconds
                    while bucket and bucket[0] <= cutoff:
                        bucket.popleft()
                    if len(bucket) >= max_hits:
                        abort(429)
                else:
                    bucket = deque()
                    needed_slots += 1
                checked_buckets.append((bucket_key, bucket, window_seconds))

            if needed_slots > 0 and len(self._buckets) + needed_slots > self._max_buckets:
                target_size = max(self._max_buckets - needed_slots, 0)
                self._reclaim_expired_buckets(now, target_size)
                # Recount in case reclamation removed an expired bucket needed by this request.
                needed_slots = sum(
                    1 for bucket_key, _, _ in checked_buckets if bucket_key not in self._buckets
                )
                # Explicit fail-closed overflow policy: never evict live quotas.
                if len(self._buckets) + needed_slots > self._max_buckets:
                    abort(429)

            for bucket_key, bucket, window_seconds in checked_buckets:
                is_new = bucket_key not in self._buckets
                bucket.append(now)
                expires_at = now + window_seconds
                self._buckets[bucket_key] = (bucket, expires_at)
                if is_new:
                    heapq.heappush(self._expiry_heap, (expires_at, bucket_key))


def rate_limit_client_ip():
    """Use the configured proxy's client address for the limiter only."""
    if RATE_LIMIT_TRUSTED_PROXY_HOPS:
        addresses = request.headers.get("X-Forwarded-For", "").rsplit(
            ",", RATE_LIMIT_TRUSTED_PROXY_HOPS
        )
        if len(addresses) >= RATE_LIMIT_TRUSTED_PROXY_HOPS:
            candidate = addresses[-RATE_LIMIT_TRUSTED_PROXY_HOPS].strip()
            try:
                address = ipaddress.ip_address(candidate)
            except ValueError:
                return get_remote_address()
            if isinstance(address, ipaddress.IPv6Address):
                if address.scope_id is not None:
                    return get_remote_address()
                if address.ipv4_mapped is not None:
                    return str(address.ipv4_mapped)
            return str(address)
    return get_remote_address()


rate_limit_enabled = os.getenv("RATE_LIMIT_DISABLED", "1") != "1"
limiter: Final = InMemoryRateLimiter(
    rate_limit_client_ip,
    app=app,
    # NOTE: Rate limits are per-instance/pod only.
    # Default per-endpoint hourly rate limit for routes without an explicit @limiter.limit().
    default_limits=(f"{RATE_LIMIT}/hour",),
    enabled=rate_limit_enabled,
)

if not rate_limit_enabled:
    logger.info("Rate limiting is disabled; set RATE_LIMIT_DISABLED=0 to enable it")


@app.errorhandler(429)
def ratelimit_handler(_e):
    return json_response(
        {"error": "Rate limit exceeded. Please wait and try again.", "code": 429}, 429
    )


@app.errorhandler(RequestEntityTooLarge)
def request_entity_too_large_handler(_e):
    max_content_length = app.config.get("MAX_CONTENT_LENGTH")
    payload = {
        "error": "Upload exceeds the maximum allowed size.",
        "code": 413,
    }
    if isinstance(max_content_length, int) and max_content_length > 0:
        payload["error"] = (
            f"Upload exceeds the maximum allowed size of {max_content_length / (1024 * 1024):g} MB."
        )
        payload["max_upload_size_bytes"] = max_content_length
        payload["max_upload_size_mb"] = max_content_length / (1024 * 1024)
    return json_response(payload, 413)


@app.after_request
def add_security_headers(response):
    """Add security headers to all responses."""
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    # A more complete CSP. Only the HTML document route loads Google's Cast Web Sender SDK.
    if request.endpoint == "index":
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' https://www.gstatic.com; "
            "frame-src 'self' https://www.gstatic.com; "
            "base-uri 'self'; form-action 'self'; frame-ancestors 'self'"
        )
    else:
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; base-uri 'self'; form-action 'self'; frame-ancestors 'self'"
        )
    if request.endpoint == "play_file":
        # Deliberate public-media CORS policy for unauthenticated, content-addressed
        # playback streams (e.g., remote media receivers).
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Expose-Headers"] = (
            "Content-Length, Content-Range, Accept-Ranges"
        )
        if request.method == "OPTIONS":
            response.headers["Access-Control-Allow-Methods"] = "GET, HEAD, OPTIONS"
            response.headers["Access-Control-Allow-Headers"] = "Range"
            response.headers["Access-Control-Max-Age"] = "86400"
    return response


@app.before_request
def maybe_cleanup_before_request():
    """Apply gated cleanup on eligible requests without initializing remote storage."""
    if should_skip_request_cleanup(request.path):
        return
    maybe_run_local_cleanup()
    cleanup_cache_files(force=False)


DUAL_FILE_MODULES: Final = [
    {"pattern_data": "dns", "sample_data": "smp"},  # Dynamic Synthesizer
    {"pattern_data": "dum", "sample_data": "ins"},  # Infogrames
    {"pattern_data": "han", "sample_data": "smp"},  # Digital Sound Creations
    {"pattern_data": "hst", "sample_data": "smp"},  # Jochen Hippel ST
    {"pattern_data": "max", "sample_data": "smp"},  # Maximum Effect
    {"pattern_data": "mdat", "sample_data": "smpl"},  # TFMX (V7, Pro)
    {"pattern_data": "mdst", "sample_data": "smpl"},  # TFMX ST
    {"pattern_data": "mfp", "sample_data": "smp"},  # Magnetic Fields Packer
    {"pattern_data": "mus", "sample_data": "smp"},  # UFO
    {"pattern_data": "npp", "sample_data": "smp"},  # Nick Pelling Packer
    {"pattern_data": "osp", "sample_data": "smp"},  # Synth Pack
    {"pattern_data": "pap", "sample_data": "smp"},  # Pierre Adane
    {"pattern_data": "pat", "sample_data": "smp"},  # Paul Tonge
    {"pattern_data": "qpa", "sample_data": "smp"},  # Quartet
    {"pattern_data": "qts", "sample_data": "smp"},  # Quartet ST
    {"pattern_data": "rjp", "sample_data": "smp"},  # Richard Joseph Player
    {"pattern_data": "sdc", "sample_data": "smp"},  # Jochen Hippel ST
    {"pattern_data": "sdr", "sample_data": "smp"},  # Synth Dream
    {"pattern_data": "sjs", "sample_data": "smp"},  # SoundPlayer
    {"pattern_data": "sng", "sample_data": "ins"},  # Richard Joseph Player / etc.
    {"pattern_data": "soc", "sample_data": "smp"},  # Jochen Hippel COSO
    {"pattern_data": "tfmx1.5", "sample_data": "smpl"},  # TFMX 1.5
    {"pattern_data": "tfmx7v", "sample_data": "smpl"},  # TFMX 7V
    {"pattern_data": "tfmxpro", "sample_data": "smpl"},  # TFMX Pro
    {"pattern_data": "th", "sample_data": "smp"},  # Thomas Hermann
    {"pattern_data": "tpu", "sample_data": "smp"},  # Dirk Bialluch
    {"pattern_data": "uds", "sample_data": "smp"},  # Blade Packer / Unique Development Sweden
    {"pattern_data": "ufo", "sample_data": "smp"},  # UFO
]
_DUAL_FILE_SAMPLE_EXTENSIONS: Final[frozenset[str]] = frozenset(
    entry["sample_data"] for entry in DUAL_FILE_MODULES
)
_EAGLEPLAYER_PREFIXES_RE: Final = re.compile(r"\bprefixes=([^\s]+)")
_SAFE_ACCEPT_EXTENSION_RE: Final = re.compile(r"^[a-z0-9][a-z0-9._-]*$")

# Acronym and special-case overrides for UADE EaglePlayer IDs in eagleplayer.conf.
PLAYER_DISPLAY_NAMES: Final[dict[str, str]] = {
    "ADPCM_mono": "ADPCM Mono",
    "AM-Composer": "A.M. Composer",
    "AMOS": "AMOS Music Bank",
    "AbyssHighestExperience": "Abyss' Highest eXperience (AHX)",
    "ArtOfNoise-4V": "Art of Noise 4V",
    "ArtOfNoise-8V": "Art of Noise 8V",
    "DIGI-Booster": "DIGI Booster",
    "EMS": "Editeur Musical Sequentiel (EMS)",
    "EMS-6": "Editeur Musical Sequentiel v6 (EMS-6)",
    "GMC": "Game Music Creator",
    "JochenHippel-7V": "Jochen Hippel 7V",
    "JochenHippel-CoSo_UADE": "Jochen Hippel COSO",
    "MED": "MED / OctaMED",
    "MMDC": "MED / OctaMED (MMDC Packed)",
    "MusicMaker-4V": "MusicMaker 4V",
    "MusicMaker-8V": "MusicMaker 8V",
    "Octa-MED": "OctaMED",
    "Octa-MED-SS": "OctaMED SoundStudio",
    "Octa-MED-Ss": "OctaMED SoundStudio",
    "PTK-Prowiz": "Protracker / ProWizard",
    "SCUMM": "SCUMM",
    "SUN-Tronic": "SunTronic",
    "Sierra-AGI": "Sierra AGI",
    "Sound-FX": "SoundFX",
    "SpeedyA1System": "Speedy A1 System",
    "TFMX": "TFMX",
    "TFMX-1.5-TFHD": "TFMX 1.5 (TFHD)",
    "TFMX-7V": "TFMX 7V",
    "TFMX-7V-TFHD": "TFMX 7V (TFHD)",
    "TFMX-Pro": "TFMX Pro",
    "TFMX-Pro-TFHD": "TFMX Pro (TFHD)",
    "TFMX-ST": "TFMX ST",
    "YM-2149": "YM-2149",
    "custom": "Custom Amiga Module",
    "onEscapee": "onEscapee",
}

# Verified human-friendly names for ProWizard packer prefixes grouped under PTK-Prowiz
# (verified against Deli-Wizard 2.20 inside /usr/local/share/uade/players/PTK-Prowiz).
PROWIZ_PACKER_DISPLAY_NAMES: Final[dict[str, str]] = {
    "!pm!": "Power Music",
    "40a": "The Player 4.0A",
    "40b": "The Player 4.0B",
    "41a": "The Player 4.1A",
    "50a": "The Player 5.0A",
    "60a": "The Player 6.0A",
    "61a": "The Player 6.1A",
    "ac1": "AC1D-DC1A Packer",
    "ac1d": "AC1D-DC1A Packer",
    "chan": "Channel Players",
    "cp": "Channel Players",
    "crb": "HeatSeeker mc1.0",
    "di": "Digital Illusions",
    "eu": "Eureka Packer",
    "fc-m": "FC-M Packer",
    "fcm": "FC-M Packer",
    "fuz": "Fuzzac Packer",
    "fuzz": "Fuzzac Packer",
    "hmc": "HeatSeeker mc1.0",
    "hrt": "Hornet Packer",
    "hrt!": "Hornet Packer",
    "ice": "Ice Tracker",
    "it1": "Ice Tracker",
    "kef": "Kefrens Sound Machine",
    "kef7": "Kefrens Sound Machine",
    "krs": "KRIS Tracker",
    "ksm": "Kefrens Sound Machine",
    "lax": "Laxity Tracker",
    "mexxmp": "Mexx MP",
    "mpro": "Module Protector",
    "noisepacker2": "NoisePacker 2.x",
    "noisepacker3": "NoisePacker 3.x",
    "np": "NoisePacker",
    "np1": "NoisePacker 1.x",
    "np2": "NoisePacker 2.x",
    "np3": "NoisePacker 3.x",
    "nr": "NoiseRunner",
    "nru": "NoiseRunner",
    "ntpk": "NoiseTracker Pak",
    "p10": "Promizer 1.0c",
    "p21": "ProPacker 2.1",
    "p30": "ProPacker 3.0",
    "p40a": "The Player 4.0A",
    "p40b": "The Player 4.0B",
    "p41a": "The Player 4.1A",
    "p4x": "The Player 4.x",
    "p50a": "The Player 5.0A",
    "p5a": "The Player 5.x",
    "p5x": "The Player 5.x",
    "p60": "The Player 6.0A",
    "p60a": "The Player 6.0A",
    "p61": "The Player 6.1A",
    "p61a": "The Player 6.1A",
    "p6x": "The Player 6.x",
    "pha": "Pha Packer",
    "pm": "Power Music",
    "pm0": "Promizer 0.1",
    "pm01": "Promizer 0.1",
    "pm1": "Promizer 1.x",
    "pm10c": "Promizer 1.0c",
    "pm18a": "Promizer 1.8a",
    "pm2": "Promizer 2.0",
    "pm20": "Promizer 2.0",
    "pm4": "Promizer 4.0",
    "pm40": "Promizer 4.0",
    "pmz": "Promizer",
    "polk": "Polka Packer",
    "pp10": "ProPacker 1.0",
    "pp20": "ProPacker 2.0",
    "pp21": "ProPacker 2.1",
    "pp30": "ProPacker 3.0",
    "ppk": "ProPacker",
    "pr1": "Promizer 1.x",
    "pr2": "Promizer 2.0",
    "prom": "Promizer",
    "pru": "ProRunner",
    "pru1": "ProRunner 1.0",
    "pru2": "ProRunner 2.0",
    "prun": "ProRunner 1.0",
    "prun1": "ProRunner 1.0",
    "prun2": "ProRunner 2.0",
    "pwr": "Power Music",
    "pyg": "Pygmy Packer",
    "pygm": "Pygmy Packer",
    "pygmy": "Pygmy Packer",
    "skt": "SKYT Packer",
    "skyt": "SKYT Packer",
    "snt": "ProRunner 1.0",
    "snt!": "ProRunner 2.0",
    "st2": "SoundTracker 2.6",
    "st26": "SoundTracker 2.6",
    "st30": "StarTrekker",
    "star": "StarTrekker",
    "stpk": "StarTrekker Packer",
    "tp": "Tracker Packer",
    "tp1": "Tracker Packer 1",
    "tp2": "Tracker Packer 2",
    "tp3": "Tracker Packer 3",
    "un2": "Unic Tracker 2",
    "unic": "Unic Tracker",
    "unic2": "Unic Tracker 2",
    "wn": "Wanton Packer",
    "xan": "Xann Player",
    "xann": "Xann Player",
    "zen": "Zen Packer",
}


def _humanize_player_name(player_name: str) -> str:
    """Convert a UADE EaglePlayer ID into a readable display name."""
    if player_name in PLAYER_DISPLAY_NAMES:
        return PLAYER_DISPLAY_NAMES[player_name]
    cleaned = player_name.removesuffix("_UADE").replace("_", " ")
    cleaned = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", cleaned)
    cleaned = re.sub(r"(?<=[A-Za-z])(?=\d)", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _load_eagleplayer_formats(
    conf_path: Path = UADE_EAGLEPLAYER_CONF,
) -> tuple[frozenset[str], dict[str, str], frozenset[str]]:
    """Load playable module prefixes, display names, and PTK-Prowiz packer prefixes."""
    prefixes: set[str] = set()
    display_names: dict[str, str] = {}
    packed_protracker_prefixes: set[str] = set()
    try:
        lines = conf_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        logger.warning("Could not read UADE eagleplayer.conf at %s", conf_path)
        return frozenset(), {}, frozenset()

    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        player_name = line.split()[0]
        match = _EAGLEPLAYER_PREFIXES_RE.search(line)
        if match is None:
            continue
        default_display = _humanize_player_name(player_name)
        is_prowiz_packer_line = player_name == "PTK-Prowiz" and "epopt=type:" not in line
        for token in match.group(1).split(","):
            prefix = token.strip().lower()
            if not prefix or prefix in _DUAL_FILE_SAMPLE_EXTENSIONS:
                continue
            prefixes.add(prefix)
            if is_prowiz_packer_line:
                packed_protracker_prefixes.add(prefix)
            if prefix not in display_names:
                fallback = (
                    "Protracker / ProWizard (Other)" if is_prowiz_packer_line else default_display
                )
                display_names[prefix] = PROWIZ_PACKER_DISPLAY_NAMES.get(prefix, fallback)

    return (
        frozenset(prefixes),
        dict(sorted(display_names.items())),
        frozenset(packed_protracker_prefixes),
    )


# Single source of truth for UADE module prefixes/postfixes loaded from eagleplayer.conf.
(
    MODULE_FILE_EXTENSIONS,
    MODULE_FORMAT_DISPLAY_NAMES,
    PACKED_PROTRACKER_PREFIXES,
) = _load_eagleplayer_formats()


def _build_supported_format_groups(
    display_names: dict[str, str],
) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Group prefixes into standard EaglePlayer formats vs Packed Protracker (PTK-Prowiz)."""
    eagleplayer: dict[str, list[str]] = {}
    packed_protracker: dict[str, list[str]] = {}
    for prefix, display_name in display_names.items():
        target = packed_protracker if prefix in PACKED_PROTRACKER_PREFIXES else eagleplayer
        target.setdefault(display_name, []).append(prefix)
    return (
        {name: sorted(prefixes) for name, prefixes in sorted(eagleplayer.items())},
        {name: sorted(prefixes) for name, prefixes in sorted(packed_protracker.items())},
    )


EAGLEPLAYER_FORMAT_GROUPS, PACKED_PROTRACKER_FORMAT_GROUPS = _build_supported_format_groups(
    MODULE_FORMAT_DISPLAY_NAMES
)
SUPPORTED_FORMAT_COUNT: Final = len(EAGLEPLAYER_FORMAT_GROUPS) + len(
    PACKED_PROTRACKER_FORMAT_GROUPS
)


def _render_supported_formats_text() -> str:
    """Render a grouped plain-text directory of supported UADE formats and prefixes/postfixes."""
    header = (
        "UADE Web Player | Supported Amiga Music Formats "
        f"({SUPPORTED_FORMAT_COUNT} formats, "
        f"{len(MODULE_FORMAT_DISPLAY_NAMES)} prefixes/postfixes)"
    )
    lines = [
        header,
        "JSON: /supported-formats?format=json",
        "",
        f"== EaglePlayer Formats ({len(EAGLEPLAYER_FORMAT_GROUPS)}) ==",
    ]
    for format_name, prefixes in EAGLEPLAYER_FORMAT_GROUPS.items():
        lines.append(f"{format_name}: {', '.join(prefixes)}")

    lines.extend(
        [
            "",
            f"== Packed Protracker / PTK-Prowiz ({len(PACKED_PROTRACKER_FORMAT_GROUPS)}) ==",
        ]
    )
    for format_name, prefixes in PACKED_PROTRACKER_FORMAT_GROUPS.items():
        lines.append(f"{format_name}: {', '.join(prefixes)}")

    lines.extend(
        [
            "",
            f"== Dual-File Formats (Pattern + Sample) ({len(DUAL_FILE_MODULES)}) ==",
        ]
    )
    lines.extend(f"{entry['pattern_data']} + {entry['sample_data']}" for entry in DUAL_FILE_MODULES)

    lines.extend(
        [
            "",
            "== Archives (2) ==",
            ".lha, .zip",
            "",
        ]
    )
    return "\n".join(lines)


SUPPORTED_FORMATS_TEXT: Final[str] = _render_supported_formats_text()

# Combined set of extensions and prefixes for finding playable music modules within archives.
# This excludes archive formats (lha, zip) and explicitly excludes sample data extensions
# (smpl, smp, ins) to avoid incorrectly identifying them as primary music modules.
PLAYABLE_MODULE_EXTENSIONS: Final[frozenset[str]] = MODULE_FILE_EXTENSIONS | frozenset(
    entry["pattern_data"] for entry in DUAL_FILE_MODULES
)
_DOTTED_PLAYABLE_MODULE_EXTENSIONS: Final[frozenset[str]] = frozenset(
    ext for ext in PLAYABLE_MODULE_EXTENSIONS if "." in ext
)
_DUAL_FILE_SUFFIXES: Final[frozenset[str]] = frozenset(
    suffix
    for entry in DUAL_FILE_MODULES
    for suffix in (entry["pattern_data"], entry["sample_data"])
)
_LHA_LISTING_PATTERNS: Final = (
    re.compile(r"^\s*\S+\s+\d+/\d+\s+(\d+)\s+\S+\s+\S+\s+\d{1,2}\s+\S+\s+(.+)$"),
    re.compile(r"^\s*\[[^]]+\]\s+(\d+)\s+\d+(?:\.\d+)?%\s+\S+\s+\d{1,2}\s+\d{4}\s+(.+)$"),
)

# Example modules - keeping it simple with proven working examples
EXAMPLES: Final = [
    {
        "id": "captain-space-debris",
        "name": "Captain - Space Debris",
        "format": "Protracker",
        "duration": "5:06",
        "url": "https://modland.com/pub/modules/Protracker/Captain/space_debris.mod",
        "type": "mod",
    },
    {
        "id": "lizardking-doskpop",
        "name": "Lizardking - Doskpop",
        "format": "Protracker",
        "duration": "2:26",
        "url": "https://modland.com/pub/modules/Protracker/Lizardking/l.k%27s%20doskpop.mod",
        "type": "mod",
    },
    {
        "id": "pink-stormlord",
        "name": "Pink - Stormlord",
        "format": "AHX",
        "duration": "8:31 (12KB!)",
        "url": "https://modland.com/pub/modules/AHX/Pink/stormlord.ahx",
        "type": "ahx",
    },
    {
        "id": "huelsbeck-turrican2",
        "name": "Chris Huelsbeck - Turrican 2",
        "format": "TFMX",
        "duration": "12 min (Level 0 Intro)",
        "url": "https://modland.com/pub/modules/TFMX/Chris%20Huelsbeck/mdat.turrican%202%20level%200-intro",
        "sample_url": "https://modland.com/pub/modules/TFMX/Chris%20Huelsbeck/smpl.turrican%202%20level%200-intro",
        "type": "tfmx",
    },
    {
        "id": "moby-late-nite",
        "name": "Moby - Late Nite",
        "format": "Oktalyzer",
        "duration": "6:27",
        "url": "https://modland.com/pub/modules/Oktalyzer/Moby/late%20nite.okta",
        "type": "okta",
    },
    {
        "id": "romeo-knight-beat",
        "name": "Romeo Knight - Beat to the Pulp",
        "format": "SidMon 1",
        "duration": "2:41",
        "url": "https://modland.com/pub/modules/SidMon%201/Romeo%20Knight/beat%20to%20the%20pulp.sid",
        "type": "sid",
    },
    {
        "id": "wings-of-death-levels",
        "name": "Jochen Hippel - Wings of Death",
        "format": "Hippel-COSO",
        "duration": "23 min (Levels 1-7)",
        "url": "https://zakalwe.fi/uade/amiga-music/customs/WingsOfDeath-Levels1-7/cust.WingsOfDeath-Levels1-7",
        "type": "hipc",
    },
    {
        "id": "led-storm",
        "name": "Tim Follin - LED Storm",
        "format": "Custom",
        "duration": "38 min (7 tracks)",
        "url": (
            "https://ftp.modland.com/pub/modules/Delitracker%20Custom/Tim%20Follin/led%20storm.cus"
        ),
        "type": "cust",
    },
    {
        "id": "hoffman-way-too-rude",
        "name": "Hoffman - Way Too Rude",
        "format": "Protracker",
        "duration": "4:17",
        "url": "https://api.modarchive.org/downloads.php?moduleid=188875#way_too_rude.mod",
        "type": "mod",
    },
]


def _log_duration(operation, started_at, **fields):
    """Log elapsed wall time for a conversion stage."""
    duration_ms = (time.perf_counter() - started_at) * 1000
    details = ", ".join(f"{key}={value}" for key, value in fields.items() if value is not None)
    suffix = f" ({details})" if details else ""
    logger.info(f"{operation} took {duration_ms:.2f}ms{suffix}")


def json_response(data, status=200):
    """
    Wrap jsonify to enforce charset=utf-8 in the Content-Type header.

    Args:
        data: The data to be returned as JSON.
        status (int, optional): HTTP status code for the response. Defaults to 200.
    """
    response = jsonify(data)
    response.headers.extend({"Content-Type": "application/json; charset=utf-8"})
    response.status_code = status
    return response


def processing_response(error="Conversion in progress.", *, phase="conversion"):
    """Return the standard retryable processing response with an explicit phase."""
    return json_response(
        {
            "error": error,
            "status": "processing",
            "retryable": True,
            "phase": phase,
        },
        409,
    )


def log_request_user_agent(prefix="User-Agent"):
    """Log a sanitized request User-Agent value."""
    user_agent = request.headers.get("User-Agent", "")
    sanitized_user_agent = user_agent.replace("\r", "").replace("\n", "")
    logger.info(f"{prefix}: {sanitized_user_agent}")


LOG_PLAY_ORIGIN: Final = os.getenv("LOG_PLAY_ORIGIN", "0") == "1"


def log_play_cors_telemetry():
    """Opt-in sanitized Origin/method/Range/UA logging for /play CORS debugging."""
    if not LOG_PLAY_ORIGIN:
        return
    origin = request.headers.get("Origin")
    user_agent = request.headers.get("User-Agent", "")
    if (
        origin is None
        and request.method != "OPTIONS"
        and "CrKey" not in user_agent
        and "Chromecast" not in user_agent
    ):
        return
    safe_method = (
        "OPTIONS" if request.method == "OPTIONS" else "HEAD" if request.method == "HEAD" else "GET"
    )
    safe_origin = (
        origin[:200].replace("\r", "").replace("\n", "") if origin is not None else "<none>"
    )
    safe_ua = user_agent[:200].replace("\r", "").replace("\n", "")
    has_range = request.headers.get("Range") is not None
    logger.info(
        "Play CORS telemetry: method=%s origin=%s has_range=%s ua=%s",
        safe_method,
        safe_origin,
        has_range,
        safe_ua,
    )


def is_test_features_enabled():
    """Return whether test-only features are enabled for this process."""
    return os.getenv("UADE_TEST_MODE") == "1"


def require_test_features():
    """Return a 404 response when a test-only route is hit with test features off."""
    if not is_test_features_enabled():
        return json_response({"error": "Not found"}, 404)
    return None


def test_route(rule, **options):
    """Register a test-only route that is exempt from rate limiting."""
    if not rule.startswith("/test/"):
        raise ValueError("test_route paths must start with /test/")

    def decorator(route_handler):
        @wraps(route_handler)
        def wrapped(*args, **kwargs):
            if (test_features_response := require_test_features()) is not None:
                return test_features_response
            return route_handler(*args, **kwargs)

        wrapped = limiter.exempt(wrapped)
        return app.route(rule, **options)(wrapped)

    return decorator


@app.before_request
def hide_test_routes_outside_test_mode():
    """Return 404 for /test routes before Flask handles methods or OPTIONS."""
    if request.path.startswith("/test/"):
        return require_test_features()
    return None


def request_json_or_empty():
    """Return request JSON body or an empty dict when parsing fails."""
    return request.get_json(silent=True) or {}


def validated_file_id(file_id):
    """Validate and sanitize a file_id used in local/remote artifact paths."""
    if not isinstance(file_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", file_id):
        return None
    return secure_filename(file_id)


def validated_md5_hash(value):
    """Validate a lowercase MD5 hex string used for cache/module identifiers."""
    if not isinstance(value, str) or not _MD5_HEX_RE.fullmatch(value):
        return None
    # Reconstruct from decoded bytes so static taint analysis (CodeQL) sees a
    # canonical lowercase-hex value independent of the raw request string.
    return bytes.fromhex(value).hex()


def _safe_client_filename(filename, *, fallback="module"):
    """Normalize untrusted client filenames to a stable safe subset."""
    if not isinstance(filename, str):
        return fallback
    normalized = unicodedata.normalize("NFKC", filename)
    return secure_filename(normalized)[:100] or fallback


def new_unique_id():
    """Return a compact UUID suitable for internal filenames and lock markers."""
    return uuid.uuid4().hex


def _validated_managed_path(path, *roots):
    """Validate that a path stays under one of the managed storage roots."""
    candidate = Path(path)
    resolved_candidate = candidate.resolve(strict=False)

    def is_under_root(root):
        resolved_root = Path(root).resolve(strict=False)
        try:
            resolved_candidate.relative_to(resolved_root)
            return True
        except ValueError:
            return False

    for root in roots:
        if is_under_root(root):
            return candidate
    raise ValueError(f"Path {candidate} is outside managed roots")


def _managed_modules_path(*, filename, suffix):
    """Build a validated path under MODULES_DIR for uploaded/probed module storage."""
    return _validated_managed_path(
        MODULES_DIR / _module_storage_filename(filename, suffix),
        MODULES_DIR,
    )


def _module_storage_filename(filename, unique_suffix):
    """Build the shared safe-name-plus-unique-suffix storage filename."""
    return f"{_safe_client_filename(filename)}_{unique_suffix}"


def _safe_log_name(value):
    """Return a safe short name for logs derived from filenames or paths."""
    if isinstance(value, Path):
        value = value.name
    return _safe_client_filename(str(value))


def upload_error_response(message, *, probe=False):
    """Return the appropriate upload error payload for convert or probe endpoints."""
    if probe:
        return json_response({"ok": False, "playable": False, "error": message}, 400)
    return json_response({"error": message}, 400)


def normalized_cleanup_path(path):
    """Return a comparable absolute path without requiring the target to exist."""
    return Path(os.fspath(path)).resolve(strict=False)


def path_contains(parent, child):
    """Return True when child is at or below parent."""
    try:
        normalized_cleanup_path(child).relative_to(normalized_cleanup_path(parent))
    except ValueError:
        return False
    return True


def register_active_local_cleanup_path(path):
    """Mark a local managed path as in-use so cleanup will not remove it."""
    with ACTIVE_LOCAL_CLEANUP_PATHS_LOCK:
        ACTIVE_LOCAL_CLEANUP_PATHS.add(normalized_cleanup_path(path))


def unregister_active_local_cleanup_path(path):
    """Remove a local managed path from the cleanup in-use registry."""
    with ACTIVE_LOCAL_CLEANUP_PATHS_LOCK:
        ACTIVE_LOCAL_CLEANUP_PATHS.discard(normalized_cleanup_path(path))


def has_active_local_cleanup_registry_entry(directory):
    """Return True when an active managed path is at or below directory."""
    directory = normalized_cleanup_path(directory)
    with ACTIVE_LOCAL_CLEANUP_PATHS_LOCK:
        return any(
            path_contains(directory, active_path) for active_path in ACTIVE_LOCAL_CLEANUP_PATHS
        )


def is_local_lock_marker(path):
    """Return True for local lock files that signal in-flight work."""
    name = Path(path).name
    return name.endswith(".lock") or ".metadatalock." in name


def is_active_local_lock_marker(path, cutoff):
    """Return True when a local lock marker is still inside the cleanup window."""
    try:
        return is_local_lock_marker(path) and Path(path).lstat().st_mtime >= cutoff
    except FileNotFoundError:
        return False


def directory_has_active_local_lock(directory, cutoff):
    """Return True when directory contains or is paired with an active lock marker."""
    directory = Path(directory)
    if is_active_local_lock_marker(directory, cutoff):
        return True

    if "_extracted_" in directory.name:
        source_name = directory.name.split("_extracted_", maxsplit=1)[0]
        if is_active_local_lock_marker(directory.with_name(f"{source_name}.lock"), cutoff):
            return True

    try:
        return any(
            is_active_local_lock_marker(descendant, cutoff) for descendant in directory.rglob("*")
        )
    except OSError:
        return True


def should_skip_local_directory_cleanup(directory, cutoff):
    """Return True when a directory is known to contain in-flight work."""
    return has_active_local_cleanup_registry_entry(directory) or directory_has_active_local_lock(
        directory, cutoff
    )


PROBED_PAIR_LOCK_PATH: Final[Path] = MODULES_DIR / ".probed_pair.lock"


def cleanup_old_file_entry(filepath, cutoff):
    """Remove one stale local file or symlink entry."""
    try:
        if filepath == PROBED_PAIR_LOCK_PATH:
            return 0
        if filepath.lstat().st_mtime >= cutoff:
            return 0
        filepath.unlink(missing_ok=True)
        logger.info(f"Cleaned up old file/symlink: {filepath}")
        return 1
    except FileNotFoundError:
        logger.info(f"File not found during cleanup (likely race condition): {filepath}")
        return 0


def cleanup_empty_old_directory(directory, cutoff):
    """Remove an empty directory only when its own mtime is stale."""
    try:
        if should_skip_local_directory_cleanup(directory, cutoff):
            return 0
        if directory.lstat().st_mtime >= cutoff:
            return 0
        if any(directory.iterdir()):
            return 0
        directory.rmdir()
        logger.info(f"Cleaned up old empty directory: {directory}")
        return 1
    except FileNotFoundError:
        logger.info(f"Directory not found during cleanup (likely race condition): {directory}")
    except OSError:
        logger.info(f"Directory not empty or unavailable during cleanup: {directory}")
    return 0


def cleanup_old_directory_entries(directory, cutoff):
    """Remove stale descendants without deleting recent or active directory contents."""
    if should_skip_local_directory_cleanup(directory, cutoff):
        logger.info(f"Skipping local cleanup for active directory: {directory}")
        return 0

    removed = 0
    for root, dirs, files in os.walk(directory, topdown=False, followlinks=False):
        root_path = Path(root)
        for filename in files:
            removed += cleanup_old_file_entry(root_path / filename, cutoff)
        for dirname in dirs:
            child_dir = root_path / dirname
            if child_dir.is_symlink():
                removed += cleanup_old_file_entry(child_dir, cutoff)
            else:
                removed += cleanup_empty_old_directory(child_dir, cutoff)
    removed += cleanup_empty_old_directory(directory, cutoff)
    return removed


def get_uploaded_request_file():
    """Validate the standard multipart upload field and return the file plus safe filename."""
    if "file" not in request.files:
        return None, None, "No file provided"

    file = request.files["file"]
    if file.filename == "":
        return None, None, "No file selected"

    file.seek(0, os.SEEK_END)
    file_size = file.tell()
    file.seek(0, os.SEEK_SET)
    if file_size == 0:
        return None, None, "Empty file provided"

    return file, _safe_client_filename(file.filename), None


def _get_optional_uploaded_sample_file():
    """Validate optional sample_file upload field and return (file, error_message)."""
    if "sample_file" not in request.files:
        return None, None

    sample_file = request.files["sample_file"]
    if not sample_file or sample_file.filename == "":
        return None, None

    sample_file.seek(0, os.SEEK_END)
    sample_size = sample_file.tell()
    sample_file.seek(0, os.SEEK_SET)
    if sample_size == 0:
        return None, "Empty sample file provided"

    return sample_file, None


DUAL_FILE_PAIR_COUNT: Final[int] = 2


def _resolve_probed_pair_dir(pair_dir: Path, *, touch=False) -> tuple[Path, Path] | None:
    """Return (primary_path, sample_path) from a probed pair directory if both files are valid."""
    try:
        entries = [entry for entry in pair_dir.iterdir() if entry.is_file()]
    except OSError:
        return None
    if len(entries) != DUAL_FILE_PAIR_COUNT:
        return None

    for idx, candidate in enumerate(entries):
        other = entries[1 - idx]
        try:
            if candidate.stat().st_size == 0 or other.stat().st_size == 0:
                return None
        except OSError:
            return None
        _, _, sample_name, sample_suffix = get_dual_file_module_filenames(candidate.name)
        if sample_name and f"{sample_name}{sample_suffix}".casefold() == other.name.casefold():
            if touch:
                touch_for_lru(pair_dir)
                touch_for_lru(candidate)
                touch_for_lru(other)
            return candidate, other

    return None


def prepare_uploaded_request_source(*, content_addressed=False):
    """Persist the uploaded module (and optional companion sample) and return a source."""
    file, filename, error_message = get_uploaded_request_file()
    if error_message is not None:
        return None, None, error_message

    sample_file, sample_error = _get_optional_uploaded_sample_file()
    if sample_error is not None:
        return None, None, sample_error

    if sample_file is not None:
        base_name, suffix, sample_name, sample_suffix = get_dual_file_module_filenames(filename)
        if not sample_name:
            return None, None, "Uploaded file does not match a known dual-file format"

        if not content_addressed:
            uid = new_unique_id()
            module_path = _validated_managed_path(
                MODULES_DIR / f"{base_name}_{uid}{suffix}", MODULES_DIR
            )
            sample_path = _validated_managed_path(
                MODULES_DIR / f"{sample_name}_{uid}{sample_suffix}", MODULES_DIR
            )
            file.save(module_path)
            sample_file.save(sample_path)
            return (
                ResolvedModuleSource(
                    module_path=module_path,
                    filename=filename,
                    sample_file_and_alias=SampleFileAndAlias(
                        sample_path, sample_path, include_in_cache_key=True
                    ),
                ),
                None,
                None,
            )

        staging_dir = _validated_managed_path(
            MODULES_DIR / f".probed_stage_{new_unique_id()}", MODULES_DIR
        )
        primary_pair_name = f"{base_name}{suffix}"
        sample_pair_name = f"{sample_name}{sample_suffix}"
        staging_dir.mkdir(parents=True, exist_ok=True)
        staging_dir.chmod(0o770)
        try:
            staged_primary = staging_dir / primary_pair_name
            staged_sample = staging_dir / sample_pair_name
            file.save(staged_primary)
            sample_file.save(staged_sample)
            pair_hash = get_source_hash(
                staged_primary,
                SampleFileAndAlias(staged_sample, staged_sample, include_in_cache_key=True),
            )
            pair_dir = _validated_managed_path(MODULES_DIR / f"probed_{pair_hash}.d", MODULES_DIR)
            with PROBED_PAIR_LOCK_PATH.open("a+b") as lock_fd:
                fcntl.flock(lock_fd.fileno(), fcntl.LOCK_EX)
                resolved = (
                    _resolve_probed_pair_dir(pair_dir, touch=True) if pair_dir.exists() else None
                )
                if resolved is not None:
                    shutil.rmtree(staging_dir, ignore_errors=True)
                else:
                    if pair_dir.exists():
                        shutil.rmtree(pair_dir, ignore_errors=True)
                    staging_dir.replace(pair_dir)
        except Exception:
            shutil.rmtree(staging_dir, ignore_errors=True)
            raise

        published = _resolve_probed_pair_dir(pair_dir)
        if published is None:
            return None, None, "Failed to persist uploaded module pair"
        return (
            ResolvedModuleSource(
                module_path=published[0],
                filename=filename,
                sample_file_and_alias=SampleFileAndAlias(
                    published[1], published[1], include_in_cache_key=True
                ),
            ),
            pair_hash,
            None,
        )

    temp_path = _managed_modules_path(filename=filename, suffix=new_unique_id())
    file.save(temp_path)

    if not content_addressed:
        return ResolvedModuleSource(module_path=temp_path, filename=filename), None, None

    module_hash = get_file_hash(temp_path)
    probed_path = _validated_managed_path(MODULES_DIR / f"probed_{module_hash}", MODULES_DIR)

    if probed_path.exists():
        try:
            if probed_path.stat().st_size > 0:
                temp_path.unlink(missing_ok=True)
                touch_for_lru(probed_path)
            else:
                temp_path.unlink(missing_ok=True)
        except FileNotFoundError:
            temp_path.replace(probed_path)
    else:
        temp_path.replace(probed_path)

    return ResolvedModuleSource(module_path=probed_path, filename=filename), module_hash, None


def _cleanup_old_files_impl():
    """
    Remove files older than CLEANUP_INTERVAL from local directories.
    Callers should serialize concurrent runs when invoking this helper.
    """
    try:
        cutoff = time.time() - CLEANUP_INTERVAL
        removed = 0
        for directory in [MODULES_DIR, CONVERTED_DIR]:
            for filepath in directory.glob("*"):
                try:
                    if not filepath.is_symlink() and filepath.is_dir():
                        removed += cleanup_old_directory_entries(filepath, cutoff)
                    else:
                        removed += cleanup_old_file_entry(filepath, cutoff)
                except FileNotFoundError:
                    # File was deleted by another process/thread after glob and before lstat/unlink
                    logger.info(
                        f"File not found during cleanup (likely race condition): {filepath}"
                    )
                    continue
        if removed == 0:
            logger.info("No old files to clean up in local directories.")
    except Exception:
        logger.exception("Cleanup error")
        CLEANUP_STATUSES["local"] = "cleanup_error"
    else:
        CLEANUP_TIMESTAMPS["local"] = datetime.now(UTC)
        CLEANUP_STATUSES["local"] = "old_entries_removed" if removed > 0 else "no_old_entries_found"


def should_run_local_cleanup(now, last_check):
    """Return True when the local cleanup interval has elapsed."""
    return (now - last_check) >= CLEANUP_INTERVAL


def should_skip_request_cleanup(path):
    """Return True for request paths that should stay on the fast path."""
    return path in {
        "/",
        "/cli",
        "/client-config.js",
        "/examples",
        "/favicon.ico",
        "/health",
        "/robots.txt",
        "/sitemap.xml",
        "/supported-extensions",
        "/supported-formats",
    } or path.startswith(("/static/", "/play/", "/download/", "/test/"))


def log_skipped_local_cleanup(elapsed):
    """Log that request-triggered local cleanup was skipped due to interval gating."""
    logger.debug(
        "Skipping local cleanup; last request-triggered cleanup check ran "
        f"{elapsed:.1f}s ago (interval {CLEANUP_INTERVAL}s)"
    )


def run_local_cleanup_locked(*, source):
    """
    Run local cleanup while serializing concurrent local cleanup requests.

    Request-triggered cleanup obeys the cleanup interval gate and never blocks
    concurrent request threads if another thread is already cleaning up. Manual
    cleanup requests share the same lock and wait so test and explicit
    maintenance flows can force an immediate run.
    """
    blocking = source != "request"
    if not LOCAL_CLEANUP_LOCK.acquire(blocking=blocking):
        return
    try:
        now = time.monotonic()
        last_check = LOCAL_CLEANUP_STATE["last_check_monotonic"]
        elapsed = now - last_check
        if source == "request" and not should_run_local_cleanup(now, last_check):
            log_skipped_local_cleanup(elapsed)
            return

        LOCAL_CLEANUP_STATE["last_check_monotonic"] = now
        if source == "request":
            if last_check == 0.0:
                logger.info(
                    "Running local cleanup from request hook for the first time in this process"
                )
            else:
                logger.info(
                    "Running local cleanup from request hook after "
                    f"{elapsed:.1f}s since the previous check"
                )
        else:
            logger.info("Running local cleanup from manual trigger")
        _cleanup_old_files_impl()
    finally:
        LOCAL_CLEANUP_LOCK.release()


def maybe_run_local_cleanup():
    """
    Run local cleanup at most once per cleanup interval across incoming requests.

    Avoid acquiring the lock if the current request clearly falls within the
    existing cleanup interval; the lock-protected helper re-checks before running.
    """
    now = time.monotonic()
    last_check = LOCAL_CLEANUP_STATE["last_check_monotonic"]
    elapsed = now - last_check
    if not should_run_local_cleanup(now, last_check):
        log_skipped_local_cleanup(elapsed)
        return

    run_local_cleanup_locked(source="request")


def iter_conversion_lock_paths():
    """Yield conversion lock files from the shared lock backend."""
    if CONVERSION_LOCKS_ROOT_LOCAL is not None:
        yield from CONVERSION_LOCKS_ROOT_LOCAL.glob("*.lock")
        return
    yield from fs_cache.glob(f"{CONVERSION_LOCKS_ROOT_REMOTE}/*.lock")


def cleanup_stale_conversion_locks():
    """Remove expired conversion locks while preserving the managed lock directory."""
    removed = 0
    for lock_path in iter_conversion_lock_paths():
        if _clear_stale_conversion_lock(lock_path):
            removed += 1
    return removed


def cleanup_cache_files(*, force=True):
    """Serialize cache cleanup; request-triggered runs require an initialized GCS client."""
    if not force:
        if not isinstance(fs_cache, GoogleCacheFilesystem) or not fs_cache.initialized:
            return
        last_check = CACHE_CLEANUP_STATE["last_check_monotonic"]
        if last_check and time.monotonic() - last_check < CLEANUP_INTERVAL:
            return
    if not CACHE_CLEANUP_LOCK.acquire(blocking=force):
        return
    try:
        now = time.monotonic()
        last_check = CACHE_CLEANUP_STATE["last_check_monotonic"]
        if not force and last_check and now - last_check < CLEANUP_INTERVAL:
            return
        CACHE_CLEANUP_STATE["last_check_monotonic"] = now
        _cleanup_cache_files_impl()
    finally:
        CACHE_CLEANUP_LOCK.release()


def _cleanup_cache_files_impl():
    """Remove files older than CACHE_CLEANUP_INTERVAL from remote cache (supports file, s3, gcs)"""
    logger.info("Cleaning up cache files")
    try:
        cutoff = time.time() - CACHE_CLEANUP_INTERVAL
        removed = 0
        removed += cleanup_stale_conversion_locks()
        stale_cache_hashes = set()
        # List all files in cache root
        for cache_file in fs_cache.glob(f"{root_cache}/*"):
            try:
                if is_cache_directory(cache_file):
                    continue
                if is_cache_access_temp_file(cache_file):
                    fs_cache.rm_file(cache_file)
                    logger.info(f"Cleaned up orphaned cache access temp file: {cache_file}")
                    removed += 1
                    continue
                if is_cache_access_record(cache_file):
                    continue

                cache_hash = get_cache_hash_from_remote_path(cache_file)
                mtime_ts = get_cache_entry_last_access_ts(cache_hash, cache_file)
                if mtime_ts < cutoff:
                    fs_cache.rm_file(cache_file)
                    logger.info(f"Cleaned up old cache file: {cache_file}")
                    removed += 1
                    stale_cache_hashes.add(cache_hash)
            except Exception:
                logger.warning(f"Cache cleanup error for {cache_file}", exc_info=True)

        for cache_hash in stale_cache_hashes:
            access_record_path = get_cache_access_record_path(cache_hash)
            if fs_cache.exists(access_record_path):
                try:
                    fs_cache.rm_file(access_record_path)
                    logger.info(f"Cleaned up old cache access record: {access_record_path}")
                    removed += 1
                except Exception:
                    logger.warning(
                        f"Cache cleanup error for access record {access_record_path}",
                        exc_info=True,
                    )
        if removed == 0:
            logger.info("No old files to clean up in remote cache.")
    except Exception:
        logger.exception("Cache cleanup error")
        CLEANUP_STATUSES["cache"] = "cleanup_error"
    else:
        CLEANUP_TIMESTAMPS["cache"] = datetime.now(UTC)
        CLEANUP_STATUSES["cache"] = "old_entries_removed" if removed > 0 else "no_old_entries_found"


def get_file_hash(file_path):
    """Calculate MD5 hash of a file for caching"""
    file_path = _validated_managed_path(file_path, MODULES_DIR, CONVERTED_DIR)
    with file_path.open("rb") as f:
        # Only used for caching, not security
        return hashlib.file_digest(f, lambda: hashlib.md5(usedforsecurity=False)).hexdigest()


def get_source_hash(input_path, sample_file_and_alias=None):
    """Calculate MD5 cache key for a single module or an isolated module+sample pair."""
    primary_hash = get_file_hash(input_path)
    if (
        sample_file_and_alias is not None
        and sample_file_and_alias.include_in_cache_key
        and sample_file_and_alias.sample_path.exists()
    ):
        try:
            if sample_file_and_alias.sample_path.stat().st_size > 0:
                sample_hash = get_file_hash(sample_file_and_alias.sample_path)
                return hashlib.md5(
                    f"{primary_hash}:{sample_hash}".encode(), usedforsecurity=False
                ).hexdigest()
        except FileNotFoundError:
            return primary_hash
    return primary_hash


def touch_for_lru(file_path):
    """Touch a file to update its mtime for LRU cache eviction. Silently ignores errors."""
    try:
        Path(file_path).touch()
    except Exception:
        logger.warning(f"Could not touch file for LRU update {file_path}", exc_info=True)


def _wait_for_managed_file(file_path, *, timeout_seconds=DUPLICATE_CONVERSION_WAIT_SECONDS):
    """Wait briefly for a managed local file to appear after a concurrent replace/rebuild."""
    deadline = time.monotonic() + timeout_seconds
    file_path = Path(file_path)
    while time.monotonic() < deadline:
        if file_path.exists():
            return True
        time.sleep(min(LOCAL_LOCK_POLL_SECONDS, max(0.0, deadline - time.monotonic())))
    return file_path.exists()


def _find_probed_module_by_hash(module_hash: str) -> Path | None:
    """Find a cached probed module by validated hash without constructing a hash-based path."""
    try:
        for entry in MODULES_DIR.iterdir():
            entry_name = entry.name
            if (
                entry_name.startswith("probed_")
                and len(entry_name) == len("probed_") + 32
                and entry_name[len("probed_") :] == module_hash
                and entry.is_file()
            ):
                return entry
    except OSError:
        return None

    return None


def _find_probed_pair_dir_by_hash(module_hash: str) -> Path | None:
    """Find a cached probed dual-file pair directory by validated hash."""
    expected_name = f"probed_{module_hash}.d"
    try:
        for entry in MODULES_DIR.iterdir():
            if entry.name == expected_name and entry.is_dir():
                return entry
    except OSError:
        return None
    return None


def is_cache_access_record(remote_path):
    """Return True when the remote cache path points to a sidecar access record."""
    return str(remote_path).endswith(CACHE_ACCESS_RECORD_SUFFIX)


def is_cache_access_temp_file(remote_path):
    """Return True when the remote cache path points to a temporary sidecar access record."""
    path_str = str(remote_path)
    return CACHE_ACCESS_RECORD_SUFFIX in path_str and path_str.endswith(".tmp")


def is_cache_directory(remote_path):
    """Return True when the remote cache path points to a cache subdirectory."""
    try:
        return bool(fs_cache.isdir(remote_path))
    except FileNotFoundError, OSError:
        return False
    except AttributeError:
        try:
            return fs_cache.info(remote_path).get("type") == "directory"
        except FileNotFoundError, OSError:
            return False


def get_cache_hash_from_remote_path(remote_path):
    """Extract cache hash from a remote cache path."""
    filename = str(remote_path).rsplit("/", maxsplit=1)[-1]
    if filename.endswith(CACHE_ACCESS_RECORD_SUFFIX):
        return filename.removesuffix(CACHE_ACCESS_RECORD_SUFFIX)
    return filename.rsplit(".", maxsplit=1)[0]


def get_cache_access_record_path(cache_hash):
    """Return the remote access-record path for a cache entry."""
    return f"{root_cache}/{cache_hash}{CACHE_ACCESS_RECORD_SUFFIX}"


def parse_timestamp_to_epoch(timestamp_value):
    """Parse an ISO or backend-provided timestamp into epoch seconds."""
    if isinstance(timestamp_value, str):
        try:
            return datetime.fromisoformat(timestamp_value).timestamp()
        except ValueError:
            try:
                from dateutil.parser import parse as dtparse

                return dtparse(timestamp_value).timestamp()
            except OverflowError, TypeError, ValueError:
                return 0
    if timestamp_value is None:
        return 0
    try:
        return float(timestamp_value)
    except TypeError, ValueError:
        return 0


def get_remote_path_mtime_ts(remote_path):
    """Return the remote file mtime as epoch seconds."""
    info = fs_cache.info(remote_path)
    return parse_timestamp_to_epoch(info.get("mtime") or info.get("LastModified"))


def load_cache_access_record(cache_hash):
    """Load the sidecar access record for a cache entry."""
    access_record_path = get_cache_access_record_path(cache_hash)
    try:
        with fs_cache.open(access_record_path, "r") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except FileNotFoundError:
        return None
    except OSError as exc:
        if getattr(exc, "errno", None) == ENOENT_ERRNO:
            return None
        logger.warning(f"Could not load cache access record for {cache_hash}", exc_info=True)
    except Exception:
        logger.warning(f"Could not load cache access record for {cache_hash}", exc_info=True)
    return None


def _record_cache_access_update(cache_hash: str, updated_monotonic: float) -> None:
    """Record a recent cache-access update in memory to skip redundant remote checks."""
    with CACHE_ACCESS_RECENT_LOCK:
        if (
            len(CACHE_ACCESS_RECENT_UPDATES) >= CACHE_ACCESS_RECENT_MAX_ENTRIES
            and cache_hash not in CACHE_ACCESS_RECENT_UPDATES
        ):
            oldest_hash = min(
                CACHE_ACCESS_RECENT_UPDATES,
                key=CACHE_ACCESS_RECENT_UPDATES.__getitem__,
            )
            del CACHE_ACCESS_RECENT_UPDATES[oldest_hash]
        CACHE_ACCESS_RECENT_UPDATES[cache_hash] = updated_monotonic


def _clear_cache_access_update(cache_hash: str) -> None:
    """Drop any cached in-memory access-update timestamp for a hash."""
    with CACHE_ACCESS_RECENT_LOCK:
        CACHE_ACCESS_RECENT_UPDATES.pop(cache_hash, None)


def get_cache_entry_last_access_ts(cache_hash, remote_path):
    """Return the cache entry access time, preferring the sidecar access record."""
    access_record = load_cache_access_record(cache_hash)
    if isinstance(access_record, dict):
        access_ts = parse_timestamp_to_epoch(access_record.get("last_accessed_at"))
        if access_ts > 0:
            return access_ts
    return get_remote_path_mtime_ts(remote_path)


def update_cache_access_record(cache_hash, *, force=False):
    """Best-effort write of a sidecar access record for remote-cache LRU tracking."""
    now_monotonic = time.monotonic()
    if not force and CACHE_ACCESS_UPDATE_INTERVAL_SECONDS > 0:
        with CACHE_ACCESS_RECENT_LOCK:
            last_local_update = CACHE_ACCESS_RECENT_UPDATES.get(cache_hash)
        if (
            last_local_update is not None
            and now_monotonic - last_local_update < CACHE_ACCESS_UPDATE_INTERVAL_SECONDS
        ):
            return

    temp_record_path = None
    try:
        access_record_path = get_cache_access_record_path(cache_hash)
        now = datetime.now(UTC)
        if not force:
            existing_record = load_cache_access_record(cache_hash)
            if isinstance(existing_record, dict):
                last_accessed_ts = parse_timestamp_to_epoch(existing_record.get("last_accessed_at"))
                if last_accessed_ts > 0:
                    age_seconds = now.timestamp() - last_accessed_ts
                    if age_seconds < CACHE_ACCESS_UPDATE_INTERVAL_SECONDS:
                        observed_age = max(0.0, age_seconds)
                        _record_cache_access_update(cache_hash, now_monotonic - observed_age)
                        return

        payload = json.dumps({"last_accessed_at": now.isoformat()})
        if isinstance(fs_cache, GoogleCacheFilesystem):
            # GCS object uploads are atomic on finalization, so direct overwrite avoids extra RPCs.
            with fs_cache.open(access_record_path, "w") as f:
                f.write(payload)
            _record_cache_access_update(cache_hash, now_monotonic)
            return

        temp_record_path = f"{access_record_path}.{new_unique_id()}.tmp"
        with fs_cache.open(temp_record_path, "w") as f:
            f.write(payload)
        if fs_cache.exists(access_record_path):
            try:
                fs_cache.rm_file(access_record_path)
            except FileNotFoundError:
                logger.debug(
                    "Cache access record already removed before replacement: %s",
                    access_record_path,
                )
            except OSError as exc:
                if getattr(exc, "errno", None) != ENOENT_ERRNO:
                    raise
        fs_cache.mv(temp_record_path, access_record_path)
        _record_cache_access_update(cache_hash, now_monotonic)
    except Exception:
        logger.warning(f"Could not update cache access record for {cache_hash}", exc_info=True)
    finally:
        if temp_record_path and fs_cache.exists(temp_record_path):
            try:
                fs_cache.rm_file(temp_record_path)
            except Exception:
                logger.warning(
                    f"Could not clean up temp cache access record for {cache_hash}",
                    exc_info=True,
                )


def summarize_cache_debug_times():
    """Return optional cache timing summaries for debug health output."""
    entry_times = []
    access_times = []
    try:
        for cache_file in fs_cache.glob(f"{root_cache}/*"):
            if is_cache_directory(cache_file):
                continue
            if is_cache_access_record(cache_file):
                continue
            cache_hash = get_cache_hash_from_remote_path(cache_file)
            entry_ts = get_remote_path_mtime_ts(cache_file)
            access_ts = get_cache_entry_last_access_ts(cache_hash, cache_file)
            if entry_ts > 0:
                entry_times.append(datetime.fromtimestamp(entry_ts, UTC))
            if access_ts > 0:
                access_times.append(datetime.fromtimestamp(access_ts, UTC))
    except Exception:
        logger.warning("Could not summarize cache debug times", exc_info=True)
        return {
            "oldest_entry_at": None,
            "newest_entry_at": None,
            "oldest_accessed_at": None,
            "newest_accessed_at": None,
        }

    def as_iso(value_list, fn):
        if not value_list:
            return None
        return fn(value_list).isoformat()

    return {
        "oldest_entry_at": as_iso(entry_times, min),
        "newest_entry_at": as_iso(entry_times, max),
        "oldest_accessed_at": as_iso(access_times, min),
        "newest_accessed_at": as_iso(access_times, max),
    }


def _record_flac_compression_count(flac_path: Path) -> None:
    """Increment test-only per-track FLAC compression counter when test features are enabled."""
    if is_test_features_enabled():
        with FLAC_COMPRESSION_COUNTS_LOCK:
            FLAC_COMPRESSION_COUNTS[flac_path.stem] = (
                FLAC_COMPRESSION_COUNTS.get(flac_path.stem, 0) + 1
            )


def _render_uade_to_flac_pipe(
    input_path: Path, flac_path: Path, stderr_log_path: Path
) -> str | None:
    """Stream UADE WAV output directly into FLAC without writing a temporary WAV file.

    Returns None on success or an error message string on failure.
    """
    temp_flac_output_path = flac_path.with_name(f"{flac_path.name}.{new_unique_id()}.tmp")
    pipe_started_at = time.perf_counter()
    uade_proc = None
    flac_proc = None
    try:
        uade_cmd = [UADE123_BIN, "-c", "-f", "-", str(input_path)]
        flac_cmd = [
            FLAC_BIN,
            "-5",
            "--silent",
            "-f",
            "--ignore-chunk-sizes",
            "-o",
            str(temp_flac_output_path),
            "-",
        ]
        with Path(stderr_log_path).open("wb") as stderr_log:
            uade_proc = subprocess.Popen(  # ruff:ignore[subprocess-without-shell-equals-true]
                uade_cmd,
                stdout=subprocess.PIPE,
                stderr=stderr_log,
            )
            try:
                flac_proc = subprocess.Popen(  # ruff:ignore[subprocess-without-shell-equals-true]
                    flac_cmd,
                    stdin=uade_proc.stdout,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                )
            finally:
                if uade_proc.stdout is not None:
                    uade_proc.stdout.close()

            deadline = time.monotonic() + CONVERSION_TIMEOUT_SECONDS
            _, flac_stderr = flac_proc.communicate(timeout=CONVERSION_TIMEOUT_SECONDS)
            remaining = max(0.1, deadline - time.monotonic())
            uade_rc = uade_proc.wait(timeout=remaining)

        if (
            uade_rc == 0
            and flac_proc.returncode == 0
            and temp_flac_output_path.exists()
            and temp_flac_output_path.stat().st_size > 0
        ):
            Path.replace(temp_flac_output_path, flac_path)
            _record_flac_compression_count(flac_path)
            _log_duration(
                "UADE->FLAC pipe render",
                pipe_started_at,
                input=input_path.name,
                output=flac_path.name,
            )
            return None

        if uade_rc != 0 and flac_proc.returncode == 0:
            stderr_output = _read_text_file(stderr_log_path, tail_bytes=8192)
            logger.error(f"UADE error: {stderr_output}")
            return f"Conversion failed: {stderr_output}"

        flac_err_text = (flac_stderr or b"").decode("utf-8", errors="replace").strip()
        logger.error(
            "UADE->FLAC pipe failed (uade_rc=%s, flac_rc=%s, flac_stderr=%s)",
            uade_rc,
            flac_proc.returncode,
            flac_err_text,
        )
        return f"FLAC compression failed: {flac_err_text or 'empty output'}"
    except subprocess.TimeoutExpired:
        for proc in (uade_proc, flac_proc):
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.wait()
        raise
    except OSError as exc:
        logger.error("UADE->FLAC pipe error: %s", exc)
        for proc in (uade_proc, flac_proc):
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.wait()
        return "Audio conversion failed due to an internal I/O error"
    finally:
        temp_flac_output_path.unlink(missing_ok=True)


def _normalise_archive_member(name):
    """Return safe POSIX path parts for an archive member, or None if unsafe."""
    if not name or "\x00" in name:
        return None
    normalised = posixpath.normpath(name.replace("\\", "/"))
    if normalised in ("", ".") or normalised.startswith("/"):
        return None
    parts = tuple(part for part in normalised.split("/") if part not in ("", "."))
    if not parts or ".." in parts or len(parts) > MAX_ARCHIVE_PATH_DEPTH:
        return None
    if len(parts[0]) == WINDOWS_DRIVE_PREFIX_LENGTH and parts[0][1] == ":":
        return None
    return parts


def _archive_member_is_playable(name):
    """Return whether an archive member name can identify a primary module."""
    basename = posixpath.basename(name)
    lower_basename = basename.lower()
    ext = Path(basename).suffix.lower()[1:].strip()
    prefix = lower_basename.split(".")[0].strip()
    if ext in PLAYABLE_MODULE_EXTENSIONS or prefix in PLAYABLE_MODULE_EXTENSIONS:
        return True
    return any(
        lower_basename.startswith(f"{token}.") or lower_basename.endswith(f".{token}")
        for token in _DOTTED_PLAYABLE_MODULE_EXTENSIONS
    )


def _select_archive_members(member_names):
    """Select the deterministic primary module and any required dual-file companion."""
    playable = sorted(
        (name for name in member_names if _archive_member_is_playable(name)), reverse=True
    )
    if not playable:
        return None, [], 0

    primary = playable[0]
    selected = [primary]
    basename = posixpath.basename(primary)
    _, _, sample_name, sample_suffix = get_dual_file_module_filenames(basename.casefold())
    if sample_name:
        companion_name = f"{sample_name}{sample_suffix}"
        companion = posixpath.join(posixpath.dirname(primary), companion_name)
        member_names_by_casefold = {name.casefold(): name for name in member_names}
        actual_companion = member_names_by_casefold.get(companion.casefold())
        if actual_companion:
            selected.append(actual_companion)
    return primary, selected, len(playable)


def _archive_target(extract_dir, member_name):
    """Resolve an already-validated archive member below the extraction directory."""
    parts = _normalise_archive_member(member_name)
    if parts is None:
        raise ArchiveValidationError("unsafe archive member path")
    target = extract_dir.joinpath(*parts)
    try:
        target.resolve(strict=False).relative_to(extract_dir.resolve(strict=False))
    except ValueError:
        raise ArchiveValidationError(
            "archive member resolves outside extraction directory"
        ) from None
    return target


def _archive_surrogate_name(member_name, extraction_id):
    """Return the safe extracted filename used internally for an archive member."""
    parts = _normalise_archive_member(member_name)
    if parts is None:
        raise ArchiveValidationError("unsafe archive member path")

    safe_name = _safe_client_filename(parts[-1])
    folded_name = safe_name.casefold()
    for suffix in _DUAL_FILE_SUFFIXES:
        suffix_marker = f".{suffix}"
        if folded_name.endswith(suffix_marker):
            stem = safe_name[: -len(suffix_marker)]
            return _module_storage_filename(stem, f"{extraction_id}{suffix_marker}")
        if folded_name.startswith(f"{suffix}."):
            prefix, remainder = safe_name.split(".", maxsplit=1)
            return _module_storage_filename(f"{prefix}.{remainder}", extraction_id)

    return _module_storage_filename(safe_name, extraction_id)


def _archive_output_target(extract_dir, member_name, extraction_id):
    """Return the flat, surrogate-named output path for an extracted member."""
    return extract_dir / _archive_surrogate_name(member_name, extraction_id)


def _validate_archive_output_names(member_names, extraction_id):
    """Reject selected members whose sanitized basenames would collide."""
    output_names = [
        _archive_output_target(Path(), name, extraction_id).name for name in member_names
    ]
    if len(output_names) != len(set(output_names)):
        raise ArchiveValidationError("archive members have colliding sanitized filenames")


def _detect_archive_type(file_path) -> str | None:
    """Detect whether a file is an LHA or ZIP archive in a single header read."""
    try:
        with Path(file_path).open("rb") as f:
            header = f.read(20)
        if len(header) >= LHA_HEADER_MIN_BYTES and header[2:5] in (b"-lh", b"-lz"):
            return "LHA"
        if header[:2] == b"PK":
            return "ZIP"
        return None
    except OSError, TypeError:
        return None


def _get_cached_archive_resolution(archive_hash: str) -> tuple[str, str] | None:
    """Return a cached (inner_module_hash, logical_filename) mapping for an archive."""
    with ARCHIVE_RESOLUTION_LOCK:
        return ARCHIVE_RESOLUTION_CACHE.get(archive_hash)


def _record_cached_archive_resolution(
    archive_hash: str,
    inner_module_hash: str,
    logical_filename: str,
) -> None:
    """Cache an archive-to-module mapping in memory, evicting the oldest entry at capacity."""
    with ARCHIVE_RESOLUTION_LOCK:
        if (
            len(ARCHIVE_RESOLUTION_CACHE) >= ARCHIVE_RESOLUTION_CACHE_MAX_ENTRIES
            and archive_hash not in ARCHIVE_RESOLUTION_CACHE
        ):
            oldest_key = next(iter(ARCHIVE_RESOLUTION_CACHE))
            del ARCHIVE_RESOLUTION_CACHE[oldest_key]
        ARCHIVE_RESOLUTION_CACHE.pop(archive_hash, None)
        ARCHIVE_RESOLUTION_CACHE[archive_hash] = (inner_module_hash, logical_filename)


def _list_lha_members(lha_path):
    """List LHA members and their declared sizes without extracting them."""
    result = subprocess.run(  # ruff:ignore[subprocess-without-shell-equals-true]
        [LHA_BIN, "l", str(lha_path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if result.returncode != 0:
        logger.error("LHA listing error: %s", result.stderr)
        raise ArchiveValidationError("LHA listing failed")

    members = {}
    for line in result.stdout.splitlines():
        match = next((pattern.match(line) for pattern in _LHA_LISTING_PATTERNS), None)
        if match:
            size = int(match.group(1))
            name = match.group(2).strip()
        else:
            fields = line.split()
            if not (
                len(fields) >= LHA_GENERIC_LISTING_MIN_FIELDS
                and fields[0].startswith("[")
                and fields[0].endswith("]")
                and fields[2].endswith("%")
                and fields[4].isdigit()
                and fields[5].isdigit()
            ):
                continue
            size = int(fields[1])
            name = " ".join(fields[6:]).strip()
        if _normalise_archive_member(name) is None:
            raise ArchiveValidationError("unsafe LHA member path")
        members[name] = size
    if not members:
        raise ArchiveValidationError("LHA archive contains no readable members")
    return members


def _validate_archive_members(members):
    """Validate archive member count and declared expansion limits."""
    if len(members) > MAX_ARCHIVE_MEMBERS:
        raise ArchiveValidationError("archive contains too many members")
    total_size = 0
    for name, size in members.items():
        if _normalise_archive_member(name) is None:
            raise ArchiveValidationError("unsafe archive member path")
        if size < 0 or size > MAX_ARCHIVE_MEMBER_SIZE:
            raise ArchiveValidationError("archive member exceeds the maximum allowed size")
        total_size += size
        if total_size > MAX_ARCHIVE_TOTAL_SIZE:
            raise ArchiveValidationError("archive exceeds the maximum allowed extracted size")


def extract_lha(lha_path, extract_dir):
    """
    Extract LHA archive and return first music file found

    Returns: (success, error_message, music_file_path or None, client_fault, logical_name)
    """
    try:
        members = _list_lha_members(lha_path)
        _validate_archive_members(members)
        primary, selected, count = _select_archive_members(tuple(members))
        if not primary:
            logger.warning("Rejected LHA archive with no playable module: %s", lha_path.name)
            return False, "No music files found in LHA archive", None, True, None
        extraction_id = new_unique_id()
        _validate_archive_output_names(selected, extraction_id)
        if any(char in member_name for member_name in selected for char in "*?"):
            raise ArchiveValidationError(
                "LHA archive member contains unsupported wildcard characters"
            )

        extract_dir.mkdir(parents=True, exist_ok=True)
        cmd = [LHA_BIN, "x", str(lha_path), *selected]
        result = subprocess.run(  # ruff:ignore[subprocess-without-shell-equals-true]
            cmd, capture_output=True, text=True, check=False, timeout=30, cwd=str(extract_dir)
        )

        if result.returncode != 0:
            logger.error(f"LHA extraction error: {result.stderr}")
            return False, "LHA extraction failed", None, False, None

        for member_name in selected:
            source = _archive_target(extract_dir, member_name)
            target = _archive_output_target(extract_dir, member_name, extraction_id)
            if not source.is_file() or source.is_symlink():
                logger.warning(
                    "Rejected LHA archive because selected member was not extracted safely: %s",
                    lha_path.name,
                )
                return (
                    False,
                    "Selected music file was not extracted from LHA archive",
                    None,
                    False,
                    None,
                )
            if source != target:
                source.replace(target)

        music_file = _archive_output_target(extract_dir, primary, extraction_id)

        logger.info(
            "Extracted selected LHA module, found %s candidate(s), using: %s", count, primary
        )
        return True, None, music_file, False, _safe_client_filename(Path(primary).name)

    except subprocess.TimeoutExpired:
        return False, "LHA extraction timeout", None, False, None
    except ArchiveValidationError as exc:
        logger.warning("Rejected LHA archive: %s", exc)
        return False, str(exc), None, True, None
    except Exception:
        logger.exception("LHA extraction exception")
        return False, "LHA extraction failed", None, False, None


def extract_zip(zip_path, extract_dir):
    """
    Extract ZIP archive and return first music file found

    Returns: (success, error_message, music_file_path or None, client_fault, logical_name)
    """
    try:
        with zipfile.ZipFile(zip_path, "r") as zip_ref:
            infos = {}
            for info in zip_ref.infolist():
                if info.is_dir():
                    continue
                if (info.external_attr >> 16) & ZIP_FILE_TYPE_MASK == ZIP_SYMLINK_TYPE:
                    raise ArchiveValidationError("ZIP archive contains a symbolic link")
                infos[info.filename] = info.file_size
            _validate_archive_members(infos)
            primary, selected, count = _select_archive_members(tuple(infos))
            if not primary:
                logger.warning("Rejected ZIP archive with no playable module: %s", zip_path.name)
                return False, "No music files found in ZIP archive", None, True, None
            extraction_id = new_unique_id()
            _validate_archive_output_names(selected, extraction_id)

            extract_dir.mkdir(parents=True, exist_ok=True)
            for member_name in selected:
                target = _archive_output_target(extract_dir, member_name, extraction_id)
                with zip_ref.open(member_name, "r") as source, target.open("wb") as destination:
                    shutil.copyfileobj(source, destination, length=1024 * 1024)

        music_file = _archive_output_target(extract_dir, primary, extraction_id)
        if not music_file.is_file():
            logger.warning(
                "Rejected ZIP archive because selected module was not extracted: %s", zip_path.name
            )
            return False, "No music files found in ZIP archive", None, True, None

        logger.info(
            "Extracted selected ZIP module, found %s candidate(s), using: %s", count, primary
        )
        return True, None, music_file, False, _safe_client_filename(Path(primary).name)

    except zipfile.BadZipFile:
        return False, "ZIP extraction failed: Bad ZIP file", None, True, None
    except ArchiveValidationError as exc:
        logger.warning("Rejected ZIP archive: %s", exc)
        return False, str(exc), None, True, None
    except Exception:
        logger.exception("ZIP extraction exception")
        return False, "ZIP extraction failed", None, False, None


def save_to_cache(cache_hash, file, ext):
    """Save a converted file and metadata to remote cache (WAV or FLAC)."""
    cache_file_remote = f"{root_cache}/{cache_hash}{ext}"
    temp_file_remote = f"{cache_file_remote}.{new_unique_id()}.tmp"
    if not fs_cache.exists(cache_file_remote):
        with Path(file).open("rb") as src, fs_cache.open(temp_file_remote, "wb") as dst:
            shutil.copyfileobj(src, dst, length=1024 * 1024)  # 1MB buffer
        # Atomic move to final name
        fs_cache.mv(temp_file_remote, cache_file_remote)
        logger.info(f"Cached conversion to remote: {cache_hash}{ext}")

    # Save metadata to remote cache if local file exists
    metadata_file_local = CONVERTED_DIR / f"{cache_hash}.json"
    if metadata_file_local.exists():
        # copy to remote cache
        cache_file_remote = f"{root_cache}/{cache_hash}.json"
        temp_file_remote = f"{cache_file_remote}.{new_unique_id()}.tmp"

        if not fs_cache.exists(cache_file_remote):
            with (
                Path(metadata_file_local).open("rb") as src,
                fs_cache.open(temp_file_remote, "wb") as dst,
            ):
                shutil.copyfileobj(src, dst, length=1024 * 1024)  # 1MB buffer
            # Atomic move to final remote name
            fs_cache.mv(temp_file_remote, cache_file_remote)
            logger.info(f"Cached metadata to remote: {cache_hash}.json")

    update_cache_access_record(cache_hash, force=True)


def fetch_cached_file(cache_hash, *, load_metadata=True):
    """
    Check if a converted FLAC file exists in remote cache.
    If found, copy to local and return local path with metadata.

    Returns:
        tuple: (cache_file_path, metadata) where metadata contains subsongs and
               subsong_durations, or (None, None) if not found
    """
    ext = ".flac"
    cache_file_remote = f"{root_cache}/{cache_hash}{ext}"
    cache_file_local = CONVERTED_DIR / f"{cache_hash}{ext}"
    temp_file_local = cache_file_local.with_name(f"{cache_file_local.name}.{new_unique_id()}.tmp")
    try:
        remote_info = fs_cache.info(cache_file_remote)
    except FileNotFoundError:
        return None, None
    remote_size = int(remote_info.get("size", 0))
    if cache_file_local.exists() and cache_file_local.stat().st_size == remote_size:
        logger.info(f"Cache hit ({ext[1:].upper()}): {cache_hash} already exists locally")
        # Touch file to extend its cleanup interval (LRU-aware caching)
        touch_for_lru(cache_file_local)
        update_cache_access_record(cache_hash)
        metadata = load_metadata_cache(cache_hash) if load_metadata else None
        return cache_file_local, metadata
    # Ensure local cache directory exists
    cache_dir_local = cache_file_local.parent
    cache_dir_local.mkdir(parents=True, exist_ok=True)
    # Copy from remote cache to local temp file, then move atomically
    with (
        fs_cache.open(cache_file_remote, "rb") as src,
        Path(temp_file_local).open("wb") as dst,
    ):
        shutil.copyfileobj(src, dst, length=1024 * 1024)  # 1MB buffer
    Path.replace(temp_file_local, cache_file_local)
    logger.info(f"Cache hit ({ext[1:].upper()}): {cache_hash} from remote cache")
    # Touch file to extend its cleanup interval (LRU-aware caching)
    touch_for_lru(cache_file_local)
    update_cache_access_record(cache_hash)
    metadata = load_metadata_cache(cache_hash) if load_metadata else None
    return cache_file_local, metadata


def detect_module_metadata(input_path):
    """
    Detect module metadata using uade123 -g

    Returns a ModuleMetadataResult with detected module fields.
    """
    metadata_started_at = time.perf_counter()
    try:
        cmd = [UADE123_BIN, "-g", str(input_path)]
        # Use encoding='latin1' to avoid decode errors with non-UTF-8 bytes in output
        result = subprocess.run(  # ruff:ignore[subprocess-without-shell-equals-true]
            cmd, capture_output=True, text=True, check=False, timeout=5, encoding="latin1"
        )
        if result.returncode != 0:
            logger.warning(
                "UADE metadata detection rejected unsupported or invalid module "
                "(input=%s, stderr=%s)",
                input_path,
                result.stderr.strip(),
            )
            return _metadata_failure()

        metadata_success = False
        module_name = None
        module_format = None
        player_format = "Module"  # Default player format
        subsongs = 1

        # Parse output to extract metadata
        # Example uade123 output:
        # formatname: type: Protracker
        # modulename: space_debris
        # playername: Protracker and family
        # subsongs: cur 1 min 1 max 1
        for line in result.stdout.splitlines():
            if line.startswith("modulename:"):
                module_name = line.split(":", 1)[1].strip()
            elif line.startswith("formatname:"):
                module_format = line.split(":", 1)[1].strip()
                # Remove 'type:' prefix if present
                module_format = module_format.replace("type:", "", 1).strip()
            elif line.startswith("playername:"):
                player_format = line.split(":", 1)[1].strip()
                metadata_success = True  # A player was explicitly found
            elif line.startswith("subsongs:"):
                # Parse "subsongs: cur 1 min 1 max 1" to get subsong count
                # Extract min and max values to calculate count
                parts = line.split()
                min_val = None
                max_val = None
                for i, part in enumerate(parts):
                    if part == "min" and i + 1 < len(parts):
                        try:
                            min_val = int(parts[i + 1])
                        except ValueError:
                            logger.warning(f"Failed to parse subsong value: {parts[i + 1]}")
                    elif part == "max" and i + 1 < len(parts):
                        try:
                            max_val = int(parts[i + 1])
                        except ValueError:
                            logger.warning(f"Failed to parse subsong value: {parts[i + 1]}")
                # Calculate subsongs: max - min + 1
                if min_val is not None and max_val is not None:
                    subsongs = max_val - min_val + 1
                else:
                    subsongs = 1  # Fallback if not found

        # Check for 'uade:is_custom': True in output
        if "'uade:is_custom': True" in result.stdout:
            player_format = "Custom"
            metadata_success = True  # Custom module also means metadata was successful
            if not module_format:
                module_format = "Custom"

        logger.info(
            f"Detected: metadata_success={metadata_success}, modulename={module_name}, "
            f"moduleformat={module_format}, player={player_format}, subsongs={subsongs}"
        )
        _log_duration(
            "UADE metadata detection",
            metadata_started_at,
            input=input_path.name,
            subsongs=subsongs,
        )
        return ModuleMetadataResult(
            success=metadata_success,
            module_name=module_name,
            module_format=module_format,
            player_format=player_format,
            subsongs=subsongs,
        )

    except subprocess.TimeoutExpired:
        logger.warning(f"Detect metadata timeout (5 seconds exceeded) for file: {input_path}")
        return _metadata_failure()
    except Exception:
        logger.warning("Could not detect metadata", exc_info=True)
        return _metadata_failure()


def parse_subsong_durations(uade_output, subsong_count):
    """
    Parse UADE stdout/stderr output to extract per-subsong durations.
    Only extracts duration information for modules with more than 1 subsong.

    Args:
        uade_output (str): UADE conversion output (stderr)
        subsong_count (int): Expected number of subsongs from metadata detection

    Returns:
        tuple: (duration_list, error)
            - duration_list: list[float] ordered durations, empty if single subsong
            - error: None on success, error message string on failure
    """
    # Skip parsing for single subsong modules
    if subsong_count <= 1:
        return [], None

    # Parse durations for multiple subsongs
    durations = {}
    time_pattern = re.compile(r"Playing time position (\d+(?:\.\d+)?)s in subsong (\d+)")

    for line in uade_output.splitlines():
        time_match = time_pattern.search(line)
        if time_match:
            time_sec = float(time_match.group(1))
            subsong_index = int(time_match.group(2))
            durations[subsong_index] = time_sec

    # Construct ordered list of durations
    duration_list = [durations.get(idx, 0.0) for idx in range(subsong_count)]

    # Validate that parsed count matches expected count
    if len(duration_list) != subsong_count:
        return [], f"Subsong count mismatch: expected {subsong_count}, got {len(duration_list)}"

    return duration_list, None


def _read_text_file(path, *, tail_bytes=None, encoding="latin1"):
    """Read a text file with optional tail truncation for large subprocess logs."""
    file_path = Path(path)
    if not file_path.exists():
        return ""

    with file_path.open("rb") as handle:
        if tail_bytes is not None:
            handle.seek(0, os.SEEK_END)
            file_size = handle.tell()
            handle.seek(max(0, file_size - tail_bytes))
        return handle.read().decode(encoding, errors="replace")


def save_metadata(cache_hash, metadata):
    """
    Save metadata JSON to local disk first, then copy to remote cache
    (same pattern as audio files)
    """
    try:
        # Save to local disk
        metadata_file_local = CONVERTED_DIR / f"{cache_hash}.json"
        temp_file_local = metadata_file_local.with_name(
            f"{metadata_file_local.name}.{new_unique_id()}.tmp"
        )

        metadata_json = json.dumps(metadata)
        with Path(temp_file_local).open("w") as f:
            f.write(metadata_json)

        # Atomic move to final local name
        Path.replace(temp_file_local, metadata_file_local)
        logger.info(f"Saved metadata to local: {cache_hash}.json")

    except Exception:
        logger.warning("Could not save metadata", exc_info=True)


def load_metadata_cache(cache_hash):
    """Load metadata JSON from local disk first, fallback to remote cache if not found locally"""
    try:
        # Try local disk first
        metadata_file_local = CONVERTED_DIR / f"{cache_hash}.json"
        if metadata_file_local.exists():
            with Path(metadata_file_local).open() as f:
                metadata = json.load(f)
            logger.info(f"Loaded metadata from local: {cache_hash}.json")
            # Touch file to extend its cleanup interval (LRU-aware caching)
            touch_for_lru(metadata_file_local)
            update_cache_access_record(cache_hash)
            return metadata

        # Fallback to remote cache if not found locally
        metadata_file_remote = f"{root_cache}/{cache_hash}.json"
        try:
            with fs_cache.open(metadata_file_remote, "r") as f:
                metadata = json.load(f)
        except FileNotFoundError:
            return None
        logger.info(f"Loaded metadata from remote cache: {cache_hash}.json")
        update_cache_access_record(cache_hash)

        # Save to local disk for future access
        temp_file_local = metadata_file_local.with_name(
            f"{metadata_file_local.name}.{new_unique_id()}.tmp"
        )
        metadata_json = json.dumps(metadata)
        with Path(temp_file_local).open("w") as f:
            f.write(metadata_json)
        Path.replace(temp_file_local, metadata_file_local)
        logger.info(f"Cached metadata to local: {cache_hash}.json")
        # Touch file to extend its cleanup interval (LRU-aware caching)
        touch_for_lru(metadata_file_local)

        return metadata
    except Exception:
        logger.warning("Could not load metadata cache", exc_info=True)
    return None


def _write_lock_metadata(lock_path):
    """Persist basic owner metadata for a file-based lock."""
    try:
        lock_path = _validated_conversion_lock_path(lock_path)
        payload = {
            "pid": os.getpid(),
            "hostname": socket.gethostname(),
            "created_at": time.time(),
        }
        if isinstance(lock_path, Path):
            lock_path.write_text(json.dumps(payload), encoding="utf-8")
        else:
            with fs_cache.open(lock_path, "w") as f:
                f.write(json.dumps(payload))
    except Exception:
        logger.warning(f"Could not write lock metadata for {_lock_name(lock_path)}", exc_info=True)


def _read_lock_metadata(lock_path):
    """Return parsed lock metadata when present."""
    try:
        lock_path = _validated_conversion_lock_path(lock_path)
        if isinstance(lock_path, Path):
            metadata = json.loads(lock_path.read_text(encoding="utf-8"))
        else:
            with fs_cache.open(lock_path, "r") as f:
                metadata = json.load(f)
    except OSError, TypeError, ValueError:
        return None
    if isinstance(metadata, dict):
        return metadata
    return None


def _pid_is_alive(pid):
    """Best-effort same-host liveness check for a lock owner PID."""
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _lock_name(lock_path):
    """Return a human-readable name for local or remote lock references."""
    if isinstance(lock_path, Path):
        return lock_path.name
    return posixpath.basename(str(lock_path))


def _validated_local_conversion_lock_path(lock_path):
    """Validate and normalize a local conversion lock path."""
    if CONVERSION_LOCKS_ROOT_LOCAL is None:
        raise ValueError("Local conversion locks are not enabled")

    normalized_path_text = os.path.normpath(os.fspath(lock_path))
    normalized_root_text = os.path.normpath(os.fspath(CONVERSION_LOCKS_ROOT_LOCAL))
    normalized_path_for_compare = os.path.normcase(normalized_path_text)
    normalized_root_for_compare = os.path.normcase(normalized_root_text)
    if not Path(normalized_path_text).is_absolute():
        raise ValueError("Invalid conversion lock path")
    try:
        common_root = os.path.commonpath([normalized_root_for_compare, normalized_path_for_compare])
    except ValueError as exc:
        raise ValueError("Invalid conversion lock path") from exc
    if common_root != normalized_root_for_compare:
        raise ValueError("Invalid conversion lock path")

    normalized_path = Path(normalized_path_text)
    if normalized_path.suffix != ".lock" or not _MD5_HEX_RE.fullmatch(normalized_path.stem):
        raise ValueError("Invalid conversion lock filename")
    return normalized_path


def _validated_remote_conversion_lock_path(lock_path):
    """Validate and normalize a remote conversion lock path."""
    if not isinstance(lock_path, str):
        raise TypeError("Invalid conversion lock path type")

    normalized_remote_path = posixpath.normpath(lock_path)
    expected_prefix = f"{CONVERSION_LOCKS_ROOT_REMOTE}/"
    if not normalized_remote_path.startswith(expected_prefix):
        raise ValueError("Invalid conversion lock path")
    filename = posixpath.basename(normalized_remote_path)
    stem, suffix = posixpath.splitext(filename)
    if suffix != ".lock" or not _MD5_HEX_RE.fullmatch(stem):
        raise ValueError("Invalid conversion lock filename")
    return normalized_remote_path


def _validated_conversion_lock_path(lock_path):
    """Validate and normalize a conversion lock reference before filesystem use."""
    if isinstance(lock_path, Path):
        return _validated_local_conversion_lock_path(lock_path)
    return _validated_remote_conversion_lock_path(lock_path)


def _lock_exists(lock_path):
    """Check whether a local or remote lock exists."""
    lock_path = _validated_conversion_lock_path(lock_path)
    if isinstance(lock_path, Path):
        return lock_path.exists()
    return fs_cache.exists(lock_path)


def _lock_touch_exclusive(lock_path):
    """Create a local or remote lock atomically when possible."""
    lock_path = _validated_conversion_lock_path(lock_path)
    if isinstance(lock_path, Path):
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        lock_path.touch(exist_ok=False)
        return

    # Object stores do not need directory markers.  Use the backend's
    # generation precondition instead of gcsfs' experimental ``open("xb")``
    # mode so distributed conversion locks are created atomically on GCS.
    fs_cache.pipe_file(lock_path, b"", if_generation_match=0)


def _lock_unlink(lock_path):
    """Remove a local or remote lock if present."""
    lock_path = _validated_conversion_lock_path(lock_path)
    if isinstance(lock_path, Path):
        lock_path.unlink(missing_ok=True)
        return
    if fs_cache.exists(lock_path):
        fs_cache.rm_file(lock_path)


def _lock_age_seconds(lock_path, metadata=None):
    """Return lock age in seconds using metadata first, then mtime."""
    lock_path = _validated_conversion_lock_path(lock_path)
    metadata = metadata or {}
    created_at = metadata.get("created_at")
    if isinstance(created_at, (int, float)):
        return time.time() - float(created_at)

    if isinstance(lock_path, Path):
        return time.time() - lock_path.stat().st_mtime

    info = fs_cache.info(lock_path)
    mtime_ts = parse_timestamp_to_epoch(
        info.get("mtime") or info.get("LastModified") or info.get("updated") or info.get("created")
    )
    if mtime_ts is None:
        return 0
    return time.time() - mtime_ts


def _conversion_lock_filename(cache_hash):
    """Build a safe shared lock filename from a validated cache hash."""
    if not isinstance(cache_hash, str):
        raise TypeError("Invalid cache hash for conversion lock")
    sanitized_cache_hash = secure_filename(cache_hash).lower()
    if not _MD5_HEX_RE.fullmatch(sanitized_cache_hash):
        raise ValueError("Invalid cache hash for conversion lock")
    return f"{sanitized_cache_hash}.lock"


def get_conversion_lock_path(cache_hash):
    """Return the shared per-hash conversion lock reference."""
    filename = _conversion_lock_filename(cache_hash)
    if CONVERSION_LOCKS_ROOT_LOCAL is not None:
        return CONVERSION_LOCKS_ROOT_LOCAL / filename
    return f"{CONVERSION_LOCKS_ROOT_REMOTE}/{filename}"


@dataclass(slots=True)
class ConversionResult:
    """Structured result returned by process_audio_conversion()."""

    success: bool
    error: str | None
    final_file: Path | None
    player_format: str | None
    module_name: str | None
    module_format: str | None
    subsongs: int
    cached: bool
    cache_hash: str | None
    duration_list: list[float] = field(default_factory=list)


@dataclass(slots=True)
class ModuleMetadataResult:
    """Structured result for module metadata detection/cache lookup."""

    success: bool
    module_name: str | None
    module_format: str | None
    player_format: str | None
    subsongs: int


@dataclass(slots=True)
class SampleFileAndAlias:
    """Pair a downloaded sample cache file with its module-side alias.

    `sample_path` holds the sample artifact keyed by the *sample* URL hash (stable cache key).
    `sample_alias_path` is the alias/symlink keyed by the *module* URL hash.
    UADE actually opens symlink to `sample_path` via :func:`ensure_sample_alias`.

    `paths()` returns `(sample_path, sample_alias_path)` so callers process
    the real file before the alias.
    """

    sample_path: Path
    sample_alias_path: Path
    include_in_cache_key: bool = False

    def paths(self) -> tuple[Path, Path]:
        return (self.sample_path, self.sample_alias_path)


def _conversion_failure(
    error,
    *,
    player_format=None,
    module_name=None,
    module_format=None,
    subsongs=0,
    cache_hash=None,
):
    """Build a failed conversion result with the standard shared fields."""
    return ConversionResult(
        success=False,
        error=error,
        final_file=None,
        player_format=player_format,
        module_name=module_name,
        module_format=module_format,
        subsongs=subsongs,
        cached=False,
        cache_hash=cache_hash,
    )


def _conversion_success(
    final_file,
    *,
    player_format,
    module_name,
    module_format,
    subsongs,
    cached,
    cache_hash,
    duration_list=None,
):
    """Build a successful conversion result with consistent field names."""
    return ConversionResult(
        success=True,
        error=None,
        final_file=final_file,
        player_format=player_format,
        module_name=module_name,
        module_format=module_format,
        subsongs=subsongs,
        cached=cached,
        cache_hash=cache_hash,
        duration_list=duration_list or [],
    )


def _metadata_failure():
    """Return the standard failed metadata result."""
    return ModuleMetadataResult(
        success=False,
        module_name=None,
        module_format=None,
        player_format=None,
        subsongs=0,
    )


def _metadata_success(*, module_name, module_format, player_format, subsongs):
    """Return the standard successful metadata result."""
    return ModuleMetadataResult(
        success=True,
        module_name=module_name,
        module_format=module_format,
        player_format=player_format,
        subsongs=subsongs,
    )


def _cached_conversion_result(
    cache_hash,
    *,
    player_format,
    module_name,
    module_format,
    subsongs,
    cached_metadata=None,
):
    """Return a cached conversion result when the remote/local cache already has the artifact."""
    cached_file, metadata = fetch_cached_file(
        cache_hash,
        load_metadata=cached_metadata is None,
    )
    if not (cached_file and cached_file.exists()):
        return None

    resolved_metadata = cached_metadata if cached_metadata is not None else metadata
    duration_list = resolved_metadata.get("subsong_durations", []) if resolved_metadata else []
    return _conversion_success(
        cached_file,
        player_format=player_format,
        module_name=module_name,
        module_format=module_format,
        subsongs=subsongs,
        cached=True,
        cache_hash=cache_hash,
        duration_list=duration_list,
    )


def _processing_conversion_failure(
    *,
    player_format,
    module_name,
    module_format,
    subsongs,
    cache_hash,
):
    """Return the standard short-wait duplicate-conversion failure result."""
    return _conversion_failure(
        "Conversion in progress.",
        player_format=player_format,
        module_name=module_name,
        module_format=module_format,
        subsongs=subsongs,
        cache_hash=cache_hash,
    )


def _clear_stale_conversion_lock(lock_path):
    """Remove a stale conversion lock if it has clearly expired."""
    try:
        metadata = _read_lock_metadata(lock_path) or {}
        age_seconds = _lock_age_seconds(lock_path, metadata=metadata)
    except FileNotFoundError:
        return False
    except OSError, TypeError, ValueError:
        return False

    if age_seconds <= CONVERSION_TIMEOUT_SECONDS:
        return False

    lock_hostname = metadata.get("hostname")
    lock_pid = metadata.get("pid")
    local_hostname = socket.gethostname()

    if lock_hostname == local_hostname and isinstance(lock_pid, int) and _pid_is_alive(lock_pid):
        logger.info(
            f"Conversion lock exceeded timeout but owner pid {lock_pid} is still alive: "
            f"{_lock_name(lock_path)}"
        )
        return False

    try:
        _lock_unlink(lock_path)
        logger.warning(
            f"Removed stale conversion lock after {age_seconds:.1f}s: {_lock_name(lock_path)}"
        )
        return True
    except OSError, TypeError, ValueError:
        logger.warning(f"Could not remove stale conversion lock: {_lock_name(lock_path)}")
        return False


def wait_for_conversion(
    cache_hash,
    lock_path,
    player_format,
    module_name,
    module_format,
    subsongs,
    *,
    wait_started_at=None,
):
    """Wait briefly for an in-flight same-hash conversion to complete."""
    logger.info(f"Conversion for {cache_hash} is in progress, waiting...")
    poll_interval = (
        LOCAL_LOCK_POLL_SECONDS
        if CONVERSION_LOCKS_ROOT_LOCAL is not None
        else CONVERSION_LOCK_POLL_SECONDS
    )
    deadline = time.monotonic() + DUPLICATE_CONVERSION_WAIT_SECONDS
    while True:
        if not _lock_exists(lock_path):
            result = _cached_conversion_result(
                cache_hash,
                player_format=player_format,
                module_name=module_name,
                module_format=module_format,
                subsongs=subsongs,
            )
            if result:
                logger.info(f"Conversion for {cache_hash} completed by another thread.")
                if wait_started_at is not None:
                    _log_duration(
                        "Conversion lock wait",
                        wait_started_at,
                        cache_hash=cache_hash,
                        status="completed",
                    )
                return result
            logger.warning(
                f"Conversion lock for {cache_hash} cleared but no cached artifact was found."
            )
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(poll_interval, remaining))
    logger.info(
        f"Conversion for {cache_hash} is still in progress after "
        f"{DUPLICATE_CONVERSION_WAIT_SECONDS}s; returning processing response."
    )
    if wait_started_at is not None:
        _log_duration(
            "Conversion lock wait",
            wait_started_at,
            cache_hash=cache_hash,
            status="processing",
        )
    return None


def _resolve_inflight_conversion(
    cache_hash,
    lock_path,
    *,
    player_format,
    module_name,
    module_format,
    subsongs,
):
    """Handle a duplicate same-hash conversion by stale-lock cleanup plus short wait."""
    if _lock_exists(lock_path):
        _clear_stale_conversion_lock(lock_path)

    if not _lock_exists(lock_path):
        return None

    lock_wait_started_at = time.perf_counter()
    result = wait_for_conversion(
        cache_hash,
        lock_path,
        player_format,
        module_name,
        module_format,
        subsongs,
        wait_started_at=lock_wait_started_at,
    )
    if result:
        return result

    logger.info(f"Returning processing state for duplicate conversion request: {cache_hash}")
    return _processing_conversion_failure(
        player_format=player_format,
        module_name=module_name,
        module_format=module_format,
        subsongs=subsongs,
        cache_hash=cache_hash,
    )


@contextmanager
def _acquire_conversion_lock(lock_path):
    """Acquire the shared per-hash conversion lock and release it automatically."""
    _lock_touch_exclusive(lock_path)
    try:
        _write_lock_metadata(lock_path)
        yield
    finally:
        _lock_unlink(lock_path)


@contextmanager
def _acquire_conversion_semaphore(cache_hash, *, timeout_seconds):
    """Acquire the global conversion semaphore with timing and automatic release."""
    semaphore_wait_started_at = time.perf_counter()
    acquired = GLOBAL_CONVERSION_SEMAPHORE.acquire(timeout=timeout_seconds)
    _log_duration(
        "Conversion semaphore wait",
        semaphore_wait_started_at,
        cache_hash=cache_hash,
        acquired=acquired,
    )
    try:
        yield acquired
    finally:
        if acquired:
            GLOBAL_CONVERSION_SEMAPHORE.release()


def process_audio_conversion(
    input_path,
    *,
    sample_file_and_alias=None,
    preserve_primary_on_failure=False,
    _retried_missing_input=False,
):
    """
    Convert a module directly to canonical FLAC via a UADE -> FLAC pipe.

    This function participates in both a global conversion semaphore and a
    per-hash file lock. The semaphore caps heavy UADE/FLAC work at
    MAX_CONCURRENT_CONVERSIONS across the current process, while the file lock
    prevents duplicate work for the same module hash across threads/processes.

    Args:
        input_path (Path): Path to the module file to convert.
        sample_file_and_alias (SampleFileAndAlias | None): Optional sample file
                             and alias paths to clean up if metadata detection fails.

    Returns:
        ConversionResult containing success/error state, the converted file path,
        detected metadata, cache status, cache hash, and per-subsong durations.

    Failure modes:
        Returns a failed ConversionResult on error. If the global conversion slot
        is not acquired within CONVERSION_TIMEOUT_SECONDS, the error field is
        "Timeout waiting for global conversion slot.". If another request already
        owns the same per-hash lock and the artifact is still not ready after
        DUPLICATE_CONVERSION_WAIT_SECONDS, the error field becomes
        "Conversion in progress." so callers can return a retryable response
        instead of holding the request open.
    """
    # Hold metadata to return to the caller, even if conversion fails.
    metadata = _metadata_failure()
    cache_hash = None

    overall_started_at = time.perf_counter()
    try:
        input_path = Path(input_path)
        if not input_path.exists() and not _wait_for_managed_file(input_path):
            return _conversion_failure("File not found: source module not available yet")

        # Defensive: Restrict input_path to MODULES_DIR
        input_resolved = input_path.resolve()
        if not (input_resolved.is_relative_to(MODULES_DIR.resolve())):
            logger.error("Aborting: attempted read outside allowed directories")
            return _conversion_failure(
                "Illegal input file path",
                player_format=metadata.player_format,
                module_name=metadata.module_name,
                module_format=metadata.module_format,
                subsongs=metadata.subsongs,
                cache_hash=cache_hash,
            )

        metadata, cache_hash, cached_metadata = detect_cached_module_metadata(
            input_resolved,
            sample_file_and_alias=sample_file_and_alias,
            preserve_on_failure=preserve_primary_on_failure,
        )
        if not metadata.success:
            return _conversion_failure(
                INVALID_MODULE_ERROR,
                player_format=metadata.player_format,
                module_name=metadata.module_name,
                module_format=metadata.module_format,
                subsongs=metadata.subsongs,
                cache_hash=cache_hash,
            )

        flac_output = CONVERTED_DIR / f"{cache_hash}.flac"
        lock_path = get_conversion_lock_path(cache_hash)
        stderr_log_path = flac_output.with_name(f"{flac_output.name}.{new_unique_id()}.stderr")

        # Check remote cache first (before acquiring lock)
        cached_result = _cached_conversion_result(
            cache_hash,
            player_format=metadata.player_format,
            module_name=metadata.module_name,
            module_format=metadata.module_format,
            subsongs=metadata.subsongs,
            cached_metadata=cached_metadata,
        )
        if cached_result:
            return cached_result

        inflight_result = _resolve_inflight_conversion(
            cache_hash,
            lock_path,
            player_format=metadata.player_format,
            module_name=metadata.module_name,
            module_format=metadata.module_format,
            subsongs=metadata.subsongs,
        )
        if inflight_result:
            return inflight_result

        try:
            with _acquire_conversion_lock(lock_path):
                cached_result = _cached_conversion_result(
                    cache_hash,
                    player_format=metadata.player_format,
                    module_name=metadata.module_name,
                    module_format=metadata.module_format,
                    subsongs=metadata.subsongs,
                )
                if cached_result:
                    return cached_result

                with _acquire_conversion_semaphore(
                    cache_hash, timeout_seconds=CONVERSION_TIMEOUT_SECONDS
                ) as semaphore_acquired:
                    if not semaphore_acquired:
                        return _conversion_failure(
                            "Timeout waiting for global conversion slot.",
                            player_format=metadata.player_format,
                            module_name=metadata.module_name,
                            module_format=metadata.module_format,
                            subsongs=metadata.subsongs,
                            cache_hash=cache_hash,
                        )

                    render_error = _render_uade_to_flac_pipe(
                        input_path, flac_output, stderr_log_path
                    )
                    if render_error:
                        return _conversion_failure(
                            render_error,
                            player_format=metadata.player_format,
                            module_name=metadata.module_name,
                            module_format=metadata.module_format,
                            subsongs=metadata.subsongs,
                            cache_hash=cache_hash,
                        )

                # Multi-subsong parsing still needs the UADE timing lines, but we can
                # avoid loading the render log at all for the common single-subsong case.
                render_log_output = ""
                if metadata.subsongs > 1:
                    render_log_output = _read_text_file(stderr_log_path)
                duration_list, duration_error = parse_subsong_durations(
                    render_log_output, metadata.subsongs
                )
                if duration_error:
                    logger.warning(f"Duration parsing error: {duration_error}")

                # Save detected metadata and subsong durations to local disk first.
                metadata_payload = {
                    "subsongs": metadata.subsongs,
                    "subsong_durations": duration_list,
                    "module_name": metadata.module_name,
                    "module_format": metadata.module_format,
                    "player_format": metadata.player_format,
                }
                save_metadata(cache_hash, metadata_payload)

                # Save audio to remote cache (will also copy metadata to remote)
                cache_save_started_at = time.perf_counter()
                save_to_cache(cache_hash, flac_output, ".flac")
                _log_duration(
                    "Converted audio cache save",
                    cache_save_started_at,
                    ext=".flac",
                    cache_hash=cache_hash,
                )
                _log_duration(
                    "Full audio conversion pipeline",
                    overall_started_at,
                    cache_hash=cache_hash,
                    flac=True,
                )
                logger.info(f"Successfully converted: {input_path} -> {flac_output}")
                return _conversion_success(
                    flac_output,
                    player_format=metadata.player_format,
                    module_name=metadata.module_name,
                    module_format=metadata.module_format,
                    subsongs=metadata.subsongs,
                    cached=False,
                    cache_hash=cache_hash,
                    duration_list=duration_list,
                )

        except FileExistsError:
            result = _resolve_inflight_conversion(
                cache_hash,
                lock_path,
                player_format=metadata.player_format,
                module_name=metadata.module_name,
                module_format=metadata.module_format,
                subsongs=metadata.subsongs,
            )
            if result:
                return result
            raise
        finally:
            stderr_log_path.unlink(missing_ok=True)

    except FileNotFoundError:
        if not _retried_missing_input and _wait_for_managed_file(input_path):
            logger.warning(f"Transient missing input detected during conversion: {input_path}")
            logger.info(f"Retrying conversion after transient missing input: {input_path}")
            return process_audio_conversion(
                input_path,
                sample_file_and_alias=sample_file_and_alias,
                preserve_primary_on_failure=preserve_primary_on_failure,
                _retried_missing_input=True,
            )
        logger.error(f"File not found for processing: {input_path}")
        return _conversion_failure(f"File not found: {input_path}")

    except subprocess.TimeoutExpired:
        logger.exception("Conversion timeout")
        return _conversion_failure(
            f"Conversion timeout ({CONVERSION_TIMEOUT_SECONDS} seconds exceeded)",
            player_format=metadata.player_format,
            module_name=metadata.module_name,
            module_format=metadata.module_format,
            subsongs=metadata.subsongs,
            cache_hash=cache_hash,
        )
    except Exception:
        logger.exception("Conversion exception")
        return _conversion_failure(
            "Internal server error during conversion",
            player_format=metadata.player_format,
            module_name=metadata.module_name,
            module_format=metadata.module_format,
            subsongs=metadata.subsongs,
            cache_hash=cache_hash,
        )


@lru_cache(maxsize=2)
def _static_asset_data(path: Path, _mtime_ns: int) -> tuple[str, bytes]:
    # Key cached files by mtime so edits are visible in development.
    content = path.read_bytes()
    return hashlib.sha256(content).hexdigest(), content


@lru_cache(maxsize=8)
def _gzip_asset(content: bytes) -> tuple[bytes, str]:
    compressed = gzip.compress(content, mtime=0)
    return compressed, hashlib.sha256(compressed).hexdigest()


@lru_cache(maxsize=2)
def _cached_client_config_data(
    queue_drop_file_limit: int,
    *,
    rate_limit_is_enabled: bool,
) -> tuple[str, bytes]:
    config_payload = json.dumps(
        {
            "queueDropFileLimit": queue_drop_file_limit if rate_limit_is_enabled else None,
            "rateLimitingEnabled": rate_limit_is_enabled,
            "dualFileModules": DUAL_FILE_MODULES,
        },
        separators=(",", ":"),
    )
    content = f"window.__UADE_CONFIG__ = Object.freeze({config_payload});\n".encode()
    return hashlib.sha256(content).hexdigest(), content


def _client_config_data() -> tuple[str, bytes]:
    return _cached_client_config_data(
        QUEUE_DROP_FILE_LIMIT,
        rate_limit_is_enabled=rate_limit_enabled,
    )


def _version_info_parts() -> list[dict[str, str]]:
    """Build static footer version metadata for initial HTML rendering."""
    parts: list[dict[str, str]] = []
    if UADE_VERSION and UADE_VERSION != "unknown":
        parts.append({"type": "text", "value": f"UADE {UADE_VERSION}"})

    if get_app_mode() == "development":
        parts.append({"type": "text", "value": "dev mode"})
    elif GIT_COMMIT and GIT_COMMIT != "unknown":
        encoded_commit = urllib.parse.quote(GIT_COMMIT, safe="")
        parts.append(
            {
                "type": "link",
                "value": f"Web {GIT_COMMIT[:7]}",
                "href": f"https://github.com/rib1/uade-docker/commit/{encoded_commit}",
            }
        )

    if IMAGE_BUILD_TIME and IMAGE_BUILD_TIME != "unknown":
        parts.append(
            {
                "type": "time",
                "value": IMAGE_BUILD_TIME,
                "datetime": IMAGE_BUILD_TIME,
            }
        )
    return parts


def _send_asset(
    content: bytes,
    mimetype: str,
    *,
    version: str | None = None,
    compress: bool = False,
    last_modified: float | None = None,
):
    encodings = request.accept_encodings
    use_gzip = compress and encodings.best_match(("gzip", "identity")) == "gzip"
    if use_gzip:
        content, etag = _gzip_asset(content)
    else:
        # Identity is acceptable by default. An explicit identity value overrides a wildcard.
        qualities = {coding.lower(): quality for coding, quality in reversed(encodings)}
        if qualities.get("identity", qualities.get("*", 1)) == 0:
            return Response(status=406, headers={"Vary": "Accept-Encoding"})
        etag = version or hashlib.sha256(content).hexdigest()
    version_matches = version is not None and request.args.get("v") == version
    response = send_file(
        BytesIO(content),
        mimetype=mimetype,
        etag=etag,
        last_modified=last_modified,
        max_age=VERSIONED_ASSET_CACHE_SECONDS if version_matches else None,
    )
    if version_matches:
        response.cache_control.immutable = True
    response.vary.add("Accept-Encoding")
    if use_gzip:
        response.headers["Content-Encoding"] = "gzip"
    return response


@lru_cache(maxsize=2)
def _render_index(
    _index_mtime_ns: int,
    stylesheet_version: str,
    script_version: str,
    config_version: str,
) -> bytes:
    rendered = bytes(
        render_template("index.html", examples=EXAMPLES, version_parts=_version_info_parts()),
        "utf-8",
    )
    return (
        rendered.replace(
            b'href="/static/style.css"',
            f'href="/static/style.css?v={stylesheet_version}"'.encode(),
            1,
        )
        .replace(
            b'src="/client-config.js"',
            f'src="/client-config.js?v={config_version}"'.encode(),
            1,
        )
        .replace(
            b'src="/static/app.js"',
            f'src="/static/app.js?v={script_version}"'.encode(),
            1,
        )
    )


@app.route("/")
@app.route("/static/index.html")
@limiter.exempt
def index():
    """Serve the example cards, version footer, and content-versioned asset URLs in initial HTML."""
    stylesheet_version, _ = _static_asset_data(STYLESHEET, STYLESHEET.stat().st_mtime_ns)
    script_version, _ = _static_asset_data(PLAYER_SCRIPT, PLAYER_SCRIPT.stat().st_mtime_ns)
    config_version, _ = _client_config_data()
    content = _render_index(
        (STATIC_DIRECTORY / "index.html").stat().st_mtime_ns,
        stylesheet_version,
        script_version,
        config_version,
    )
    return _send_asset(content, "text/html", compress=True)


@app.route("/static/style.css", defaults={"filename": "style.css", "mimetype": "text/css"})
@app.route("/static/app.js", defaults={"filename": "app.js", "mimetype": "application/javascript"})
@limiter.exempt
def player_static_asset(filename: str, mimetype: str):
    """Serve the player stylesheet or script with gzip and content-versioned caching."""
    path = STATIC_DIRECTORY / filename
    asset_stat = path.stat()
    version, content = _static_asset_data(path, asset_stat.st_mtime_ns)
    return _send_asset(
        content,
        mimetype,
        version=version,
        compress=True,
        last_modified=asset_stat.st_mtime,
    )


@app.route("/cli")
@limiter.exempt
def cli_guide():
    """Provide copy-pasteable API examples as plain text."""
    host = request.host
    if not re.fullmatch(r"[a-zA-Z0-9.:\[\]-]+", host):
        return Response("Invalid host.\n", status=400, mimetype="text/plain")
    scheme = "https" if request.is_secure or os.getenv("K_SERVICE") else "http"
    base_url = f"{scheme}://{host}"
    example = next(
        (track for track in EXAMPLES if track["id"] == "lizardking-doskpop"), EXAMPLES[0]
    )
    example_url = json.dumps(example["url"])
    content = f"""UADE Web Player | Amiga music API
Browser: {base_url}/

Setup for {example["name"]}
PowerShell: add $ before base and module. Use curl.exe if curl is an alias.
  base='{base_url}'
  module='{{"url":
 {example_url}}}'

API examples (either shell)
  curl "$base/examples"
  curl "$base/supported-formats"
  echo "$module" | curl --json "@-" "$base/probe-url"
  echo "$module" | curl --json "@-" "$base/convert-url"
  curl --form "file=@my-song.mod" "$base/upload"
  curl "$base/health"

Replace /download/FILE_ID with the returned download_url.
  curl --fail -OJ "$base/download/FILE_ID"
  For files over 20 MiB, use the web player or ranged requests.
"""
    return Response(content, mimetype="text/plain")


@app.route("/favicon.ico")
@limiter.exempt
def favicon():
    """Serve the site icon at the conventional browser URL."""
    return send_from_directory(app.static_folder, "favicon.ico")


@app.route("/robots.txt")
@limiter.exempt
def robots_txt():
    """Serve robots.txt to guide web crawlers"""
    return send_from_directory(app.static_folder, "robots.txt")


@app.route("/sitemap.xml")
@limiter.exempt
def sitemap_xml():
    """Serve sitemap.xml for search engine indexing"""
    return send_from_directory(app.static_folder, "sitemap.xml")


@app.route("/supported-extensions")
@limiter.exempt
def get_supported_extensions():
    """Return a list of supported file extensions."""
    safe_extensions = [
        ext
        for ext in sorted(PLAYABLE_MODULE_EXTENSIONS)
        if _SAFE_ACCEPT_EXTENSION_RE.fullmatch(ext)
    ]
    extensions = [*safe_extensions, "lha", "zip"]
    return json_response([f".{ext}" for ext in extensions])


@app.route("/supported-formats")
@limiter.exempt
def get_supported_formats():
    """Return supported UADE formats as readable text (or JSON when requested)."""
    wants_json = (
        request.args.get("format") == "json" or request.accept_mimetypes.best == "application/json"
    )
    if wants_json:
        response = json_response(
            {
                "count": len(MODULE_FORMAT_DISPLAY_NAMES),
                "format_count": SUPPORTED_FORMAT_COUNT,
                "formats": MODULE_FORMAT_DISPLAY_NAMES,
                "groups": {
                    "eagleplayer": EAGLEPLAYER_FORMAT_GROUPS,
                    "packed_protracker": PACKED_PROTRACKER_FORMAT_GROUPS,
                    "dual_file": DUAL_FILE_MODULES,
                    "archives": ["lha", "zip"],
                },
            }
        )
    else:
        response = Response(SUPPORTED_FORMATS_TEXT, mimetype="text/plain")
    response.headers["Vary"] = "Accept"
    return response


@app.route("/client-config.js")
@limiter.exempt
def client_config_js():
    """Expose small runtime config values for the static client."""
    version, content = _client_config_data()
    return _send_asset(content, "application/javascript", version=version)


# Immutable runtime metadata probed once at startup for /health
PYTHON_VERSION: Final = sys.version.split()[0]
OS_PLATFORM: Final = platform.platform()
HEALTH_BINARIES: Final[dict[str, bool]] = {
    "uade123": Path(UADE123_BIN).exists(),
    "flac": shutil.which("flac") is not None,
    "lha": shutil.which("lha") is not None,
    "unzip": shutil.which("unzip") is not None,
}


def get_runtime_config(*, include_internal: bool = False) -> dict[str, object]:
    """Return runtime configuration for /health (public) and startup logs (full)."""
    config: dict[str, object] = {
        "max_upload_size_mb": MAX_UPLOAD_SIZE / (1024 * 1024),
        "max_download_size_mb": MAX_DOWNLOAD_SIZE / (1024 * 1024),
        "max_concurrent_conversions": MAX_CONCURRENT_CONVERSIONS,
        "conversion_timeout_seconds": CONVERSION_TIMEOUT_SECONDS,
        "duplicate_conversion_wait_seconds": DUPLICATE_CONVERSION_WAIT_SECONDS,
        "conversion_lock_poll_seconds": CONVERSION_LOCK_POLL_SECONDS,
        "local_lock_poll_seconds": LOCAL_LOCK_POLL_SECONDS,
        "rate_limiting_enabled": rate_limit_enabled,
        "rate_limit_per_hour": RATE_LIMIT,
        "conversion_rate_limit_per_minute": CONVERSION_RATE_LIMIT_PER_MINUTE,
        "download_rate_limit_per_minute": DOWNLOAD_RATE_LIMIT,
        "probe_upload_rate_limit_per_minute": PROBE_UPLOAD_RATE_LIMIT_PER_MINUTE,
        "queue_drop_file_limit": QUEUE_DROP_FILE_LIMIT,
        "cleanup_interval_seconds": CLEANUP_INTERVAL,
        "cache_cleanup_interval_seconds": CACHE_CLEANUP_INTERVAL,
        "cache_access_update_interval_seconds": CACHE_ACCESS_UPDATE_INTERVAL_SECONDS,
    }
    if include_internal:
        config.update(
            {
                "rate_limit_trusted_proxy_hops": RATE_LIMIT_TRUSTED_PROXY_HOPS,
                "disable_ssl_verify": DISABLE_SSL_VERIFY,
                "health_include_cache_debug": HEALTH_INCLUDE_CACHE_DEBUG,
                "log_play_origin": LOG_PLAY_ORIGIN,
                "test_mode_enabled": is_test_features_enabled(),
            }
        )
    return config


@dataclass(frozen=True)
class RuntimeInfo:
    """Shared runtime metadata, cache summary, and configuration for startup logs and /health."""

    mode: str
    version: str
    image_build_time: str | None
    uade_version: str
    uade_available: bool
    python_version: str
    os_platform: str
    binaries: dict[str, bool]
    cache: dict[str, object]
    config: dict[str, object]

    def to_dict(self) -> dict[str, object]:
        """Serialize runtime metadata, cache summary, and config for JSON responses."""
        return {
            "mode": self.mode,
            "version": self.version,
            "image_build_time": self.image_build_time,
            "uade_version": self.uade_version,
            "uade_available": self.uade_available,
            "python_version": self.python_version,
            "os_platform": self.os_platform,
            "binaries": self.binaries,
            "cache": self.cache,
            "config": self.config,
        }


def get_runtime_info(
    *, include_cache_debug: bool = False, include_internal_config: bool = False
) -> RuntimeInfo:
    """Gather shared runtime metadata, cache summary, and config for startup logs and /health."""
    binaries = dict(HEALTH_BINARIES)
    cache_info: dict[str, object] = {
        "protocol": fs_cache.protocol,
        "initialized": not isinstance(fs_cache, GoogleCacheFilesystem) or fs_cache.initialized,
        "uri_redacted": CACHE_URI.split("://")[0] + "://***" if "://" in CACHE_URI else "***",
        "cleanup_status": CLEANUP_STATUSES["cache"],
        "last_cleanup_at": (
            CLEANUP_TIMESTAMPS["cache"].isoformat()
            if CLEANUP_TIMESTAMPS["cache"] is not None
            else None
        ),
    }
    if include_cache_debug and HEALTH_INCLUDE_CACHE_DEBUG and "file" in CACHE_PROTOCOLS:
        cache_info["debug"] = summarize_cache_debug_times()

    return RuntimeInfo(
        mode=get_app_mode(),
        version=GIT_COMMIT,
        image_build_time=IMAGE_BUILD_TIME,
        uade_version=UADE_VERSION,
        uade_available=binaries["uade123"],
        python_version=PYTHON_VERSION,
        os_platform=OS_PLATFORM,
        binaries=binaries,
        cache=cache_info,
        config=get_runtime_config(include_internal=include_internal_config),
    )


@app.route("/health")
@limiter.exempt
def health():
    """Health check for load balancers with detailed runtime information"""
    runtime_info = get_runtime_info(include_cache_debug=True)
    temp_files_info = {
        "cleanup_status": CLEANUP_STATUSES["local"],
        "last_cleanup_at": (
            CLEANUP_TIMESTAMPS["local"].isoformat()
            if CLEANUP_TIMESTAMPS["local"] is not None
            else None
        ),
    }

    return json_response(
        {
            "status": "healthy",
            **runtime_info.to_dict(),
            "web_server": get_web_server_name(),
            "timestamp": datetime.now(UTC).isoformat(),
            "started_at": STARTED_AT.isoformat(),
            "uptime_seconds": int(time.time() - START_TIME),
            "memory": get_memory_usage(),
            "disk": get_disk_usage(TEMP_BASE),
            "temp_files": temp_files_info,
        }
    )


@test_route("/test/run-cleanup", methods=["POST"])
def test_run_cleanup():
    """Trigger cleanup paths in test mode to validate health status transitions."""
    data = request_json_or_empty()
    scope = data.get("scope", "all")
    if scope not in {"local", "cache", "all"}:
        return json_response({"error": "Invalid cleanup scope"}, 400)

    if scope in {"local", "all"}:
        run_local_cleanup_locked(source="manual")
    if scope in {"cache", "all"}:
        cleanup_cache_files()

    return json_response(
        {
            "local": {
                "cleanup_status": CLEANUP_STATUSES["local"],
                "last_cleanup_at": (
                    CLEANUP_TIMESTAMPS["local"].isoformat()
                    if CLEANUP_TIMESTAMPS["local"] is not None
                    else None
                ),
            },
            "cache": {
                "cleanup_status": CLEANUP_STATUSES["cache"],
                "last_cleanup_at": (
                    CLEANUP_TIMESTAMPS["cache"].isoformat()
                    if CLEANUP_TIMESTAMPS["cache"] is not None
                    else None
                ),
            },
        }
    )


def _resolve_test_converted_artifact(data):
    """Validate file_id and extension for test routes targeting CONVERTED_DIR artifacts."""
    file_id = validated_file_id(data.get("file_id"))
    ext = data.get("ext")
    if file_id is None:
        return None, None, None, json_response({"error": "Invalid file_id"}, 400)
    if ext not in {".wav", ".flac", ".json"}:
        return None, None, None, json_response({"error": "Invalid extension"}, 400)

    target_path = (CONVERTED_DIR / f"{file_id}{ext}").resolve()
    try:
        target_path.relative_to(CONVERTED_DIR.resolve())
    except ValueError:
        return None, None, None, json_response({"error": "Invalid target path"}, 400)

    return file_id, ext, target_path, None


@test_route("/test/set-local-file-mtime", methods=["POST"])
def test_set_local_file_mtime():
    """Set a converted local file mtime in test mode to exercise cleanup behavior."""
    data = request_json_or_empty()
    _, _, target_path, error_response = _resolve_test_converted_artifact(data)
    if error_response is not None:
        return error_response
    mtime_epoch = data.get("mtime_epoch")
    if not isinstance(mtime_epoch, (int, float)):
        return json_response({"error": "Invalid mtime_epoch"}, 400)

    if not target_path.exists():
        return json_response({"error": "File not found"}, 404)

    try:
        os.utime(target_path, (mtime_epoch, mtime_epoch))
    except PermissionError:
        temp_path = target_path.with_name(f"{target_path.name}.{new_unique_id()}.tmp")
        try:
            with Path(target_path).open("rb") as src, Path(temp_path).open("wb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
            Path.replace(temp_path, target_path)
            os.utime(target_path, (mtime_epoch, mtime_epoch))
        finally:
            temp_path.unlink(missing_ok=True)
    stat_result = target_path.stat()
    return json_response(
        {
            "path": str(target_path),
            "mtime_epoch": stat_result.st_mtime,
        }
    )


@test_route("/test/create-stale-conversion-lock", methods=["POST"])
def test_create_stale_conversion_lock():
    """Create a stale conversion lock in test mode to exercise lock reclamation behavior."""
    data = request_json_or_empty()
    cache_hash = validated_md5_hash(data.get("cache_hash"))
    age_seconds = data.get("age_seconds", CONVERSION_TIMEOUT_SECONDS + 1)
    metadata_shape = data.get("metadata_shape", "object")

    if cache_hash is None:
        return json_response({"error": "Invalid cache_hash"}, 400)
    if metadata_shape not in {"object", "list"}:
        return json_response({"error": "Invalid metadata shape"}, 400)

    try:
        lock_path = get_conversion_lock_path(cache_hash)
        if _lock_exists(lock_path):
            _lock_unlink(lock_path)
        _lock_touch_exclusive(lock_path)
        mtime_epoch = time.time() - age_seconds
        validated_lock_path = _validated_conversion_lock_path(lock_path)
        # Write metadata of a dead process
        payload = {
            "pid": 99999,  # Unlikely to be alive
            "hostname": socket.gethostname(),
            "created_at": mtime_epoch,
        }
        metadata_payload = payload if metadata_shape == "object" else [payload]
        if isinstance(validated_lock_path, Path):
            validated_lock_path.write_text(json.dumps(metadata_payload), encoding="utf-8")
            os.utime(validated_lock_path, (mtime_epoch, mtime_epoch))
        else:
            with fs_cache.open(validated_lock_path, "w") as f:
                f.write(json.dumps(metadata_payload))

        return json_response(
            {
                "success": True,
                "lock_file": str(validated_lock_path),
                "mtime_epoch": mtime_epoch,
                "age_seconds": age_seconds,
                "metadata_shape": metadata_shape,
            }
        )
    except Exception:
        logger.exception("Error creating stale lock")
        return json_response({"error": "Failed to create stale conversion lock"}, 500)


@test_route("/test/remove-cache-artifact", methods=["POST"])
def test_remove_cache_artifact():
    """Remove a local and remote cache artifact in test mode to force specific cache paths."""
    data = request_json_or_empty()
    file_id, ext, local_path, error_response = _resolve_test_converted_artifact(data)
    if error_response is not None:
        return error_response

    remote_path = f"{root_cache}/{file_id}{ext}"
    local_removed = False
    remote_removed = False

    if local_path.exists():
        local_path.unlink(missing_ok=True)
        local_removed = True
    if fs_cache.exists(remote_path):
        fs_cache.rm_file(remote_path)
        remote_removed = True
    _clear_cache_access_update(file_id)

    return json_response(
        {
            "local_removed": local_removed,
            "remote_removed": remote_removed,
        }
    )


@test_route("/test/flac-compression-count", methods=["GET", "POST"])
def test_flac_compression_count():
    """Inspect or reset FLAC compression counts in test mode."""
    if request.method == "POST":
        with FLAC_COMPRESSION_COUNTS_LOCK:
            FLAC_COMPRESSION_COUNTS.clear()
        return json_response({"reset": True})

    file_id = validated_file_id(request.args.get("file_id"))
    if file_id is None:
        return json_response({"error": "Invalid file_id"}, 400)

    with FLAC_COMPRESSION_COUNTS_LOCK:
        count = FLAC_COMPRESSION_COUNTS.get(file_id, 0)

    return json_response({"file_id": file_id, "count": count})


@test_route("/test/remove-probed-module", methods=["POST"])
def test_remove_probed_module():
    """Remove a probed module in test mode to exercise convert-probed fallback paths."""
    data = request_json_or_empty()
    module_hash = validated_md5_hash(data.get("module_hash"))

    if module_hash is None:
        return json_response({"error": "Invalid module hash"}, 400)

    removed = False
    probed_path = _find_probed_module_by_hash(module_hash)
    if probed_path and probed_path.exists():
        probed_path.unlink(missing_ok=True)
        removed = True

    return json_response(
        {
            "removed": removed,
        }
    )


@app.route("/examples")
@limiter.exempt
def get_examples():
    """Return list of example modules"""
    return json_response(EXAMPLES)


@app.route("/upload", methods=["POST"])
@limiter.limit(f"{CONVERSION_RATE_LIMIT_PER_MINUTE} per minute")
def upload_file():
    """Handle file upload and conversion"""
    upload_started_at = time.perf_counter()
    filename = None

    try:
        source, _module_hash, error_message = prepare_uploaded_request_source()
        if error_message is not None:
            return upload_error_response(error_message)

        filename = source.filename
        log_request_user_agent()
        return convert_resolved_module_source(
            source,
            unsupported_content_policy=UnsupportedContentPolicy.CLIENT_ERROR,
        )

    except RequestEntityTooLarge as exc:
        return request_entity_too_large_handler(exc)
    except Exception:
        logger.exception("Upload error")
        return json_response({"error": "Internal server error during upload"}, 500)
    finally:
        _log_duration(
            "upload request",
            upload_started_at,
            filename=filename,
        )


@app.route("/probe-upload", methods=["POST"])
@limiter.limit(f"{PROBE_UPLOAD_RATE_LIMIT_PER_MINUTE} per minute")
def probe_upload():
    """Validate an uploaded module file and return metadata without converting audio.

    Saves the file using a content-based hash so identical content is stored only once.
    Returns a module_hash that /convert-probed can use to convert without re-uploading.
    """
    probe_upload_started_at = time.perf_counter()
    filename = None

    try:
        source, module_hash, error_message = prepare_uploaded_request_source(content_addressed=True)
        if error_message is not None:
            return upload_error_response(error_message, probe=True)

        filename = source.filename
        response = probe_resolved_module_source(
            source,
            unsupported_content_policy=UnsupportedContentPolicy.CLIENT_ERROR,
        )

        # Inject module_hash into successful probe responses
        if response.status_code < HTTP_CLIENT_ERROR_MIN:
            data = response.get_json()
            data["module_hash"] = module_hash
            return json_response(data)

        return response
    except RequestEntityTooLarge as exc:
        return request_entity_too_large_handler(exc)
    except Exception:
        logger.exception("Probe upload error")
        return json_response(
            {
                "ok": False,
                "playable": False,
                "error": "Internal server error during upload probe",
            },
            500,
        )
    finally:
        _log_duration(
            "probe-upload request",
            probe_upload_started_at,
            filename=filename,
        )


@app.route("/convert-probed", methods=["POST"])
@limiter.limit(f"{CONVERSION_RATE_LIMIT_PER_MINUTE} per minute")
def convert_probed():
    """Convert a previously probed module file using its content hash.

    Expects JSON body with:
        module_hash (str): MD5 hex hash returned by /probe-upload.
        filename (str): Original filename (for display/download naming).
    Returns 404 if the probed file has been cleaned up, signalling the client to re-upload.
    """
    convert_probed_started_at = time.perf_counter()
    filename = None
    try:
        source, error_response = prepare_probed_source_from_payload(request.get_json(silent=True))
        if error_response is not None:
            return error_response

        filename = source.filename
        log_request_user_agent("Convert-probed User-Agent")
        response = convert_resolved_module_source(source)
        response_data = response.get_json(silent=True) or {}
        if response.status_code == HTTP_SERVER_ERROR_MIN and str(
            response_data.get("error", "")
        ).startswith("File not found:"):
            return json_response({"error": "Module not found! Please re-upload"}, 404)
        return response
    except Exception:
        logger.exception("Convert-probed error")
        return json_response({"error": "Internal server error"}, 500)
    finally:
        _log_duration(
            "convert-probed request",
            convert_probed_started_at,
            filename=filename,
        )


def process_module_and_respond(
    module_path,
    filename,
    *,
    url_cached=False,
    sample_file_and_alias=None,
    preserve_primary_on_failure=False,
    unsupported_content_policy: UnsupportedContentPolicy = UnsupportedContentPolicy.SERVER_ERROR,
):
    """
    Shared logic for archive detection, extraction, conversion, metadata, cleanup, and response.
    """
    validated_path = _validated_managed_path(module_path, MODULES_DIR)
    archive_type = _detect_archive_type(validated_path)
    archive_hash = get_file_hash(validated_path) if archive_type is not None else None
    if archive_hash is not None:
        cached_archive = _get_cached_archive_resolution(archive_hash)
        if cached_archive is not None:
            inner_hash, cached_filename = cached_archive
            cached_metadata = load_metadata_cache(inner_hash)
            if cached_metadata:
                try:
                    cached_result = _cached_conversion_result(
                        inner_hash,
                        player_format=cached_metadata.get("player_format", "Module"),
                        module_name=cached_metadata.get("module_name"),
                        module_format=cached_metadata.get("module_format"),
                        subsongs=cached_metadata.get("subsongs", 1),
                    )
                except FileNotFoundError:
                    logger.info(
                        "Cached audio vanished during %s fast-path lookup for %s; falling back",
                        archive_type,
                        inner_hash,
                    )
                    cached_result = None
                if cached_result:
                    logger.info(
                        "Skipping %s re-extraction on cache hit: %s -> %s",
                        archive_type,
                        archive_hash,
                        inner_hash,
                    )
                    return conversion_success_response(
                        cached_result,
                        cached_filename,
                        url_cached=url_cached,
                    )

    prepared_source, error_response = prepare_module_source(
        validated_path,
        filename,
        mode="convert",
        unsupported_content_policy=unsupported_content_policy,
        archive_type=archive_type,
    )
    if error_response is not None:
        return error_response

    try:
        module_path = prepared_source.module_path
        filename = prepared_source.filename

        # Render WAV, then produce the canonical FLAC artifact.
        conversion_result = process_audio_conversion(
            module_path,
            sample_file_and_alias=sample_file_and_alias,
            preserve_primary_on_failure=preserve_primary_on_failure,
        )

        if not conversion_result.success:
            if conversion_result.error == "Conversion in progress.":
                return processing_response(conversion_result.error)
            if conversion_result.error == INVALID_MODULE_ERROR:
                return invalid_module_response(policy=unsupported_content_policy)
            return json_response({"error": conversion_result.error}, 500)

        if archive_hash is not None and conversion_result.cache_hash:
            _record_cached_archive_resolution(
                archive_hash,
                conversion_result.cache_hash,
                filename,
            )

        return conversion_success_response(
            conversion_result,
            filename,
            url_cached=url_cached,
        )

    finally:
        # Clean up extracted files only (do not delete cached files)
        cleanup_prepared_module_source(prepared_source)


def detect_cached_module_metadata(
    input_path, sample_file_and_alias=None, *, preserve_on_failure=False
):
    """
    Load cached metadata or detect it from the module without converting audio.

    On detection failure, truncate the module (and sample files, if any) to cache the
    invalid state, unless `preserve_on_failure` is True (e.g. when a guessed companion
    sample file was unavailable and the primary file itself may still be valid).
    """
    cache_hash = get_source_hash(input_path, sample_file_and_alias)
    cached_metadata = load_metadata_cache(cache_hash)
    if cached_metadata:
        metadata = _metadata_success(
            module_name=cached_metadata.get("module_name"),
            module_format=cached_metadata.get("module_format"),
            player_format=cached_metadata.get("player_format", "Module"),
            subsongs=cached_metadata.get("subsongs", 1),
        )
        logger.info(
            f"Using cached metadata for {cache_hash}: "
            f"{metadata.module_name} ({metadata.player_format})"
        )
        return metadata, cache_hash, cached_metadata

    unique_metadata_lock = MODULES_DIR / f"{cache_hash}.metadatalock.{new_unique_id()}"
    unique_metadata_lock.touch(exist_ok=True)
    try:
        metadata = detect_module_metadata(input_path)
    finally:
        unique_metadata_lock.unlink(missing_ok=True)

    if not metadata.success:
        if preserve_on_failure:
            logger.info(
                f"Could not detect metadata for {input_path} without companion sample; "
                "preserving cached primary file."
            )
            return metadata, cache_hash, None
        lock_glob = MODULES_DIR.glob(f"{cache_hash}.metadatalock.*")
        if not any(lock_glob):
            logger.info(
                f"Could not detect metadata for {input_path}. "
                "Truncating file to 0 bytes to cache as invalid module."
            )
            with Path(input_path).open("w") as _:
                pass

            if sample_file_and_alias is not None:
                for sample_file_path in sample_file_and_alias.paths():
                    if sample_file_path and sample_file_path.exists():
                        if sample_file_path.is_symlink():
                            sample_file_path.unlink(missing_ok=True)
                            logger.info(f"Removed sample symlink: {sample_file_path}")
                        else:
                            with Path(sample_file_path).open("w") as _:
                                pass
                            logger.info(f"Truncated sample file to 0 bytes: {sample_file_path}")
        else:
            logger.info(
                f"Could not detect metadata for {input_path}, but other locks exist. "
                "Retaining file for ongoing metadata detection."
            )

    return metadata, cache_hash, None


@dataclass(slots=True)
class ArchiveResolutionResult:
    """Resolved module path/name after optional archive extraction."""

    module_path: Path
    filename: str
    error: str | None = None
    client_fault: bool = False


@dataclass(slots=True)
class PreparedModuleSource:
    """Module path/name plus extraction dir after common archive preparation."""

    module_path: Path
    filename: str
    extract_dir: Path


def cleanup_prepared_module_source(prepared_source):
    """Clean up and unregister a prepared module source's extraction directory."""
    try:
        if prepared_source.extract_dir.exists():
            shutil.rmtree(prepared_source.extract_dir, ignore_errors=True)
    finally:
        unregister_active_local_cleanup_path(prepared_source.extract_dir)


@dataclass(slots=True)
class ResolvedModuleSource:
    """Source artifact plus response metadata needed by probe/convert routes."""

    module_path: Path
    filename: str
    sample_file_and_alias: SampleFileAndAlias | None = None
    url_cached: bool = False
    preserve_primary_on_failure: bool = False


def invalid_module_response(
    *, probe=False, policy: UnsupportedContentPolicy = UnsupportedContentPolicy.SERVER_ERROR
):
    """Return the standard invalid-module error payload."""
    payload: dict[str, object] = {"error": INVALID_MODULE_ERROR}
    if probe:
        payload = {"ok": False, "playable": False, **payload}
    return json_response(payload, policy.status_code)


def archive_processing_error_response(
    error,
    *,
    probe=False,
    policy: UnsupportedContentPolicy = UnsupportedContentPolicy.SERVER_ERROR,
    client_fault=False,
):
    """Return the standard archive-processing error payload."""
    payload: dict[str, object] = {"error": error}
    if probe:
        payload = {"ok": False, "playable": False, **payload}
    status_code = (
        policy.status_code if client_fault else UnsupportedContentPolicy.SERVER_ERROR.status_code
    )
    return json_response(payload, status_code)


def resolve_archive_module(
    module_path,
    filename,
    extract_dir,
    *,
    mode,
    archive_type=_UNSET_ARCHIVE_TYPE,
):
    """Resolve LHA/ZIP archives to their playable inner module file."""
    extractors = {
        "LHA": extract_lha,
        "ZIP": extract_zip,
    }
    detected_type = (
        _detect_archive_type(module_path) if archive_type is _UNSET_ARCHIVE_TYPE else archive_type
    )
    extractor = extractors.get(detected_type) if isinstance(detected_type, str) else None
    if extractor is None:
        return ArchiveResolutionResult(module_path=module_path, filename=filename)

    mode_suffix = " during probe" if mode == "probe" else ""
    logger.info(f"Detected {detected_type} archive{mode_suffix}: {_safe_log_name(filename)}")
    success, error, music_file, client_fault, logical_name = extractor(module_path, extract_dir)
    if not success:
        return ArchiveResolutionResult(
            module_path=module_path,
            filename=filename,
            error=error,
            client_fault=client_fault,
        )
    archive_filename = logical_name
    archive_filename, _, _, _ = get_dual_file_module_filenames(archive_filename)
    return ArchiveResolutionResult(module_path=music_file, filename=archive_filename)


def prepare_module_source(
    module_path,
    filename,
    *,
    mode,
    unsupported_content_policy: UnsupportedContentPolicy = UnsupportedContentPolicy.SERVER_ERROR,
    archive_type=_UNSET_ARCHIVE_TYPE,
):
    """Prepare a module path/name for convert or probe processing."""
    module_path = _validated_managed_path(module_path, MODULES_DIR)
    filename = _safe_client_filename(filename)
    unique_id = new_unique_id()
    extract_dir = Path(f"{module_path}_extracted_{unique_id}")
    register_active_local_cleanup_path(extract_dir)
    source_prepared = False

    try:
        if module_path.exists() and module_path.stat().st_size == 0:
            logger.info(
                f"Skipping {mode} for known invalid zero-byte module: {_safe_log_name(module_path)}"
            )
            return None, invalid_module_response(
                probe=(mode == "probe"),
                policy=unsupported_content_policy,
            )

        archive_result = resolve_archive_module(
            module_path,
            filename,
            extract_dir,
            mode=mode,
            archive_type=archive_type,
        )
        if archive_result.error:
            module_path.unlink(missing_ok=True)
            return None, archive_processing_error_response(
                archive_result.error,
                probe=(mode == "probe"),
                policy=unsupported_content_policy,
                client_fault=archive_result.client_fault,
            )

        source_prepared = True
        return (
            PreparedModuleSource(
                module_path=archive_result.module_path,
                filename=archive_result.filename,
                extract_dir=extract_dir,
            ),
            None,
        )
    finally:
        if not source_prepared:
            unregister_active_local_cleanup_path(extract_dir)


def conversion_success_response(conversion_result, filename, *, url_cached):
    """Return the standard successful conversion response body."""
    return json_response(
        {
            "success": True,
            "file_id": conversion_result.cache_hash,
            "filename": filename,
            "module_name": conversion_result.module_name,
            "module_format": conversion_result.module_format,
            "player_format": conversion_result.player_format,
            "subsongs": conversion_result.subsongs,
            "subsong_durations": conversion_result.duration_list,
            "audio_format": "flac",
            "play_url": f"/play/{conversion_result.cache_hash}",
            "download_url": (
                f"/download/{conversion_result.cache_hash}?filename="
                f"{urllib.parse.quote(conversion_result.module_name or filename)}"
            ),
            "cached": conversion_result.cached,
            "url_cached": url_cached,
        }
    )


def probe_success_response(
    *,
    filename,
    module_name,
    module_format,
    player_format,
    subsongs,
    url_cached,
    sample_file_and_alias,
):
    """Return the standard successful metadata-only probe response body."""
    return json_response(
        {
            "ok": True,
            "playable": True,
            "filename": filename,
            "module_name": module_name or filename,
            "module_format": module_format,
            "player_format": player_format,
            "subsongs": subsongs,
            "url_cached": url_cached,
            "source_type": "dual" if sample_file_and_alias is not None else "single",
        }
    )


def process_module_probe_response(
    module_path,
    filename,
    *,
    url_cached=False,
    sample_file_and_alias=None,
    preserve_primary_on_failure=False,
    unsupported_content_policy: UnsupportedContentPolicy = UnsupportedContentPolicy.SERVER_ERROR,
):
    """Shared logic for archive handling and metadata-only probe responses."""
    validated_path = _validated_managed_path(module_path, MODULES_DIR)
    archive_type = _detect_archive_type(validated_path)
    archive_hash = get_file_hash(validated_path) if archive_type is not None else None
    if archive_hash is not None:
        cached_archive = _get_cached_archive_resolution(archive_hash)
        if cached_archive is not None:
            inner_hash, cached_filename = cached_archive
            cached_metadata = load_metadata_cache(inner_hash)
            if cached_metadata:
                logger.info(
                    "Skipping %s re-extraction on probe cache hit: %s -> %s",
                    archive_type,
                    archive_hash,
                    inner_hash,
                )
                return probe_success_response(
                    filename=cached_filename,
                    module_name=cached_metadata.get("module_name"),
                    module_format=cached_metadata.get("module_format"),
                    player_format=cached_metadata.get("player_format", "Module"),
                    subsongs=cached_metadata.get("subsongs", 1),
                    url_cached=url_cached,
                    sample_file_and_alias=sample_file_and_alias,
                )

    prepared_source, error_response = prepare_module_source(
        validated_path,
        filename,
        mode="probe",
        unsupported_content_policy=unsupported_content_policy,
        archive_type=archive_type,
    )
    if error_response is not None:
        return error_response

    try:
        module_path = prepared_source.module_path
        filename = prepared_source.filename

        metadata, inner_cache_hash, _ = detect_cached_module_metadata(
            module_path,
            sample_file_and_alias=sample_file_and_alias,
            preserve_on_failure=preserve_primary_on_failure,
        )

        if not metadata.success:
            return invalid_module_response(probe=True, policy=unsupported_content_policy)

        if archive_hash is not None and inner_cache_hash:
            _record_cached_archive_resolution(archive_hash, inner_cache_hash, filename)

        return probe_success_response(
            filename=filename,
            module_name=metadata.module_name,
            module_format=metadata.module_format,
            player_format=metadata.player_format,
            subsongs=metadata.subsongs,
            url_cached=url_cached,
            sample_file_and_alias=sample_file_and_alias,
        )
    finally:
        cleanup_prepared_module_source(prepared_source)


def convert_resolved_module_source(
    source: ResolvedModuleSource,
    *,
    unsupported_content_policy: UnsupportedContentPolicy = UnsupportedContentPolicy.SERVER_ERROR,
):
    """Convert a resolved module source and return the standard playback payload."""
    return process_module_and_respond(
        source.module_path,
        source.filename,
        url_cached=source.url_cached,
        sample_file_and_alias=source.sample_file_and_alias,
        preserve_primary_on_failure=source.preserve_primary_on_failure,
        unsupported_content_policy=unsupported_content_policy,
    )


def probe_resolved_module_source(
    source: ResolvedModuleSource,
    *,
    unsupported_content_policy: UnsupportedContentPolicy = UnsupportedContentPolicy.SERVER_ERROR,
):
    """Probe a resolved module source and return the standard metadata payload."""
    return process_module_probe_response(
        source.module_path,
        source.filename,
        url_cached=source.url_cached,
        sample_file_and_alias=source.sample_file_and_alias,
        preserve_primary_on_failure=source.preserve_primary_on_failure,
        unsupported_content_policy=unsupported_content_policy,
    )


def prepare_probed_source_from_payload(data):
    """Validate a convert-probed request payload and resolve its cached module source."""
    if not isinstance(data, dict) or not data:
        return None, json_response({"error": "Invalid request body"}, 400)

    module_hash = validated_md5_hash(data.get("module_hash"))
    if module_hash is None:
        return None, json_response({"error": "Invalid module hash"}, 400)

    filename = _safe_client_filename(data.get("filename"))
    probed_path = _find_probed_module_by_hash(module_hash)

    if probed_path is None or not probed_path.exists():
        pair_dir = _find_probed_pair_dir_by_hash(module_hash)
        if pair_dir is not None:
            resolved_pair = _resolve_probed_pair_dir(pair_dir, touch=True)
            if resolved_pair is not None:
                return (
                    ResolvedModuleSource(
                        module_path=resolved_pair[0],
                        filename=filename,
                        sample_file_and_alias=SampleFileAndAlias(
                            resolved_pair[1], resolved_pair[1], include_in_cache_key=True
                        ),
                    ),
                    None,
                )
        return None, json_response({"error": "Module not found! Please re-upload"}, 404)

    try:
        if probed_path.stat().st_size == 0:
            return None, json_response({"error": "Module not found! Please re-upload"}, 404)
        touch_for_lru(probed_path)
    except FileNotFoundError:
        return None, json_response({"error": "Module not found! Please re-upload"}, 404)

    return ResolvedModuleSource(module_path=probed_path, filename=filename), None


def _validated_raw_remote_url_length(raw_url: object, *, context: str) -> str | None:
    """Return raw_url if it is a string within MAX_REMOTE_URL_LENGTH, else log and return None."""
    if not isinstance(raw_url, str):
        logger.info("%s: rejected non-string URL", context)
        return None
    if len(raw_url) > MAX_REMOTE_URL_LENGTH:
        logger.info(
            "%s: rejected oversized URL (length=%d, limit=%d)",
            context,
            len(raw_url),
            MAX_REMOTE_URL_LENGTH,
        )
        return None
    return raw_url


def _reject_raw_remote_url_reason(raw_url: str) -> str | None:
    """Validate raw untrusted URL syntax before percent-decoding or DNS lookup."""
    trimmed = raw_url.strip()
    if any(ch.isspace() for ch in trimmed):
        return "raw unencoded whitespace"
    try:
        parsed_raw = urllib.parse.urlparse(trimmed)
        raw_host = (parsed_raw.hostname or "").lower()
        _ = parsed_raw.port
    except ValueError:
        return "malformed URL syntax"
    if parsed_raw.params and not (
        is_test_features_enabled() and raw_host == "uade-test-http-server"
    ):
        return "literal semicolon params segment"
    return None


def is_safe_url(u, *, context):
    """
    Reject private/LAN/loopback/non-HTTP(S) URLs for SSRF defense,
    including IDN/punycode normalization.
    """
    if _validated_raw_remote_url_length(u, context="is_safe_url") is None:
        return False

    sanitized_url_for_log = sanitized_url(u)
    try:
        parsed = urllib.parse.urlparse(u)
        if parsed.scheme not in ("http", "https"):
            logger.info(
                f"is_safe_url: rejected scheme '{parsed.scheme}' for URL: {sanitized_url_for_log}"
            )
            return False
        if not parsed.hostname:
            logger.info(f"is_safe_url: missing hostname in URL: {sanitized_url_for_log}")
            return False
        # Normalize hostname for Unicode/punycode edge cases
        try:
            normalized_hostname = parsed.hostname.encode("idna").decode("ascii")
        except UnicodeError:
            logger.info(
                f"is_safe_url: failed to normalize hostname '{parsed.hostname}' "
                f"in URL: {sanitized_url_for_log}"
            )  # codeql [py/log-injection] lgtm [py/log-injection]
            normalized_hostname = parsed.hostname

        if is_test_features_enabled() and normalized_hostname == "uade-test-http-server":
            logger.info(
                f"is_safe_url: allowed internal test host '{normalized_hostname}' "
                f"in test mode for URL: {sanitized_url_for_log}"
            )
            return True  # Allow immediately, skipping IP and other checks

        # Run cheap pure-CPU syntax checks before blocking DNS resolution.
        unquoted_path = urllib.parse.unquote(parsed.path)
        unquoted_query = urllib.parse.unquote(parsed.query)
        unquoted_fragment = urllib.parse.unquote(parsed.fragment)

        # Explicitly check for problematic characters that might cause shell injection
        problematic_chars = (
            "`",
            "\n",
            "\r",
            ";",
            "&",
            "|",
            "<",
            ">",
            "[",
            "]",
            "{",
            "}",
            "\\",
        )
        for char in problematic_chars:
            if char in unquoted_path or char in unquoted_query or char in unquoted_fragment:
                logger.info(
                    f"is_safe_url: rejected URL due to problematic character '{char}' "
                    f"in path/query/fragment for URL: {sanitized_url_for_log}"
                )
                return False

        if (
            unquoted_path.endswith(("'", '"'))
            or unquoted_query.endswith(("'", '"'))
            or unquoted_fragment.endswith(("'", '"'))
        ):
            logger.info(
                "is_safe_url: rejected URL due to dangling quote in path/query/fragment "
                f"for URL: {sanitized_url_for_log}"
            )
            return False

        # Path traversal check in path and query
        # Normalize backslashes to slashes and check for ".." segments
        normalized_path = unquoted_path.replace("\\", "/")
        normalized_query = unquoted_query.replace("\\", "/")
        if any(seg == ".." for seg in normalized_path.split("/")) or any(
            seg == ".." for seg in normalized_query.split("/")
        ):
            logger.info(
                f"is_safe_url: rejected URL due to path traversal pattern '..' "
                f"in path/query for URL: {sanitized_url_for_log}"
            )
            return False

        # IP resolution (avoid DNS rebinding, etc)
        # Attempt to resolve; fallback to hostname if not an IP.
        #
        # NOTE: This validation resolves DNS before the outbound fetch, but the
        # actual HTTP client performs its own DNS resolution later when opening
        # the connection. That leaves a small TOCTOU window for DNS rebinding:
        # a public-looking URL could be fetched from localhost, private IP
        # space, Docker-internal services, or cloud metadata endpoints
        # reachable from the machine running the app. Fully addressing this
        # requires connection-time IP pinning, especially for HTTPS.
        try:
            ip = ipaddress.ip_address(normalized_hostname)
            check_ips = [ip]
        except ValueError:
            # Resolve domain to all IPs
            try:
                check_ips = [
                    ipaddress.ip_address(addr[4][0])
                    for addr in socket.getaddrinfo(normalized_hostname, None)
                ]
            except OSError:
                logger.info(
                    f"is_safe_url: failed to resolve domain '{normalized_hostname}' "
                    f"in URL: {sanitized_url_for_log}"
                )  # codeql [py/log-injection] lgtm [py/log-injection]
                return False
        for ip in check_ips:
            if (
                ip.is_loopback
                or ip.is_private
                or ip.is_link_local
                or ip.is_reserved
                or ip.is_multicast
                or ip.is_unspecified
            ):
                logger.info(f"is_safe_url: rejected IP '{ip}' for URL: {sanitized_url_for_log}")
                return False

        # All checks passed
        logger.info("is_safe_url: accepted %s: %s", context, sanitized_url_for_log)
        return True
    except Exception:
        logger.exception("is_safe_url: exception for URL '%s'", sanitized_url_for_log)
        return False


def _validate_raw_remote_url(raw_url: object, *, context: str) -> None:
    """Reject oversized, non-string, or syntactically invalid raw URLs before DNS/decoding."""
    validated_raw = _validated_raw_remote_url_length(raw_url, context=context)
    if validated_raw is None:
        raise ValueError(f"Unsafe or disallowed {context.lower()} provided")
    rejection = _reject_raw_remote_url_reason(validated_raw)
    if rejection:
        logger.info("%s: rejected URL due to %s", context, rejection)
        raise ValueError(f"Unsafe or disallowed {context.lower()} provided")


def ensure_safe_remote_url(u, *, context="URL"):
    """Normalize untrusted input and reject any URL that fails SSRF validation."""
    validated_raw = _validated_raw_remote_url_length(
        u, context=f"ensure_safe_remote_url ({context})"
    )
    if validated_raw is None:
        raise ValueError(f"Unsafe or disallowed {context.lower()} provided")
    normalized_url = sanitized_url(validated_raw, log=False)
    if not normalized_url or not is_safe_url(normalized_url, context=context):
        raise ValueError(f"Unsafe or disallowed {context.lower()} provided")
    return normalized_url


class ArchiveValidationError(ValueError):
    """Raised when an archive member or archive limit fails validation."""


class UnsupportedRemoteContentError(Exception):
    """Raised when a remote URL returns browser-only content instead of a file."""


def is_html_response(response):
    """Return True when a response declares HTML content."""
    content_type = response.headers.get("content-type", "").split(";", maxsplit=1)[0]
    return content_type.strip().lower() in {"text/html", "application/xhtml+xml"}


def response_looks_like_browser_verification(response):
    """Return True for small browser-verification pages that set a retry cookie."""
    if not is_html_response(response):
        return False

    body = response.content.lower()
    return b"verifying your browser" in body and b"window.location.reload" in body


_REMOTE_HTTP_THREAD_LOCAL = threading.local()


def _get_remote_http_session():
    """Return a thread-local requests.Session for outbound HTTP connection reuse."""
    session = getattr(_REMOTE_HTTP_THREAD_LOCAL, "session", None)
    if session is None:
        import requests

        session = requests.Session()
        _REMOTE_HTTP_THREAD_LOCAL.session = session
    session.cookies.clear()
    return session


@contextmanager
def open_safe_remote_stream(url, *, headers, timeout=REMOTE_HTTP_TIMEOUT):
    """Open a streaming HTTP response while validating each redirect target."""
    import requests

    current_url = ensure_safe_remote_url(url, context="URL before HTTP fetch")
    session = _get_remote_http_session()

    try:
        redirect_count = 0
        verification_retry_count = 0
        while redirect_count <= MAX_REMOTE_REDIRECTS:
            response = session.get(
                current_url,
                timeout=timeout,
                verify=not DISABLE_SSL_VERIFY,
                allow_redirects=False,
                stream=True,
                headers=headers,
            )

            if response.is_redirect or response.is_permanent_redirect:
                redirect_target = response.headers.get("location")
                response.close()
                redirect_count += 1

                if not redirect_target:
                    raise requests.RequestException("Redirect response missing Location header")

                next_url = urllib.parse.urljoin(current_url, redirect_target)
                current_url = ensure_safe_remote_url(next_url, context="redirect URL")
                continue

            if response.status_code < HTTP_CLIENT_ERROR_MIN:
                if response_looks_like_browser_verification(response):
                    response.close()
                    if verification_retry_count < REMOTE_BROWSER_VERIFICATION_RETRIES:
                        verification_retry_count += 1
                        logger.info(
                            "Remote URL returned a browser verification page; "
                            "retrying once with session cookies: %s",
                            sanitized_url(current_url),
                        )
                        time.sleep(REMOTE_BROWSER_VERIFICATION_RETRY_DELAY_SECONDS)
                        continue
                    raise UnsupportedRemoteContentError(
                        "Remote host returned a browser verification page"
                    )

                if is_html_response(response):
                    response.close()
                    raise UnsupportedRemoteContentError(
                        "Remote URL returned HTML instead of a downloadable file"
                    )

            try:
                yield response, current_url
            finally:
                response.close()
            return
    finally:
        session.cookies.clear()

    raise requests.TooManyRedirects(
        f"Too many redirects while fetching remote URL: {sanitized_url(current_url)}"
    )


def get_dual_file_module_filenames(filename):
    """
    Determine the correct filenames and suffixes for dual-file modules using DUAL_FILE_MODULES.

    Handles both suffix-based and prefix-based matching for pattern_data and sample_data.
    Returns: (filename, suffix, sample_filename, sample_suffix)
    """
    # Use DUAL_FILE_MODULES array for module pattern matching
    suffix = ""
    sample_suffix = ""
    sample_filename = None
    lower_filename = filename.lower()
    # Prefix-based match using DUAL_FILE_MODULES
    for entry in DUAL_FILE_MODULES:
        pat = entry["pattern_data"]
        samp = entry["sample_data"]
        prefix_marker = f"{pat}."
        if lower_filename.startswith(prefix_marker):
            sample_filename = f"{samp}." + filename[len(prefix_marker) :]
            break
    if not sample_filename:
        for entry in DUAL_FILE_MODULES:
            pat = entry["pattern_data"]
            samp = entry["sample_data"]
            suffix_marker = f".{pat}"
            # Suffix-based match
            if lower_filename.endswith(suffix_marker):
                filename = filename[: -len(suffix_marker)]
                sample_filename = filename
                suffix = suffix_marker
                sample_suffix = f".{samp}"
                break
    return filename, suffix, sample_filename, sample_suffix


def guess_dual_file_sample_url(url: str) -> str | None:
    """Guess a companion sample file URL for a dual-file module URL when none was provided."""
    parsed = urllib.parse.urlsplit(url)
    parent, sep, segment = parsed.path.rpartition("/")
    if not segment:
        return None

    decoded_segment = urllib.parse.unquote(segment)
    _, _, sample_name, sample_suffix = get_dual_file_module_filenames(decoded_segment)
    if not sample_name:
        return None

    encoded_parent = urllib.parse.quote(parent, safe="/%:@!$&'()*+,;=-._~")
    encoded_segment = urllib.parse.quote(f"{sample_name}{sample_suffix}", safe=":@!$&'()*+,;=-._~")
    return urllib.parse.urlunsplit(
        (parsed.scheme, parsed.netloc, f"{encoded_parent}{sep}{encoded_segment}", parsed.query, "")
    )


def download_module(
    url,
    cached_path,
    *,
    cache_label,
    external_label,
    wait_seconds=DOWNLOAD_LOCK_WAIT_SECONDS,
    cache_failed_download=True,
):
    """Materialize a downloaded file and report cache-hit state.

    Returns `(cache_hit, error_response)`, where `cache_hit` is `True` only
    when `cached_path` already existed or a concurrent downloader finished
    while we waited. Fresh downloads return `False`, so callers should inspect
    `error_response` and/or `cached_path.exists()` to determine success instead
    of treating the first element as a generic success flag.
    """
    lock_path = cached_path.with_suffix(f"{cached_path.suffix}.lock")
    if cached_path.exists():
        logger.info(
            f"Cache hit for {cache_label}: {sanitized_url(url)}, using cached file: {cached_path}"
        )
        touch_for_lru(cached_path)
        return True, None

    download_lock_acquired = False
    try:
        lock_path.touch(exist_ok=False)
        download_lock_acquired = True
        if not cached_path.exists():
            logger.info(f"Downloading: {sanitized_url(url)}")
            download_started_at = time.perf_counter()
            temp_path = cached_path.with_suffix(f"{cached_path.suffix}.tmp")
            success, error_response = download_and_limit_size(
                url,
                temp_path,
                f"External {external_label}",
                failed_role=external_label,
            )
            if temp_path.exists():
                if success or cache_failed_download:
                    Path.replace(temp_path, cached_path)
                    logger.info(f"Moved partial/complete download to: {cached_path}")
                else:
                    temp_path.unlink(missing_ok=True)
            _log_duration(
                f"Remote {external_label} download",
                download_started_at,
                filename=cached_path.name,
            )
            if not success:
                return False, error_response
    except FileExistsError:
        logger.info(f"Download for {sanitized_url(url)} is already in progress, waiting...")
        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            time.sleep(min(LOCAL_LOCK_POLL_SECONDS, max(0.0, deadline - time.monotonic())))
            if cached_path.exists():
                logger.info(
                    f"Cache hit for {cache_label} completed by another thread: "
                    f"{sanitized_url(url)}, using cached file: {cached_path}"
                )
                touch_for_lru(cached_path)
                return True, None
            if not lock_path.exists():
                break
        if cached_path.exists():
            touch_for_lru(cached_path)
            return True, None
        logger.warning(f"Timeout waiting for download of {sanitized_url(url)}.")
        return False, processing_response("Download in progress.", phase="download")
    finally:
        if download_lock_acquired:
            lock_path.unlink(missing_ok=True)

    return False, None


def ensure_sample_alias(sample_path, sample_alias_path):
    """Point the sample alias path at the downloaded sample artifact.

    UADE expects the sample file to have the same base name as the module file,
    so we keep the downloaded sample at its cache path and create an alias with
    the module-side name.
    """

    def alias_points_to_cached_target():
        if not sample_alias_path.is_symlink():
            return False
        try:
            return sample_alias_path.resolve(strict=False) == sample_path.resolve(strict=False)
        except OSError:
            return False

    if alias_points_to_cached_target():
        return

    if sample_alias_path.exists() or sample_alias_path.is_symlink():
        sample_alias_path.unlink(missing_ok=True)

    try:
        sample_alias_path.symlink_to(sample_path)
    except FileExistsError:
        if alias_points_to_cached_target():
            return
        sample_alias_path.unlink(missing_ok=True)
        sample_alias_path.symlink_to(sample_path)


def prepare_remote_module_source(url, sample_url=None):
    """Validate, download, and resolve a remote module source for probe/convert routes."""
    remote_prepare_started_at = time.perf_counter()
    raw_url = url
    try:
        # Validate raw syntax on both URLs before resolving DNS for either.
        _validate_raw_remote_url(url, context="prepare_remote_module_source (module URL)")
        if sample_url:
            _validate_raw_remote_url(
                sample_url, context="prepare_remote_module_source (sample URL)"
            )
        url = ensure_safe_remote_url(url, context="module URL before cache lookup")
        if sample_url:
            sample_url = ensure_safe_remote_url(
                sample_url, context="sample URL before cache lookup"
            )
    except ValueError:
        return None, json_response({"error": "Unsafe or disallowed URL provided"}, 400)

    filename = extract_filename_from_url(url)
    url_hash = hashlib.md5(
        normalized_remote_cache_url(url).encode(), usedforsecurity=False
    ).hexdigest()

    filename, suffix, sample_filename, sample_suffix = get_dual_file_module_filenames(filename)
    module_path = MODULES_DIR / f"{filename}_{url_hash}{suffix}"
    url_cache_hit, error_response = download_module(
        url,
        module_path,
        cache_label="module",
        external_label="module",
    )
    if error_response:
        return None, error_response

    if not module_path.exists():
        return None, json_response({"error": "Failed to retrieve module file."}, 500)

    sample_file_and_alias = None
    sample_path = None
    sample_alias_path = None
    sample_url_is_guessed = False
    preserve_primary_on_failure = False
    if not sample_url:
        guessed_sample_url = guess_dual_file_sample_url(raw_url)
        if guessed_sample_url and guessed_sample_url != raw_url:
            try:
                _validate_raw_remote_url(
                    guessed_sample_url,
                    context="prepare_remote_module_source (guessed sample URL)",
                )
                sample_url = ensure_safe_remote_url(
                    guessed_sample_url, context="guessed sample URL before cache lookup"
                )
                sample_url_is_guessed = True
                logger.info(
                    "Guessed companion sample URL for %s: %s",
                    sanitized_url(url),
                    sanitized_url(sample_url),
                )
            except ValueError:
                sample_url = None
                preserve_primary_on_failure = True

    if sample_url and sample_url != url:
        if not sample_filename:
            sample_filename = extract_filename_from_url(sample_url)
        sample_url_hash = hashlib.md5(
            normalized_remote_cache_url(sample_url).encode(), usedforsecurity=False
        ).hexdigest()

        sample_path = MODULES_DIR / f"{sample_filename}_{sample_url_hash}{sample_suffix}"
        sample_alias_path = MODULES_DIR / f"{sample_filename}_{url_hash}{sample_suffix}"
        sample_file_and_alias = SampleFileAndAlias(
            sample_path,
            sample_alias_path,
        )

        sample_cache_hit, error_response = download_module(
            sample_url,
            sample_path,
            cache_label="sample file",
            external_label="sample",
            cache_failed_download=not sample_url_is_guessed,
        )
        if error_response:
            if sample_url_is_guessed and error_response.status_code != HTTP_CONFLICT:
                logger.info(
                    "Guessed sample file unavailable for %s; continuing with module only",
                    sanitized_url(url),
                )
                sample_file_and_alias = None
                sample_path = None
                sample_alias_path = None
                preserve_primary_on_failure = True
            else:
                return None, error_response
        else:
            ensure_sample_alias(sample_path, sample_alias_path)
            if sample_cache_hit:
                logger.info(
                    f"Cache hit for sample file: {sanitized_url(sample_url)}, "
                    f"using cached file {sample_path}, linking to {sample_alias_path}"
                )
            else:
                logger.info(f"Cached sample file: {sample_path}, linking to {sample_alias_path}")

    _log_duration(
        "Remote module source preparation",
        remote_prepare_started_at,
        filename=module_path.name,
        sample_filename=sample_path.name if sample_path else None,
        sample_alias=sample_alias_path.name if sample_alias_path else None,
        url_cache_hit=url_cache_hit,
    )
    return (
        ResolvedModuleSource(
            module_path=module_path,
            filename=filename,
            sample_file_and_alias=sample_file_and_alias,
            url_cached=url_cache_hit,
            preserve_primary_on_failure=preserve_primary_on_failure,
        ),
        None,
    )


def prepare_remote_source_from_payload(data):
    """Validate a URL-backed request payload and resolve its remote source."""
    if not isinstance(data, dict):
        return None, json_response({"error": "Invalid JSON body"}, 400)
    if "url" not in data:
        return None, json_response({"error": "No URL provided"}, 400)
    return prepare_remote_module_source(data["url"], data.get("sample_url"))


def convert_url_payload(data):
    """Logic for URL-backed module conversion requests."""
    convert_url_started_at = time.perf_counter()

    try:
        remote_source, error_response = prepare_remote_source_from_payload(data)
        if error_response:
            return error_response

        return convert_resolved_module_source(
            remote_source,
            unsupported_content_policy=UnsupportedContentPolicy.CLIENT_ERROR,
        )
    except Exception:
        logger.exception("Convert URL error")
        return json_response(
            {
                "error": "Internal server error during URL conversion",
                "error_id": "convert_url_internal",
            },
            500,
        )
    finally:
        _log_duration("convert-url request", convert_url_started_at)


@app.route("/convert-url", methods=["POST"])
@limiter.limit(f"{CONVERSION_RATE_LIMIT_PER_MINUTE} per minute")
def convert_url():
    """
    Download a module file from a given URL and convert it for playback.

    Supports an optional 'sample_url' parameter for dual-file (e.g., TFMX, RJP) modules.
    The request JSON should be:
        {
            "url": "<module file URL>",
            "sample_url": "<sample file URL>"  # Optional, only for dual-file modules
        }
    """
    return convert_url_payload(request.get_json(silent=True))


def probe_url_payload(data):
    """Logic for URL-backed metadata probe requests."""
    try:
        remote_source, error_response = prepare_remote_source_from_payload(data)
        if error_response:
            return error_response
        return probe_resolved_module_source(
            remote_source,
            unsupported_content_policy=UnsupportedContentPolicy.CLIENT_ERROR,
        )
    except Exception:
        logger.exception("Probe URL error")
        return json_response(
            {
                "error": "Internal server error during URL probe",
                "error_id": "probe_url_internal",
            },
            500,
        )


@app.route("/probe-url", methods=["POST"])
@limiter.limit(f"{CONVERSION_RATE_LIMIT_PER_MINUTE} per minute")
def probe_url():
    """Validate a remote module and return metadata without converting audio."""
    return probe_url_payload(request.get_json(silent=True))


def sanitized_url(url, *, log=True):
    """
    Sanitize URL for safe logging (removes control/meta chars, line breaks, trims, limits length)
    """
    if not isinstance(url, str):
        return "<non-string URL>"
    # Unquote percent-encodings (so %0d%0a becomes literal CR/LF and can be removed)
    try:
        url = urllib.parse.unquote(url)
    except Exception:
        logger.warning("Failed to unquote URL in sanitized_url", exc_info=True)
    # Normalize unicode to a consistent form
    url = unicodedata.normalize("NFKC", url)
    # Remove bidi controls and Unicode line/paragraph separators that can create fake lines
    url = re.sub(r"[\u202A-\u202E\u2066-\u2069\u2028\u2029]", "", url)
    # Remove ASCII control characters
    url = re.sub(r"[\x00-\x1f\x7f]", "", url)
    # Trim whitespace
    url = url.strip()
    if not log:
        return url
    # Replace remaining non-ASCII / non-printable with \uXXXX escapes so logs are unforgeable
    out_chars = []
    for ch in url:
        o = ord(ch)
        if ASCII_PRINTABLE_MIN <= o <= ASCII_PRINTABLE_MAX:
            out_chars.append(ch)
        else:
            out_chars.append(f"\\u{o:04x}")
    out = "".join(out_chars)
    if len(out) > SANITIZED_URL_LOG_MAX_LEN:
        out = out[:SANITIZED_URL_LOG_MAX_LEN] + "..."
    return out


def normalized_remote_cache_url(url):
    """Return a canonical URL string for remote-download cache keys only."""
    normalized_url = sanitized_url(url, log=False)
    parsed = urllib.parse.urlparse(normalized_url)

    test_only_cache_buster_keys = {
        "_",
        "cache_bust",
        "cachebust",
        "test_id",
    }
    hostname = (parsed.hostname or "").lower()
    filtered_query_pairs = []
    for key, value in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True):
        lowered_key = key.lower()
        is_tracking_param = lowered_key.startswith("utm_")
        is_test_cache_buster = (
            is_test_features_enabled()
            and hostname == "uade-test-http-server"
            and lowered_key in test_only_cache_buster_keys
        )
        if is_tracking_param or is_test_cache_buster:
            continue
        filtered_query_pairs.append((key, value))

    canonical_query = urllib.parse.urlencode(filtered_query_pairs, doseq=True)
    canonical_fragment = ""
    if "api.modarchive" in parsed.netloc.lower():
        canonical_fragment = parsed.fragment

    return urllib.parse.urlunparse(
        (
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            parsed.path,
            parsed.params,
            canonical_query,
            canonical_fragment,
        )
    )


def download_and_limit_size(url, temp_file_path, error_context="", *, failed_role=None):
    """
    Downloads a file from a given URL in chunks, enforcing the maximum allowed download size
    (MAX_DOWNLOAD_SIZE).

    This limit applies to all downloads, including LHA and ZIP archives fetched via URL.
    If the file exceeds the configured limit, the download is aborted and an error is returned.

    Important: When a download exceeds the size limit, the partial file is intentionally
    left on disk and moved to its final cache location. This enables URL caching -
    subsequent requests for the same URL will find the cached file and immediately
    return an error without re-downloading.
    This prevents repeated downloads of oversized files and protects against bandwidth abuse.

    Args:
        url (str): The URL to download.
        temp_file_path (Path): The path to save the downloaded file temporarily.
        error_context (str): Additional context for error messages (e.g., 'External sample',
                             'LHA archive').
        failed_role (str | None): Optional role label ('module' or 'sample') included in error
                                  payloads alongside the sanitized failed filename.

    Returns:
        tuple: (True, None) on success, or (False, json_response) on failure.
    """
    import requests

    downloaded_size = 0
    max_size = app.config["MAX_DOWNLOAD_SIZE"]
    failed_file = _safe_client_filename(extract_filename_from_url(url))

    def _download_error(message: str, status_code: int):
        payload: dict[str, object] = {"error": message}
        if failed_role:
            payload["failed_role"] = failed_role
            payload["failed_file"] = failed_file
        return False, json_response(payload, status_code)

    try:
        # Preserve the download URL's existing decoding before the stream validates it.
        url = sanitized_url(url, log=False)
        # Set a proper User-Agent header
        headers = {
            "User-Agent": f"UADE-Web-Player/{GIT_COMMIT} (https://github.com/rib1/uade-docker)"
        }

        with open_safe_remote_stream(url, headers=headers) as (response, final_url):
            response.raise_for_status()

            # Check Content-Length header first to avoid unnecessary downloads
            content_length = response.headers.get("content-length")
            if content_length:
                try:
                    content_length = int(content_length)
                    if content_length > max_size:
                        logger.warning(
                            f"External download size ({content_length} bytes) exceeds limit "
                            f"before download ({error_context}): {sanitized_url(final_url)}"
                        )
                        # Create zero-byte file to cache that this URL is oversized
                        temp_file_path.touch()
                        return _download_error(
                            f"{error_context} file size exceeds the maximum "
                            f"allowed limit of {max_size / (1024 * 1024):.0f}MB",
                            413,
                        )
                except ValueError:
                    # Invalid Content-Length header, continue with chunked download
                    logger.info(
                        f"Invalid Content-Length header for {sanitized_url(final_url)}, "
                        "continuing with chunked download"
                    )

            try:
                with Path(temp_file_path).open("wb") as fd:
                    for chunk in response.iter_content(chunk_size=8192):
                        fd.write(chunk)
                        downloaded_size += len(chunk)
                        if downloaded_size > max_size:
                            response.close()
                            logger.warning(
                                f"External download exceeded limit during download "
                                f"({error_context}): {sanitized_url(final_url)}"
                            )
                            return _download_error(
                                f"{error_context} file size exceeds the maximum "
                                f"allowed limit of {max_size / (1024 * 1024):.0f}MB",
                                413,
                            )
            except Exception:
                # Clean up partial file on any write error
                if temp_file_path.exists():
                    temp_file_path.unlink(missing_ok=True)
                raise

        return True, None

    except requests.HTTPError as exc:
        status_code = exc.response.status_code if exc.response is not None else None
        if temp_file_path.exists():
            temp_file_path.unlink(missing_ok=True)

        if status_code is not None and HTTP_CLIENT_ERROR_MIN <= status_code < HTTP_SERVER_ERROR_MIN:
            logger.warning(
                f"Remote fetch rejected for {sanitized_url(url)} ({error_context}) "
                f"with HTTP {status_code}"
            )
            return _download_error(
                f"{error_context} URL could not be fetched",
                HTTP_CLIENT_ERROR_MIN,
            )

        upstream_body_snippet = None
        if exc.response is not None and exc.response.text:
            upstream_body_snippet = exc.response.text.strip().replace("\n", " ")[:200]
        logger.warning(
            "Remote fetch failed for %s (%s) with upstream status %s [%s]%s",
            sanitized_url(url),
            error_context,
            status_code if status_code is not None else "unknown",
            type(exc).__name__,
            (f" body={upstream_body_snippet}" if upstream_body_snippet is not None else ""),
        )
        return _download_error(f"Download failed for {error_context}", HTTP_BAD_GATEWAY)
    except UnsupportedRemoteContentError as exc:
        logger.warning(
            "Remote fetch rejected unsupported content for %s (%s): %s",
            sanitized_url(url),
            error_context,
            exc,
        )
        if temp_file_path.exists():
            temp_file_path.unlink(missing_ok=True)
        return _download_error(
            f"{error_context} URL did not return a downloadable file",
            HTTP_CLIENT_ERROR_MIN,
        )
    except ValueError:
        logger.warning(
            f"Rejected unsafe URL while downloading {sanitized_url(url)} ({error_context})",
        )
        if temp_file_path.exists():
            temp_file_path.unlink(missing_ok=True)
        return _download_error("Unsafe or disallowed URL provided", 400)
    except requests.RequestException as exc:
        logger.warning(
            "Remote fetch transport failure for %s (%s): %s: %s",
            sanitized_url(url),
            error_context,
            type(exc).__name__,
            exc,
        )
        # Clean up partial file
        if temp_file_path.exists():
            temp_file_path.unlink(missing_ok=True)
        return _download_error(f"Download failed for {error_context}", HTTP_BAD_GATEWAY)
    except Exception:
        logger.exception(
            "Unexpected error during download for %s (%s)",
            sanitized_url(url),
            error_context,
        )
        # Clean up partial file
        if temp_file_path.exists():
            temp_file_path.unlink(missing_ok=True)
        return False, json_response(
            {"error": f"Unexpected error during {error_context} download"}, 500
        )


def extract_filename_from_url(url):
    """
    Extract a safe filename from a URL.

    For ModArchive, gets the fragment filename.
    For Modland and similar, it gets the last path segment.
    For query-based URLs (Exotica, Scene.org), gets the last segment of the query path.
    Returns a normalized, secure filename string.
    """
    url_for_filename = sanitized_url(url, log=False)
    if url_for_filename.count("api.modarchive"):
        filename = url_for_filename.split("#")[-1]
    elif url_for_filename.count("?file=") or url_for_filename.count("get:"):
        filename = (
            url_for_filename.split("?file=")[-1].split("get:")[-1].split("/")[-1].split("?")[0]
        )
    else:
        filename = url_for_filename.split("/")[-1].split("?")[0]
    return _safe_client_filename(filename)


@app.route("/play/<file_id>", methods=["GET", "HEAD", "OPTIONS"])
@limiter.limit("50 per minute", exempt_when=lambda: request.method == "OPTIONS")
def play_file(file_id):
    """Stream audio file for playback (FLAC or WAV) with range request support."""
    log_play_cors_telemetry()
    if request.method == "OPTIONS":
        return Response("", 204)
    return serve_audio_file(file_id, as_attachment=False)


@app.route("/download/<file_id>")
@limiter.limit(
    f"{DOWNLOAD_RATE_LIMIT} per minute",
    exempt_when=lambda: request.headers.get("Range") is not None,
)
def download_file(file_id):
    """
    Download audio file (FLAC or WAV) with custom filename support.

    Client can pass ?filename=desired_name excluding extension to set the download filename.

    Rate limiting: Apply DOWNLOAD_RATE_LIMIT per minute only to initial requests (no Range header).
    Range requests for chunked downloads are exempt to avoid blocking large file downloads.
    """
    custom_filename = request.args.get("filename")
    if custom_filename:
        custom_filename = _safe_client_filename(custom_filename, fallback=None)
    return serve_audio_file(file_id, as_attachment=True, custom_filename=custom_filename)


def serve_audio_file(file_id, *, as_attachment=False, custom_filename=None):
    """
    Shared logic for serving audio files (FLAC/WAV) with range support.

    If as_attachment is True, sets Content-Disposition for download.
    Also checks remote cache if local file is missing.
    """
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", file_id):
        return json_response({"error": "Invalid file_id"}, 400)
    # Content-addressed artifacts always use 32-char lowercase hex MD5 hashes;
    # short-circuit non-MD5 IDs before touching disk or remote cache.
    safe_file_id = validated_md5_hash(file_id)
    if safe_file_id is None:
        return json_response({"error": "File not found or forbidden"}, 404)

    converted_dir_base = CONVERTED_DIR.resolve()
    try:
        file_path = None
        mimetype = "audio/flac"
        filename = None
        candidate_path = CONVERTED_DIR / f"{safe_file_id}.flac"
        if not candidate_path.exists():
            # Fetch from cache (we don't need the metadata here)
            cached_file, _ = fetch_cached_file(safe_file_id, load_metadata=False)
            if cached_file:
                candidate_path = cached_file

        if candidate_path.exists():
            try:
                # Verify path is within converted_dir_base
                candidate_path.resolve().relative_to(converted_dir_base)
                file_path = candidate_path.resolve()
                # Use custom filename if provided, else fallback to default
                if custom_filename:
                    filename = f"uade_{custom_filename}.flac"
                else:
                    filename = f"uade_{safe_file_id}.flac"
            except ValueError:
                logger.debug(
                    "Skipping candidate outside converted directory: %s",
                    candidate_path,
                )

        if not file_path:
            return json_response({"error": "File not found or forbidden"}, 404)

    except Exception:
        logger.exception("Error serving file %s", safe_file_id)
        return json_response({"error": "Internal server error"}, 500)

    file_size = file_path.stat().st_size

    if request.method == "HEAD":
        response = Response("", 200, mimetype=mimetype)
        response.headers["Content-Length"] = str(file_size)
        response.headers["Accept-Ranges"] = "bytes"
        if as_attachment:
            response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
        else:
            response.headers["Cache-Control"] = "public, max-age=2592000, immutable"
        return response

    # Handle range requests for large downloads (Cloud Run has 32MB response limit)
    range_header = request.headers.get("Range")
    range_info = parse_range_header(range_header, file_size)
    if range_info:
        start, end, length = range_info
        response = Response(stream_file_range(file_path, start, length), 206, mimetype=mimetype)
        # Custom header to indicate only single range requests are supported
        # (for client-side handling)
        response.headers["X-Single-Range-Only"] = "true"
        response.headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"
        response.headers["Content-Length"] = str(length)
        response.headers["Accept-Ranges"] = "bytes"
        if as_attachment:
            response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
        else:
            # Set aggressive client-side cache for audio streaming: one month (2,592,000 seconds)
            # with the 'immutable' directive, as file_id refers to content-hashed, unchanging audio.
            response.headers["Cache-Control"] = "public, max-age=2592000, immutable"
        return response
    if range_header:
        # Malformed or invalid range
        response = Response("", 416)
        response.headers["Content-Range"] = f"bytes */{file_size}"
        return response
    # For large /download requests without a Range header, return the minimal 206 prompt
    # so client-side JavaScript downloads via range requests (see app.js).
    if as_attachment and file_size > MAX_RANGE_CHUNK_BYTES:
        response = Response("", 206, mimetype=mimetype)
        # Custom header to indicate only single range requests are supported
        # (for client-side handling)
        response.headers["X-Single-Range-Only"] = "true"
        response.headers["Content-Range"] = f"bytes 0-0/{file_size}"
        response.headers["Content-Length"] = "0"
        response.headers["Accept-Ranges"] = "bytes"
        response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response
    # Stream the entire file with 200 OK. For large /play responses (> 20 MiB), omit
    # Content-Length so WSGI/Gunicorn uses chunked transfer encoding, which is exempt
    # from Cloud Run's 32 MiB buffered HTTP/1 response limit.
    response = Response(stream_full_file(file_path), mimetype=mimetype)
    if file_size <= MAX_RANGE_CHUNK_BYTES:
        response.headers["Content-Length"] = str(file_size)
    response.headers["Accept-Ranges"] = "bytes"
    if as_attachment:
        response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    else:
        # Set aggressive client-side cache for audio streaming: one month (2,592,000 seconds)
        # with the 'immutable' directive, as file_id refers to content-hashed, unchanging audio.
        response.headers["Cache-Control"] = "public, max-age=2592000, immutable"
    return response


def stream_full_file(file_path, chunk_size=AUDIO_STREAM_CHUNK_SIZE):
    """Yield the entire file in chunks (used for small file streaming)"""
    with Path(file_path).open("rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            yield chunk


def stream_file_range(file_path, start, length, chunk_size=AUDIO_STREAM_CHUNK_SIZE):
    """Yield a byte range from a file (used for range requests)"""
    with Path(file_path).open("rb") as f:
        f.seek(start)
        remaining = length
        while remaining > 0:
            this_chunk = min(chunk_size, remaining)
            chunk = f.read(this_chunk)
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


def parse_range_header(range_header, file_size):
    """
    Parse and validate a Range header for a file of given size.

    Returns (start, end, length) if valid, else None.
    Only supports single range: bytes=start-end, bytes=start-, or bytes=-suffix.
    """
    if not range_header or file_size <= 0:
        return None
    range_match = re.match(r"^bytes=(\d*)-(\d*)$", range_header.strip())
    if not range_match:
        return None
    start_str, end_str = range_match.groups()
    if not start_str and not end_str:
        return None
    if not start_str:
        try:
            suffix_length = int(end_str)
        except ValueError:
            return None
        if suffix_length <= 0:
            return None
        # Preserve the actual tail when clamping to MAX_RANGE_CHUNK_BYTES.
        length = min(suffix_length, file_size, MAX_RANGE_CHUNK_BYTES)
        start = file_size - length
        end = file_size - 1
        return start, end, length
    try:
        start = int(start_str)
    except ValueError:
        return None
    try:
        end = int(end_str) if end_str else file_size - 1
    except ValueError:
        return None
    # Validation: start/end must be within file bounds
    if start < 0 or end < 0 or end < start or start >= file_size:
        return None
    if end >= file_size:
        end = file_size - 1
    # Limit chunk size to 20MiB to stay well under Cloud Run's 32MiB limit
    if end - start >= MAX_RANGE_CHUNK_BYTES:
        end = start + MAX_RANGE_CHUNK_BYTES - 1
    length = end - start + 1
    return start, end, length


def log_queue_probe_capacity_warning():
    """Warn when the queue UI can generate probes faster than the probe rate limit supports."""
    if not rate_limit_enabled:
        logger.info(
            "Skipping queue probe capacity check because rate limiting is disabled "
            "(QUEUE_DROP_FILE_LIMIT=%s, PROBE_UPLOAD_RATE_LIMIT_PER_MINUTE=%s)",
            QUEUE_DROP_FILE_LIMIT,
            PROBE_UPLOAD_RATE_LIMIT_PER_MINUTE,
        )
        return

    minimum_recommended_probe_limit = QUEUE_DROP_FILE_LIMIT * 2
    if minimum_recommended_probe_limit > PROBE_UPLOAD_RATE_LIMIT_PER_MINUTE:
        logger.warning(
            "Queue drop limit and /probe-upload rate limit are misaligned: "
            "QUEUE_DROP_FILE_LIMIT=%s, PROBE_UPLOAD_RATE_LIMIT_PER_MINUTE=%s, "
            "recommended minimum=%s. Users may hit probe rate limits when "
            "dropping files repeatedly within one minute.",
            QUEUE_DROP_FILE_LIMIT,
            PROBE_UPLOAD_RATE_LIMIT_PER_MINUTE,
            minimum_recommended_probe_limit,
        )
        return

    logger.info(
        "Queue drop limit and /probe-upload rate limit are aligned: "
        "QUEUE_DROP_FILE_LIMIT=%s, PROBE_UPLOAD_RATE_LIMIT_PER_MINUTE=%s",
        QUEUE_DROP_FILE_LIMIT,
        PROBE_UPLOAD_RATE_LIMIT_PER_MINUTE,
    )


def log_startup_config() -> None:
    """Log startup metadata, cache summary, and essential runtime configuration."""
    runtime_info = get_runtime_info(include_internal_config=True)
    cache_info = runtime_info.cache
    logger.info(
        "Starting UADE Web Player "
        "(mode: %s, commit: %s, build_time: %s, uade_version: %s, python: %s) on port %s",
        runtime_info.mode,
        runtime_info.version,
        runtime_info.image_build_time,
        runtime_info.uade_version,
        runtime_info.python_version,
        PORT,
    )
    logger.info("Binaries: %s", runtime_info.binaries)
    logger.info(
        "Cache URI: %s (protocol: %s, initialized: %s)",
        CACHE_URI,
        cache_info["protocol"],
        cache_info["initialized"],
    )
    for key, value in runtime_info.config.items():
        logger.info("Config %s: %s", key, value)


log_startup_config()
log_queue_probe_capacity_warning()

# GCS loading and cleanup wait for cache use; other backends keep startup cleanup.
if not isinstance(fs_cache, GoogleCacheFilesystem):
    cleanup_cache_files()

if __name__ == "__main__":
    development_mode = get_app_mode() == "development"
    # Dev-only Flask entrypoint; production containers use Gunicorn from Dockerfile.web.
    app.run(  # nosem
        host="0.0.0.0",  # nosec B104
        port=PORT,
        debug=development_mode,
        use_reloader=development_mode,
    )
