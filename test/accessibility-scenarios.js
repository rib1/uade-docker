const APP_URL = "http://uade-web:5000";
const DEFAULT_TIMEOUT_MS = 120000;

const IPHONE_15_VIEWPORT = {
  width: 393,
  height: 852,
  deviceScaleFactor: 3,
  isMobile: true,
  hasTouch: true,
};

const SHARED_QUEUE_URL =
  `${APP_URL}?queue=` +
  "eyJ2IjoxLCJ0IjpbeyJuIjoiQ2FwdGFpbiAtIFNwYWNlIERlYnJpcyIsInUiOiJodHRwczovL21vZGxhbmQuY29tL3B1Yi9tb2R1bGVzL1Byb3RyYWNrZXIvQ2FwdGFpbi9zcGFjZSUyMGRlYnJpcy5tb2QiLCJzIjpudWxsLCJmIjoiUHJvdHJhY2tlciIsIm8iOiJleGFtcGxlIn1dfQ";

const EXAMPLE_PLAY_BUTTON_SELECTOR = ".example-card .play-btn[data-example-id]";
const PLAYER_SECTION_SELECTOR = "#player-section";
const URL_INPUT_SELECTOR = "#url-input";
const URL_SUBMIT_SELECTOR = "#url-submit";
const PLAYLIST_LAUNCHER_SELECTOR = "#playlist-launcher";
const PLAYLIST_TOGGLE_BUTTON_SELECTOR = "#playlist-toggle-btn";
const PLAYLIST_PANEL_SELECTOR = "#playlist-panel";
const SUPPORTED_FORMATS_BUTTON_SELECTOR = "#supported-formats-btn";
const SUPPORTED_FORMATS_DIALOG_SELECTOR = "#supported-formats-dialog[open]";
const SUPPORTED_FORMATS_GROUP_TITLE_SELECTOR = "#supported-formats-body .formats-group-title";
const SAMPLE_URL_INPUT_SELECTOR = "#sample-url-input";
const SAMPLE_URL_DETAILS_SELECTOR = ".sample-url-details";
const DUAL_FILE_TEST_URL =
  "https://modland.com/pub/modules/TFMX/Chris%20Huelsbeck/mdat.turrican%202%20level%200-intro";
const DUAL_FILE_EXPECTED_SAMPLE_URL =
  "https://modland.com/pub/modules/TFMX/Chris%20Huelsbeck/smpl.turrican%202%20level%200-intro";

const STATUS_EXPECTATIONS = {
  info: {
    selector: "#status-container .status-info",
    backgroundColor: "rgb(0, 130, 151)",
    textColor: "rgb(255, 255, 255)",
  },
  success: {
    selector: "#status-container .status-success",
    backgroundColor: "rgb(10, 137, 39)",
    textColor: "rgb(255, 255, 255)",
  },
  warning: {
    selector: "#status-container .status-warning",
    backgroundColor: "rgb(255, 193, 7)",
    textColor: "rgb(0, 0, 0)",
  },
  error: {
    selector: "#status-container .status-error",
    backgroundColor: "rgb(220, 53, 69)",
    textColor: "rgb(255, 255, 255)",
  },
};

/**
 * Assert status colors, reduced-motion behavior, and live-region placement.
 */
async function expectStatus(page, type) {
  const expected = STATUS_EXPECTATIONS[type];
  const status = page.locator(expected.selector).last();
  await status.waitFor({ state: "visible", timeout: DEFAULT_TIMEOUT_MS });

  const styles = await status.evaluate((element) => {
    const computed = window.getComputedStyle(element);
    return {
      backgroundColor: computed.backgroundColor,
      color: computed.color,
      animationName: computed.animationName,
      reducedMotion: window.matchMedia("(prefers-reduced-motion: reduce)").matches,
      live: element.closest("[aria-live]")?.getAttribute("aria-live"),
    };
  });

  if (styles.live !== "polite") {
    throw new Error(`${type} messages must be inside a polite live region.`);
  }
  if (styles.reducedMotion && styles.animationName !== "none") {
    throw new Error(`${type} messages must not slide when reduced motion is requested.`);
  }

  if (
    styles.backgroundColor !== expected.backgroundColor ||
    styles.color !== expected.textColor
  ) {
    throw new Error(
      `${expected.selector} colors mismatch for ${type}. ` +
      `Expected background ${expected.backgroundColor} and text ${expected.textColor}, got ` +
      `${styles.backgroundColor} and ${styles.color}.`
    );
  }
}

