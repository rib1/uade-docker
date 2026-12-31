// UADE Web Player - Client Side JavaScript

// State
let currentDownloadUrl = null;
let currentSubsongDurations = [];
let currentSubsongs = 1;
let currentSubsongIndex = 0;
let playbackLoadId = 0;
let currentShareableUrl = null; // For shareable URLs feature
let currentShareableSampleUrl = null;
let currentPlayableTrackName = null;
let currentPlayableTrackFormat = null;
let currentLocalTrackData = null;
let playlistTracks = [];
let currentPlaylistTrackId = null;
let currentExampleUrl = null;
let isPlaylistPanelOpen = false;
let isUiLocked = false;
const SAVED_QUEUE_STORAGE_KEY = "uade.savedQueue.v1";
const QUEUE_URL_WARNING_LENGTH = 2000;
const QUEUE_DROP_FILE_LIMIT = window.__UADE_CONFIG__
  ? window.__UADE_CONFIG__.queueDropFileLimit
  : 20;
const QUEUE_DROP_LIMIT_ENABLED = Number.isFinite(QUEUE_DROP_FILE_LIMIT) && QUEUE_DROP_FILE_LIMIT > 0;
const DUAL_FILE_MODULES = Array.isArray(window.__UADE_CONFIG__?.dualFileModules)
  ? window.__UADE_CONFIG__.dualFileModules
  : [];
const ADDED_TO_QUEUE_STATUS = (name) => `✓ Added ${name} to queue`;
const FILE_READ_TIMEOUT_MS = 5000;

// DOM Elements
const dropZone = document.getElementById("drop-zone");
const fileInput = document.getElementById("module-file-input");
const urlInput = document.getElementById("url-input");
const urlSubmit = document.getElementById("url-submit");
const playlistAddUrlBtn = document.getElementById("playlist-add-url-btn");
const sampleUrlInput = document.getElementById("sample-url-input");
const sampleUrlDetails = document.querySelector(".sample-url-details");
const uploadLabel = document.getElementById("upload-btn"); // The label acts as the button
const audioPlayer = document.getElementById("audio-player");
const playerSection = document.getElementById("player-section");
const currentTrack = document.getElementById("current-track");
const trackFormat = document.getElementById("track-format");
const downloadBtn = document.getElementById("download-btn");
const shareBtn = document.getElementById("share-btn");
const addCurrentToPlaylistBtn = document.getElementById("add-current-to-playlist-btn");
const castBtn = document.getElementById("cast-btn");
const castPlayerControls = document.getElementById("cast-player-controls");
const castDeviceLabel = document.getElementById("cast-device-label");
const castTimeDisplay = document.getElementById("cast-time-display");
const castPlayPauseBtn = document.getElementById("cast-play-pause-btn");
const castSeekSlider = document.getElementById("cast-seek-slider");
const castMuteBtn = document.getElementById("cast-mute-btn");
const castVolumeSlider = document.getElementById("cast-volume-slider");
const examplesGrid = document.getElementById("examples-grid");
const statusContainer = document.getElementById("status-container");
const playlistLauncher = document.getElementById("playlist-launcher");
const playlistLauncherBar = document.querySelector(".playlist-launcher-bar");
const playlistLauncherHitbox = document.getElementById("playlist-launcher-hitbox");
const playlistLauncherLabel = document.getElementById("playlist-launcher-label");
const playlistLauncherNext = document.getElementById("playlist-launcher-next");
const playlistToggleBtn = document.getElementById("playlist-toggle-btn");
const playlistPrevBtn = document.getElementById("playlist-prev-btn");
const playlistNextBtn = document.getElementById("playlist-next-btn");
const playlistSaveBtn = document.getElementById("playlist-save-btn");
const playlistBookmarkBtn = document.getElementById("playlist-bookmark-btn");
const playlistShareBtn = document.getElementById("playlist-share-btn");
const playlistPanel = document.getElementById("playlist-panel");
const playlistClearBtn = document.getElementById("playlist-clear-btn");
const playlistList = document.getElementById("playlist-list");
const playlistEmptyState = document.getElementById("playlist-empty-state");
const playlistPanelSummary = document.getElementById("playlist-panel-summary");
const queueFileInput = document.getElementById("queue-file-input");
const queueBrowseBtn = document.getElementById("queue-browse-btn");
const mobileQueueMediaQuery = window.matchMedia("(max-width: 600px)");
const DRAG_UPLOAD_ICON = "⤴";

const elementsToDisable = [
  fileInput,
  urlInput,
  urlSubmit,
  sampleUrlInput,
  playlistAddUrlBtn,
];

function extractDownloadFilename(contentDisposition, fallback = "downloaded_file") {
  if (!contentDisposition) {
    return fallback;
  }

  const filenameStarMatch = contentDisposition.match(/filename\*\s*=\s*UTF-8''([^;]+)/i);
  if (filenameStarMatch) {
    try {
      return decodeURIComponent(filenameStarMatch[1]).replace(/[/\\]/g, "_").trim() || fallback;
    } catch {
      return fallback;
    }
  }

  const filenameMatch = contentDisposition.match(/filename\s*=\s*"([^"]+)"|filename\s*=\s*([^;]+)/i);
  const rawFilename = filenameMatch ? (filenameMatch[1] || filenameMatch[2]) : "";
  const sanitizedFilename = rawFilename.replace(/["']/g, "").replace(/[/\\]/g, "_").trim();
  return sanitizedFilename || fallback;
}

function filenameFromUrl(url) {
  try {
    const pathname = new URL(url).pathname;
    const lastSegment = decodeURIComponent(pathname.split("/").filter(Boolean).pop() || "");
    return lastSegment || "Module";
  } catch {
    return "Module";
  }
}

function getLocalTrackSourceIdentity(file) {
  return {
    originalLocalName: file?.name || null,
    originalLocalSize: Number.isFinite(file?.size) ? file.size : null,
    originalLocalType: file?.type || "",
  };
}

function matchesLocalTrackSource(track, file) {
  if (!track || track.source !== "local" || !file) {
    return false;
  }

  const trackName = track.localFile?.name || track.originalLocalName || null;
  const trackSize = Number.isFinite(track.localFile?.size) ? track.localFile.size : track.originalLocalSize;
  const trackType = track.localFile?.type || track.originalLocalType || "";

  return trackName === file.name && trackSize === file.size && trackType === file.type;
}

// Helper function to download large files using range requests
async function downloadWithRangeRequests(url, filename, fileSize) {
  const chunkSize = 10 * 1024 * 1024; // 10MB chunks (well under 32MB limit)
  const chunks = [];

  for (let start = 0; start < fileSize; start += chunkSize) {
    const end = Math.min(start + chunkSize - 1, fileSize - 1);
    const response = await fetch(url, {
      headers: { "Range": `bytes=${start}-${end}` }
    });

    if (!response.ok && response.status !== 206) {
      throw new Error(`Server returned ${response.status} for range request`);
    }

    const chunk = await response.arrayBuffer();
    chunks.push(chunk);
  }

  // Combine chunks into single blob
  const blob = new Blob(chunks);
  const blobUrl = URL.createObjectURL(blob);

  // Trigger download
  const a = document.createElement("a");
  a.href = blobUrl;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();

  // Clean up blob URL after short delay
  setTimeout(() => URL.revokeObjectURL(blobUrl), 1000);
}

// Initialize
document.addEventListener("DOMContentLoaded", () => {
  setupDragAndDrop();
  setupFileInput();
  setupUrlForm();
  setupPlaylistControls();
  setupShareButton();
  setupDownloadButton();
  setupCastButton();
  setupExampleButtons();
  formatVersionBuildTime();
  setupSupportedFormatsModal();
  createAutoplayOverlay();

  // Hide overlay whenever playback starts for any reason (e.g., user clicks native play)
  audioPlayer.addEventListener("play", () => {
    const autoplayOverlay = document.getElementById("autoplay-overlay");
    if (autoplayOverlay) {
      autoplayOverlay.style.display = "none";
      autoplayOverlay.style.pointerEvents = "none"; // Disable interaction
    }
    if ("mediaSession" in navigator) {
      navigator.mediaSession.playbackState = "playing";
      updateMediaSessionNavigationHandlers();
    }
    syncPlaybackToggleButtons();
  });

  audioPlayer.addEventListener("pause", () => {
    if ("mediaSession" in navigator) {
      navigator.mediaSession.playbackState = "paused";
      updateMediaSessionNavigationHandlers();
    }
    syncPlaybackToggleButtons();
  });

  audioPlayer.addEventListener("ended", () => {
    syncPlaybackToggleButtons();
    handlePlaylistEnded();
  });

  restoreSavedOrSharedQueue();
  renderPlaylist();
  // Check for shared URL parameter and auto-convert
  checkSharedUrlParameter();
  updatePlaylistMobileLabels();
  mobileQueueMediaQuery.addEventListener("change", renderPlaylist);
  updatePlayerSectionVisibility();
  updatePlayerMetaVisibility();
  updatePrimaryPlayerActions();
});

// Check for ?url= parameter for shareable URLs
function checkSharedUrlParameter() {
  const urlParams = new URLSearchParams(window.location.search);
  if (urlParams.get("queue")) {
    return;
  }
  const sharedUrl = urlParams.get("url");
  const sampleUrl = urlParams.get("sample");

  if (sharedUrl) {
    // Populate URL input fields
    urlInput.value = sharedUrl;
    if (sampleUrl) {
      sampleUrlInput.value = sampleUrl;
    }

    // Scroll to URL input section for visibility
    urlInput.scrollIntoView({
      behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth",
      block: "center",
    });

    // Auto-trigger conversion after short delay (allow UI to settle)
    setTimeout(() => {
      handleUrlConvert();
      // Clear URL parameters after conversion starts to prevent accidental bookmarking
      clearUrlParameters();
    }, 300);
  }
}

// Clear URL parameters from address bar without page reload
function clearUrlParameters() {
  const cleanUrl = window.location.origin + window.location.pathname;
  window.history.replaceState({}, document.title, cleanUrl);
}

function updatePlayerSectionVisibility() {
  const playerContent = document.getElementById("player-content");
  const hasPlayableTrack = Boolean(audioPlayer.getAttribute("src"));
  playerContent.hidden = !hasPlayableTrack;
}

function updatePlayerMetaVisibility() {
  const hasFormatText = Boolean(trackFormat.textContent.trim());
  trackFormat.hidden = !hasFormatText;
  trackFormat.style.display = hasFormatText ? "inline-block" : "none";
}

function updatePrimaryPlayerActions() {
  syncUiLockState(isUiLocked);
}

async function readFileBufferWithTimeout(file, timeoutMs = FILE_READ_TIMEOUT_MS) {
  const timeoutPromise = new Promise((_, reject) => {
    window.setTimeout(() => {
      reject(new Error(`File read timed out after ${timeoutMs}ms`));
    }, timeoutMs);
  });

  return Promise.race([file.arrayBuffer(), timeoutPromise]);
}

async function materializeUploadFile(file) {
  const buffer = await readFileBufferWithTimeout(file);
  const normalizedType = file.type || "application/octet-stream";

  try {
    return new File([buffer], file.name, {
      type: normalizedType,
      lastModified: file.lastModified || Date.now(),
    });
  } catch (_err) {
    const blob = new Blob([buffer], { type: normalizedType });
    blob.name = file.name;
    blob.lastModified = file.lastModified || Date.now();
    return blob;
  }
}

/**
 * Synchronizes the disabled/busy state of lockable UI elements.
 */
function syncUiLockState(uiLocked) {
  isUiLocked = uiLocked;
  const hasPlaylist = playlistTracks.length > 0;
  const ariaBusy = uiLocked ? "true" : "false";

  const selectorMatchedElements = document.querySelectorAll(
    ".play-btn, .add-playlist-btn, .playlist-play-btn, .playlist-remove-btn, .playlist-move-btn, .playlist-toggle-btn, .playlist-prev-btn, .playlist-next-btn, .playlist-save-btn, .playlist-bookmark-btn, .playlist-share-btn, #playlist-clear-btn",
  );
  const lockableElements = [...elementsToDisable, ...selectorMatchedElements];
  const primaryActionButtons = [
    [downloadBtn, Boolean(currentDownloadUrl)],
    [shareBtn, Boolean(currentShareableUrl)],
    [addCurrentToPlaylistBtn, Boolean(currentShareableUrl || currentLocalTrackData)],
    [castBtn, Boolean(currentPlayUrl || isCastConnected)],
  ];

  lockableElements.forEach((el) => {
    if (!el) {
      return;
    }
    const contentDisabled = el.dataset.contentDisabled === "true";
    el.disabled = uiLocked || contentDisabled;
    el.setAttribute("aria-busy", ariaBusy);
  });

  // Handle specific elements not caught by the broad selector or requiring extra logic
  if (playlistLauncherHitbox) {
    playlistLauncherHitbox.disabled = uiLocked || !hasPlaylist;
  }
  if (playlistPanel) {
    playlistPanel.hidden = !isPlaylistPanelOpen || !hasPlaylist;
  }

  // Primary action buttons always depend on content availability AND the global lock.
  primaryActionButtons.forEach(([button, isAvailable]) => {
    if (!button) {
      return;
    }
    button.disabled = uiLocked || !isAvailable;
    button.setAttribute("aria-busy", ariaBusy);
  });
  syncSubsongButtonsDisabledState();

  if (uploadLabel) {
    uploadLabel.classList.toggle("disabled", uiLocked);
    uploadLabel.setAttribute("aria-busy", ariaBusy);
  }
  if (queueFileInput) {
    queueFileInput.disabled = uiLocked;
    queueFileInput.setAttribute("aria-busy", ariaBusy);
  }
  if (queueBrowseBtn) {
    queueBrowseBtn.classList.toggle("disabled", uiLocked);
    queueBrowseBtn.setAttribute("aria-busy", ariaBusy);
    queueBrowseBtn.setAttribute("aria-disabled", uiLocked ? "true" : "false");
    queueBrowseBtn.tabIndex = uiLocked ? -1 : 0;
  }
  updatePlayerSectionVisibility();
  updateMediaSessionNavigationHandlers();
  if (!uiLocked) {
    syncPlaybackToggleButtons();
  }
}

function setDropCueActive(label, isActive) {
  if (!label || label.disabled || label.getAttribute("aria-busy") === "true") {
    return;
  }

  if (!label.dataset.defaultText) {
    label.dataset.defaultText = label.textContent;
  }

  label.textContent = isActive ? DRAG_UPLOAD_ICON : label.dataset.defaultText;
  label.dataset.dragCueActive = isActive ? "true" : "false";
}

function getButtonRestoreText(button, originalText) {
  if (button.dataset.defaultAriaLabel) {
    button.setAttribute("aria-label", button.dataset.defaultAriaLabel);
    delete button.dataset.defaultAriaLabel;
  }
  if (button === queueBrowseBtn && queueBrowseBtn?.dataset.defaultText) {
    return queueBrowseBtn.dataset.defaultText;
  }

  return originalText;
}

function hasPlayableLoadedAudio() {
  if (!currentPlayUrl) {
    return false;
  }
  if (isCastPlaybackActive && castRemotePlayer) {
    return true;
  }
  return Boolean(audioPlayer.getAttribute("src")) && !audioPlayer.error;
}

function isActivePlaybackPlaying() {
  if (!currentPlayUrl) {
    return false;
  }
  if (isCastPlaybackActive && castRemotePlayer) {
    return !castRemotePlayer.isPaused && castRemotePlayer.playerState !== "IDLE";
  }
  return Boolean(audioPlayer.getAttribute("src")) && !audioPlayer.error && !audioPlayer.paused && !audioPlayer.ended;
}

function playLocalAudio({ onSuccess, onError, showStatusOnError = false } = {}) {
  const loadId = playbackLoadId;
  const isCurrent = () => playbackLoadId === loadId && !isCastPlaybackActive;
  return audioPlayer.play().then(() => {
    if (isCurrent() && onSuccess) {
      onSuccess();
    }
  }).catch((err) => {
    if ((err && err.name === "AbortError") || !isCurrent()) {
      return;
    }
    if (onError) {
      onError(err);
      return;
    }
    console.error("Playback error:", err);
    if (showStatusOnError) {
      showStatus("An error occurred during playback. Check console for details.", "error");
    }
  });
}

function toggleActivePlayback() {
  if (!hasPlayableLoadedAudio()) {
    return;
  }
  if (isCastPlaybackActive && castRemotePlayerController) {
    castRemotePlayerController.playOrPause();
    syncPlaybackToggleButtons();
    return;
  }
  if (!audioPlayer.paused && !audioPlayer.ended) {
    audioPlayer.pause();
    return;
  }
  playLocalAudio({ showStatusOnError: true });
}

function createPlaybackIcon(modifier = "") {
  const icon = document.createElement("span");
  icon.className = modifier ? `playback-icon ${modifier}` : "playback-icon";
  icon.setAttribute("aria-hidden", "true");
  return icon;
}

function setPlaybackButtonContent(button, isPlaying, text) {
  const icon = createPlaybackIcon(isPlaying ? "playback-icon-pause" : "");
  const label = document.createElement("span");
  label.className = "button-state-text";
  label.textContent = text;
  button.replaceChildren(icon, label);
}

function setPlayToggleButtonState(button, { isPlaying, name, idleText }) {
  const label = isPlaying ? "Pause" : idleText;
  if (button.classList.contains("playlist-play-btn")) {
    button.textContent = label;
  } else {
    setPlaybackButtonContent(button, isPlaying, label);
  }
  button.setAttribute("aria-label", `${isPlaying ? "Pause" : "Play"} ${name}`);
  button.setAttribute("aria-pressed", String(isPlaying));
  delete button.dataset.defaultAriaLabel;
}

function syncPlaybackToggleButtons() {
  if (isUiLocked) {
    return;
  }
  const playing = isActivePlaybackPlaying();
  const hasAudio = Boolean(currentPlayUrl);

  for (const card of examplesGrid?.querySelectorAll(".example-card") ?? []) {
    const playBtn = card.querySelector(".play-btn");
    if (!playBtn) {
      continue;
    }
    setPlayToggleButtonState(playBtn, {
      isPlaying: playing && hasAudio && !currentPlaylistTrackId && card.dataset.url === currentExampleUrl,
      name: playBtn.dataset.exampleName || card.querySelector("h3")?.textContent || "example",
      idleText: playBtn.dataset.defaultText || "Play",
    });
  }

  for (const item of playlistList?.querySelectorAll(".playlist-item") ?? []) {
    const playBtn = item.querySelector(".playlist-play-btn");
    if (!playBtn) {
      continue;
    }
    setPlayToggleButtonState(playBtn, {
      isPlaying: playing && hasAudio && item.classList.contains("active"),
      name: playBtn.dataset.trackName || "track",
      idleText: "Play",
    });
  }
}

/**
 * Restores a button after conversion/load completes, unlocks the UI immediately,
 * and syncs active Play/Pause buttons to real playback state.
 */
function finishButtonAction(button, originalText) {
  button.textContent = getButtonRestoreText(button, originalText);
  syncUiLockState(false);
}

function createButtonStateText(button, text) {
  const label = document.createElement("span");
  label.className = "button-state-text";
  label.textContent = ` ${text}`;
  if (button.classList.contains("playlist-play-btn")) {
    button.dataset.defaultAriaLabel ||= button.getAttribute("aria-label") || "Play track";
    const trackName = button.dataset.defaultAriaLabel.replace(/^Play /, "");
    button.setAttribute("aria-label", `${text} ${trackName}`);
  }
  return label;
}

function setButtonLoadingState(button, loadingText) {
  const spinner = document.createElement("span");
  spinner.className = "loading";
  spinner.setAttribute("aria-hidden", "true");
  button.replaceChildren(spinner, createButtonStateText(button, loadingText));
}

/**
 * Shows loading spinner on a button and returns its original text content.
 */
function showButtonLoadingAndGetOriginal(button, loadingText = "Converting...") {
  const originalText = button.textContent;
  setButtonLoadingState(button, loadingText);
  return originalText;
}

// Drag and Drop
function setupDragAndDrop() {
  let dragDepth = 0;

  ["dragenter", "dragover", "dragleave", "drop"].forEach((eventName) => {
    dropZone.addEventListener(eventName, preventDefaults, false);
  });

  function preventDefaults(e) {
    e.preventDefault();
    e.stopPropagation();
  }

  dropZone.addEventListener("dragenter", () => {
    dragDepth += 1;
    dropZone.classList.add("drag-over");
    setDropCueActive(uploadLabel, true);
  });

  dropZone.addEventListener("dragover", () => {
    dropZone.classList.add("drag-over");
    setDropCueActive(uploadLabel, true);
  });

  ["dragleave", "drop"].forEach((eventName) => {
    dropZone.addEventListener(eventName, () => {
      dragDepth = eventName === "drop" ? 0 : Math.max(0, dragDepth - 1);
      if (dragDepth === 0) {
        setDropCueActive(uploadLabel, false);
      }
      dropZone.classList.remove("drag-over");
    });
  });

  dropZone.addEventListener("drop", handleDrop);
}

function handleDirectFileSelection(fileList) {
  const paired = pairUploadedFiles(fileList);
  if (paired.length > 0) {
    handleFileUpload(paired[0].file, paired[0].sampleFile);
  }
}

function handleDrop(e) {
  // Prevent drop if upload label is disabled (UI locked)
  if (uploadLabel && uploadLabel.classList.contains("disabled")) {
    return; // Do nothing if UI is locked
  }
  handleDirectFileSelection(e.dataTransfer.files);
}

// File Input
function setupFileInput() {
  fileInput.addEventListener("change", (e) => {
    handleDirectFileSelection(e.target.files);
  });

  // Make label keyboard accessible
  uploadLabel.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fileInput.click();
    }
  });
}

