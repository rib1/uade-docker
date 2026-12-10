#!/bin/sh

set -eu

failures=0

pass() {
  echo "PASS: $1"
}

fail() {
  echo "FAIL: $1" >&2
  failures=$((failures + 1))
}

# Import the configured cloud path without allowing the storage SDK to load.
if CACHE_URI=gcs://import-test-bucket/cache RATE_LIMIT_DISABLED=1 python3 - <<'PY'
import builtins
from unittest.mock import patch

original_import = builtins.__import__


def guard_cloud_import(name, *args, **kwargs):
    if name == "google.cloud" or name.startswith("google.cloud."):
        raise AssertionError("Server import must not load the cloud storage SDK")
    return original_import(name, *args, **kwargs)


with patch("builtins.__import__", side_effect=guard_cloud_import):
    import server

    assert server.CACHE_URI == "gcs://import-test-bucket/cache"
    assert server.root_cache == "import-test-bucket/cache"
    assert isinstance(server.fs_cache, server.GoogleCacheFilesystem)
    assert server.fs_cache._bucket_name == "import-test-bucket"
    assert not server.fs_cache.initialized
    assert server.CLEANUP_STATUSES["cache"] == "not_run_yet"
PY
then
  pass "configured GCS cache stays uninitialized during server import"
else
  fail "configured GCS cache initialized during server import"
fi

# Keep cloud-client quotas separate and ignore untrusted entries in the header.
if RATE_LIMIT_DISABLED=0 RATE_LIMIT_TRUSTED_PROXY_HOPS=1 python3 - <<'PY'
import sys

from flask import Flask

import server

assert "flask_limiter" not in sys.modules
assert "asyncio" not in sys.modules

from unittest.mock import patch

probe = Flask(__name__)
server.InMemoryRateLimiter(server.rate_limit_client_ip, app=probe, default_limits=["1 per minute"])
probe.add_url_rule("/", view_func=lambda: "ok")

with probe.test_client() as client:
    for forwarded, expected in (
        ("203.0.113.10", 200),
        ("198.51.100.1, 203.0.113.10", 429),
        ("198.51.100.2, 203.0.113.10", 429),
        ("203.0.113.20", 200),
        ("2001:db8::1", 200),
        ("2001:0db8:0:0:0:0:0:1", 429),
        ("::ffff:203.0.113.10", 429),
    ):
        result = client.get("/", headers={"X-Forwarded-For": forwarded})
        assert result.status_code == expected, (forwarded, result.status_code)

for forwarded in (None, "203.0.113.10, invalid", "fe80::1%arbitrary"):
    headers = {"X-Forwarded-For": forwarded} if forwarded else {"X-Real-IP": "203.0.113.10"}
    with server.app.test_request_context("/", headers=headers, environ_base={"REMOTE_ADDR": "192.0.2.1"}):
        assert server.rate_limit_client_ip() == "192.0.2.1", forwarded

with patch.object(server, "RATE_LIMIT_TRUSTED_PROXY_HOPS", 0):
    with server.app.test_request_context(
        "/", headers={"X-Forwarded-For": "203.0.113.10"},
        environ_base={"REMOTE_ADDR": "192.0.2.1"},
    ):
        assert server.rate_limit_client_ip() == "192.0.2.1"

# Verify per-endpoint default scope, route overrides with exempt_when, and bucket eviction.
scope_app = Flask(__name__)
scope_limiter = server.InMemoryRateLimiter(
    server.rate_limit_client_ip,
    app=scope_app,
    default_limits=("1 per hour",),
)


@scope_app.route("/a")
def route_a():
    return "a"


@scope_app.route("/b")
def route_b():
    return "b"


@scope_app.route("/download")
@scope_limiter.limit(
    "2 per minute",
    exempt_when=lambda: server.request.headers.get("Range") is not None,
)
def route_download():
    return "dl"


clock = [10.0]
with patch.object(server.time, "monotonic", side_effect=lambda: clock[0]):
    with scope_app.test_client() as client:
        hdr = {"X-Forwarded-For": "203.0.113.10"}
        # Default limits are scoped per endpoint, not shared across endpoints.
        assert client.get("/a", headers=hdr).status_code == 200
        assert client.get("/a", headers=hdr).status_code == 429
        assert client.get("/b", headers=hdr).status_code == 200
        assert client.get("/b", headers=hdr).status_code == 429

        # Explicit @limiter.limit() overrides default_limits, including exempt_when().
        assert client.get("/download", headers=hdr).status_code == 200
        assert client.get("/download", headers=hdr).status_code == 200
        assert client.get("/download", headers=hdr).status_code == 429
        for _ in range(5):
            range_hdr = {"X-Forwarded-For": "203.0.113.10", "Range": "bytes=0-1023"}
            assert client.get("/download", headers=range_hdr).status_code == 200