function buildExampleInfoActions() {
  return [
    `wait for element ${EXAMPLE_PLAY_BUTTON_SELECTOR} to be visible`,
    `click element ${EXAMPLE_PLAY_BUTTON_SELECTOR}`,
    `wait for element ${STATUS_EXPECTATIONS.info.selector} to be added`,
    `wait for element ${STATUS_EXPECTATIONS.info.selector} to be visible`,
  ];
}

function buildExamplePlayingActions() {
  return [
    `wait for element ${EXAMPLE_PLAY_BUTTON_SELECTOR} to be visible`,
    `click element ${EXAMPLE_PLAY_BUTTON_SELECTOR}`,
    `wait for element ${PLAYER_SECTION_SELECTOR} to be visible`,
    `wait for element ${STATUS_EXPECTATIONS.success.selector} to be added`,
    `wait for element ${STATUS_EXPECTATIONS.success.selector} to be visible`,
  ];
}

function buildQueueOpenActions() {
  return [
    `wait for element ${PLAYLIST_LAUNCHER_SELECTOR} to be visible`,
    `click element ${PLAYLIST_TOGGLE_BUTTON_SELECTOR}`,
    `wait for element ${PLAYLIST_PANEL_SELECTOR} to be visible`,
  ];
}

async function expectQueueFilePicker(page, key) {
  const picker = page.locator("#queue-browse-btn");
  const isLabel = await picker.evaluate((element) =>
    element.tagName === "LABEL" && element.htmlFor === "queue-file-input",
  );
  if (!isLabel) {
    throw new Error("Queue picker must preserve its native file-input label association.");
  }
  const [chooser] = await Promise.all([
    page.waitForEvent("filechooser"),
    key ? picker.press(key) : picker.tap(),
  ]);
  if (!chooser.isMultiple()) {
    throw new Error("Queue file picker must allow selecting multiple modules.");
  }
  await chooser.setFiles([]);
}

async function expectQueueDisclosure(page) {
  for (const selector of [PLAYLIST_TOGGLE_BUTTON_SELECTOR, "#playlist-launcher-hitbox"]) {
    for (const [step, expanded] of [false, true, false].entries()) {
      if (step > 0) {
        await page.click(selector);
      }
      const matches = await page.evaluate((expected) => {
        const panel = window.document.getElementById("playlist-panel");
        return ["playlist-toggle-btn", "playlist-launcher-hitbox"].every((id) => {
          const button = window.document.getElementById(id);
          return button.getAttribute("aria-controls") === panel.id &&
            button.getAttribute("aria-expanded") === String(expected) &&
            panel.hidden === !expected;
        });
      }, expanded);
      if (!matches) {
        throw new Error(`Both queue toggles must announce expanded=${expanded}.`);
      }
    }
  }
}