function buildModuleUploadFormData(file, sampleFile = null) {
  const formData = new FormData();
  formData.append("file", file);
  if (sampleFile) {
    formData.append("sample_file", sampleFile);
  }
  return formData;
}

// Upload File
async function handleFileUpload(file, sampleFile = null) {
  // Hide share button for uploaded files (not shareable via URL)
  updateShareButton(false);

  const formData = buildModuleUploadFormData(file, sampleFile);

  await performConversion(
    "/upload",
    { method: "POST", body: formData },
    uploadLabel, // The button/label element
    "Uploading and converting...",
    "✓ {moduleName} uploaded and converted, ready to play",
    null, // moduleNameOverride
    (data) => {
      currentLocalTrackData = {
        name: data.module_name || data.filename || file.name,
        playUrl: data.play_url,
        downloadUrl: data.download_url,
        audioFormat: data.audio_format || "wav",
        moduleFormat: data.module_format,
        playerFormat: data.player_format || "Module",
        subsongs: data.subsongs,
        subsongDurations: data.subsong_durations || [],
        localFile: file,
        localSampleFile: sampleFile || null,
        moduleHash: data.module_hash || null,
        ...getLocalTrackSourceIdentity(file),
      };
      updatePrimaryPlayerActions();
    },
  );
}

// Same-hash followers should keep retrying long enough to outlast the worst
// known heavy owner conversion on the current Cloud Run-shaped workload.
const PROCESSING_RETRY_DELAYS_MS = [1000, 2000, 4000, 8000, 16000, 32000];
// Download-in-progress retries use wider spacing paired with the 5s server download-lock
// wait so up to five concurrent /probe-url or /convert-url requests from a shared IP stay
// within the 10/minute quota across the full 20s remote read window.
const DOWNLOAD_PROCESSING_RETRY_DELAYS_MS = [12000, 15000];

async function parseJsonResponse(response, fallbackMessage) {
  const contentType = response.headers.get("content-type") || "";
  if (!contentType.includes("application/json")) {
    throw new Error(fallbackMessage);
  }
  return response.json();
}

function handleSuccessfulConversionPlayback(
  data,
  {
    moduleNameOverride = null,
    successMessageTemplate = "✓ {moduleName} converted and ready to play",
    playFileOptions = {},
    onSuccessCallback = () => {},
    activePlaylistTrackId = null,
    button = null,
    originalBtnText = null,
  } = {},
) {
  const moduleName = moduleNameOverride || data.module_name || data.filename;
  const statusMessage = getCacheStatusMessage(
    data,
    moduleName,
    successMessageTemplate.replace("{moduleName}", moduleName),
  );

  showStatus(statusMessage, "success");
  playFile(
    data.file_id,
    moduleName,
    data.play_url,
    data.download_url,
    data.player_format || "Module",
    data.audio_format || "wav",
    data.module_format,
    data.subsongs,
    data.subsong_durations || [],
    playFileOptions,
  );
  onSuccessCallback(data);

  if (button && originalBtnText !== null) {
    finishButtonAction(
      getLivePlaylistPlayButton(activePlaylistTrackId, button),
      originalBtnText,
    );
  } else {
    syncUiLockState(false);
  }
}

function isDownloadProcessingResponse(data) {
  if (data?.phase !== undefined && data?.phase !== null) {
    return data.phase === "download";
  }
  return String(data?.error || "").trim() === "Download in progress.";
}

async function fetchConversionResponseWithRetry(
  endpoint,
  options,
  {
    nonJsonMessage = "Conversion returned a non-JSON response",
    processingStatusMessage = "Still converting, retrying...",
    showProcessingStatus = true,
    retryDelaysMs = PROCESSING_RETRY_DELAYS_MS,
    downloadRetryDelaysMs = DOWNLOAD_PROCESSING_RETRY_DELAYS_MS,
  } = {},
) {
  let response;
  let data;
  let conversionAttempt = 0;
  let downloadAttempt = 0;
  for (;;) {
    response = await fetch(endpoint, options);
    data = await parseJsonResponse(response, nonJsonMessage);

    if (response.status !== 409 || data?.status !== "processing" || !data?.retryable) {
      return { response, data };
    }

    const isDownloadWait = isDownloadProcessingResponse(data);
    const activeDelays = isDownloadWait ? downloadRetryDelaysMs : retryDelaysMs;
    const activeAttempt = isDownloadWait ? downloadAttempt : conversionAttempt;
    if (activeAttempt >= activeDelays.length) {
      return { response, data };
    }

    if (isDownloadWait) {
      downloadAttempt += 1;
    } else {
      conversionAttempt += 1;
    }

    if (showProcessingStatus) {
      showStatus(
        isDownloadWait ? "Still downloading, retrying..." : processingStatusMessage,
        "info",
      );
    }
    await new Promise((resolve) => {
      window.setTimeout(resolve, activeDelays[activeAttempt]);
    });
  }
}

// Perform a conversion (upload, URL, or example)
async function performConversion(
  endpoint,
  options,
  button,
  initialStatusMessage,
  successMessageTemplate,
  moduleNameOverride,
  onSuccessCallback = () => {},
  {
    uiAlreadyLocked = false,
    originalBtnText: providedOriginalBtnText = null,
    playFileOptions = {},
    activePlaylistTrackId = null,
    showInitialStatus = true,
  } = {},
) {
  let originalBtnText = providedOriginalBtnText;
  if (!uiAlreadyLocked || originalBtnText === null) {
    syncUiLockState(true);
    originalBtnText = showButtonLoadingAndGetOriginal(button);
  } else {
    setButtonLoadingState(button, "Converting...");
  }
  if (showInitialStatus) {
    showStatus(initialStatusMessage, "info");
  }

  try {
    const { response, data } = await fetchConversionResponseWithRetry(endpoint, options);

    if (response.ok) {
      handleSuccessfulConversionPlayback(data, {
        moduleNameOverride,
        successMessageTemplate,
        playFileOptions,
        onSuccessCallback,
        activePlaylistTrackId,
        button,
        originalBtnText,
      });
      return; // on success, the function ends here.
    }
    showStatus(`✗ ${formatApiErrorMessage(data, "Conversion failed")}`, "error");
    revealFailedSampleInput(data);
  } catch (error) {
    showStatus(`✗ Conversion failed: ${error.message}`, "error");
  }
  // This part is only reached if the conversion failed
  // (i.e., if `response.ok` was false or an error was thrown).
  button.textContent = getButtonRestoreText(button, originalBtnText);
  syncUiLockState(false);
}

async function performProbeRequest(
  endpoint,
  requestOptions,
  button,
  {
    showInitialStatus = true,
    showErrorStatus = true,
  } = {},
) {
  syncUiLockState(true);
  const originalBtnText = button ? showButtonLoadingAndGetOriginal(button, "Checking...") : null;
  const shouldShowInitialStatus = showInitialStatus && Boolean(button);
  if (shouldShowInitialStatus) {
    showStatus("Checking module metadata...", "info");
  }

  try {
    const { response, data } = await fetchConversionResponseWithRetry(endpoint, requestOptions, {
      nonJsonMessage: "Probe returned a non-JSON response",
      processingStatusMessage: "Still downloading, retrying...",
      showProcessingStatus: showErrorStatus,
    });

    if (!response.ok) {
      if (showErrorStatus) {
        showStatus(`✗ ${formatApiErrorMessage(data, "Probe failed")}`, "error");
      }
      revealFailedSampleInput(data);
      return null;
    }

    if (!data.ok || !data.playable || !(data.module_name || data.filename)) {
      throw new Error("Probe returned incomplete module metadata");
    }

    return data;
  } catch (error) {
    if (showErrorStatus) {
      showStatus(`✗ Probe failed: ${error.message}`, "error");
    }
    return null;
  } finally {
    if (button && originalBtnText !== null) {
      button.textContent = getButtonRestoreText(button, originalBtnText);
    }
    syncUiLockState(false);
  }
}

