const { Buffer } = require("buffer");
const { URL } = require("url");

function createAudioFixture() {
  const sampleRate = 8000;
  const audio = Buffer.alloc(44 + sampleRate * 60);
  audio.write("RIFF", 0);
  audio.writeUInt32LE(audio.length - 8, 4);
  audio.write("WAVEfmt ", 8);
  audio.writeUInt32LE(16, 16);
  audio.writeUInt16LE(1, 20);
  audio.writeUInt16LE(1, 22);
  audio.writeUInt32LE(sampleRate, 24);
  audio.writeUInt32LE(sampleRate, 28);
  audio.writeUInt16LE(1, 32);
  audio.writeUInt16LE(8, 34);
  audio.write("data", 36);
  audio.writeUInt32LE(audio.length - 44, 40);
  for (let i = 44; i < audio.length; i++) {
    audio[i] = 128 + Math.round(16 * Math.sin(2 * Math.PI * 440 * (i - 44) / sampleRate));
  }
  return audio;
}

module.exports = async function verifyMediaSessionNavigation(browser, url) {
  console.log("Checking browser media controls: queue tracks and standalone subtunes");
  const context = await browser.newContext();
  try {
    await context.addInitScript(() => {
      const session = window.navigator.mediaSession;
      const register = session.setActionHandler.bind(session);
      window.mediaTestHandlers = {};
      session.setActionHandler = (action, handler) => {
        register(action, handler);
        window.mediaTestHandlers[action] = handler;
      };
    });
    const page = await context.newPage();
    const audio = createAudioFixture();
    let failMiddleAudio = false;
    let delayedMiddleAudio = null;
    await page.route("**/media-session-test.wav*", async (route) => {
      if (failMiddleAudio && route.request().url().includes("track=middle")) {
        return route.fulfill({ contentType: "audio/wav", body: "invalid audio" });
      }
      if (delayedMiddleAudio && route.request().url().includes("track=middle")) {
        const metadataGate = delayedMiddleAudio;
        delayedMiddleAudio = null;
        await metadataGate;
        if (route.request().failure()) {
          return undefined;
        }
      }
      const range = route.request().headers().range?.match(/^bytes=(\d+)-(\d*)$/);
      const start = range ? Number(range[1]) : 0;
      const end = range?.[2] ? Math.min(Number(range[2]), audio.length - 1) : audio.length - 1;
      const headers = { "Accept-Ranges": "bytes" };
      if (range) {
        headers["Content-Range"] = `bytes ${start}-${end}/${audio.length}`;
      }
      return route.fulfill({ status: range ? 206 : 200, headers,
        contentType: "audio/wav", body: audio.subarray(start, end + 1) }).catch((error) => {
        if (!route.request().failure()) {
          throw error;
        }
      });
    });
    let convertUrlRequests = 0;
    let delayedConvertUrl = null;
    let failNextConvertUrl = false;
    await page.route("**/convert-url", async (route) => {
      convertUrlRequests += 1;
      if (delayedConvertUrl) {
        const convertGate = delayedConvertUrl;
        delayedConvertUrl = null;
        await convertGate;
      }
      if (failNextConvertUrl) {
        failNextConvertUrl = false;
        return route.fulfill({ status: 500, json: { error: "Simulated conversion error" } });
      }
      const name = new URL(route.request().postDataJSON().url).pathname.split("/").pop();
      return route.fulfill({ json: {
        success: true, file_id: name, module_name: name, subsongs: 3,
        subsong_durations: [10, 20, 30], audio_format: "wav", module_format: "Test",
        play_url: `/media-session-test.wav?track=${name}`, download_url: "/unused.wav",
      } });
    });
    await page.goto(url, { waitUntil: "networkidle" });

    // Autoplay from an Add To Queue button must reset that originating button.
    await page.route("**/probe-url", (route) => route.fulfill({ json: {
      ok: true, playable: true, module_name: "URL track", module_format: "Test",
    } }));
    for (const source of ["example", "url"]) {
      console.log(`Checking autoplay button cleanup from ${source} queue add`);
      const addButton = source === "example"
        ? page.locator(".example-card").filter({ hasText: "Lizardking - Doskpop" })
          .locator(".add-playlist-btn")
        : page.locator("#playlist-add-url-btn");
      const originalText = await addButton.textContent();
      if (source === "url") {
        await page.fill("#url-input", "https://example.com/url-track");
      }
      await addButton.click();
      await page.waitForFunction((expected) =>
        window.document.getElementById("current-track").textContent.startsWith(expected) &&
        !window.document.getElementById("audio-player").paused &&
        !window.document.getElementById("url-submit").disabled,
      source === "example" ? "Lizardking - Doskpop" : "URL track", { timeout: 5000 });
      if (await addButton.locator(".loading").count() !== 0 ||
          await addButton.textContent() !== originalText || !await addButton.isEnabled()) {
        throw new Error(`The ${source} Add To Queue button must stop spinning and restore its label after autoplay.`);
      }
      const queuePlayBtn = page.locator(".playlist-play-btn");
      if (await queuePlayBtn.textContent() !== "⏸ Pause" ||
          await queuePlayBtn.getAttribute("aria-pressed") !== "true") {
        throw new Error("The active queue Play button must show the Pause toggle while playing.");
      }
      await page.reload({ waitUntil: "networkidle" });
    }

    await page.click("h1");
    await page.evaluate(() => {
      window.loadPlaylistFromPayload({ v: 1, t: [
        { n: "First", u: "https://example.com/first" },
        { n: "Middle", u: "https://example.com/middle" },
        { n: "Last", u: "https://example.com/last" },
      ] });
      window.mediaTestHandlers.nexttrack();
      if (window.mediaTestHandlers.nexttrack !== null || window.mediaTestHandlers.previoustrack !== null) {
        throw new Error("Media track navigation must be disabled during conversion.");
      }
    });
    await page.waitForFunction(() =>
      window.document.getElementById("current-track").textContent.startsWith("First") &&
      !window.document.getElementById("url-submit").disabled,
    null, { timeout: 5000 });
    const expectTrack = async (name, position = 0) => {
      await page.waitForFunction((expected) =>
        window.document.getElementById("current-track").textContent.startsWith(expected.name) &&
        window.document.getElementById("audio-player").seekable.length > 0 &&
        Math.abs(window.document.getElementById("audio-player").currentTime - expected.position) < 2,
      { name, position }, { timeout: 5000 });
      // Ensure the UI has unlocked after playback starts.
      await page.waitForFunction(() => !window.document.getElementById("url-submit").disabled,
        null, { timeout: 5000 });
    };
    const media = (action) => page.evaluate((mediaAction) =>
      window.mediaTestHandlers[mediaAction](), action);

    await expectTrack("First");
    await media("previoustrack");
    await expectTrack("First");
    await media("nexttrack");
    await expectTrack("First", 10);
    await media("nexttrack");
    await expectTrack("First", 30);
    await media("nexttrack");
    await expectTrack("Middle");
    await media("previoustrack");
    await expectTrack("First", 30);
    await media("nexttrack");
    await expectTrack("Middle");

    // HTML queue controls still skip whole modules, including any remaining subtunes.
    await page.click("#playlist-next-btn");
    await expectTrack("Last");
    await page.click("#playlist-prev-btn");
    await expectTrack("Middle");
    await page.click("#playlist-next-btn");
    await expectTrack("Last");
    await page.click(".subsong-buttons button:nth-child(3)");
    await expectTrack("Last", 30);
    await page.click(".subsong-buttons button:first-child");
    await expectTrack("Last");
    await media("nexttrack");
    await expectTrack("Last", 10);
    await media("nexttrack");
    await expectTrack("Last", 30);
    await page.evaluate(() => {
      if (window.mediaTestHandlers.nexttrack !== null) {
        throw new Error("Next must be disabled only at the last subtune of the last queue track.");
      }
    });
    await page.evaluate(() => { window.document.getElementById("audio-player").currentTime = 35; });
    await media("previoustrack");
    await expectTrack("Last", 30);
    await media("previoustrack");
    await expectTrack("Last", 10);
    await media("previoustrack");
    await expectTrack("Last");
    await media("previoustrack");
    await expectTrack("Middle", 30);
    await media("nexttrack");
    await expectTrack("Last");

    // A failed cross-module seek must not affect a later HTML Play action.
    failMiddleAudio = true;
    await media("previoustrack");
    await page.waitForFunction(() =>
      window.document.getElementById("current-track").textContent.startsWith("Middle") &&
      window.document.getElementById("audio-player").error !== null &&
      !window.document.getElementById("url-submit").disabled,
    null, { timeout: 5000 });
    failMiddleAudio = false;
    await page.click("#playlist-toggle-btn");
    await page.click(".playlist-item.active .playlist-play-btn");
    await expectTrack("Middle");
    await page.click("#playlist-next-btn");
    await expectTrack("Last");

    console.log("Checking same-track Pause toggle before delayed metadata arrives");
    let releaseMetadata;
    delayedMiddleAudio = new Promise((resolve) => { releaseMetadata = resolve; });
    try {
      await media("previoustrack");
      await page.waitForFunction(() =>
        window.document.getElementById("current-track").textContent.startsWith("Middle") &&
        window.document.getElementById("audio-player").readyState === 0 &&
        !window.document.getElementById("audio-player").paused &&
        !window.document.getElementById("url-submit").disabled,
      null, { timeout: 5000 });
      const countBeforeDelayedClick = convertUrlRequests;
      await page.click(".playlist-item.active .playlist-play-btn");
      await page.waitForFunction(() =>
        window.document.getElementById("audio-player").paused &&
        window.document.querySelector(".playlist-item.active .playlist-play-btn")
          .textContent === "Play",
      null, { timeout: 5000 });
      if (convertUrlRequests !== countBeforeDelayedClick) {
        throw new Error("Clicking active track while metadata is delayed must toggle pause without re-converting.");
      }
      // Clicking Play again while metadata is still pending must resume without re-converting.
      await page.click(".playlist-item.active .playlist-play-btn");
      await page.waitForFunction(() =>
        !window.document.getElementById("audio-player").paused &&
        window.document.querySelector(".playlist-item.active .playlist-play-btn")
          .textContent === "⏸ Pause",
      null, { timeout: 5000 });
      if (convertUrlRequests !== countBeforeDelayedClick) {
        throw new Error("Clicking Play again while metadata is still pending must resume without re-converting.");
      }
      releaseMetadata();
      await expectTrack("Middle", 30);
    } finally {
      releaseMetadata();
    }

    console.log("Checking paused active track syncs button after another conversion fails");
    let releaseFailedConvert;
    try {
      delayedConvertUrl = new Promise((resolve) => { releaseFailedConvert = resolve; });
      failNextConvertUrl = true;
      await page.click("#playlist-next-btn");
      await page.waitForFunction(() => window.document.getElementById("url-submit").disabled,
        null, { timeout: 5000 });
      await page.evaluate(() => { window.document.getElementById("audio-player").pause(); });
      releaseFailedConvert();
      await page.waitForFunction(() =>
        !window.document.getElementById("url-submit").disabled &&
        window.document.querySelector(".playlist-item.active .playlist-play-btn").textContent === "Play" &&
        window.document.querySelector(".playlist-item.active .playlist-play-btn").getAttribute("aria-pressed") === "false",
      null, { timeout: 5000 });
    } finally {
      if (releaseFailedConvert) {
        releaseFailedConvert();
      }
    }

    console.log("Checking late play() rejection does not unlock an in-flight conversion");
    let releaseSecondConvert;
    try {
      await page.evaluate(() => {
        const player = window.document.getElementById("audio-player");
        const nativePlay = player.play.bind(player);
        player.play = () => {
          player.play = nativePlay;
          return new Promise((_, reject) => {
            window.__rejectPendingPlay = reject;
          });
        };
      });
      await page.click("#playlist-next-btn");
      await page.waitForFunction(() =>
        window.document.getElementById("current-track").textContent.startsWith("Last") &&
        typeof window.__rejectPendingPlay === "function" &&
        !window.document.getElementById("url-submit").disabled,
      null, { timeout: 5000 });
      delayedConvertUrl = new Promise((resolve) => { releaseSecondConvert = resolve; });
      await page.click("#playlist-prev-btn");
      await page.waitForFunction(() => window.document.getElementById("url-submit").disabled,
        null, { timeout: 5000 });
      await page.evaluate(() => {
        window.__rejectPendingPlay(new Error("late play failure"));
        delete window.__rejectPendingPlay;
      });
      await page.waitForTimeout(50);
      if (!await page.locator("#url-submit").isDisabled()) {
        throw new Error("A late play() rejection must not unlock a newer in-flight conversion.");
      }
      releaseSecondConvert();
      await expectTrack("Middle");
    } finally {
      if (releaseSecondConvert) {
        releaseSecondConvert();
      }
    }
    await page.click("#playlist-next-btn");
    await expectTrack("Last");

    await page.evaluate(() => { window.clearPlaylist(); });
    await page.evaluate(() => {
      if (window.navigator.mediaSession.playbackState !== "playing") {
        throw new Error("Media session must reflect active playback.");
      }
      window.mediaTestHandlers.pause();
    });
    await page.waitForFunction(() => window.navigator.mediaSession.playbackState === "paused",
      null, { timeout: 5000 });
    await page.evaluate(() => window.mediaTestHandlers.play());
    await page.waitForFunction(() => window.navigator.mediaSession.playbackState === "playing",
      null, { timeout: 5000 });
    const jumps = await page.evaluate(() => {
      window.mediaTestHandlers.nexttrack();
      const first = window.document.getElementById("audio-player").currentTime;
      window.mediaTestHandlers.nexttrack();
      return { first, second: window.document.getElementById("audio-player").currentTime };
    });
    console.log("Subtune skip positions:", jumps);
    await page.waitForFunction(() => {
      const player = window.document.getElementById("audio-player");
      return player.currentTime >= 30 && player.currentTime < 32 && !player.paused;
    }, null, { timeout: 5000 });
    await page.evaluate(() => {
      if (window.mediaTestHandlers.nexttrack !== null) {
        throw new Error("Next must be disabled at the last subtune.");
      }
      window.mediaTestHandlers.previoustrack();
    });
    await page.waitForFunction(() => {
      const time = window.document.getElementById("audio-player").currentTime;
      return time >= 10 && time < 12;
    }, null, { timeout: 5000 });
    await page.evaluate(() => { window.document.getElementById("audio-player").currentTime = 35; });
    await page.waitForFunction(() => window.mediaTestHandlers.nexttrack === null,
      null, { timeout: 5000 });
    await page.evaluate(() => { window.document.getElementById("audio-player").currentTime = 15; });
    await page.waitForFunction(() => typeof window.mediaTestHandlers.nexttrack === "function",
      null, { timeout: 5000 });
    await media("previoustrack");
    await expectTrack("Last", 10);
    await media("previoustrack");
    await expectTrack("Last");
    await page.evaluate(() => {
      window.mediaTestHandlers.previoustrack();
      if (window.document.getElementById("audio-player").currentTime >= 1) {
        throw new Error("Previous at the first subtune must restart it.");
      }
      window.playFile("single", "Single", "/media-session-test.wav", "/unused.wav");
      if (window.mediaTestHandlers.nexttrack !== null ||
          typeof window.mediaTestHandlers.previoustrack !== "function") {
        throw new Error("A standalone module without subtunes must allow restart but disable Next.");
      }
    });
  } finally {
    await context.close();
  }
};