# Verify bounded expired-bucket reclamation and fail-closed overflow (never evicting live quotas).
evict_app = Flask(__name__)
evict_limiter = server.InMemoryRateLimiter(
    server.rate_limit_client_ip,
    app=evict_app,
    default_limits=("2 per minute",),
    max_buckets=2,
    max_reclaim_steps=1,
)


@evict_app.route("/item")
def route_item():
    return "ok"


clock = [10.0]
with patch.object(server.time, "monotonic", side_effect=lambda: clock[0]):
    with evict_app.test_client() as client:
        # Fill both live bucket slots (client 1 at t=10, client 2 at t=11).
        assert client.get("/item", headers={"X-Forwarded-For": "203.0.113.1"}).status_code == 200
        clock[0] = 11.0
        assert client.get("/item", headers={"X-Forwarded-For": "203.0.113.2"}).status_code == 200

        # When all buckets are live, a new client fails closed (429) without evicting live quotas.
        clock[0] = 12.0
        assert client.get("/item", headers={"X-Forwarded-For": "203.0.113.3"}).status_code == 429

        # Refresh client 1 at t=20 (extends its expiry to 80.0 and exhausts its 2/min quota).
        clock[0] = 20.0
        assert client.get("/item", headers={"X-Forwarded-For": "203.0.113.1"}).status_code == 200
        assert client.get("/item", headers={"X-Forwarded-For": "203.0.113.1"}).status_code == 429

        # At t=71.5, client 2 (expiry 71.0) is expired while client 1 (expiry 80.0) is still live.
        # With max_reclaim_steps=1, the first attempt lazily refreshes client 1's heap entry
        # and fails closed; the next attempt reclaims client 2 in 1 step and allows client 3.
        clock[0] = 71.5
        assert client.get("/item", headers={"X-Forwarded-For": "203.0.113.3"}).status_code == 429
        clock[0] = 71.6
        assert client.get("/item", headers={"X-Forwarded-For": "203.0.113.3"}).status_code == 200
        # Client 1 still holds its t=20.0 hit (1/2 used in [11.6, 71.6]), so 1 hit succeeds and the next is 429.
        assert client.get("/item", headers={"X-Forwarded-For": "203.0.113.1"}).status_code == 200
        assert client.get("/item", headers={"X-Forwarded-For": "203.0.113.1"}).status_code == 429
        assert len(evict_limiter._buckets) == 2
        assert len(evict_limiter._expiry_heap) == 2

# Verify multi-rule requests cannot exceed max_buckets when reclamation drops one of their own expired buckets.
multi_app = Flask(__name__)
multi_limiter = server.InMemoryRateLimiter(
    server.rate_limit_client_ip,
    app=multi_app,
    default_limits=("5 per minute",),
    max_buckets=2,
)
second_rule_exempt = [True]


@multi_app.route("/multi")
@multi_limiter.limit("5 per minute")
@multi_limiter.limit("5 per hour", exempt_when=lambda: second_rule_exempt[0])
def route_multi():
    return "multi"


@multi_app.route("/other")
def route_other():
    return "other"


clock = [10.0]
with patch.object(server.time, "monotonic", side_effect=lambda: clock[0]):
    with multi_app.test_client() as client:
        # Bucket 1: /multi rule 0 for client 1 (expires at 70.0).
        assert client.get("/multi", headers={"X-Forwarded-For": "203.0.113.1"}).status_code == 200
        # Bucket 2: /other for client 2 (live until 110.0).
        clock[0] = 50.0
        assert client.get("/other", headers={"X-Forwarded-For": "203.0.113.2"}).status_code == 200
        # At t=80.0, bucket 1 is expired and bucket 2 is live. Enabling rule 1 means /multi needs
        # 2 slots total after reclamation removes bucket 1; with 1 live bucket remaining, cap=2 must reject.
        clock[0] = 80.0
        second_rule_exempt[0] = False
        assert client.get("/multi", headers={"X-Forwarded-For": "203.0.113.1"}).status_code == 429
        assert len(multi_limiter._buckets) <= 2
        assert len(multi_limiter._expiry_heap) == len(multi_limiter._buckets)

# Verify 5 concurrent /probe-url or /convert-url requests from a shared IP stay within
# the 10/minute quota across a 16s download using the actual DOWNLOAD_PROCESSING_RETRY_DELAYS_MS
# from app.js.
import re
from pathlib import Path

app_js_text = Path("/app/static/app.js").read_text(encoding="utf-8")
retry_match = re.search(
    r"const\s+DOWNLOAD_PROCESSING_RETRY_DELAYS_MS\s*=\s*\[([^\]]+)\]",
    app_js_text,
)
assert retry_match is not None, "DOWNLOAD_PROCESSING_RETRY_DELAYS_MS not found in app.js"
assert "function isDownloadProcessingResponse(data)" in app_js_text
assert 'data?.phase !== undefined && data?.phase !== null' in app_js_text and '"Download in progress."' in app_js_text
download_retry_delays_s = [
    int(tok.strip()) / 1000.0 for tok in retry_match.group(1).split(",") if tok.strip()
]
assert download_retry_delays_s, "DOWNLOAD_PROCESSING_RETRY_DELAYS_MS must not be empty"