async function performProbe(url, sampleUrl, button) {
  const payload = { url };
  if (sampleUrl) {
    payload.sample_url = sampleUrl;
  }

  return performProbeRequest(
    "/probe-url",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
    button,
  );
}

async function performFileProbe(file, button, options = {}, sampleFile = null) {
  const formData = buildModuleUploadFormData(file, sampleFile);

  return performProbeRequest(
    "/probe-upload",
    {
      method: "POST",
      body: formData,
    },
    button,
    options,
  );
}

// URL Form
function formatApiErrorMessage(data, fallback) {
  const baseMessage = data?.error || fallback;
  if (data?.failed_file) {
    const roleLabel = data.failed_role === "sample" ? "Sample file" : "Module file";
    return `${roleLabel} (${data.failed_file}): ${baseMessage}`;
  }
  return `Error: ${baseMessage}`;
}

function revealFailedSampleInput(data) {
  if (data?.failed_role === "sample" && sampleUrlDetails) {
    sampleUrlDetails.open = true;
  }
}

function findDualFileSampleName(filename) {
  if (!filename || DUAL_FILE_MODULES.length === 0) {
    return null;
  }
  const lowerName = filename.toLowerCase();
  for (const entry of DUAL_FILE_MODULES) {
    const prefixMarker = `${entry.pattern_data}.`;
    if (lowerName.startsWith(prefixMarker)) {
      return `${entry.sample_data}.${filename.slice(prefixMarker.length)}`;
    }
  }
  for (const entry of DUAL_FILE_MODULES) {
    const suffixMarker = `.${entry.pattern_data}`;
    if (lowerName.endsWith(suffixMarker)) {
      return `${filename.slice(0, -suffixMarker.length)}.${entry.sample_data}`;
    }
  }
  return null;
}

function pairUploadedFiles(fileList) {
  const files = Array.from(fileList || []);
  if (files.length <= 1) {
    return files.map((file) => ({ file, sampleFile: null }));
  }

  const byLowerName = new Map();
  files.forEach((file, idx) => {
    const key = (file.name || "").toLowerCase();
    if (!byLowerName.has(key)) {
      byLowerName.set(key, idx);
    }
  });

  const matchedSamples = new Map();
  const consumedSamples = new Set();
  files.forEach((file, idx) => {
    if (consumedSamples.has(idx)) {
      return;
    }
    const expectedSample = findDualFileSampleName(file.name);
    if (expectedSample) {
      const sampleIdx = byLowerName.get(expectedSample.toLowerCase());
      if (
        sampleIdx !== undefined &&
        sampleIdx !== idx &&
        !consumedSamples.has(sampleIdx) &&
        !matchedSamples.has(sampleIdx)
      ) {
        matchedSamples.set(idx, sampleIdx);
        consumedSamples.add(sampleIdx);
      }
    }
  });

  const paired = [];
  files.forEach((file, idx) => {
    if (consumedSamples.has(idx)) {
      return;
    }
    const sampleIdx = matchedSamples.get(idx);
    paired.push({ file, sampleFile: sampleIdx !== undefined ? files[sampleIdx] : null });
  });
  return paired;
}

function guessDualFileSampleUrl(rawUrl) {
  if (!rawUrl || DUAL_FILE_MODULES.length === 0) {
    return null;
  }
  let parsed;
  try {
    parsed = new URL(rawUrl);
  } catch {
    return null;
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    return null;
  }

  const slashIdx = parsed.pathname.lastIndexOf("/");
  if (slashIdx === -1) {
    return null;
  }
  const parent = parsed.pathname.slice(0, slashIdx + 1);
  const rawSegment = parsed.pathname.slice(slashIdx + 1);
  if (!rawSegment) {
    return null;
  }

  let decodedSegment;
  try {
    decodedSegment = decodeURIComponent(rawSegment);
  } catch {
    decodedSegment = rawSegment;
  }
  const guessedSegment = findDualFileSampleName(decodedSegment);
  if (!guessedSegment) {
    return null;
  }

  parsed.pathname = `${parent}${encodeURIComponent(guessedSegment)}`;
  parsed.hash = "";
  return parsed.toString();
}

function syncGuessedSampleUrlField() {
  const currentSample = sampleUrlInput.value.trim();
  const canAutoUpdate = !currentSample || sampleUrlInput.dataset.autoGuessed === "true";
  if (!canAutoUpdate) {
    return;
  }

  const guessed = guessDualFileSampleUrl(normalizePastedRemoteUrl(urlInput.value));
  if (guessed) {
    sampleUrlInput.value = guessed;
    sampleUrlInput.dataset.autoGuessed = "true";
    if (sampleUrlDetails) {
      sampleUrlDetails.open = true;
    }
  } else if (sampleUrlInput.dataset.autoGuessed === "true") {
    sampleUrlInput.value = "";
    delete sampleUrlInput.dataset.autoGuessed;
  }
}

function setupUrlForm() {
  urlSubmit.addEventListener("click", handleUrlConvert);
  playlistAddUrlBtn.addEventListener("click", handleAddUrlToPlaylist);
  urlInput.addEventListener("input", syncGuessedSampleUrlField);
  sampleUrlInput.addEventListener("input", () => {
    delete sampleUrlInput.dataset.autoGuessed;
  });
  urlInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.isComposing) {
      handleUrlConvert();
    }
  });
  sampleUrlInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.isComposing) {
      handleUrlConvert();
    }
  });
}

function setupPlaylistControls() {
  playlistLauncherHitbox.addEventListener("click", togglePlaylistPanel);
  playlistToggleBtn.addEventListener("click", togglePlaylistPanel);
  playlistSaveBtn.addEventListener("click", savePlaylistLocally);
  playlistBookmarkBtn.addEventListener("click", bookmarkPlaylist);
  playlistShareBtn.addEventListener("click", sharePlaylist);
  playlistClearBtn.addEventListener("click", clearPlaylist);
  playlistPrevBtn.addEventListener("click", (event) => {
    event.stopPropagation();
    playPreviousPlaylistTrack();
  });
  playlistNextBtn.addEventListener("click", (event) => {
    event.stopPropagation();
    playNextPlaylistTrack();
  });
  addCurrentToPlaylistBtn.addEventListener("click", handleAddCurrentToPlaylist);
  setupQueueDropZone();
}

function setupQueueDropZone() {
  let queueDragDepth = 0;

  if (queueBrowseBtn && !queueBrowseBtn.dataset.defaultText) {
    queueBrowseBtn.dataset.defaultText = queueBrowseBtn.textContent.trim();
  }

  function preventDefaults(e) {
    e.preventDefault();
    e.stopPropagation();
  }

  const dropTargets = [playlistLauncherBar, playlistPanel];

  dropTargets.forEach((target) => {
    ["dragenter", "dragover", "dragleave", "drop"].forEach((eventName) => {
      target.addEventListener(eventName, preventDefaults, false);
    });

    target.addEventListener("dragenter", () => {
      queueDragDepth += 1;
      target.classList.add("queue-drag-over");
      setDropCueActive(queueBrowseBtn, true);
    });

    target.addEventListener("dragover", () => {
      target.classList.add("queue-drag-over");
      setDropCueActive(queueBrowseBtn, true);
    });

    ["dragleave", "drop"].forEach((eventName) => {
      target.addEventListener(eventName, () => {
        queueDragDepth = eventName === "drop" ? 0 : Math.max(0, queueDragDepth - 1);
        if (queueDragDepth === 0) {
          setDropCueActive(queueBrowseBtn, false);
        }
        target.classList.remove("queue-drag-over");
      });
    });

    target.addEventListener("drop", async (e) => {
      if (isUiLocked) {
        return;
      }
      await handleQueueFileBatch(e.dataTransfer.files);
    });
  });

  queueFileInput.addEventListener("change", async (e) => {
    await handleQueueFileBatch(e.target.files);
    e.target.value = "";
  });

  queueBrowseBtn.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      queueFileInput.click();
    }
  });
}

async function handleQueueFileBatch(fileList) {
  const files = Array.from(fileList || []);
  if (files.length === 0) {
    return;
  }

  if (QUEUE_DROP_LIMIT_ENABLED && files.length > QUEUE_DROP_FILE_LIMIT) {
    showStatus(
      `✗ Queue accepts up to ${QUEUE_DROP_FILE_LIMIT} files at a time. Drop fewer files and try again.`,
      "warning",
    );
    return;
  }

  const pairedFiles = pairUploadedFiles(files);
  const batchStatus = showStatus(
    `Checking queue file 1 of ${pairedFiles.length}: ${pairedFiles[0].file.name}`,
    "info",
  );
  const shouldAutoPlayAfterBatch = playlistTracks.length === 0 && !audioPlayer.getAttribute("src");
  let addedCount = 0;
  let skippedCount = 0;
  let lastAddedName = "";
  let firstAddedTrackId = null;

  for (const [index, { file, sampleFile }] of pairedFiles.entries()) {
    updateStatusMessage(
      batchStatus,
      `Checking queue file ${index + 1} of ${pairedFiles.length}: ${file.name}`,
      "info",
    );
    const result = await handleQueueFileDrop(file, {
      showStatusMessages: false,
      autoPlayWhenAdded: false,
      sampleFile,
    });
    if (result.added) {
      addedCount += 1;
      lastAddedName = result.name || lastAddedName;
      firstAddedTrackId = firstAddedTrackId || result.trackId || null;
    } else {
      skippedCount += 1;
    }
  }

  if (shouldAutoPlayAfterBatch && addedCount > 0 && firstAddedTrackId) {
    void playPlaylistTrack(firstAddedTrackId);
  }

  if (pairedFiles.length === 1) {
    if (addedCount === 1) {
      updateStatusMessage(batchStatus, ADDED_TO_QUEUE_STATUS(lastAddedName), "success");
    } else {
      updateStatusMessage(batchStatus, `✗ Skipped ${pairedFiles[0].file.name}`, "warning");
    }
    return;
  }

  if (addedCount > 0 && skippedCount === 0) {
    updateStatusMessage(batchStatus, `✓ Added ${addedCount} file(s) to queue`, "success");
  } else if (addedCount > 0) {
    updateStatusMessage(
      batchStatus,
      `✓ Added ${addedCount} file(s) to queue, skipped ${skippedCount}`,
      "warning",
    );
  } else {
    updateStatusMessage(batchStatus, `✗ Skipped all ${skippedCount} file(s)`, "warning");
  }
}

async function handleQueueFileDrop(
  file,
  { showStatusMessages = true, autoPlayWhenAdded = true, sampleFile = null } = {},
) {
  if (file.size === 0 || (sampleFile && sampleFile.size === 0)) {
    if (showStatusMessages) {
      showStatus(`✗ Skipped empty file: ${file.name}`, "warning");
    }
    return { added: false, name: file.name };
  }

  let queueFile = file;
  let queueSampleFile = sampleFile;
  try {
    queueFile = await materializeUploadFile(file);
    if (sampleFile) {
      queueSampleFile = await materializeUploadFile(sampleFile);
    }
  } catch (_error) {
    if (showStatusMessages) {
      showStatus(`✗ Skipped unreadable dropped file: ${file.name}`, "warning");
    }
    return { added: false, name: file.name };
  }

  if (!queueSampleFile) {
    const existing = playlistTracks.find(
      (t) => !t.localSampleFile && matchesLocalTrackSource(t, queueFile),
    );
    if (existing) {
      return { added: false, name: existing.name, trackId: existing.id || null };
    }
  }

  let name, moduleFormat, playerFormat, moduleHash;
  const probeData = await performFileProbe(
    queueFile,
    null,
    {
      showInitialStatus: false,
      showErrorStatus: showStatusMessages,
    },
    queueSampleFile,
  );
  if (!probeData) {
    return { added: false, name: file.name };
  }
  name = probeData.module_name || probeData.filename || file.name;
  moduleFormat = probeData.module_format;
  playerFormat = probeData.player_format;
  moduleHash = probeData.module_hash || null;
  if (moduleHash) {
    const existingByHash = playlistTracks.find(
      (t) => t.source === "local" && t.moduleHash === moduleHash,
    );
    if (existingByHash) {
      return { added: false, name: existingByHash.name, trackId: existingByHash.id || null };
    }
  }
  const shouldAutoPlay = autoPlayWhenAdded && playlistTracks.length === 0 && !audioPlayer.getAttribute("src");
  const sourceIdentity = getLocalTrackSourceIdentity(queueFile);
  const track = {
    id: createPlaylistTrackId(),
    name,
    url: null,
    sample_url: null,
    format: moduleFormat || playerFormat || "Module",
    source: "local",
    localFile: queueFile,
    localSampleFile: queueSampleFile || null,
    playUrl: null,
    downloadUrl: null,
    audioFormat: null,
    moduleFormat,
    playerFormat,
    moduleHash,
    subsongs: null,
    subsongDurations: [],
    ...sourceIdentity,
  };
  addTrackToPlaylist(track);
  if (showStatusMessages) {
    showStatus(ADDED_TO_QUEUE_STATUS(name), "success");
  }
  if (shouldAutoPlay) {
    void playPlaylistTrack(track.id);
  }
  return { added: true, name, trackId: track.id };
}

function getSerializablePlaylistTracks() {
  return playlistTracks
    .filter((track) => track.source !== "local")
    .map((track) => ({
      n: track.name,
      u: track.url,
      s: track.sample_url || null,
      f: track.format || "Module",
      o: track.source || "queue",
    }));
}

function getSaveablePlaylistTracks() {
  return playlistTracks
    .filter((track) => track.source !== "local" || Boolean(track.moduleHash))
    .map((track) => {
      if (track.source === "local" && track.playUrl && track.moduleHash) {
        return {
          n: track.name,
          f: track.format || "Module",
          o: "local-cached",
          pu: track.playUrl,
          du: track.downloadUrl,
          af: track.audioFormat || "wav",
          mh: track.moduleHash,
          mf: track.moduleFormat || null,
          pf: track.playerFormat || null,
          ss: track.subsongs || null,
          sd: track.subsongDurations || null,
        };
      }
      if (track.source === "local" && track.moduleHash) {
        return {
          n: track.name,
          f: track.format || "Module",
          o: "local-deferred",
          mh: track.moduleHash,
          mf: track.moduleFormat || null,
          pf: track.playerFormat || null,
          ss: track.subsongs || null,
          sd: track.subsongDurations || null,
        };
      }
      return {
        n: track.name,
        u: track.url,
        s: track.sample_url || null,
        f: track.format || "Module",
        o: track.source || "queue",
      };
    });
}

function buildQueuePayload() {
  return {
    v: 1,
    t: getSerializablePlaylistTracks(),
  };
}

function buildSaveableQueuePayload() {
  return {
    v: 1,
    t: getSaveablePlaylistTracks(),
  };
}