const accessibilityScenarios = [
  {
    label: "desktop-home",
    url: APP_URL,
  },
  {
    label: "iphone15-home",
    url: APP_URL,
    viewport: IPHONE_15_VIEWPORT,
  },
  {
    label: "iphone15-example-info",
    url: APP_URL,
    viewport: IPHONE_15_VIEWPORT,
    actions: buildExampleInfoActions(),
    async preflight(page) {
      await page.waitForSelector(EXAMPLE_PLAY_BUTTON_SELECTOR, { state: "visible" });
      await page.click(EXAMPLE_PLAY_BUTTON_SELECTOR);
      await expectStatus(page, "info");
    },
  },
  {
    label: "iphone15-example-playing",
    url: APP_URL,
    viewport: IPHONE_15_VIEWPORT,
    actions: buildExamplePlayingActions(),
    async preflight(page) {
      await page.waitForSelector(EXAMPLE_PLAY_BUTTON_SELECTOR, { state: "visible" });
      await page.click(EXAMPLE_PLAY_BUTTON_SELECTOR);
      await expectStatus(page, "info");
      await expectStatus(page, "success");

      const deadline = Date.now() + DEFAULT_TIMEOUT_MS;
      while (Date.now() < deadline) {
        const trackText = await page.locator("#current-track").textContent();
        const downloadEnabled = await page.locator("#download-btn").isEnabled();
        if (
          trackText &&
          trackText.trim() !== "" &&
          trackText.trim() !== "No track loaded" &&
          downloadEnabled
        ) {
          return;
        }
        await page.waitForTimeout(500);
      }

      throw new Error("Player did not reach a loaded, interactive state after clicking an example.");
    },
  },
  {
    label: "desktop-url-warning-empty",
    url: APP_URL,
    actions: [
      `wait for element ${URL_SUBMIT_SELECTOR} to be visible`,
      `click element ${URL_SUBMIT_SELECTOR}`,
      `wait for element ${STATUS_EXPECTATIONS.warning.selector} to be added`,
      `wait for element ${STATUS_EXPECTATIONS.warning.selector} to be visible`,
    ],
    async preflight(page) {
      await page.waitForSelector(URL_SUBMIT_SELECTOR, { state: "visible" });
      await page.click(URL_SUBMIT_SELECTOR);
      await expectStatus(page, "warning");
    },
  },
  {
    label: "desktop-url-error-invalid",
    url: APP_URL,
    actions: [
      `wait for element ${URL_INPUT_SELECTOR} to be visible`,
      `set field ${URL_INPUT_SELECTOR} to this-is-not-a-valid-url`,
      `click element ${URL_SUBMIT_SELECTOR}`,
      `wait for element ${STATUS_EXPECTATIONS.error.selector} to be added`,
      `wait for element ${STATUS_EXPECTATIONS.error.selector} to be visible`,
    ],
    async preflight(page) {
      await page.waitForSelector(URL_INPUT_SELECTOR, { state: "visible" });
      await page.fill(URL_INPUT_SELECTOR, "this-is-not-a-valid-url");
      await page.click(URL_SUBMIT_SELECTOR);
      await expectStatus(page, "error");
    },
  },
  {
    label: "iphone15-queue-open",
    url: SHARED_QUEUE_URL,
    viewport: IPHONE_15_VIEWPORT,
    actions: buildQueueOpenActions(),
    async preflight(page) {
      await page.waitForSelector(PLAYLIST_LAUNCHER_SELECTOR, {
        state: "visible",
        timeout: DEFAULT_TIMEOUT_MS,
      });
      await expectQueueDisclosure(page);
      await page.click(PLAYLIST_TOGGLE_BUTTON_SELECTOR);
      await page.waitForSelector(PLAYLIST_PANEL_SELECTOR, {
        state: "visible",
        timeout: DEFAULT_TIMEOUT_MS,
      });
      await expectQueueFilePicker(page);
    },
  },
  {
    label: "desktop-queue-open",
    url: SHARED_QUEUE_URL,
    actions: buildQueueOpenActions(),
    async preflight(page) {
      await page.waitForSelector(PLAYLIST_LAUNCHER_SELECTOR, {
        state: "visible",
        timeout: DEFAULT_TIMEOUT_MS,
      });
      await expectQueueDisclosure(page);
      await page.click(PLAYLIST_TOGGLE_BUTTON_SELECTOR);
      await page.waitForSelector(PLAYLIST_PANEL_SELECTOR, {
        state: "visible",
        timeout: DEFAULT_TIMEOUT_MS,
      });
      await expectQueueFilePicker(page, "Enter");
      await expectQueueFilePicker(page, "Space");
    },
  },
  {
    label: "desktop-supported-formats-modal",
    url: APP_URL,
    actions: [
      `wait for element ${SUPPORTED_FORMATS_BUTTON_SELECTOR} to be visible`,
      `click element ${SUPPORTED_FORMATS_BUTTON_SELECTOR}`,
      `wait for element ${SUPPORTED_FORMATS_DIALOG_SELECTOR} to be visible`,
      `wait for element ${SUPPORTED_FORMATS_GROUP_TITLE_SELECTOR} to be visible`,
    ],
    async preflight(page) {
      await page.waitForSelector(SUPPORTED_FORMATS_BUTTON_SELECTOR, {
        state: "visible",
        timeout: DEFAULT_TIMEOUT_MS,
      });
      await page.click(SUPPORTED_FORMATS_BUTTON_SELECTOR);
      await page.waitForSelector(SUPPORTED_FORMATS_DIALOG_SELECTOR, {
        state: "visible",
        timeout: DEFAULT_TIMEOUT_MS,
      });
      await page.waitForSelector(SUPPORTED_FORMATS_GROUP_TITLE_SELECTOR, {
        state: "visible",
        timeout: DEFAULT_TIMEOUT_MS,
      });
      const groupCount = await page.locator(SUPPORTED_FORMATS_GROUP_TITLE_SELECTOR).count();
      if (groupCount !== 4) {
        throw new Error(`Expected 4 supported format groups in modal, got ${groupCount}.`);
      }
      await page.click("#supported-formats-close-btn");
      await page.waitForSelector(SUPPORTED_FORMATS_DIALOG_SELECTOR, {
        state: "detached",
        timeout: DEFAULT_TIMEOUT_MS,
      });
    },
  },
  {
    label: "iphone15-supported-formats-modal",
    url: APP_URL,
    viewport: IPHONE_15_VIEWPORT,
    actions: [
      `wait for element ${SUPPORTED_FORMATS_BUTTON_SELECTOR} to be visible`,
      `click element ${SUPPORTED_FORMATS_BUTTON_SELECTOR}`,
      `wait for element ${SUPPORTED_FORMATS_DIALOG_SELECTOR} to be visible`,
      `wait for element ${SUPPORTED_FORMATS_GROUP_TITLE_SELECTOR} to be visible`,
    ],
    async preflight(page) {
      await page.waitForSelector(SUPPORTED_FORMATS_BUTTON_SELECTOR, {
        state: "visible",
        timeout: DEFAULT_TIMEOUT_MS,
      });
      await page.click(SUPPORTED_FORMATS_BUTTON_SELECTOR);
      await page.waitForSelector(SUPPORTED_FORMATS_DIALOG_SELECTOR, {
        state: "visible",
        timeout: DEFAULT_TIMEOUT_MS,
      });
      await page.waitForSelector(SUPPORTED_FORMATS_GROUP_TITLE_SELECTOR, {
        state: "visible",
        timeout: DEFAULT_TIMEOUT_MS,
      });
      const metrics = await page.locator(SUPPORTED_FORMATS_DIALOG_SELECTOR).evaluate((el) => {
        const rect = el.getBoundingClientRect();
        const closeRect = el.querySelector("#supported-formats-close-btn").getBoundingClientRect();
        return {
          fitsViewportWidth: rect.right <= window.innerWidth + 1 && rect.left >= -1,
          fitsViewportHeight: rect.bottom <= window.innerHeight + 1 && rect.top >= -1,
          closeHeight: closeRect.height,
        };
      });
      if (!metrics.fitsViewportWidth || !metrics.fitsViewportHeight) {
        throw new Error(`Mobile supported formats modal overflows viewport: ${JSON.stringify(metrics)}`);
      }
      if (metrics.closeHeight < 44) {
        throw new Error(`Mobile modal close button tap target too small: ${metrics.closeHeight}px`);
      }
      await page.click("#supported-formats-close-btn");
      await page.waitForSelector(SUPPORTED_FORMATS_DIALOG_SELECTOR, {
        state: "detached",
        timeout: DEFAULT_TIMEOUT_MS,
      });
    },
  },
  {
    label: "desktop-dual-file-sample-guess",
    url: APP_URL,
    actions: [
      `wait for element ${URL_INPUT_SELECTOR} to be visible`,
      `set field ${URL_INPUT_SELECTOR} to ${DUAL_FILE_TEST_URL}`,
      `wait for element ${SAMPLE_URL_INPUT_SELECTOR} to be visible`,
    ],
    async preflight(page) {
      await page.waitForSelector(URL_INPUT_SELECTOR, {
        state: "visible",
        timeout: DEFAULT_TIMEOUT_MS,
      });
      await page.fill(URL_INPUT_SELECTOR, DUAL_FILE_TEST_URL);
      await page.waitForSelector(SAMPLE_URL_INPUT_SELECTOR, {
        state: "visible",
        timeout: DEFAULT_TIMEOUT_MS,
      });
      const detailsOpen = await page
        .locator(SAMPLE_URL_DETAILS_SELECTOR)
        .evaluate((element) => element.open);
      if (!detailsOpen) {
        throw new Error("Dual-file URL guess must automatically open .sample-url-details.");
      }
      const guessedValue = await page.locator(SAMPLE_URL_INPUT_SELECTOR).inputValue();
      if (guessedValue !== DUAL_FILE_EXPECTED_SAMPLE_URL) {
        throw new Error(
          `Expected guessed sample URL ${DUAL_FILE_EXPECTED_SAMPLE_URL}, got ${guessedValue}.`
        );
      }
    },
  },
];