quota_app = Flask(__name__)
quota_limiter = server.InMemoryRateLimiter(
    server.rate_limit_client_ip,
    app=quota_app,
    default_limits=("200 per hour",),
)
download_complete_at = 16.0
quota_clock = [0.0]


@quota_app.route("/probe-url", methods=["POST"])
@quota_limiter.limit(f"{server.CONVERSION_RATE_LIMIT_PER_MINUTE} per minute")
def simulated_probe_url():
    if quota_clock[0] + server.DOWNLOAD_LOCK_WAIT_SECONDS < download_complete_at:
        return server.processing_response("Download in progress.", phase="download")
    return server.json_response({"ok": True, "playable": True, "module_name": "fixture"}, 200)


@quota_app.route("/convert-url", methods=["POST"])
@quota_limiter.limit(f"{server.CONVERSION_RATE_LIMIT_PER_MINUTE} per minute")
def simulated_convert_url():
    if quota_clock[0] + server.DOWNLOAD_LOCK_WAIT_SECONDS < download_complete_at:
        return server.processing_response("Download in progress.", phase="download")
    return server.json_response({"success": True, "file_id": "a" * 32}, 200)


@quota_app.route("/legacy-download", methods=["POST"])
@quota_limiter.limit(f"{server.CONVERSION_RATE_LIMIT_PER_MINUTE} per minute")
def simulated_legacy_download():
    # Simulates a rolled-back server omitting the explicit phase field.
    if quota_clock[0] + server.DOWNLOAD_LOCK_WAIT_SECONDS < download_complete_at:
        return server.json_response(
            {"error": "Download in progress.", "status": "processing", "retryable": True}, 409
        )
    return server.json_response({"success": True, "file_id": "a" * 32}, 200)


with patch.object(server.time, "monotonic", side_effect=lambda: quota_clock[0]):
    with quota_app.test_client() as client:
        for idx, route_path in enumerate(("/probe-url", "/convert-url", "/legacy-download")):
            shared_ip = {"X-Forwarded-For": f"203.0.113.{77 + idx}"}
            quota_clock[0] = 0.0
            first_resp = client.post(route_path, headers=shared_ip)
            assert first_resp.status_code == 409
            first_body = first_resp.get_json()
            is_download = (
                first_body["phase"] == "download"
                if first_body.get("phase") is not None
                else first_body.get("error") == "Download in progress."
            )
            assert is_download, (route_path, first_body)
            pending_followers = 4
            for _ in range(pending_followers):
                assert client.post(route_path, headers=shared_ip).status_code == 409

            current_time = float(server.DOWNLOAD_LOCK_WAIT_SECONDS)
            for delay_s in download_retry_delays_s:
                current_time += delay_s
                quota_clock[0] = current_time
                next_pending = 0
                for _ in range(pending_followers):
                    resp = client.post(route_path, headers=shared_ip)
                    assert resp.status_code in (200, 409), (route_path, current_time, resp.status_code)
                    if resp.status_code == 409:
                        next_pending += 1
                pending_followers = next_pending
                if pending_followers == 0:
                    break
                current_time += float(server.DOWNLOAD_LOCK_WAIT_SECONDS)
            assert pending_followers == 0, f"{route_path} followers did not succeed within retry schedule"
PY
then
  pass "rate limiter separates clients behind a trusted proxy and ignores untrusted addresses"
else
  fail "rate limiter trusted proxy behavior"
fi

# Preserve the outbound path and distinguish the two validation stages in logs.
if python3 - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from requests import Response

import server

url = "https://example.com/dir%25252Ffixture.mod"
response = Response()
response.status_code = 200
response.headers["Content-Type"] = "application/octet-stream"
response._content = b"fixture"
response._content_consumed = True

with (
    TemporaryDirectory() as tmp_dir,
    patch.object(server, "MODULES_DIR", Path(tmp_dir)),
    patch("socket.getaddrinfo", return_value=[(None, None, None, "", ("8.8.8.8", 0))]),
    patch("requests.Session.get", return_value=response) as get,
    TestCase().assertLogs(server.logger, "INFO") as logs,
):
    source, error = server.prepare_remote_module_source(url)
    assert error is None, error
    assert source.module_path.read_bytes() == b"fixture"
    assert get.call_count == 1, get.call_count
    assert get.call_args.args[0] == "https://example.com/dir/fixture.mod", get.call_args
    accepted = [line for line in logs.output if "is_safe_url: accepted" in line]
    assert len(accepted) == 2, accepted
    assert "before cache lookup" in accepted[0], accepted
    assert "before HTTP fetch" in accepted[1], accepted
    assert get.call_args.kwargs.get("timeout") == server.REMOTE_HTTP_TIMEOUT, get.call_args