function sanitizePlaylistTrack(track) {
  if (!track || typeof track !== "object") {
    return null;
  }

  const rawSource = typeof track.o === "string" ? track.o : track.source;
  const source = typeof rawSource === "string" && rawSource.trim() ? rawSource.trim() : "queue";

  if (source === "local-cached") {
    return sanitizeLocalCachedTrack(track);
  }
  if (source === "local-deferred") {
    return sanitizeLocalDeferredTrack(track);
  }

  const rawUrl = typeof track.u === "string" ? track.u : track.url;
  if (typeof rawUrl !== "string") {
    return null;
  }

  const url = rawUrl.trim();
  if (!url) {
    return null;
  }

  const rawSampleUrl = typeof track.s === "string" ? track.s : track.sample_url;
  const rawName = typeof track.n === "string" ? track.n : track.name;
  const rawFormat = typeof track.f === "string" ? track.f : track.format;

  const sampleUrl = typeof rawSampleUrl === "string" ? rawSampleUrl.trim() : "";
  const name = typeof rawName === "string" && rawName.trim() ? rawName.trim() : "Module";
  const format = typeof rawFormat === "string" && rawFormat.trim() ? rawFormat.trim() : "Module";

  return {
    id: createPlaylistTrackId(),
    name,
    url,
    sample_url: sampleUrl || null,
    format,
    source,
  };
}

function buildSanitizedLocalTrack(track, overrides) {
  const rawName = typeof track.n === "string" ? track.n : track.name;
  const rawFormat = typeof track.f === "string" ? track.f : track.format;

  return {
    id: createPlaylistTrackId(),
    name: typeof rawName === "string" && rawName.trim() ? rawName.trim() : "Module",
    url: null,
    sample_url: null,
    format: typeof rawFormat === "string" && rawFormat.trim() ? rawFormat.trim() : "Module",
    source: "local",
    playUrl: null,
    downloadUrl: null,
    audioFormat: null,
    moduleFormat: typeof track.mf === "string" ? track.mf.trim() : null,
    playerFormat: typeof track.pf === "string" ? track.pf.trim() : null,
    subsongs: typeof track.ss === "number" ? track.ss : null,
    subsongDurations: Array.isArray(track.sd) ? track.sd : null,
    localFile: null,
    moduleHash: null,
    ...overrides,
  };
}

function sanitizeLocalDeferredTrack(track) {
  const moduleHash = typeof track.mh === "string" ? track.mh.trim() : "";
  if (!moduleHash) {
    return null;
  }
  return buildSanitizedLocalTrack(track, { moduleHash });
}

function sanitizeLocalCachedTrack(track) {
  const playUrl = typeof track.pu === "string" ? track.pu.trim() : "";
  if (!playUrl) {
    return null;
  }
  return buildSanitizedLocalTrack(track, {
    playUrl,
    downloadUrl: typeof track.du === "string" ? track.du.trim() : playUrl,
    audioFormat: typeof track.af === "string" ? track.af.trim() : "wav",
    moduleHash: typeof track.mh === "string" && track.mh.trim() ? track.mh.trim() : null,
  });
}

function encodeQueuePayload(queuePayload) {
  const bytes = new TextEncoder().encode(JSON.stringify(queuePayload));
  let binary = "";
  bytes.forEach((byte) => {
    binary += String.fromCharCode(byte);
  });
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/u, "");
}

function decodeQueuePayload(encodedPayload) {
  const padded = encodedPayload.replace(/-/g, "+").replace(/_/g, "/");
  const base64 = padded + "=".repeat((4 - (padded.length % 4)) % 4);
  const binary = atob(base64);
  const bytes = Uint8Array.from(binary, (char) => char.charCodeAt(0));
  return JSON.parse(new TextDecoder().decode(bytes));
}

function buildQueueUrlFromPayload(queuePayload) {
  const baseUrl = window.location.origin + window.location.pathname;
  return `${baseUrl}?queue=${encodeURIComponent(encodeQueuePayload(queuePayload))}`;
}

function warnIfQueueUrlIsLong(queueUrl) {
  if (queueUrl.length <= QUEUE_URL_WARNING_LENGTH) {
    return false;
  }

  showStatus(
    `Queue URL is long (${queueUrl.length} chars) and may not share or bookmark reliably`,
    "warning",
  );
  return true;
}

function getStoredQueue() {
  try {
    return window.localStorage.getItem(SAVED_QUEUE_STORAGE_KEY);
  } catch (_error) {
    showStatus("Browser storage is unavailable; saved queue restore was skipped", "warning");
    return null;
  }
}

function setStoredQueue(serializedQueue) {
  try {
    window.localStorage.setItem(SAVED_QUEUE_STORAGE_KEY, serializedQueue);
    return true;
  } catch (_error) {
    showStatus("Browser storage is unavailable; queue was not saved locally", "warning");
    return false;
  }
}

function clearStoredQueue(options = {}) {
  try {
    window.localStorage.removeItem(SAVED_QUEUE_STORAGE_KEY);
    return true;
  } catch (_error) {
    if (!options.silent) {
      showStatus("Browser storage is unavailable; saved queue could not be cleared", "warning");
    }
    return false;
  }
}

function hasSaveableTracks() {
  return playlistTracks.some(
    (track) => track.source !== "local" || Boolean(track.moduleHash),
  );
}

function hasSerializableTracks() {
  return playlistTracks.some((track) => track.source !== "local");
}

function savePlaylistLocally() {
  if (playlistTracks.length === 0) {
    showStatus("Queue is empty", "warning");
    return;
  }
  if (!hasSaveableTracks()) {
    showStatus("Queue contains only unconverted local files — play them first to save", "warning");
    return;
  }

  const payload = buildSaveableQueuePayload();
  if (!setStoredQueue(JSON.stringify(payload))) {
    return;
  }
  showStatus("✓ Queue saved locally", "success");
}

function bookmarkPlaylist() {
  if (playlistTracks.length === 0) {
    showStatus("Queue is empty", "warning");
    return;
  }
  if (!hasSerializableTracks()) {
    showStatus("Queue contains only local files — nothing to bookmark", "warning");
    return;
  }

  const payload = buildQueuePayload();
  const queueUrl = buildQueueUrlFromPayload(payload);
  const bookmarkUrl = new URL(window.location.href);
  const encodedQueue = new URL(queueUrl).searchParams.get("queue");

  if (bookmarkUrl.searchParams.get("queue") === encodedQueue) {
    bookmarkUrl.searchParams.delete("queue");
    window.history.replaceState({}, document.title, bookmarkUrl.toString());
    showStatus("✓ Queue bookmark removed from page URL", "success");
    return;
  }

  warnIfQueueUrlIsLong(queueUrl);
  bookmarkUrl.search = "";
  bookmarkUrl.searchParams.set("queue", encodedQueue);
  window.history.replaceState({}, document.title, bookmarkUrl.toString());
  const hasLocalTracks = playlistTracks.some((t) => t.source === "local");
  if (hasLocalTracks) {
    showStatus("✓ Queue bookmarked — local files were excluded (not bookmarkable)", "success");
  } else {
    showStatus("✓ Queue added to page URL for bookmarking", "success");
  }
}

async function sharePlaylist() {
  if (playlistTracks.length === 0) {
    showStatus("Queue is empty", "warning");
    return;
  }
  if (!hasSerializableTracks()) {
    showStatus("Queue contains only local files — nothing to share", "warning");
    return;
  }

  const payload = buildQueuePayload();
  const shareUrl = buildQueueUrlFromPayload(payload);

  warnIfQueueUrlIsLong(shareUrl);

  try {
    await navigator.clipboard.writeText(shareUrl);
    const hasLocalTracks = playlistTracks.some((t) => t.source === "local");
    if (hasLocalTracks) {
      showStatus("Link copied \u2014 local files were excluded (not shareable)", "warning");
    }
    const originalText = playlistShareBtn.textContent;
    playlistShareBtn.textContent = "✓ Copied!";
    setTimeout(() => {
      playlistShareBtn.textContent = originalText;
    }, 2000);
  } catch (_err) {
    showStatus("Failed to copy queue link to clipboard", "warning");
  }
}

function loadPlaylistFromPayload(payload) {
  const tracks = Array.isArray(payload?.t) ? payload.t : payload?.tracks;
  if (!payload || typeof payload !== "object" || !Array.isArray(tracks)) {
    throw new Error("Invalid queue payload");
  }

  const restoredTracks = tracks
    .map(sanitizePlaylistTrack)
    .filter((track) => track !== null);

  if (restoredTracks.length === 0) {
    return; // Empty or local-only queue — nothing to restore
  }

  playlistTracks = restoredTracks;
  currentPlaylistTrackId = null;
  isPlaylistPanelOpen = false;
  renderPlaylist();
}

function restoreSavedOrSharedQueue() {
  const urlParams = new URLSearchParams(window.location.search);
  const sharedQueue = urlParams.get("queue");

  if (sharedQueue) {
    try {
      loadPlaylistFromPayload(decodeQueuePayload(sharedQueue));
      showStatus("✓ Queue loaded from shared link", "success");
    } catch (_error) {
      showStatus("✗ Failed to load shared queue", "error");
    }
    return;
  }

  const savedQueue = getStoredQueue();
  if (!savedQueue) {
    return;
  }

  try {
    loadPlaylistFromPayload(JSON.parse(savedQueue));
    showStatus("✓ Restored saved queue", "success");
  } catch (_error) {
    clearStoredQueue({ silent: true });
  }
}

// Share Button
function setupShareButton() {
  shareBtn.addEventListener("click", handleShare);
}

async function handleShare() {
  if (!currentShareableUrl) {
    return;
  }

  // Build share URL
  const baseUrl = window.location.origin + window.location.pathname;
  let shareUrl = `${baseUrl}?url=${encodeURIComponent(currentShareableUrl)}`;

  if (currentShareableSampleUrl) {
    shareUrl += `&sample=${encodeURIComponent(currentShareableSampleUrl)}`;
  }

  // Copy to clipboard
  try {
    await navigator.clipboard.writeText(shareUrl);
    const originalText = shareBtn.textContent;
    shareBtn.textContent = "✓ Copied!";
    setTimeout(() => {
      shareBtn.textContent = originalText;
    }, 2000);
  } catch (_err) {
    // Fallback for older browsers or insecure contexts
    showStatus("Failed to copy link to clipboard", "warning");
  }
}

function updateShareButton(show) {
  if (show && currentShareableUrl) {
    shareBtn.style.display = "inline-block";
    currentLocalTrackData = null;
  } else {
    shareBtn.style.display = "none";
    currentShareableUrl = null;
    currentShareableSampleUrl = null;
    currentPlayableTrackName = null;
    currentPlayableTrackFormat = null;
  }
  updatePrimaryPlayerActions();
}

function handleAddCurrentToPlaylist() {
  let track;

  if (currentShareableUrl) {
    track = {
      id: createPlaylistTrackId(),
      name: currentPlayableTrackName || currentTrack.textContent.trim() || "Module",
      url: currentShareableUrl,
      sample_url: currentShareableSampleUrl || null,
      format: currentPlayableTrackFormat || "Module",
      source: "current",
    };
  } else if (currentLocalTrackData) {
    track = {
      id: createPlaylistTrackId(),
      name: currentPlayableTrackName || currentLocalTrackData.name || "Module",
      url: null,
      sample_url: null,
      format: currentPlayableTrackFormat || currentLocalTrackData.playerFormat || "Module",
      source: "local",
      playUrl: currentLocalTrackData.playUrl,
      downloadUrl: currentLocalTrackData.downloadUrl,
      audioFormat: currentLocalTrackData.audioFormat,
      moduleFormat: currentLocalTrackData.moduleFormat,
      playerFormat: currentLocalTrackData.playerFormat,
      subsongs: currentLocalTrackData.subsongs,
      subsongDurations: currentLocalTrackData.subsongDurations,
      localFile: currentLocalTrackData.localFile,
      localSampleFile: currentLocalTrackData.localSampleFile || null,
      moduleHash: currentLocalTrackData.moduleHash,
      originalLocalName: currentLocalTrackData.originalLocalName || null,
      originalLocalSize: currentLocalTrackData.originalLocalSize ?? null,
      originalLocalType: currentLocalTrackData.originalLocalType || "",
    };
  } else {
    showStatus("Current track cannot be added to queue", "warning");
    return;
  }

  addTrackToPlaylist(track);
  showStatus(ADDED_TO_QUEUE_STATUS(track.name), "success");
}

function normalizePastedRemoteUrl(rawValue) {
  const trimmed = rawValue.trim();
  if (!trimmed) {
    return "";
  }
  try {
    return new URL(trimmed).href;
  } catch {
    return trimmed;
  }
}

async function handleUrlConvert() {
  const url = normalizePastedRemoteUrl(urlInput.value);
  const rawSampleUrl = normalizePastedRemoteUrl(sampleUrlInput.value);
  const sampleUrl = sampleUrlInput.dataset.autoGuessed === "true" ? "" : rawSampleUrl;

  if (!url) {
    showStatus("Please enter a URL", "warning");
    return;
  }

  const body = { url };
  let initialStatusMessage = "Downloading and converting...";
  let successMessageTemplate = "✓ {moduleName} downloaded and converted, ready to play";

  if (sampleUrl) {
    // Specific for dual-file
    body.sample_url = sampleUrl;
    initialStatusMessage = "Downloading and converting dual-file module...";
    successMessageTemplate = "✓ {moduleName} (dual-file) downloaded and converted, ready to play";
  }

  await performConversion(
    "/convert-url",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
    urlSubmit,
    initialStatusMessage,
    successMessageTemplate,
    null, // moduleNameOverride
    () => {
      currentShareableUrl = url;
      currentShareableSampleUrl = sampleUrl || null;
      urlInput.value = "";
      sampleUrlInput.value = "";
      delete sampleUrlInput.dataset.autoGuessed;
      // Show share button after successful URL conversion
      updateShareButton(true);
    }
  );
}

async function handleAddUrlToPlaylist() {
  const url = normalizePastedRemoteUrl(urlInput.value);
  const rawSampleUrl = normalizePastedRemoteUrl(sampleUrlInput.value);
  const sampleUrl = sampleUrlInput.dataset.autoGuessed === "true" ? "" : rawSampleUrl;

  if (!url) {
    showStatus("Please enter a URL", "warning");
    return;
  }

  const probeData = await performProbe(url, sampleUrl, playlistAddUrlBtn);
  if (!probeData) {
    return;
  }

  const name = probeData.module_name || probeData.filename || filenameFromUrl(url);
  const shouldAutoPlay = playlistTracks.length === 0 && !audioPlayer.getAttribute("src");
  const track = {
    id: createPlaylistTrackId(),
    name,
    url,
    sample_url: sampleUrl || null,
    format: probeData.module_format || probeData.player_format || "Module",
    source: "url",
  };
  addTrackToPlaylist(track);
  showStatus(ADDED_TO_QUEUE_STATUS(name), "success");
  urlInput.value = "";
  sampleUrlInput.value = "";
  delete sampleUrlInput.dataset.autoGuessed;
  if (shouldAutoPlay) {
    void playPlaylistTrack(track.id, playlistAddUrlBtn);
  }
}

