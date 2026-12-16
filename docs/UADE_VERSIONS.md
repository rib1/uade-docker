# UADE Base Image Versions Changelog

This file tracks all published versions of the `uade-cli` base Docker image and their deployment status.

## Current Stable Version

**`3.05-base.6`** (latest published stable release)

---

## Version History

### 3.05-base.6 (2026-12-15) [TWO-STAGE CLI BUILD]

- **Image:** `ghcr.io/rib1/uade-cli:3.05-base.6`
- **UADE Binary Version:** 3.05 (stable)
- **Status:** Stable version (published)
- **Base Image:** `debian:stable-slim`

**Changes:**

- Converted `Dockerfile` to a 2-stage build (`builder` → `debian:stable-slim`) so build-toolchain layers (`build-essential`, `git`, `meson`, `libsdl2-dev`, etc.) are excluded from the final runtime image (~171 MB uncompressed)
- Updated Debian security-revision wildcard pins for `ca-certificates` (`20250419+deb13u*`) and `rsync` (`3.5.0+ds1-0+deb13u*`)
- Preserved non-setuid `uade123` (`755`) and non-root `uadeuser` runtime hardening
- Bumped the build number to `3.05-base.6`

**Testing:**

- ✅ Local 2-stage build succeeds (`~171 MB` uncompressed)
- ✅ Verified `uade123 3.05`, `--help`, non-setuid `755` permissions, `uade-convert`/`curl`/`rsync`/`unzip`/`lha`, and zero missing shared libraries under `--cap-drop=ALL --security-opt=no-new-privileges`
- ✅ Repository code quality suite passes (Hadolint + docs checks)

**Deployment Status:**

- Available as: `ghcr.io/rib1/uade-cli:3.05-base.6`, `ghcr.io/rib1/uade-cli:3.05-base`, `ghcr.io/rib1/uade-cli:latest`
- Verified binary: `uade123 3.05`; runtime binary is non-setuid

---

### 3.05-base.5 (2026-10-22) [NON-SETUID CLI RUNTIME HARDENING]

- **Image:** `ghcr.io/rib1/uade-cli:3.05-base.5`
- **UADE Binary Version:** 3.05 (stable)
- **Status:** Stable version (published)
- **Base Image:** `debian:stable-slim`

**Changes:**

- Removed the legacy setuid workaround from `uade123`
- Keeps CLI conversion unprivileged; emulated Amiga audio activity does not require host audio-device access
- Bumped the build number according to the Docker Base Image Versioning Schema

**Testing:**

- ✅ Hardened CLI smoke conversions passed as `uadeuser` with `CAP_DROP=ALL` and `no-new-privileges`
- ✅ Exotic source formats converted successfully without privilege elevation
- ✅ Local repository quality and endpoint integration suites pass for this change

**Deployment Status:**

- Available as: `ghcr.io/rib1/uade-cli:3.05-base.5`
- Verified binary: `uade123 3.05`; runtime binary is non-setuid

---

### 3.05-base.4 (2026-05-25) [DEBIAN RUNTIME PACKAGE REVISION RESILIENCE]

- **Image:** `ghcr.io/rib1/uade-cli:3.05-base.4`
- **UADE Binary Version:** 3.05 (stable)
- **Status:** Stable version
- **Base Image:** `debian:stable-slim`

**Changes:**

- Changed runtime `curl` and `rsync` pins in `Dockerfile` to Debian security-revision wildcard pins
- Allows Debian `deb13u*` security revision updates without breaking image builds when a single revision leaves the current package index
- Keeps package families constrained while avoiding stale exact runtime pins
- Version bump to `3.05-base.4`

**Features:**

- All features from `3.05-base.3`
- More resilient CLI image rebuilds when Debian stable publishes new `curl` or `rsync` security revisions

**Testing:**

- ✅ Repository code quality suite passes after the Dockerfile update
- ✅ Endpoint integration suite passes
- ✅ CLI image builds locally with `docker build -f Dockerfile -t uade-cli:3.05-base.4 .`
- ✅ CLI image reports `uade123 3.05` and the help command works

**Deployment Status:**

- Available as: `ghcr.io/rib1/uade-cli:3.05-base.4`, `ghcr.io/rib1/uade-cli:3.05-base`, `ghcr.io/rib1/uade-cli:latest`
- Verified binary: `uade123 3.05`

---

### 3.05-base.3 (2026-03-16) [SECURITY/COMPLIANCE PACKAGE PINNING]

- **Image:** `ghcr.io/rib1/uade-cli:3.05-base.3`
- **UADE Binary Version:** 3.05 (stable)
- **Status:** Stable version
- **Base Image:** `debian:stable-slim`

**Changes:**

- Pinned build-stage `apt-get` package versions in `Dockerfile`
- Pinned runtime `apt-get` package versions in `Dockerfile`
- Pinned `ca-certificates` in both the build dependency install step and the post-purge reinstall step
- Addresses Hadolint package version pinning guidance for the base image
- Version bump to `3.05-base.3`

**Features:**