const reducedMotionScenarioLabels = new Set([
  "iphone15-example-info",
  "iphone15-example-playing",
  "desktop-url-warning-empty",
  "desktop-url-error-invalid",
]);
accessibilityScenarios.push(
  ...accessibilityScenarios
    .filter((scenario) => reducedMotionScenarioLabels.has(scenario.label))
    .map((scenario) => ({
      ...scenario,
      label: `${scenario.label}-reduced-motion`,
      reducedMotion: "reduce",
    }))
);

function validateAccessibilityScenarios() {
  const missingPreflight = accessibilityScenarios
    .filter((scenario) => scenario.actions && typeof scenario.preflight !== "function")
    .map((scenario) => scenario.label);
  const missingActions = accessibilityScenarios
    .filter((scenario) => typeof scenario.preflight === "function" && !scenario.actions)
    .map((scenario) => scenario.label);

  if (missingPreflight.length > 0) {
    throw new Error(
      "Every Pa11y scenario with actions must define a matching preflight function. " +
      `Missing preflight for: ${missingPreflight.join(", ")}`
    );
  }

  if (missingActions.length > 0) {
    throw new Error(
      "Every accessibility preflight scenario must define matching Pa11y actions. " +
      `Missing actions for: ${missingActions.join(", ")}`
    );
  }
}