function setupExampleButtons() {
  for (const card of examplesGrid.querySelectorAll(".example-card")) {
    const example = {
      name: card.querySelector("h3").textContent,
      format: card.querySelector(".format-badge").textContent,
      url: card.dataset.url,
      sample_url: card.dataset.sampleUrl,
    };
    const playBtn = card.querySelector(".play-btn");
    const addBtn = card.querySelector(".add-playlist-btn");
    playBtn.dataset.defaultText = playBtn.textContent.trim();
    playBtn.dataset.exampleName = example.name;
    playBtn.setAttribute("aria-label", `Play ${example.name}`);
    playBtn.setAttribute("aria-pressed", "false");
    playBtn.addEventListener("click", () => handleExamplePlay(example, playBtn));
    addBtn.addEventListener("click", () => handleExampleAddToPlaylist(example, addBtn));
  }
}

// Play Example
async function handleExamplePlay(example, button) {
  if (
    !isUiLocked &&
    currentExampleUrl === example.url &&
    !currentPlaylistTrackId &&
    hasPlayableLoadedAudio()
  ) {
    toggleActivePlayback();
    return;
  }

  const payload = {
    url: example.url,
  };
  if (example.sample_url) {
    payload.sample_url = example.sample_url;
  }

  await performConversion(
    "/convert-url",
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify(payload),
    },
    button,
    `Converting ${example.name}...`,
    "✓ {moduleName} converted and ready to play",
    example.name, // Override module name to ensure it's displayed correctly
    () => {
      currentShareableUrl = example.url;
      currentShareableSampleUrl = example.sample_url || null;
      // Show share button after successful example conversion
      updateShareButton(true);
    },
    {
      playFileOptions: { exampleUrl: example.url },
    },
  );
}

function handleExampleAddToPlaylist(example, button) {
  const shouldAutoPlay = playlistTracks.length === 0 && !audioPlayer.getAttribute("src");
  const track = {
    id: createPlaylistTrackId(),
    name: example.name,
    url: example.url,
    sample_url: example.sample_url || null,
    format: example.format || example.type || "Module",
    source: "example",
  };
  addTrackToPlaylist(track);
  showStatus(ADDED_TO_QUEUE_STATUS(example.name), "success");
  if (shouldAutoPlay) {
    void playPlaylistTrack(track.id, button);
  }
}

function createPlaylistTrackId() {
  if (window.crypto && "randomUUID" in window.crypto) {
    return window.crypto.randomUUID();
  }
  return `playlist-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function addTrackToPlaylist(track) {
  playlistTracks.push(track);
  renderPlaylist();
}

function removeTrackFromPlaylist(trackId) {
  const removedIndex = playlistTracks.findIndex((track) => track.id === trackId);
  if (removedIndex === -1) {
    return;
  }

  playlistTracks = playlistTracks.filter((track) => track.id !== trackId);
  if (currentPlaylistTrackId === trackId) {
    currentPlaylistTrackId = null;
  }

  if (playlistTracks.length === 0) {
    setPlaylistPanelOpen(false);
    if (getStoredQueue()) {
      showStatus("Queue is empty. Saved local queue is still available.", "info");
    }
  }

  renderPlaylist();
}

function clearPlaylist() {
  if (playlistTracks.length === 0) {
    return;
  }

  playlistTracks = [];
  currentPlaylistTrackId = null;
  isPlaylistPanelOpen = false;
  clearStoredQueue();
  renderPlaylist();
  showStatus("✓ Queue cleared. Saved local queue was also removed.", "success");
}

function movePlaylistTrack(trackId, direction) {
  const currentIndex = playlistTracks.findIndex((track) => track.id === trackId);
  if (currentIndex === -1) {
    return;
  }

  const targetIndex = currentIndex + direction;
  if (targetIndex < 0 || targetIndex >= playlistTracks.length) {
    return;
  }

  const updatedTracks = [...playlistTracks];
  const [movedTrack] = updatedTracks.splice(currentIndex, 1);
  updatedTracks.splice(targetIndex, 0, movedTrack);
  playlistTracks = updatedTracks;
  renderPlaylist();
}

function renderPlaylistLauncherBar(hasPlaylist) {
  const isExpanded = isPlaylistPanelOpen && hasPlaylist;
  playlistLauncherHitbox.setAttribute("aria-expanded", String(isExpanded));
  playlistToggleBtn.setAttribute("aria-expanded", String(isExpanded));
  playlistLauncher.classList.toggle("expanded", isPlaylistPanelOpen && hasPlaylist);
  playlistLauncherHitbox.disabled = isUiLocked || !hasPlaylist;
  playlistLauncherHitbox.setAttribute("aria-label", isPlaylistPanelOpen ? "Hide queue" : "Open queue");
  playlistPanelSummary.textContent = `${playlistTracks.length} track${playlistTracks.length === 1 ? "" : "s"}`;
  playlistLauncherLabel.replaceChildren(
    Object.assign(document.createElement("strong"), { textContent: "Queue" }),
    document.createTextNode(` (${playlistTracks.length})`),
  );
  playlistLauncherNext.textContent = getPlaylistNextLabel();
  playlistToggleBtn.textContent = isPlaylistPanelOpen ? "Hide" : "Open";
  playlistToggleBtn.setAttribute("aria-label", isPlaylistPanelOpen ? "Hide queue" : "Open queue");
}

function renderPlaylistPanelControls(hasPlaylist, hasPreviousTrack, hasNextTrack) {
  playlistToggleBtn.dataset.contentDisabled = (!hasPlaylist).toString();
  playlistToggleBtn.disabled = isUiLocked || !hasPlaylist;

  playlistPrevBtn.dataset.contentDisabled = (!hasPreviousTrack).toString();
  playlistPrevBtn.disabled = isUiLocked || !hasPreviousTrack;

  playlistNextBtn.dataset.contentDisabled = (!hasNextTrack).toString();
  playlistNextBtn.disabled = isUiLocked || !hasNextTrack;

  const canSave = hasSaveableTracks();
  const canSerialize = hasSerializableTracks();

  playlistSaveBtn.dataset.contentDisabled = (!canSave).toString();
  playlistSaveBtn.disabled = isUiLocked || !canSave;

  playlistBookmarkBtn.dataset.contentDisabled = (!canSerialize).toString();
  playlistBookmarkBtn.disabled = isUiLocked || !canSerialize;

  playlistShareBtn.dataset.contentDisabled = (!canSerialize).toString();
  playlistShareBtn.disabled = isUiLocked || !canSerialize;

  playlistClearBtn.dataset.contentDisabled = (!hasPlaylist).toString();
  playlistClearBtn.disabled = isUiLocked || !hasPlaylist;
}

function renderPlaylistTrackItem(track, index) {
  const item = document.createElement("div");
  item.className = "playlist-item";
  item.setAttribute("role", "listitem");
  item.setAttribute("aria-label", `Queue item ${index + 1}: ${track.name}`);
  if (track.id === currentPlaylistTrackId) {
    item.classList.add("active");
  }

  const main = document.createElement("div");
  main.className = "playlist-item-main";

  const title = document.createElement("div");
  title.className = "playlist-item-title";
  title.textContent = track.name;
  main.appendChild(title);

  const meta = document.createElement("div");
  meta.className = "playlist-item-meta";
  if (track.source === "local") {
    const localBadge = document.createElement("span");
    localBadge.className = "playlist-local-badge";
    localBadge.textContent = "📁 local";
    meta.appendChild(localBadge);
    meta.appendChild(document.createTextNode(" " + (track.format || "Module")));
  } else {
    meta.textContent = track.format || "Module";
  }
  main.appendChild(meta);

  const actions = document.createElement("div");
  actions.className = "playlist-item-actions";

  const playBtn = document.createElement("button");
  playBtn.type = "button";
  playBtn.className = "btn btn-secondary btn-small playlist-play-btn";
  playBtn.dataset.trackName = track.name;
  setPlayToggleButtonState(playBtn, { isPlaying: false, name: track.name, idleText: "Play" });
  playBtn.disabled = isUiLocked;
  playBtn.addEventListener("click", () => playPlaylistTrack(track.id, playBtn));
  actions.appendChild(playBtn);

  const removeBtn = document.createElement("button");
  removeBtn.type = "button";
  removeBtn.className = "btn btn-secondary btn-small playlist-remove-btn";
  removeBtn.textContent = mobileQueueMediaQuery.matches ? "Del" : "Remove";
  removeBtn.setAttribute("aria-label", `Remove ${track.name} from queue`);
  removeBtn.disabled = isUiLocked;
  removeBtn.addEventListener("click", () => removeTrackFromPlaylist(track.id));

  const moveUpBtn = document.createElement("button");
  moveUpBtn.type = "button";
  moveUpBtn.className = "btn btn-secondary btn-small playlist-move-btn";
  moveUpBtn.textContent = "↑";
  moveUpBtn.setAttribute("aria-label", `Move ${track.name} up in queue`);
  const moveUpContentDisabled = playlistTracks.length === 1 || index === 0;
  moveUpBtn.dataset.contentDisabled = moveUpContentDisabled.toString();
  moveUpBtn.disabled = isUiLocked || moveUpContentDisabled;
  moveUpBtn.addEventListener("click", () => movePlaylistTrack(track.id, -1));
  actions.appendChild(moveUpBtn);

  const moveDownBtn = document.createElement("button");
  moveDownBtn.type = "button";
  moveDownBtn.className = "btn btn-secondary btn-small playlist-move-btn";
  moveDownBtn.textContent = "↓";
  moveDownBtn.setAttribute("aria-label", `Move ${track.name} down in queue`);
  const moveDownContentDisabled =
    playlistTracks.length === 1 || index === playlistTracks.length - 1;
  moveDownBtn.dataset.contentDisabled = moveDownContentDisabled.toString();
  moveDownBtn.disabled = isUiLocked || moveDownContentDisabled;
  moveDownBtn.addEventListener("click", () => movePlaylistTrack(track.id, 1));
  actions.appendChild(moveDownBtn);

  actions.appendChild(removeBtn);

  item.appendChild(main);
  item.appendChild(actions);
  return item;
}

function renderPlaylist() {
  const hasPlaylist = playlistTracks.length > 0;
  const currentIndex = playlistTracks.findIndex((track) => track.id === currentPlaylistTrackId);
  const hasPreviousTrack = currentIndex > 0;
  const hasNextTrack =
    hasPlaylist && (currentIndex === -1 ? playlistTracks.length > 0 : currentIndex < playlistTracks.length - 1);

  renderPlaylistLauncherBar(hasPlaylist);
  renderPlaylistPanelControls(hasPlaylist, hasPreviousTrack, hasNextTrack);

  playlistList.replaceChildren();
  playlistEmptyState.hidden = playlistTracks.length > 0;
  playlistTracks.forEach((track, index) => {
    playlistList.appendChild(renderPlaylistTrackItem(track, index));
  });

  playlistPanel.hidden = !isPlaylistPanelOpen || playlistTracks.length === 0;
  updatePlayerSectionVisibility();
  updatePrimaryPlayerActions();
  updatePlaylistMobileLabels();
  updateMediaSessionNavigationHandlers();
  syncPlaybackToggleButtons();
}

function updatePlaylistMobileLabels() {
  const isMobileQueueLayout = mobileQueueMediaQuery.matches;
  if (isMobileQueueLayout) {
    playlistPrevBtn.textContent = "Prev";
    playlistNextBtn.textContent = "Next";
    return;
  }
  playlistPrevBtn.replaceChildren(createPlaybackIcon("playback-icon-prev"));
  playlistNextBtn.replaceChildren(createPlaybackIcon("playback-icon-next"));
}

function setPlaylistPanelOpen(isOpen) {
  isPlaylistPanelOpen = isOpen && playlistTracks.length > 0;
  renderPlaylist();
}

function togglePlaylistPanel() {
  setPlaylistPanelOpen(!isPlaylistPanelOpen);
}

function getPlaylistNextLabel() {
  if (playlistTracks.length === 0) {
    return "";
  }

  const currentIndex = playlistTracks.findIndex((track) => track.id === currentPlaylistTrackId);
  const nextTrack = currentIndex >= 0 ? playlistTracks[currentIndex + 1] : playlistTracks[0];
  return nextTrack ? `Next: ${nextTrack.name}` : "End of playlist";
}

function getLivePlaylistPlayButton(trackId, fallbackButton) {
  if (!trackId || !fallbackButton?.classList.contains("playlist-play-btn")) {
    return fallbackButton;
  }

  const activeButton = playlistList.querySelector(".playlist-item.active .playlist-play-btn");
  if (activeButton) {
    return activeButton;
  }

  const trackIndex = playlistTracks.findIndex((track) => track.id === trackId);
  if (trackIndex === -1) {
    return fallbackButton;
  }

  const items = playlistList.querySelectorAll(".playlist-item");
  return items[trackIndex]?.querySelector(".playlist-play-btn") || fallbackButton;
}

function activateLocalPlaylistTrack(track, trackId) {
  currentPlaylistTrackId = trackId;
  currentShareableUrl = null;
  currentShareableSampleUrl = null;
  currentLocalTrackData = {
    name: track.name,
    playUrl: track.playUrl,
    downloadUrl: track.downloadUrl,
    audioFormat: track.audioFormat,
    moduleFormat: track.moduleFormat,
    playerFormat: track.playerFormat,
    subsongs: track.subsongs,
    subsongDurations: track.subsongDurations,
    localFile: track.localFile,
    localSampleFile: track.localSampleFile || null,
    moduleHash: track.moduleHash,
    originalLocalName: track.originalLocalName || null,
    originalLocalSize: track.originalLocalSize ?? null,
    originalLocalType: track.originalLocalType || "",
  };
  updateShareButton(false);
}

async function playCachedLocalTrack(track, trackId, button) {
  syncUiLockState(true);
  const originalBtnText = showButtonLoadingAndGetOriginal(button);
  showStatus(`Loading ${track.name}...`, "info");

  const abortPlayback = (message, { remove = false } = {}) => {
    if (remove) {
      removeTrackFromPlaylist(trackId);
    }
    showStatus(message, "error");
    button.textContent = getButtonRestoreText(button, originalBtnText);
    syncUiLockState(false);
  };

  const fallbackToLocalRecovery = async () => {
    if (!track.moduleHash && !track.localFile) {
      return false;
    }

    track.playUrl = null;
    track.downloadUrl = null;
    track.audioFormat = null;
    const recoveryMessage = track.moduleHash
      ? `Cached audio for ${track.name} expired — reconverting from saved upload...`
      : `Cached audio for ${track.name} expired — re-uploading saved local file...`;
    showStatus(recoveryMessage, "info");
    await playDeferredLocalTrack(track, trackId, button, {
      uiAlreadyLocked: true,
      originalBtnText,
    });
    return true;
  };

  try {
    const headResponse = await fetch(track.playUrl, { method: "HEAD" });
    if (!headResponse.ok) {
      if (headResponse.status === 404 || headResponse.status === 410) {
        if (await fallbackToLocalRecovery()) {
          return;
        }

        abortPlayback(`✗ "${track.name}" has expired from server cache and was removed — drop the file again to re-add`, {
          remove: true,
        });
        return;
      }

      abortPlayback(`✗ Couldn't verify cached audio for ${track.name}. Please try again.`);
      return;
    }
  } catch (_err) {
    abortPlayback(`✗ Couldn't verify cached audio for ${track.name}. Please try again.`);
    return;
  }

  activateLocalPlaylistTrack(track, trackId);
  showStatus(`✓ ${track.name} loaded from conversion cache and ready to play`, "success");
  playFile(
    null,
    track.name,
    track.playUrl,
    track.downloadUrl,
    track.playerFormat || "Module",
    track.audioFormat || "wav",
    track.moduleFormat,
    track.subsongs,
    track.subsongDurations || [],
    { preservePlaylistSelection: true },
  );
  renderPlaylist();
  finishButtonAction(getLivePlaylistPlayButton(trackId, button), originalBtnText);
}