- All features from `3.05-base.2`
- Improved base-image supply-chain traceability through explicit Debian package pinning for both build and runtime dependencies

**Testing:**

- ✅ Repository code quality suite passes after the Dockerfile update
- ✅ Endpoint integration suite passes

**Deployment Status:**

- Available as: `ghcr.io/rib1/uade-cli:3.05-base.3`, `ghcr.io/rib1/uade-cli:3.05-base`, `ghcr.io/rib1/uade-cli:latest`
- Verified binary: `uade123 3.05`

---

### 3.05-base.2 (2025-11-15) [LHA/UNZIP SUPPORT]

- **Image:** `ghcr.io/rib1/uade-cli:3.05-base.2`
- **UADE Binary Version:** 3.05 (stable)
- **Status:** Stable version
- **Base Image:** `debian:stable-slim`
- **Build Duration:** ~8 minutes

**Changes:**

- Added `lhasa` and `unzip` to base image for LHA and ZIP archive extraction
- Updated documentation with tested LHA and ZIP extraction examples
- Version bump to v3.05-base.2

**Features:**

- All features from 3.05-base.1
- Extract and convert Amiga modules directly from LHA and ZIP archives in one command

**Testing:**

- ✅ LHA extraction and conversion tested (Project-X.lha)
- ✅ ZIP extraction and conversion tested (chip_shop.zip)

**Deployment Status:**

- Available as: `ghcr.io/rib1/uade-cli:3.05-base.2`, `ghcr.io/rib1/uade-cli:3.05-base`, `ghcr.io/rib1/uade-cli:latest`
- Verified binary: `uade123 3.05`

---

### 3.05-base.1 (2025-11-11) [INITIAL RELEASE]

- **Image:** `ghcr.io/rib1/uade-cli:3.05-base.1`
- **UADE Binary Version:** 3.05 (stable)
- **Status:** Stable version (pinned in Dockerfile.web)
- **Base Image:** `debian:stable-slim`
- **Build Duration:** ~8 minutes

**Changes:**

- Initial versioned release of UADE CLI base image
- Implements semantic versioning: UADE_VERSION-base.BUILD_NUMBER
- Enables controlled updates and prevents breaking changes from upstream

**Features:**

- Core UADE command-line tools (uade123, uade-convert)
- Support for MOD, AHX, TFMX, S3M, XM, IT, and other formats
- Non-root user security
- SUID permissions for audio device access
- Helper script: `uade-convert` for TFMX dual-file conversion

**Testing:**

- ✅ Health check: `uade123 --version` works
- ✅ Conversion test: UADE available and functional
- ✅ Web player integration: Dockerfile.web builds and runs successfully
- ✅ API endpoints: Health, examples, and core functionality verified

**Deployment Status:**

- Currently used by: Dockerfile.web
- Available as: `ghcr.io/rib1/uade-cli:3.05-base.1`, `ghcr.io/rib1/uade-cli:3.05-base`, `ghcr.io/rib1/uade-cli:latest`
- Verified binary: `uade123 3.05`

---

## Planned Updates

### Next: UADE 3.06 Base Image (Pending Upstream Release)

- **Status:** Awaiting UADE upstream release
- **Expected:** Q1 2025 (check [UADE Releases](https://gitlab.com/uade-music-player/uade/-/releases))
- For the maintainer workflow to publish the next version, see [DOCKER_VERSIONING.md](./DOCKER_VERSIONING.md).

---

## Version Pinning in Dockerfile.web

| Dockerfile.web Version | UADE CLI Version | Release Date | Status |
|---|---|---|---|
| v1.0 | 3.05-base.1 | 2025-11-11 | Current Dockerfile.web pin |

---

## Dependencies

### System Libraries (debian:stable-slim)

- **libao4:** UADE audio output
- **libao-dev:** Build-time dependency (removed after build)
- **ca-certificates:** TLS verification for curl
- **curl:** Download modules from web
- **openssl:** TLS/SSL support

### Build Dependencies (removed after build)

- build-essential
- git
- autoconf / automake
- libtool
- pkg-config
- meson
- ninja-build

### Upstream Dependencies

- **bencodetools:** UADE prerequisite (auto-cloned and built)
- **libzakalwe:** UADE prerequisite (auto-cloned and built)

---

## Maintainer Workflow

This file tracks published versions and deployment status only.

For maintainer procedures, use [`DOCKER_VERSIONING.md`](./DOCKER_VERSIONING.md):

- build and tag commands
- GHCR publish workflow
- `Dockerfile.web` pinning policy
- rollback steps
- version-bump checklist

---

## Documentation Links

- **UADE Upstream Releases:** [GitLab Releases](https://gitlab.com/uade-music-player/uade/-/releases)
- **UADE Documentation:** [GitHub](https://github.com/libsidplay/uade)
- **Dockerfile Versioning Schema:** [DOCKER_VERSIONING.md](./DOCKER_VERSIONING.md)
- **Base Image Issues:** [GitHub Issues](https://github.com/rib1/uade-docker/issues)