# Early-exit validation must reject syntax/whitespace/length/literal-semicolon errors without DNS
# or HTTP, while still allowing percent-encoded semicolons (%3B) in filenames.
with (
    patch("socket.getaddrinfo") as mock_dns,
    patch("requests.Session.get") as mock_http,
):
    for bad_url in (
        "https://modland.com/pub/modules/space_debris.mod'",
        "https://modland.com/pub/modules/space_debris.mod>1",
        "https://modland.com/pub/../etc/passwd",
        "https://modland.com/pub/" + ("a" * 2100),
    ):
        assert not server.is_safe_url(bad_url, context="early-exit test"), bad_url

    with server.app.app_context():
        for rejected_raw in (
            "https://modland.com/pub/modules/space_debris.mod / (DBMS_SESSION.SLEEP(15))",
            "https://modland.com/pub/modules/smpl.turrican and exists (1) --",
            "https://modland.com/pub/modules/space_debris.mod;sleep15;",
            "https://modland.com/pub/" + ("b" * 2100),
            "http://[::1",
            "https://example.com:invalidport/space_debris.mod",
        ):
            source, err = server.prepare_remote_module_source(rejected_raw)
            assert source is None and err is not None
            assert err.status_code == 400
            # Malformed sample_url must also return 400 (never 500).
            source2, err2 = server.prepare_remote_module_source(
                "https://modland.com/pub/modules/space_debris.mod", rejected_raw
            )
            assert source2 is None and err2 is not None
            assert err2.status_code == 400

    assert mock_dns.call_count == 0, mock_dns.call_count
    assert mock_http.call_count == 0, mock_http.call_count

# Oversized URLs must be rejected before sanitized_url() processes the whole string.
with patch.object(server, "sanitized_url", side_effect=AssertionError("sanitized_url must not run")):
    assert not server.is_safe_url("https://modland.com/pub/" + ("c" * 2100), context="size-guard")

# Percent-encoded semicolons (%3B) in filenames must remain allowed.
with (
    TemporaryDirectory() as tmp_dir,
    patch.object(server, "MODULES_DIR", Path(tmp_dir)),
    patch("socket.getaddrinfo", return_value=[(None, None, None, "", ("8.8.8.8", 0))]),
    patch("requests.Session.get", return_value=response),
):
    source, err = server.prepare_remote_module_source("https://example.com/Example%3Bmix.mod")
    assert err is None and source is not None, err

with patch.object(
    server, "fetch_cached_file", side_effect=AssertionError("cache must not be queried for non-MD5 file_id")
):
    with server.app.test_client() as client:
        resp = client.get("/play/not-a-real-file-id")
        assert resp.status_code == 404
        assert "File not found or forbidden" in resp.get_data(as_text=True)

# Request-triggered local cleanup must never block when LOCAL_CLEANUP_LOCK is held
# (run on a second thread with a bounded join so a blocking regression fails instead of deadlocking),
# and download_module must return a retryable 409 within the short wait budget.
import threading

cleanup_errors = []


def invoke_request_cleanup():
    try:
        server.run_local_cleanup_locked(source="request")
    except Exception as exc:  # pragma: no cover - defensive test capture
        cleanup_errors.append(exc)


with server.LOCAL_CLEANUP_LOCK:
    with patch.object(
        server, "_cleanup_old_files_impl", side_effect=AssertionError("cleanup should not run")
    ):
        worker = threading.Thread(target=invoke_request_cleanup, daemon=True)
        worker.start()
        worker.join(timeout=2.0)
        assert not worker.is_alive(), "request-triggered local cleanup blocked on held lock"
        assert not cleanup_errors, cleanup_errors

with TemporaryDirectory() as tmp_dir, server.app.app_context():
    cached_path = Path(tmp_dir) / "test.mod_deadbeef"
    lock_path = cached_path.with_suffix(f"{cached_path.suffix}.lock")
    lock_path.touch()
    started = server.time.monotonic()
    hit, err = server.download_module(
        "https://example.com/test.mod",
        cached_path,
        cache_label="module",
        external_label="module",
        wait_seconds=0.3,
    )
    elapsed = server.time.monotonic() - started
    assert not hit and err is not None
    assert err.status_code == 409
    assert elapsed < 1.5, elapsed
    payload = err.get_json()
    assert payload["status"] == "processing" and payload["retryable"] is True
    assert payload["phase"] == "download", payload
    conv_payload = server.processing_response().get_json()
    assert conv_payload["phase"] == "conversion", conv_payload
PY
then
  pass "multiply encoded module URL keeps its outbound path and logs both validation stages"
else
  fail "multiply encoded module URL changed its outbound path"
fi