async function playDeferredLocalTrack(
  track,
  trackId,
  button,
  { uiAlreadyLocked = false, originalBtnText: providedOriginalBtnText = null } = {},
) {
  let originalBtnText = providedOriginalBtnText;
  let hasShownConversionStatus = false;

  const ensureLoadingState = (loadingText = "Converting...") => {
    if (!uiAlreadyLocked || originalBtnText === null) {
      syncUiLockState(true);
      originalBtnText = showButtonLoadingAndGetOriginal(button, loadingText);
      uiAlreadyLocked = true;
      return;
    }

    setButtonLoadingState(button, loadingText);
  };

  const restoreUiState = () => {
    if (originalBtnText !== null) {
      button.textContent = getButtonRestoreText(button, originalBtnText);
    }
    syncUiLockState(false);
  };

  const onConversionSuccess = (data) => {
    track.playUrl = data.play_url;
    track.downloadUrl = data.download_url;
    track.audioFormat = data.audio_format || "wav";
    track.subsongs = data.subsongs;
    track.subsongDurations = data.subsong_durations || [];

    activateLocalPlaylistTrack(track, trackId);
    renderPlaylist();
  };

  // Try converting by hash (module already on server from probe) before re-uploading
  if (track.moduleHash) {
    ensureLoadingState("Converting...");
    showStatus(`Converting ${track.name}...`, "info");
    hasShownConversionStatus = true;

    try {
      const { response, data } = await fetchConversionResponseWithRetry("/convert-probed", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ module_hash: track.moduleHash, filename: track.name }),
      });

      if (response.ok) {
        handleSuccessfulConversionPlayback(data, {
          moduleNameOverride: track.name,
          successMessageTemplate: "✓ {moduleName} converted and ready to play",
          playFileOptions: { preservePlaylistSelection: true },
          onSuccessCallback: onConversionSuccess,
          activePlaylistTrackId: trackId,
          button,
          originalBtnText,
        });
        return;
      }

      if (response.status !== 404 && !track.localFile) {
        showStatus(`✗ Error: ${data?.error || "Conversion failed"}`, "error");
        restoreUiState();
        return;
      }
      // 404 means the probed source is no longer available on this server instance.
      // Treat /convert-probed as an optimization only and fall back to /upload.
    } catch (_err) {
      // Network error — fall through to re-upload
    }
  }

  if (!track.localFile) {
    restoreUiState();
    showStatus(`✗ "${track.name}" has expired from server — drop the file again to re-add`, "error");
    removeTrackFromPlaylist(track.id);
    return;
  }

  const formData = buildModuleUploadFormData(track.localFile, track.localSampleFile || null);

  await performConversion(
    "/upload",
    { method: "POST", body: formData },
    button,
    `Converting ${track.name}...`,
    "✓ {moduleName} converted and ready to play",
    track.name,
    onConversionSuccess,
    {
      uiAlreadyLocked,
      originalBtnText,
      playFileOptions: { preservePlaylistSelection: true },
      activePlaylistTrackId: trackId,
      showInitialStatus: !hasShownConversionStatus,
    },
  );
}

async function playUrlTrack(track, trackId, button) {
  const body = { url: track.url };
  if (track.sample_url) {
    body.sample_url = track.sample_url;
  }

  await performConversion(
    "/convert-url",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
    button,
    `Converting ${track.name}...`,
    "✓ {moduleName} converted and ready to play",
    track.name,
    () => {
      currentPlaylistTrackId = trackId;
      currentShareableUrl = track.url;
      currentShareableSampleUrl = track.sample_url;
      updateShareButton(true);
      renderPlaylist();
    },
    {
      playFileOptions: { preservePlaylistSelection: true },
      activePlaylistTrackId: trackId,
    },
  );
}

async function playPlaylistTrack(trackId, button) {
  const track = playlistTracks.find((candidate) => candidate.id === trackId);
  if (!track) {
    return;
  }

  if (
    !isUiLocked &&
    trackId === currentPlaylistTrackId &&
    hasPlayableLoadedAudio() &&
    button?.classList.contains("playlist-play-btn")
  ) {
    toggleActivePlayback();
    return;
  }

  if (!button || !button.parentNode) {
    const trackIndex = playlistTracks.indexOf(track);
    const items = playlistList.querySelectorAll(".playlist-item");
    button = items[trackIndex]?.querySelector(".playlist-play-btn") || playlistNextBtn;
  }

  if (track.source === "local" && track.playUrl) {
    return playCachedLocalTrack(track, trackId, button);
  }
  if (track.source === "local" && (track.localFile || track.moduleHash) && !track.playUrl) {
    return playDeferredLocalTrack(track, trackId, button);
  }
  return playUrlTrack(track, trackId, button);
}

function playNextPlaylistTrack() {
  if (playlistTracks.length === 0) {
    return;
  }

  const currentIndex = playlistTracks.findIndex((track) => track.id === currentPlaylistTrackId);
  const nextTrack = currentIndex >= 0 ? playlistTracks[currentIndex + 1] : playlistTracks[0];
  if (!nextTrack) {
    return;
  }

  void playPlaylistTrack(nextTrack.id);
}

function playPreviousPlaylistTrack() {
  if (playlistTracks.length === 0) {
    return;
  }

  const currentIndex = playlistTracks.findIndex((track) => track.id === currentPlaylistTrackId);
  if (currentIndex <= 0) {
    return;
  }

  const previousTrack = playlistTracks[currentIndex - 1];
  if (!previousTrack) {
    return;
  }

  void playPlaylistTrack(previousTrack.id);
}

function handlePlaylistEnded() {
  const currentIndex = playlistTracks.findIndex((track) => track.id === currentPlaylistTrackId);
  if (currentIndex === -1 || currentIndex >= playlistTracks.length - 1) {
    return;
  }
  playNextPlaylistTrack();
}

// Chromecast (Google Cast Web Sender SDK) state
const CAST_SENDER_SDK_URL =
  "https://www.gstatic.com/cv/js/sender/v1/cast_sender.js?loadCastFramework=1";
let castContext = null;
let castRemotePlayer = null;
let castRemotePlayerController = null;
let isCastAvailable = false;
let isCastConnected = false;
let isCastPlaybackActive = false;
let activeCastMediaUrl = null;
let castStateValue = "NO_DEVICES_AVAILABLE";
let currentPlayUrl = null;
let currentAudioFormat = "wav";
let currentCastTrackTitle = "Amiga Module";
let currentTrackArtist = "Amiga Module";
let castMediaEndedHandled = false;
let isCastSeeking = false;
let castSdkLoadStarted = false;
let castSessionGeneration = 0;
let castLoadGeneration = 0;

function getActivePlaybackTime() {
  if (isCastConnected && isCastPlaybackActive && castRemotePlayer) {
    return castRemotePlayer.currentTime || 0;
  }
  return audioPlayer ? audioPlayer.currentTime || 0 : 0;
}

function syncSubsongButtonsDisabledState() {
  const disableForCast =
    isCastConnected &&
    isCastPlaybackActive &&
    (!castRemotePlayer || !castRemotePlayer.canSeek);
  document.querySelectorAll(".btn-subsong").forEach((btn) => {
    btn.disabled = isUiLocked || disableForCast;
  });
}

function syncCastPlayerControlsUi() {
  const showCastControls = isCastConnected && isCastPlaybackActive;
  if (audioPlayer) {
    audioPlayer.hidden = showCastControls;
  }
  syncSubsongButtonsDisabledState();
  if (!castPlayerControls) {
    return;
  }
  castPlayerControls.hidden = !showCastControls;
  if (!showCastControls) {
    syncPlaybackToggleButtons();
    return;
  }

  const session = castContext ? castContext.getCurrentSession() : null;
  const device = session && typeof session.getCastDevice === "function"
    ? session.getCastDevice()
    : null;
  if (castDeviceLabel) {
    castDeviceLabel.textContent =
      device && device.friendlyName ? `Casting to ${device.friendlyName}` : "Casting audio";
  }

  const currentSec = castRemotePlayer ? Math.floor(castRemotePlayer.currentTime || 0) : 0;
  const durationSec = castRemotePlayer ? Math.floor(castRemotePlayer.duration || 0) : 0;
  if (castTimeDisplay) {
    castTimeDisplay.textContent = `${formatTime(currentSec)} / ${formatTime(durationSec)}`;
  }

  if (castSeekSlider && !isCastSeeking) {
    castSeekSlider.max = durationSec > 0 ? String(durationSec) : "100";
    castSeekSlider.value = durationSec > 0 ? String(Math.min(currentSec, durationSec)) : "0";
    castSeekSlider.disabled = !castRemotePlayer || !castRemotePlayer.canSeek || durationSec <= 0;
  }

  if (castPlayPauseBtn) {
    const isPaused = Boolean(castRemotePlayer && castRemotePlayer.isPaused);
    setPlaybackButtonContent(castPlayPauseBtn, !isPaused, isPaused ? "Play" : "Pause");
    castPlayPauseBtn.disabled = !castRemotePlayer || !castRemotePlayer.canPause;
  }

  if (castMuteBtn) {
    const isMuted = Boolean(castRemotePlayer && castRemotePlayer.isMuted);
    castMuteBtn.textContent = isMuted ? "🔇" : "🔊";
    castMuteBtn.setAttribute("aria-pressed", isMuted ? "true" : "false");
    castMuteBtn.disabled = !castRemotePlayer || !castRemotePlayer.canControlVolume;
  }

  if (castVolumeSlider && castRemotePlayer) {
    const volumePct = Math.round((castRemotePlayer.volumeLevel || 0) * 100);
    castVolumeSlider.value = String(volumePct);
    castVolumeSlider.disabled = !castRemotePlayer.canControlVolume;
  }
  syncPlaybackToggleButtons();
}

function updateCastButtonUi() {
  if (!castBtn) {
    return;
  }
  castBtn.hidden = !isCastAvailable && !isCastConnected;
  castBtn.setAttribute("aria-pressed", isCastConnected ? "true" : "false");
  castBtn.classList.toggle("btn-cast-active", isCastConnected);
  if (isCastConnected) {
    castBtn.textContent = "📺 Casting";
  } else if (castStateValue === "CONNECTING") {
    castBtn.textContent = "📺 Connecting…";
  } else {
    castBtn.textContent = "📺 Cast";
  }
  castBtn.disabled = isUiLocked || (!currentPlayUrl && !isCastConnected);
  syncCastPlayerControlsUi();
}

function getAbsoluteAssetUrl(relativeOrAbsoluteUrl) {
  return new window.URL(relativeOrAbsoluteUrl, window.location.origin).href;
}

async function loadCurrentTrackOnCast(startTime = 0) {
  if (!isCastConnected || !castContext || !currentPlayUrl) {
    return false;
  }
  const session = castContext.getCurrentSession();
  if (!session || !window.chrome || !window.chrome.cast || !window.chrome.cast.media) {
    return false;
  }
  const mediaNamespace = window.chrome.cast.media;
  const mediaUrl = getAbsoluteAssetUrl(currentPlayUrl);
  const mimeType = currentAudioFormat === "flac" ? "audio/flac" : "audio/wav";
  const mediaInfo = new mediaNamespace.MediaInfo(mediaUrl, mimeType);
  mediaInfo.streamType = mediaNamespace.StreamType.BUFFERED;

  const metadata = new mediaNamespace.MusicTrackMediaMetadata();
  metadata.title = currentCastTrackTitle || "Amiga Module";
  metadata.artist = currentTrackArtist || "Amiga Module";
  metadata.albumName = "UADE Web Player";
  metadata.images = [
    new window.chrome.cast.Image(getAbsoluteAssetUrl("/static/protracker_square.png")),
  ];
  mediaInfo.metadata = metadata;

  const loadRequest = new mediaNamespace.LoadRequest(mediaInfo);
  loadRequest.autoplay = true;
  if (startTime > 0) {
    loadRequest.currentTime = startTime;
  }
  castMediaEndedHandled = false;
  const expectedLoadGen = ++castLoadGeneration;

  try {
    await session.loadMedia(loadRequest);
    return castLoadGeneration === expectedLoadGen;
  } catch (err) {
    console.error("Cast loadMedia error:", err);
    return false;
  }
}