function buildPa11yConfig(chromePath, reducedMotion = "no-preference") {
  const chromeLaunchConfig = { args: ["--no-sandbox", "--disable-setuid-sandbox"] };
  if (reducedMotion === "reduce") {
    chromeLaunchConfig.args.push("--force-prefers-reduced-motion");
  }
  if (chromePath) {
    chromeLaunchConfig.executablePath = chromePath;
  }
  return {
    concurrency: 1,
    urls: accessibilityScenarios.filter((scenario) =>
      (scenario.reducedMotion || "no-preference") === reducedMotion,
    ).map(({ label, url, viewport, actions }) => {
      const entry = { url, label };
      if (viewport) {
        entry.viewport = viewport;
      }
      if (actions) {
        entry.actions = actions;
      }
      return entry;
    }),
    defaults: {
      chromeLaunchConfig,
      hideElements: "#version-info",
      standard: "WCAG2AA",
      runners: ["htmlcs", "axe"],
      levelCapWhenNeedsReview: "warning",
      // Audit the settled status message after its 300ms slide-in animation.
      wait: 500,
      timeout: DEFAULT_TIMEOUT_MS,
    },
  };
}

module.exports = {
  accessibilityScenarios,
  buildPa11yConfig,
  validateAccessibilityScenarios,
};