# The web image must not run its application or native converter as root.
if [ "$(id -u)" -ne 0 ]; then
  pass "runtime process is non-root"
else
  fail "runtime process is root"
fi

# A runtime image must not expose the host Docker control socket.
if [ ! -e /var/run/docker.sock ]; then
  pass "Docker socket is not present"
else
  fail "Docker socket is present"
fi

# A setuid converter can regain root even when the container starts non-root.
uade_permissions="$(stat -c '%A' /usr/local/bin/uade123 2>/dev/null || true)"
uade_mode="$(stat -c '%a' /usr/local/bin/uade123 2>/dev/null || true)"
case "$uade_permissions" in
  ???s*|???S*)
    fail "uade123 has a setuid bit (mode $uade_mode)"
    ;;
  *)
    pass "uade123 is not setuid (mode ${uade_mode:-unknown})"
    ;;
esac

# Conversion storage is writable; application and system paths are not.
for writable_dir in /tmp/modules /tmp/converted /tmp/cache; do
  mkdir -p "$writable_dir"
  marker="$writable_dir/.runtime-hardening-check"
  if touch "$marker" 2>/dev/null; then
    rm -f "$marker"
    pass "$writable_dir is writable for managed artifacts"
  else
    fail "$writable_dir is not writable for managed artifacts"
  fi
done

for protected_dir in /app /usr/local/bin; do
  marker="$protected_dir/.runtime-hardening-check"
  if touch "$marker" 2>/dev/null; then
    rm -f "$marker"
    fail "$protected_dir is writable by the runtime user"
  else
    pass "$protected_dir is protected from runtime writes"
  fi
done

# Module smoke tests run with no-new-privileges, so the inherited SUID bit
# cannot elevate UADE. This catches format-specific conversion regressions.
if command -v setpriv >/dev/null 2>&1 && [ -d /fixtures/modules ]; then
  for module in space_debris.mod stormlord.ahx mdat.turrican_2_level_0-intro; do
    module_path="/fixtures/modules/$module"
    output_path="/tmp/runtime-hardening-${module}.wav"
    if [ ! -f "$module_path" ]; then
      fail "fixture is missing: $module"
      continue
    fi
    if setpriv --no-new-privs /usr/local/bin/uade123 -t 1 -f "$output_path" "$module_path" \
      >/dev/null 2>&1; then
      pass "${module} converts without privilege elevation"
      rm -f "$output_path"
    else
      fail "${module} requires privilege elevation or does not convert"
    fi
  done
else
  fail "setpriv and module fixtures are required for non-SUID conversion checks"
fi

# Exercise the retired-feature contracts against real conversion tools.
if python3 - <<'PY'
import os
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path
from unittest.mock import patch