function handleCastApiAvailable(available) {
  if (
    !available ||
    !window.cast ||
    !window.cast.framework ||
    !window.chrome ||
    !window.chrome.cast ||
    !window.chrome.cast.media
  ) {
    return;
  }

  const framework = window.cast.framework;
  castContext = framework.CastContext.getInstance();
  castContext.setOptions({
    receiverApplicationId: window.chrome.cast.media.DEFAULT_MEDIA_RECEIVER_APP_ID,
    autoJoinPolicy: window.chrome.cast.AutoJoinPolicy.ORIGIN_SCOPED,
  });

  castRemotePlayer = new framework.RemotePlayer();
  castRemotePlayerController = new framework.RemotePlayerController(castRemotePlayer);

  const syncCastState = (state) => {
    castStateValue = state;
    isCastAvailable = state !== framework.CastState.NO_DEVICES_AVAILABLE;
    isCastConnected = state === framework.CastState.CONNECTED;
    updateCastButtonUi();
  };

  syncCastState(castContext.getCastState());
  castContext.addEventListener(framework.CastContextEventType.CAST_STATE_CHANGED, (event) => {
    syncCastState(event.castState);
  });

  castContext.addEventListener(framework.CastContextEventType.SESSION_STATE_CHANGED, (event) => {
    if (
      event.sessionState === framework.SessionState.SESSION_STARTED ||
      event.sessionState === framework.SessionState.SESSION_RESUMED
    ) {
      castSessionGeneration += 1;
      const sessionGen = castSessionGeneration;
      const expectedSession = castContext.getCurrentSession();
      isCastConnected = true;
      if (currentPlayUrl) {
        const loadId = playbackLoadId;
        const resumeAt = audioPlayer.currentTime || 0;
        // Preserve local playback until the receiver accepts the track.
        loadCurrentTrackOnCast(resumeAt).then((loaded) => {
          const stillSameSession =
            isCastConnected &&
            castSessionGeneration === sessionGen &&
            castContext.getCurrentSession() === expectedSession &&
            playbackLoadId === loadId;
          if (!stillSameSession) {
            return;
          }
          isCastPlaybackActive = loaded;
          activeCastMediaUrl = loaded ? getAbsoluteAssetUrl(currentPlayUrl) : null;
          updateCastButtonUi();
          if (loaded) {
            audioPlayer.pause();
            showStatus("Connected to Cast device.", "info");
          } else {
            showStatus(
              "Could not start playback on the Cast device. Continuing local playback.",
              "error",
            );
          }
        });
      } else {
        isCastPlaybackActive = false;
        activeCastMediaUrl = null;
        updateCastButtonUi();
        showStatus("Connected to Cast device.", "info");
      }
    } else if (event.sessionState === framework.SessionState.SESSION_ENDED) {
      castSessionGeneration += 1;
      castLoadGeneration += 1;
      const resumeAt = castRemotePlayer ? castRemotePlayer.currentTime || 0 : 0;
      const wasSameTrack =
        isCastPlaybackActive &&
        Boolean(currentPlayUrl) &&
        activeCastMediaUrl === getAbsoluteAssetUrl(currentPlayUrl);
      isCastConnected = false;
      isCastPlaybackActive = false;
      activeCastMediaUrl = null;
      updateCastButtonUi();
      showStatus("Disconnected from Cast device.", "info");
      if (wasSameTrack && resumeAt > 0 && audioPlayer.readyState >= 1) {
        audioPlayer.currentTime = resumeAt;
      }
    }
  });

  castRemotePlayerController.addEventListener(
    framework.RemotePlayerEventType.CURRENT_TIME_CHANGED,
    () => {
      if (isCastConnected && castRemotePlayer) {
        updateCurrentSubsongIndex(castRemotePlayer.currentTime || 0);
        syncCastPlayerControlsUi();
      }
    },
  );

  [
    framework.RemotePlayerEventType.DURATION_CHANGED,
    framework.RemotePlayerEventType.IS_PAUSED_CHANGED,
    framework.RemotePlayerEventType.IS_MUTED_CHANGED,
    framework.RemotePlayerEventType.VOLUME_LEVEL_CHANGED,
  ].forEach((eventType) => {
    castRemotePlayerController.addEventListener(eventType, () => {
      if (isCastConnected) {
        syncCastPlayerControlsUi();
      }
    });
  });

  castRemotePlayerController.addEventListener(
    framework.RemotePlayerEventType.PLAYER_STATE_CHANGED,
    () => {
      if (!isCastConnected || !castContext) {
        return;
      }
      syncCastPlayerControlsUi();
      const session = castContext.getCurrentSession();
      const mediaSession = session ? session.getMediaSession() : null;
      const idleReason = mediaSession ? mediaSession.idleReason : null;
      if (castRemotePlayer && castRemotePlayer.playerState === "PLAYING") {
        castMediaEndedHandled = false;
      } else if (
        castRemotePlayer &&
        castRemotePlayer.playerState === "IDLE" &&
        idleReason === "FINISHED" &&
        !castMediaEndedHandled
      ) {
        castMediaEndedHandled = true;
        handlePlaylistEnded();
      }
    },
  );
}

window.__onGCastApiAvailable = handleCastApiAvailable;

function loadCastSenderSdkAsync() {
  if (castSdkLoadStarted) {
    return;
  }
  castSdkLoadStarted = true;
  const script = document.createElement("script");
  script.src = CAST_SENDER_SDK_URL;
  script.async = true;
  script.onerror = () => {
    console.warn("Google Cast Web Sender SDK failed to load.");
  };
  document.head.appendChild(script);
}

function setupCastButton() {
  if (!castBtn) {
    return;
  }
  updateCastButtonUi();
  loadCastSenderSdkAsync();
  castBtn.addEventListener("click", async () => {
    if (!castContext) {
      return;
    }
    try {
      await castContext.requestSession();
    } catch (err) {
      if (err !== "cancel" && (!err || err.code !== "cancel")) {
        console.error("Cast session request failed:", err);
        showStatus("Could not connect to a Cast device.", "error");
      }
    }
  });

  if (castPlayPauseBtn) {
    castPlayPauseBtn.addEventListener("click", () => {
      if (isCastConnected && castRemotePlayerController) {
        castRemotePlayerController.playOrPause();
      }
    });
  }

  if (castSeekSlider) {
    castSeekSlider.addEventListener("pointerdown", () => {
      isCastSeeking = true;
    });
    castSeekSlider.addEventListener("input", () => {
      if (castTimeDisplay && castRemotePlayer) {
        const targetSec = Number(castSeekSlider.value) || 0;
        const durationSec = Math.floor(castRemotePlayer.duration || 0);
        castTimeDisplay.textContent = `${formatTime(targetSec)} / ${formatTime(durationSec)}`;
      }
    });
    castSeekSlider.addEventListener("change", () => {
      isCastSeeking = false;
      if (isCastConnected && castRemotePlayer && castRemotePlayerController) {
        const targetSec = Number(castSeekSlider.value) || 0;
        castRemotePlayer.currentTime = targetSec;
        castRemotePlayerController.seek();
        updateCurrentSubsongIndex(targetSec);
      }
    });
  }

  if (castMuteBtn) {
    castMuteBtn.addEventListener("click", () => {
      if (isCastConnected && castRemotePlayerController) {
        castRemotePlayerController.muteOrUnmute();
      }
    });
  }

  if (castVolumeSlider) {
    castVolumeSlider.addEventListener("input", () => {
      if (isCastConnected && castRemotePlayer && castRemotePlayerController) {
        castRemotePlayer.volumeLevel = Number(castVolumeSlider.value) / 100;
        castRemotePlayerController.setVolumeLevel();
      }
    });
  }
}

// Play File
function playFile(
  fileId,
  moduleName,
  playUrl,
  downloadUrl,
  playerFormat = "",
  audioFormat = "wav",
  moduleFormat,
  subsongs = "1",
  subsongDurations = [],
  { preservePlaylistSelection = false, exampleUrl = null } = {},
) {
  playbackLoadId += 1;
  currentDownloadUrl = downloadUrl;
  currentPlayUrl = playUrl;
  currentExampleUrl = preservePlaylistSelection ? null : exampleUrl;
  currentAudioFormat = audioFormat || "wav";
  currentPlayableTrackName = moduleName || "Module";
  currentCastTrackTitle = moduleName || "Amiga Module";
  currentPlayableTrackFormat = moduleFormat || playerFormat || "Module";
  currentTrackArtist = moduleFormat || playerFormat || "Amiga Module";
  currentSubsongs = parseInt(subsongs) || 1;
  currentSubsongDurations = subsongDurations || [];

  // Non-queue playback should not leave queue navigation highlighted as active.
  if (!preservePlaylistSelection && currentPlaylistTrackId !== null) {
    currentPlaylistTrackId = null;
    renderPlaylist();
  }

  audioPlayer.src = playUrl;

  // Build current track display: moduleName + subsongs if more than 1
  let trackDisplay = moduleName;
  if (subsongs && parseInt(subsongs) > 1) {
    trackDisplay += ` (${subsongs} subsongs)`;
  }
  currentTrack.textContent = trackDisplay;

  // Update subsong navigation
  updateSubsongNavigation();

  trackFormat.textContent = ""; // Clear previous content
  if (moduleFormat && playerFormat && moduleFormat !== playerFormat) {
    // Show both if they're different, separated by a line break (use <br> safely)
    trackFormat.appendChild(document.createTextNode(moduleFormat));
    trackFormat.appendChild(document.createElement("br"));
    trackFormat.appendChild(document.createTextNode(playerFormat));
  } else if (moduleFormat) {
    // Show module format if available
    trackFormat.textContent = moduleFormat;
  } else if (playerFormat) {
    // Fallback to player format
    trackFormat.textContent = playerFormat;
  } else {
    trackFormat.textContent = "Module";
  }
  updatePlayerMetaVisibility();

  // Show infobox for Custom modules
  const customInfo = document.getElementById("custom-info");
  if (playerFormat === "Custom") {
    customInfo.style.display = "block";
  } else {
    customInfo.style.display = "none";
  }

  // Update download button text with correct format
  downloadBtn.textContent =
    audioFormat === "flac" ? "⬇ Download FLAC" : "⬇ Download WAV";

  updatePlayerSectionVisibility();
  updatePrimaryPlayerActions();
  playerSection.scrollIntoView({
    behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth",
    block: "nearest",
  });

  const autoplayOverlay = document.getElementById("autoplay-overlay");
  if (autoplayOverlay) {
    autoplayOverlay.style.display = "none";
    autoplayOverlay.style.pointerEvents = "none";
  }

  // Remove previous error handler to avoid stacking
  audioPlayer.onerror = null;

  // Add error handler for failed playback (e.g., rate limit, invalid audio)
  audioPlayer.onerror = function () {
    showStatus("Audio cannot be played. You may have hit the rate limit or the file is invalid.", "error");
  };

  const startLocalPlayback = () => {
    playLocalAudio({
      onSuccess: () => audioPlayer.focus(),
      onError: (err) => {
        // Gracefully handle autoplay rejection on mobile
        if (err && err.name === "NotAllowedError") {
          showStatus("Autoplay blocked. Tap the play icon to start.", "info");
          if (autoplayOverlay) {
            autoplayOverlay.style.display = "flex";
            autoplayOverlay.style.pointerEvents = "auto";
          }
          console.warn("Autoplay was prevented by browser policy.");
        } else {
          console.error("Playback error:", err);
          showStatus("An error occurred during playback. Check console for details.", "error");
        }
      },
    });
  };

  if (isCastConnected && castContext && castContext.getCurrentSession()) {
    const loadId = playbackLoadId;
    const sessionGen = castSessionGeneration;
    const expectedSession = castContext.getCurrentSession();
    loadCurrentTrackOnCast(0).then((loaded) => {
      if (playbackLoadId !== loadId) {
        return;
      }
      const stillSameSession =
        isCastConnected &&
        castSessionGeneration === sessionGen &&
        castContext.getCurrentSession() === expectedSession;
      if (!stillSameSession) {
        return;
      }
      isCastPlaybackActive = loaded;
      activeCastMediaUrl = loaded ? getAbsoluteAssetUrl(currentPlayUrl) : null;
      updateCastButtonUi();
      if (loaded) {
        audioPlayer.pause();
      } else {
        showStatus("Could not load track on Cast device. Playing locally instead.", "error");
        startLocalPlayback();
      }
    });
  } else {
    isCastPlaybackActive = false;
    activeCastMediaUrl = null;
    updateCastButtonUi();
    startLocalPlayback();
  }

  // Update media session for lock screen
  updateMediaSession(trackDisplay, currentTrackArtist, "UADE Web Player");
}

// Update Media Session
function updateMediaSession(title, artist, album) {
  if ("mediaSession" in navigator) {
    const artworkUrl = getAbsoluteAssetUrl("/static/protracker_square.png");
    navigator.mediaSession.metadata = new MediaMetadata({
      title: title,
      artist: artist,
      album: album,
      artwork: [
        { src: artworkUrl, sizes: "96x96", type: "image/png" },
        { src: artworkUrl, sizes: "128x128", type: "image/png" },
        { src: artworkUrl, sizes: "192x192", type: "image/png" },
        { src: artworkUrl, sizes: "256x256", type: "image/png" },
        { src: artworkUrl, sizes: "384x384", type: "image/png" },
        { src: artworkUrl, sizes: "512x512", type: "image/png" },
      ],
    });
    updateMediaSessionNavigationHandlers();
  }
}

function hasActivePlaylistTrack() {
  return (
    currentPlaylistTrackId !== null &&
    playlistTracks.some((track) => track.id === currentPlaylistTrackId)
  );
}

function canPlayPreviousPlaylistTrack() {
  if (!hasActivePlaylistTrack()) {
    return false;
  }
  const currentIndex = playlistTracks.findIndex((track) => track.id === currentPlaylistTrackId);
  return currentIndex > 0;
}

function canPlayNextPlaylistTrack() {
  if (playlistTracks.length === 0) {
    return false;
  }
  const currentIndex = playlistTracks.findIndex((track) => track.id === currentPlaylistTrackId);
  return currentIndex < playlistTracks.length - 1;
}

async function playPreviousMediaSessionTrack() {
  const index = playlistTracks.findIndex((track) => track.id === currentPlaylistTrackId);
  const previous = playlistTracks[index - 1];
  if (!previous) {
    return;
  }
  await playPlaylistTrack(previous.id);
  if (currentPlaylistTrackId !== previous.id) {
    return;
  }
  const source = audioPlayer.src;
  const loadId = playbackLoadId;
  const pendingSeek = new AbortController();
  const jumpToLastSubsong = () => {
    pendingSeek.abort();
    if (playbackLoadId === loadId && currentPlaylistTrackId === previous.id && audioPlayer.src === source) {
      const start = currentSubsongDurations.slice(0, -1).reduce((sum, duration) => sum + duration, 0);
      jumpToSubsong(start);
    }
  };
  if (audioPlayer.readyState >= 1) {
    jumpToLastSubsong();
  } else {
    audioPlayer.addEventListener("loadedmetadata", jumpToLastSubsong,
      { once: true, signal: pendingSeek.signal });
    audioPlayer.addEventListener("error", () => pendingSeek.abort(),
      { once: true, signal: pendingSeek.signal });
  }
}

