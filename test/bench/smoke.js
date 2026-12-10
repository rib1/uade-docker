import http from "k6/http";
import { check, fail, sleep } from "k6";

const baseUrl = __ENV.BASE_URL || "http://uade-web-player:5000";

export const options = {
  vus: 4,
  duration: "30s",
  thresholds: {
    checks: ["rate==1"],
    http_req_failed: ["rate<0.01"],
    http_req_duration: ["p(95)<200"],
    "http_req_duration{endpoint:health}": ["p(95)<100"],
    "http_req_duration{endpoint:index}": ["p(95)<250"],
    "http_req_duration{endpoint:style-css}": ["p(95)<150"],
    "http_req_duration{endpoint:app-js}": ["p(95)<150"],
    "http_req_duration{endpoint:client-config}": ["p(95)<150"],
    "http_req_duration{endpoint:supported-extensions}": ["p(95)<150"],
  },
};

function getHeader(response, targetName) {
  const lowerTarget = targetName.toLowerCase();
  for (const [name, value] of Object.entries(response.headers || {})) {
    if (name.toLowerCase() === lowerTarget) {
      return value;
    }
  }
  return "";
}

function extractVersionedAssetPath(html, prefix) {
  const escaped = prefix.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = html.match(new RegExp(`["'](${escaped}\\?v=[a-f0-9]+)["']`));
  if (!match) {
    fail(`Initial HTML did not contain versioned asset URL for ${prefix}`);
  }
  return match[1];
}

export function setup() {
  const response = http.get(`${baseUrl}/`, {
    headers: { "Accept-Encoding": "gzip" },
    tags: { endpoint: "index-setup" },
  });

  if (response.status !== 200) {
    fail(`index setup returned status ${response.status}`);
  }

  return {
    stylePath: extractVersionedAssetPath(response.body, "/static/style.css"),
    appPath: extractVersionedAssetPath(response.body, "/static/app.js"),
    clientConfigPath: extractVersionedAssetPath(response.body, "/client-config.js"),
  };
}

export default function (data) {
  const requests = [
    {
      name: "health",
      path: "/health",
      expectedStatus: 200,
      bodyCheck: "\"status\":\"healthy\"",
    },
    {
      name: "index",
      path: "/",
      expectedStatus: 200,
      bodyCheck: "example-card",
      expectGzip: true,
    },
    {
      name: "style-css",
      path: data.stylePath,
      expectedStatus: 200,
      bodyCheck: "--primary",
      expectGzip: true,
      expectImmutable: true,
    },
    {
      name: "app-js",
      path: data.appPath,
      expectedStatus: 200,
      bodyCheck: "setupExampleButtons",
      expectGzip: true,
      expectImmutable: true,
    },
    {
      name: "client-config",
      path: data.clientConfigPath,
      expectedStatus: 200,
      bodyCheck: "window.__UADE_CONFIG__",
      expectImmutable: true,
    },
    {
      name: "supported-extensions",
      path: "/supported-extensions",
      expectedStatus: 200,
      bodyCheck: ".mod",
    },
  ];

  for (const requestDef of requests) {
    const response = http.get(`${baseUrl}${requestDef.path}`, {
      headers: { "Accept-Encoding": "gzip" },
      tags: { endpoint: requestDef.name },
    });

    const checks = {
      [`${requestDef.name} returned ${requestDef.expectedStatus}`]: (res) =>
        res.status === requestDef.expectedStatus,
      [`${requestDef.name} body contained expected marker`]: (res) =>
        res.body.includes(requestDef.bodyCheck),
    };

    if (requestDef.expectGzip) {
      checks[`${requestDef.name} served gzip with Vary header`] = (res) =>
        getHeader(res, "Content-Encoding").toLowerCase().includes("gzip") &&
        getHeader(res, "Vary").toLowerCase().includes("accept-encoding");
    }

    if (requestDef.name === "index") {
      checks["index rendered version footer without loading placeholder"] = (res) =>
        res.body.includes("id=\"version-info\"") && !res.body.includes("Loading version...");
    }

    if (requestDef.expectImmutable) {
      checks[`${requestDef.name} advertised immutable cache-control`] = (res) =>
        getHeader(res, "Cache-Control").toLowerCase().includes("immutable");
    }

    check(response, checks);
  }

  sleep(1);
}