with tempfile.TemporaryDirectory(prefix="conversion-contracts-", dir="/tmp") as temporary:
    root = Path(temporary)
    with (
        patch.dict(os.environ, {"TMPDIR": temporary, "CACHE_URI": f"file://{root}/cache"}),
        patch.object(tempfile, "tempdir", None),
    ):
        import server

        with (
            patch.dict(os.environ, {"GIT_COMMIT": "supplied-build-commit"}),
            patch.object(server.subprocess, "run", side_effect=AssertionError("Git invoked")),
        ):
            assert server.get_git_commit() == "supplied-build-commit"
        with patch.dict(os.environ, {}, clear=True):
            with patch.object(
                server.subprocess, "run",
                return_value=subprocess.CompletedProcess([], 0, stdout="local-commit\n"),
            ):
                assert server.get_git_commit() == "local-commit"
            with patch.object(server.subprocess, "run", side_effect=FileNotFoundError):
                assert server.get_git_commit() == "unknown"

        wav = root / "counter.wav"
        with wave.open(str(wav), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(16000)
            audio.writeframes(b"\0\0" * 16000)
        with patch.dict(os.environ, {"UADE_TEST_MODE": "0"}):
            assert server.compress_to_flac(wav, root / "production.flac")
            assert not server.FLAC_COMPRESSION_COUNTS
        with patch.dict(os.environ, {"UADE_TEST_MODE": "1"}):
            assert server.compress_to_flac(wav, root / "test.flac")
            assert server.FLAC_COMPRESSION_COUNTS == {"test": 1}

        module = server.MODULES_DIR / "fallback.mod"
        shutil.copyfile("/fixtures/modules/space_debris.mod", module)
        with (
            patch.dict(os.environ, {"UADE_TEST_MODE": "0"}),
            patch.object(server, "compress_to_flac", return_value=False),
        ):
            result = server.process_audio_conversion(module)
        assert result.success, result.error
        assert result.final_file is not None and result.final_file.suffix == ".wav"
        assert result.final_file.is_file()
        response = server.app.test_client().get(
            f"/play/{result.cache_hash}", headers={"Range": "bytes=0-63"}
        )
        assert response.status_code == 206
        assert response.mimetype == "audio/wav"
        assert len(response.data) == 64
        result.final_file.unlink()
        response = server.app.test_client().get(
            f"/play/{result.cache_hash}", headers={"Range": "bytes=0-63"}
        )
        assert response.status_code == 206 and response.mimetype == "audio/wav"
        assert len(response.data) == 64
        assert server.FLAC_COMPRESSION_COUNTS == {"test": 1}
PY
then
  pass "build commit precedence, local Git fallback, test-only counters, and WAV fallback"
else
  fail "conversion cleanup contracts"
fi

if CACHE_ACCESS_UPDATE_INTERVAL_SECONDS=300 RATE_LIMIT_DISABLED=1 python3 - <<'PY'
import json
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import server

with tempfile.TemporaryDirectory() as tmp:
    cache_dir = Path(tmp) / "cache"
    cache_dir.mkdir()
    cache_hash = "a" * 32
    sidecar = cache_dir / f"{cache_hash}{server.CACHE_ACCESS_RECORD_SUFFIX}"

    base_wall = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    sidecar.write_text(
        json.dumps({"last_accessed_at": (base_wall - timedelta(seconds=299)).isoformat()}),
        encoding="utf-8",
    )

    class FixedDateTime(datetime):
        current = base_wall

        @classmethod
        def now(cls, tz=None):
            return cls.current if tz is not None else cls.current.replace(tzinfo=None)

    monotonic_now = 1000.0
    with (
        patch.object(server, "root_cache", str(cache_dir)),
        patch.object(server, "fs_cache", server.LocalCacheFilesystem()),
        patch.object(server, "datetime", FixedDateTime),
        patch.object(server.time, "monotonic", side_effect=lambda: monotonic_now),
    ):
        server.CACHE_ACCESS_RECENT_UPDATES.clear()

        # At age 299s (< 300s), sidecar should not be rewritten and throttle must backdate by 299s.
        server.update_cache_access_record(cache_hash)
        record_after_read = json.loads(sidecar.read_text(encoding="utf-8"))
        assert record_after_read["last_accessed_at"] == (base_wall - timedelta(seconds=299)).isoformat()
        assert abs(server.CACHE_ACCESS_RECENT_UPDATES[cache_hash] - 701.0) < 1e-6

        # 2s later (age 301s >= 300s), the original deadline has passed so sidecar must refresh.
        FixedDateTime.current = base_wall + timedelta(seconds=2)
        monotonic_now = 1002.0
        server.update_cache_access_record(cache_hash)
        record_after_expiry = json.loads(sidecar.read_text(encoding="utf-8"))
        assert record_after_expiry["last_accessed_at"] == (base_wall + timedelta(seconds=2)).isoformat()

        # Filling past CACHE_ACCESS_RECENT_MAX_ENTRIES must evict only the oldest entry.
        server.CACHE_ACCESS_RECENT_UPDATES.clear()
        limit = server.CACHE_ACCESS_RECENT_MAX_ENTRIES
        for i in range(limit):
            server._record_cache_access_update(f"{i:032x}", float(i + 1))
        server._record_cache_access_update("f" * 32, float(limit + 1))
        assert len(server.CACHE_ACCESS_RECENT_UPDATES) == limit
        assert f"{0:032x}" not in server.CACHE_ACCESS_RECENT_UPDATES
        assert f"{1:032x}" in server.CACHE_ACCESS_RECENT_UPDATES
        assert ("f" * 32) in server.CACHE_ACCESS_RECENT_UPDATES
PY
then
  pass "cache-access throttle preserves original refresh deadline and evicts oldest entry"
else
  fail "cache-access throttle deadline or eviction contract"
fi

if RATE_LIMIT_DISABLED=1 python3 - <<'PY'
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch

import server

with tempfile.TemporaryDirectory() as tmp:
    tmp_path = Path(tmp)
    modules_dir = tmp_path / "modules"
    converted_dir = tmp_path / "converted"
    cache_dir = tmp_path / "cache"
    for directory in (modules_dir, converted_dir, cache_dir):
        directory.mkdir()

    zip_path = modules_dir / "space_debris.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write("/fixtures/modules/space_debris.mod", arcname="space_debris.mod")

    lha_header_path = modules_dir / "fake.lha"
    lha_header_path.write_bytes(b"\x00\x00-lh5-\x00\x00\x00\x00")

    assert server._detect_archive_type(zip_path) == "ZIP"
    assert server._detect_archive_type(lha_header_path) == "LHA"
    assert server._detect_archive_type(Path("/fixtures/modules/space_debris.mod")) is None

    with (
        patch.object(server, "MODULES_DIR", modules_dir),
        patch.object(server, "CONVERTED_DIR", converted_dir),
        patch.object(server, "root_cache", str(cache_dir)),
        patch.object(server, "fs_cache", server.LocalCacheFilesystem()),
    ):
        server.ARCHIVE_RESOLUTION_CACHE.clear()
        with server.app.test_request_context("/convert-url", method="POST"):
            resp1 = server.process_module_and_respond(zip_path, "space_debris.zip")
            assert resp1.status_code == 200
            payload1 = resp1.get_json()
            assert payload1["success"] is True
            file_id = payload1["file_id"]

        # Warm convert and probe hits must skip re-extraction completely.
        with patch.object(server, "extract_zip", side_effect=AssertionError("extract_zip should not run")):
            with server.app.test_request_context("/convert-url", method="POST"):
                resp2 = server.process_module_and_respond(zip_path, "space_debris.zip", url_cached=True)
                assert resp2.status_code == 200
                assert resp2.get_json()["cached"] is True
            with server.app.test_request_context("/probe-url", method="POST"):
                probe_resp = server.process_module_probe_response(zip_path, "space_debris.zip", url_cached=True)
                assert probe_resp.status_code == 200
                assert probe_resp.get_json()["playable"] is True

        # Transient FileNotFoundError during fast-path lookup must fall back cleanly to extraction.
        original_cached_lookup = server._cached_conversion_result
        lookup_calls = {"count": 0}

        def flaky_cached_lookup(*args, **kwargs):
            lookup_calls["count"] += 1
            if lookup_calls["count"] == 1:
                raise FileNotFoundError("transient cache eviction during fast-path lookup")
            return original_cached_lookup(*args, **kwargs)

        with (
            patch.object(server, "_cached_conversion_result", side_effect=flaky_cached_lookup),
            server.app.test_request_context("/convert-url", method="POST"),
        ):
            flaky_resp = server.process_module_and_respond(
                zip_path, "space_debris.zip", url_cached=True
            )
            assert flaky_resp.status_code == 200
            assert flaky_resp.get_json()["file_id"] == file_id

        # Evicting the cached audio must fall back cleanly to normal extraction and reconversion.
        (converted_dir / f"{file_id}.flac").unlink(missing_ok=True)
        (cache_dir / f"{file_id}.flac").unlink(missing_ok=True)
        with server.app.test_request_context("/convert-url", method="POST"):
            resp3 = server.process_module_and_respond(zip_path, "space_debris.zip")
            assert resp3.status_code == 200
            assert resp3.get_json()["file_id"] == file_id

        # Capacity bound evicts only the oldest entry.
        server.ARCHIVE_RESOLUTION_CACHE.clear()
        limit = server.ARCHIVE_RESOLUTION_CACHE_MAX_ENTRIES
        for i in range(limit):
            server._record_cached_archive_resolution(f"{i:032x}", f"{i:032x}", f"mod_{i}.mod")
        server._record_cached_archive_resolution("f" * 32, "e" * 32, "latest.mod")
        assert len(server.ARCHIVE_RESOLUTION_CACHE) == limit
        assert f"{0:032x}" not in server.ARCHIVE_RESOLUTION_CACHE
        assert f"{1:032x}" in server.ARCHIVE_RESOLUTION_CACHE
        assert ("f" * 32) in server.ARCHIVE_RESOLUTION_CACHE
PY
then
  pass "archive detection and warm cache-hit extraction skip contracts"
else
  fail "archive cache-hit optimization contracts"
fi

if python3 - <<'PY'
import tempfile
from pathlib import Path
from unittest.mock import patch

import server

cap = server.MAX_RANGE_CHUNK_BYTES

# Suffix-byte and forward-range parsing contracts.
assert server.parse_range_header("bytes=-64", 1000) == (936, 999, 64)
assert server.parse_range_header("bytes=-2000", 1000) == (0, 999, 1000)
# Suffix larger than cap must preserve the actual tail of the file.
large_size = 50 * 1024 * 1024
suffix_over_cap = 30 * 1024 * 1024
assert server.parse_range_header(f"bytes=-{suffix_over_cap}", large_size) == (
    large_size - cap,
    large_size - 1,
    cap,
)
assert server.parse_range_header("bytes=0-", large_size) == (0, cap - 1, cap)
assert server.parse_range_header("bytes=-0", 1000) is None
assert server.parse_range_header("bytes=-", 1000) is None
assert server.parse_range_header("bytes=0-10", 0) is None

with tempfile.TemporaryDirectory() as tmpdir:
    converted_dir = Path(tmpdir) / "converted"
    converted_dir.mkdir(parents=True, exist_ok=True)
    file_id = "a" * 32
    payload = bytes(range(256))
    (converted_dir / f"{file_id}.flac").write_bytes(payload)

    with (
        patch.object(server, "CONVERTED_DIR", converted_dir),
        patch.object(server, "fetch_cached_file", side_effect=AssertionError("unexpected cache lookup")),
    ):
        client = server.app.test_client()

        # OPTIONS preflight returns 204 with CORS headers and no cache lookup.
        opt_resp = client.options(f"/play/{file_id}")
        assert opt_resp.status_code == 204
        assert opt_resp.data == b""
        assert opt_resp.headers.get("Access-Control-Allow-Origin") == "*"
        assert opt_resp.headers.get("Access-Control-Allow-Methods") == "GET, HEAD, OPTIONS"
        assert opt_resp.headers.get("Access-Control-Allow-Headers") == "Range"
        assert opt_resp.headers.get("Access-Control-Max-Age") == "86400"
        assert "Content-Range" in opt_resp.headers.get("Access-Control-Expose-Headers", "")

        # HEAD ignores Range and returns 200 with full Content-Length and empty body.
        head_resp = client.head(f"/play/{file_id}", headers={"Range": "bytes=0-15"})
        assert head_resp.status_code == 200
        assert head_resp.data == b""
        assert head_resp.headers.get("Content-Length") == str(len(payload))
        assert head_resp.headers.get("Accept-Ranges") == "bytes"
        assert head_resp.headers.get("Access-Control-Allow-Origin") == "*"

        # Suffix range returns exact tail bytes and CORS headers.
        suffix_resp = client.get(f"/play/{file_id}", headers={"Range": "bytes=-16"})
        assert suffix_resp.status_code == 206
        assert suffix_resp.data == payload[-16:]
        assert suffix_resp.headers.get("Content-Range") == f"bytes 240-255/{len(payload)}"
        assert suffix_resp.headers.get("Access-Control-Allow-Origin") == "*"

        # Invalid range returns 416 with RFC Content-Range and CORS headers.
        bad_range_resp = client.get(f"/play/{file_id}", headers={"Range": "bytes=-0"})
        assert bad_range_resp.status_code == 416
        assert bad_range_resp.headers.get("Content-Range") == f"bytes */{len(payload)}"
        assert bad_range_resp.headers.get("Access-Control-Allow-Origin") == "*"

        # Large file without Range: /play streams 200 without Content-Length; /download keeps empty 206.
        with patch.object(server, "MAX_RANGE_CHUNK_BYTES", 128):
            play_large = client.get(f"/play/{file_id}")
            assert play_large.status_code == 200
            assert play_large.data == payload
            assert "Content-Length" not in play_large.headers
            assert play_large.headers.get("Accept-Ranges") == "bytes"
            assert play_large.headers.get("Access-Control-Allow-Origin") == "*"

            dl_large = client.get(f"/download/{file_id}")
            assert dl_large.status_code == 206
            assert dl_large.data == b""
            assert dl_large.headers.get("Content-Length") == "0"
            assert dl_large.headers.get("Content-Range") == f"bytes 0-0/{len(payload)}"
            assert "Access-Control-Allow-Origin" not in dl_large.headers

        # Non-/play endpoints must not carry wildcard CORS, and Cast CSP stays scoped to index.
        health_resp = client.get("/health")
        assert health_resp.status_code == 200
        assert "Access-Control-Allow-Origin" not in health_resp.headers
        assert (
            health_resp.headers.get("Content-Security-Policy")
            == "default-src 'self'; base-uri 'self'; form-action 'self'; frame-ancestors 'self'"
        )
        index_resp = client.get("/")
        assert index_resp.status_code == 200
        assert "https://www.gstatic.com" in index_resp.headers.get("Content-Security-Policy", "")
        assert "Access-Control-Allow-Origin" not in index_resp.headers

        # Limiter 429 on /play must still carry scoped CORS, and OPTIONS must not consume quota.
        with patch.object(server.limiter, "enabled", True):
            orig_rules = server.limiter._route_limits.get(server.play_file)
            server.limiter._route_limits[server.play_file] = [
                (1, 60.0, lambda: server.request.method == "OPTIONS"),
            ]
            server.limiter._buckets.clear()
            server.limiter._expiry_heap.clear()
            try:
                assert client.options(f"/play/{file_id}").status_code == 204
                assert client.options(f"/play/{file_id}").status_code == 204
                assert client.get(f"/play/{file_id}").status_code == 200
                limited_resp = client.get(f"/play/{file_id}")
                assert limited_resp.status_code == 429
                assert limited_resp.headers.get("Access-Control-Allow-Origin") == "*"
                assert "Content-Range" in limited_resp.headers.get(
                    "Access-Control-Expose-Headers", ""
                )
            finally:
                if orig_rules is not None:
                    server.limiter._route_limits[server.play_file] = orig_rules
                server.limiter._buckets.clear()
                server.limiter._expiry_heap.clear()
PY
then
  pass "/play suffix range, HEAD, large-file 200, and scoped CORS contracts"
else
  fail "/play suffix range, HEAD, large-file 200, and scoped CORS contracts"
fi

if [ "$failures" -ne 0 ]; then
  echo "Runtime hardening checks failed: $failures" >&2
  exit 1
fi

echo "Runtime hardening checks passed"