function updateMediaSessionNavigationHandlers() {
  if (!("mediaSession" in navigator)) {
    return;
  }

  const hasSubtunes = currentSubsongs > 1 && currentSubsongDurations.length > 1;
  const canPrevious = !isUiLocked && Boolean(audioPlayer.getAttribute("src"));
  const canNext = !isUiLocked && (canPlayNextPlaylistTrack() ||
    (hasSubtunes && currentSubsongIndex < currentSubsongDurations.length - 1));

  navigator.mediaSession.setActionHandler("play", () => {
    if (isCastConnected && isCastPlaybackActive && castRemotePlayer && castRemotePlayerController) {
      if (castRemotePlayer.isPaused) {
        castRemotePlayerController.playOrPause();
      }
      return;
    }
    playLocalAudio();
  });
  navigator.mediaSession.setActionHandler("pause", () => {
    if (isCastConnected && isCastPlaybackActive && castRemotePlayer && castRemotePlayerController) {
      if (!castRemotePlayer.isPaused) {
        castRemotePlayerController.playOrPause();
      }
      return;
    }
    audioPlayer.pause();
  });
  navigator.mediaSession.setActionHandler("previoustrack", canPrevious ? () => {
    if (isUiLocked) {
      return;
    }
    const activeTime = getActivePlaybackTime();
    updateCurrentSubsongIndex(activeTime);
    const start = currentSubsongDurations.slice(0, currentSubsongIndex)
      .reduce((sum, duration) => sum + duration, 0);
    if (activeTime - start > 3 ||
        (currentSubsongIndex === 0 && !canPlayPreviousPlaylistTrack())) {
      jumpToSubsong(start);
    } else if (currentSubsongIndex > 0) {
      navigateToPreviousSubsong();
    } else {
      playPreviousMediaSessionTrack().catch(err => console.error("Playback error:", err));
    }
  } : null);

  navigator.mediaSession.setActionHandler("nexttrack", canNext ? () => {
    if (isUiLocked) {
      return;
    }
    updateCurrentSubsongIndex();
    if (hasSubtunes && currentSubsongIndex < currentSubsongDurations.length - 1) {
      navigateToNextSubsong();
    } else {
      playNextPlaylistTrack();
    }
  } : null);
}

// Subsong Navigation
function updateSubsongNavigation() {
  const container = document.getElementById("subsong-navigation");
  if (!container) {
    return;
  }

  // Clear existing content
  container.replaceChildren();

  // Only show navigation if there are multiple subsongs with duration data
  if (currentSubsongs <= 1 || currentSubsongDurations.length === 0) {
    container.style.display = "none";
    currentSubsongIndex = 0;
    return;
  }

  container.style.display = "flex";
  currentSubsongIndex = 0;

  // Track which subsong we're in based on playback time
  audioPlayer.addEventListener("timeupdate", updateCurrentSubsongIndex);

  // Create subsong buttons
  const buttonsContainer = document.createElement("div");
  buttonsContainer.className = "subsong-buttons";

  // Calculate cumulative start times for each subsong
  let cumulativeTime = 0;
  const subsongStartTimes = [];

  for (let i = 0; i < currentSubsongDurations.length; i++) {
    subsongStartTimes.push(cumulativeTime);
    cumulativeTime += currentSubsongDurations[i];

    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn btn-subsong";
    button.textContent = `${i + 1}`;
    button.title = `Jump to subsong ${i + 1} (${formatTime(currentSubsongDurations[i])})`;

    const startTime = subsongStartTimes[i];
    button.addEventListener("click", () => {
      jumpToSubsong(startTime);
    });

    buttonsContainer.appendChild(button);
  }

  const label = document.createElement("span");
  label.className = "subsong-label";
  label.textContent = "Jump to subsong: ";

  container.appendChild(label);
  container.appendChild(buttonsContainer);
  syncSubsongButtonsDisabledState();
}

function jumpToSubsong(startTime) {
  if (isCastConnected && isCastPlaybackActive) {
    if (castRemotePlayer && castRemotePlayerController && castRemotePlayer.canSeek) {
      castRemotePlayer.currentTime = startTime;
      castRemotePlayerController.seek();
      updateCurrentSubsongIndex(startTime);
    }
    return;
  }
  if (audioPlayer) {
    audioPlayer.currentTime = startTime;
    updateCurrentSubsongIndex();
    if (audioPlayer.paused) {
      playLocalAudio();
    }
  }
}

function formatTime(seconds) {
  if (!seconds || seconds === 0) {
    return "0:00";
  }
  const mins = Math.floor(seconds / 60);
  const secs = Math.floor(seconds % 60);
  return `${mins}:${secs.toString().padStart(2, "0")}`;
}

function updateCurrentSubsongIndex(overrideTime = null) {
  if (!audioPlayer || currentSubsongDurations.length === 0) {
    return;
  }

  const currentTime = typeof overrideTime === "number" ? overrideTime : getActivePlaybackTime();
  let cumulativeTime = 0;
  let subsongIndex = currentSubsongDurations.length - 1;

  for (let i = 0; i < currentSubsongDurations.length; i++) {
    cumulativeTime += currentSubsongDurations[i];
    if (currentTime < cumulativeTime) {
      subsongIndex = i;
      break;
    }
  }
  if (currentSubsongIndex !== subsongIndex) {
    currentSubsongIndex = subsongIndex;
    updateMediaSessionNavigationHandlers();
  }
}

function navigateToPreviousSubsong() {
  updateCurrentSubsongIndex();
  if (currentSubsongIndex > 0) {
    // Calculate start time of previous subsong
    let startTime = 0;
    for (let i = 0; i < currentSubsongIndex - 1; i++) {
      startTime += currentSubsongDurations[i];
    }
    jumpToSubsong(startTime);
  } else {
    // If at first subsong, restart it
    audioPlayer.currentTime = 0;
  }
}

function navigateToNextSubsong() {
  updateCurrentSubsongIndex();
  if (currentSubsongIndex < currentSubsongDurations.length - 1) {
    // Calculate start time of next subsong
    let startTime = 0;
    for (let i = 0; i <= currentSubsongIndex; i++) {
      startTime += currentSubsongDurations[i];
    }
    jumpToSubsong(startTime);
  }
}

// Download Button
function setupDownloadButton() {
  downloadBtn.addEventListener("click", async () => {
    if (currentDownloadUrl) {
      // Lock button and show spinner
      downloadBtn.disabled = true;
      const originalText = downloadBtn.textContent;
      setButtonLoadingState(downloadBtn, "Preparing download...");

      try {
        const response = await fetch(currentDownloadUrl);
        const contentType = response.headers.get("content-type") || "";
        if (contentType.includes("application/json")) {
          const data = await response.json();
          showStatus(`✗ Error: ${data.error || "Rate limit exceeded"}`, "error");
          downloadBtn.textContent = originalText;
          downloadBtn.disabled = false;
        } else if (response.status === 206 && response.headers.get("content-length") === "0") {
          // Server sent empty 206 prompt for large file - download with range requests
          const contentRange = response.headers.get("content-range");
          const fileSizeMatch = contentRange ? contentRange.match(/\/(\d+)$/) : null;
          const fileSize = fileSizeMatch ? parseInt(fileSizeMatch[1]) : null;

          if (!fileSize) {
            showStatus("✗ Download failed: Invalid server response", "error");
            downloadBtn.textContent = originalText;
            downloadBtn.disabled = false;
            return;
          }

          // Extract filename from Content-Disposition header
          const filename = extractDownloadFilename(
            response.headers.get("content-disposition")
          );

          setButtonLoadingState(downloadBtn, "Downloading...");
          showStatus("Downloading large file...", "info");

          try {
            await downloadWithRangeRequests(currentDownloadUrl, filename, fileSize);
            showStatus("Download complete", "success");
            // Re-enable after short delay to allow download window to pop up
            setTimeout(() => {
              downloadBtn.textContent = originalText;
              downloadBtn.disabled = false;
            }, 1000);
          } catch (error) {
            showStatus(`✗ Download failed: ${error.message}`, "error");
            downloadBtn.textContent = originalText;
            downloadBtn.disabled = false;
          }
        } else if (response.ok) {
          // Standard download for small files
          // Extract filename from Content-Disposition header
          const filename = extractDownloadFilename(
            response.headers.get("content-disposition")
          );
          // Create a temporary anchor and trigger download
          const a = document.createElement("a");
          a.href = currentDownloadUrl;
          a.download = filename;
          a.target = "_blank";
          document.body.appendChild(a);
          a.click();
          a.remove();
          showStatus("Download started", "success");
          // Re-enable after short delay to allow download window to pop up
          setTimeout(() => {
            downloadBtn.textContent = originalText;
            downloadBtn.disabled = false;
          }, 1000);
        } else {
          showStatus("✗ Download failed: Server error", "error");
          downloadBtn.textContent = originalText;
          downloadBtn.disabled = false;
        }
      } catch (error) {
        showStatus(`✗ Download failed: ${error.message}`, "error");
        downloadBtn.textContent = originalText;
        downloadBtn.disabled = false;
      }
    }
  });
}

function getCacheStatusMessage(data, moduleName, nonCacheMessage) {
  if (data.url_cached && data.cached) {
    return `✓ ${moduleName} loaded from URL & conversion cache and ready to play`;
  }
  if (data.cached) {
    return `✓ ${moduleName} loaded from conversion cache and ready to play`;
  }
  if (data.url_cached) {
    return `✓ ${moduleName} loaded from URL cache, converted and ready to play`;
  }
  return nonCacheMessage;
}

// Status Messages
function clearStatusMessageTimers(status) {
  if (status._removeTimer) {
    clearTimeout(status._removeTimer);
    status._removeTimer = null;
  }
  if (status._fadeTimer) {
    clearTimeout(status._fadeTimer);
    status._fadeTimer = null;
  }
}

function scheduleStatusRemoval(status) {
  clearStatusMessageTimers(status);
  status._removeTimer = setTimeout(() => {
    status.style.opacity = "0";
    status._fadeTimer = setTimeout(() => status.remove(), 300);
  }, 5000);
}

function updateStatusMessage(status, message, type = "info") {
  if (!status) {
    return showStatus(message, type);
  }

  status.className = `status-message status-${type}`;
  status.textContent = message;
  status.style.opacity = "1";
  scheduleStatusRemoval(status);
  return status;
}

function showStatus(message, type = "info") {
  const status = document.createElement("div");
  status.className = `status-message status-${type}`;
  status.textContent = message;

  statusContainer.appendChild(status);
  scheduleStatusRemoval(status);
  return status;
}

// Create and setup the overlay for blocked autoplay
function createAutoplayOverlay() {
  const playerContainer = document.getElementById("player-container");
  if (!playerContainer) {
    return;
  }

  const overlay = document.createElement("button");
  overlay.type = "button";
  overlay.id = "autoplay-overlay";
  overlay.setAttribute("aria-label", "Play");
  const overlayIcon = document.createElement("span");
  overlayIcon.className = "play-button-overlay-icon";
  overlay.appendChild(overlayIcon);

  playerContainer.appendChild(overlay);

  overlay.addEventListener("click", () => {
    const audioPlayer = document.getElementById("audio-player");
    playLocalAudio({
      onSuccess: () => audioPlayer.focus(), // Set focus after user-initiated play
      showStatusOnError: true,
    });
    overlay.style.display = "none";
    overlay.style.pointerEvents = "none"; // Disable interaction after click
  });
}

// Localize server-rendered build timestamp without an extra /health fetch
function formatVersionBuildTime() {
  const buildTimeElement = document.querySelector("#version-info time[datetime]");
  if (!buildTimeElement) {
    return;
  }

  const rawBuildTime = buildTimeElement.getAttribute("datetime");
  if (!rawBuildTime) {
    return;
  }

  const buildTime = new Date(rawBuildTime);
  if (Number.isNaN(buildTime.getTime())) {
    return;
  }

  const year = String(buildTime.getFullYear());
  const month = String(buildTime.getMonth() + 1).padStart(2, "0");
  const day = String(buildTime.getDate()).padStart(2, "0");
  const hours = String(buildTime.getHours()).padStart(2, "0");
  const minutes = String(buildTime.getMinutes()).padStart(2, "0");
  const seconds = String(buildTime.getSeconds()).padStart(2, "0");
  buildTimeElement.textContent = `${year}-${month}-${day} ${hours}:${minutes}:${seconds}`;
}

let cachedSupportedFormats = null;

function createFormatGroupSection(title, items) {
  const section = document.createElement("section");
  const heading = document.createElement("h3");
  heading.className = "formats-group-title";
  heading.textContent = `${title} (${items.length})`;
  section.appendChild(heading);

  const list = document.createElement("ul");
  list.className = "formats-group-list";

  for (const { name, exts } of items) {
    const li = document.createElement("li");
    li.className = "formats-group-item";

    const nameSpan = document.createElement("span");
    nameSpan.className = "formats-item-name";
    nameSpan.textContent = name;
    li.appendChild(nameSpan);

    if (exts) {
      li.appendChild(document.createTextNode(" "));
      const extSpan = document.createElement("span");
      extSpan.className = "formats-item-exts";
      extSpan.textContent = `(${exts})`;
      li.appendChild(extSpan);
    }

    list.appendChild(li);
  }

  section.appendChild(list);
  return section;
}

function renderSupportedFormatsModal(data, summaryEl, bodyEl) {
  summaryEl.textContent =
    `${data.format_count} formats (${data.count} prefixes/postfixes) loaded from UADE eagleplayer.conf.`;
  bodyEl.replaceChildren();

  const groups = data.groups || {};
  const eagleplayerItems = Object.entries(groups.eagleplayer || {}).map(([name, prefixes]) => ({
    name,
    exts: prefixes.join(", "),
  }));
  const packedItems = Object.entries(groups.packed_protracker || {}).map(([name, prefixes]) => ({
    name,
    exts: prefixes.join(", "),
  }));
  const dualItems = (groups.dual_file || []).map((entry) => ({
    name: `${entry.pattern_data} + ${entry.sample_data}`,
    exts: "pattern + sample",
  }));
  const archiveItems = (groups.archives || []).map((ext) => ({
    name: `.${ext}`,
    exts: "archive",
  }));

  bodyEl.appendChild(createFormatGroupSection("EaglePlayer Formats", eagleplayerItems));
  bodyEl.appendChild(createFormatGroupSection("Packed Protracker (PTK-Prowiz)", packedItems));
  bodyEl.appendChild(createFormatGroupSection("Dual-File Formats", dualItems));
  bodyEl.appendChild(createFormatGroupSection("Archives", archiveItems));
}

function setupSupportedFormatsModal() {
  const triggerBtn = document.getElementById("supported-formats-btn");
  const dialog = document.getElementById("supported-formats-dialog");
  const closeBtn = document.getElementById("supported-formats-close-btn");
  const summaryEl = document.getElementById("supported-formats-summary");
  const bodyEl = document.getElementById("supported-formats-body");
  if (!triggerBtn || !dialog || !closeBtn || !summaryEl || !bodyEl) {
    return;
  }

  triggerBtn.addEventListener("click", async () => {
    if (!dialog.open && typeof dialog.showModal === "function") {
      dialog.showModal();
    }
    if (cachedSupportedFormats) {
      renderSupportedFormatsModal(cachedSupportedFormats, summaryEl, bodyEl);
      return;
    }

    summaryEl.textContent = "Loading supported formats...";
    bodyEl.replaceChildren();
    try {
      const response = await fetch("/supported-formats?format=json");
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }
      cachedSupportedFormats = await response.json();
      renderSupportedFormatsModal(cachedSupportedFormats, summaryEl, bodyEl);
    } catch {
      summaryEl.textContent = "Could not load supported formats right now.";
    }
  });

  closeBtn.addEventListener("click", () => {
    dialog.close();
  });

  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) {
      dialog.close();
    }
  });
}
