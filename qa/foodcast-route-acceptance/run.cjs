const assert = require("node:assert/strict");
const http = require("node:http");
const net = require("node:net");
const fs = require("node:fs");
const path = require("node:path");
const crypto = require("node:crypto");
const { createRequire } = require("node:module");
const os = require("node:os");
const mode = process.argv[2] ?? "routes";
const checkout = path.resolve(__dirname, "../..");
const appDir = path.join(checkout, "foodcast");
const atApp = createRequire(path.join(appDir, "package.json"));
const loop = "127.0.0.1";
const nextVersion = "16.1.6";

function preflightNativeSwc() {
  assert.equal(process.platform, "linux");
  assert.equal(process.arch, "x64");
  assert.equal(process.versions.node, "22.19.0");
  const nextPackage = atApp.resolve("next/package.json");
  assert.equal(JSON.parse(fs.readFileSync(nextPackage, "utf8")).version, nextVersion);
  const atNext = createRequire(nextPackage);
  const swcPackage = "@next/swc-linux-x64-gnu";
  const binary = atNext.resolve(swcPackage);
  const manifest = JSON.parse(fs.readFileSync(path.join(path.dirname(binary), "package.json"), "utf8"));
  assert.equal(manifest.version, nextVersion);
  console.log("Resolved the pinned Linux x64 GNU SWC binary; importing it directly.");
  const swc = atNext(binary);
  const source = "export const qaSwcSentinel: number = 42;";
  const options = Buffer.from(JSON.stringify({ filename: "qa-swc-probe.ts",
    jsc: { target: "es2020", parser: { syntax: "typescript" } }, module: { type: "commonjs" } }));
  const output = swc.transformSync(source, false, options);
  assert.match(output.code, /\bqaSwcSentinel\s*=\s*42\b/);
  assert.doesNotMatch(output.code, /:\s*number\b/);
  console.log("PASS: pinned native SWC import and trivial TypeScript transform, without loading the app.");
}

if (mode === "--swc-preflight") {
  preflightNativeSwc();
  return;
}
assert.ok(mode === "routes" || mode === "--fixture-self-test", "Unknown route check mode");

const M = 86_400_000;
const ref = Date.parse(new Date().toISOString().slice(0, 10) + "T00:00:00Z");
const day = i => new Date(ref + i * M).toISOString().slice(0, 10);
const anchor = day(-1);
const values = Array.from({ length: 8 }, (_, i) => ({
  date: day(i - 1), name: day(i - 1), actual: i === 0 ? 90 : null, predicted: i === 0 ? null : 90 + i,
  horizon: "daily", target_period_start: day(i - 1), target_period_end: day(i - 1),
  forecast_step: i, covered_days: 1, period_days: 1
}));
const product = {
  id: "foodcast-route-qa-lentil", name: "Synthetic QA Lentil", category: "Vegetables", variant: "Standard", origin: "QA Fixture", unit: "kg",
  description: "Synthetic route test only; not production food prices.",
  image: "data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHdpZHRoPSIxNiIgaGVpZ2h0PSIxNiI+PC9zdmc+",
  currentPrice: 90, previousPrice: 88, predictedPrice: 91, sentiment: "Bullish", volume: "0 kg",
  sparklineData: [{ value: 88 }, { value: 90 }],
  forecastData: values, dailyForecast: values.slice(1).map(item => ({
    date: item.date, predicted_price: item.predicted, reasoning: "Synthetic QA fixture"
  })),
  forecastOriginDate: anchor, lastActualDate: anchor, forecastSource: "model", forecastModelRunId: "synthetic-qa-only",
};
const providers = { products: [product], "product-history": [values[0]], categories: ["Vegetables"], news: [],
  "trending-interactions": {}, "forecast-status": null };
const knownArchive = {
  kind: "archived_replay", horizon: "daily", lead: 1, contractId: "historical_archived_daily14_leads1_to7",
  modelId: "20261001T025925Z_0661960a:incumbent_served", identity: "Vegetables||Synthetic QA Lentil||Standard||QA Fixture||kg",
  points: [
    { targetDate: "2025-01-03", asOf: "2025-01-02", latestFeatureDate: "2025-01-01", actual: 27.25, predicted: 62.5 },
    { targetDate: "2025-01-07", asOf: "2025-01-06", latestFeatureDate: "2025-01-05", actual: 43.5, predicted: 28.25 }
  ],
};
const identityFields = ["category", "name", "variant", "origin", "unit"];
function isSyntheticArchiveRequest(url, method) {
  return method === "GET" && url.pathname === "/api/forecast/backtest"
    && identityFields.every(key => url.searchParams.getAll(key).length === 1)
    && identityFields.map(key => url.searchParams.get(key)).join("||") === knownArchive.identity;
}

if (mode === "--fixture-self-test") {
  const base = "http://127.0.0.1:49100";
  const exact = new URL("/api/forecast/backtest", base);
  for (const [i, key] of identityFields.entries()) exact.searchParams.set(key, knownArchive.identity.split("||")[i]);
  assert.equal(isSyntheticArchiveRequest(exact, "GET"), true);
  assert.equal(isSyntheticArchiveRequest(exact, "POST"), false);
  for (const field of identityFields) {
    const wrong = new URL(exact);
    wrong.searchParams.set(field, "different fixture");
    assert.equal(isSyntheticArchiveRequest(wrong, "GET"), false);
    const missing = new URL(exact);
    missing.searchParams.delete(field);
    assert.equal(isSyntheticArchiveRequest(missing, "GET"), false);
    const duplicate = new URL(exact);
    duplicate.searchParams.append(field, exact.searchParams.get(field));
    assert.equal(isSyntheticArchiveRequest(duplicate, "GET"), false);
  }
  assert.equal(isSyntheticArchiveRequest(new URL("/api/forecast/status?" + exact.searchParams, base), "GET"), false);
  assert.equal(values.filter(row => row.predicted !== null).length, 7);
  for (const p of knownArchive.points) {
    assert.equal(Date.parse(p.targetDate) - Date.parse(p.asOf), M);
    assert.ok(p.latestFeatureDate <= p.asOf && p.actual > 0 && p.predicted > 0);
  }
  console.log("PASS: hermetic fixture shape and exact archive-scope checks; no app or browser started.");
  return;
}

const out = fs.mkdtempSync(path.join(process.env.RUNNER_TEMP ?? os.tmpdir(), "foodcast-route-qa-"));
const browserCache = process.env.PLAYWRIGHT_BROWSERS_PATH;
const browserPath = process.env.FOODCAST_QA_CHROME;
if (browserPath) assert.ok(["/usr/bin/google-chrome", "/usr/bin/google-chrome-stable", "/usr/bin/chromium"].includes(browserPath));
else assert.ok(browserCache && path.isAbsolute(browserCache), "Playwright fallback browser cache must be explicit");
process.chdir(appDir);
for (const key of Object.keys(process.env)) {
  if (!/^(PATH|HOME|TMPDIR|TMP|TEMP|LANG|LC_ALL|PLAYWRIGHT_BROWSERS_PATH)$/i.test(key)) delete process.env[key];
}
Object.assign(process.env, { NODE_ENV: "development", CI: "1", NEXT_TELEMETRY_DISABLED: "1",
  NEXT_FONT_GOOGLE_MOCKED_RESPONSES: path.join(__dirname, "font-mock.cjs"),
  NEXT_PUBLIC_SUPABASE_ANON_KEY: "synthetic-route-fixture-only" });

const allow = new Set([loop, "::1", "[::1]", "::ffff:127.0.0.1", "localhost"]);
const connect = net.Socket.prototype.connect;
net.Socket.prototype.connect = function (...given) {
  const args = Array.isArray(given[0]) ? given[0] : given;
  const arg = args[0];
  if (typeof arg === "string" && arg.startsWith("\\\\.\\pipe\\")) return connect.apply(this, given);
  if (arg && typeof arg === "object" && !arg.host && typeof arg.path === "string"
    && arg.path.startsWith("\\\\.\\pipe\\")) return connect.apply(this, given);
  const host = typeof arg === "number" ? (typeof args[1] === "string" ? args[1] : "localhost")
    : (arg && typeof arg === "object" ? arg.host ?? arg.hostname ?? "localhost" : arg);
  if (!allow.has(host)) throw new Error("Non-loopback connect denied by synthetic route QA fixture");
  return connect.apply(this, given);
};

const observed = { providers: {}, archiveFixture: 0, blockedBrowser: 0, errors: [], passed: [], requestRoutes: {}, loopbackClosed: false };
let server, nextApp, edgeContext, ownOrigin, handle, port, ownedAddress;
const digest = file => crypto.createHash("sha256").update(fs.readFileSync(file)).digest("hex");
function json(res, code, body) {
  res.writeHead(code,{ "Content-Type": "application/json", "Cache-Control": "no-store", "X-Foodcast-QA": "owned-synthetic-loopback" });
  res.end(JSON.stringify(body));
}
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
async function bounded(promise, time, name) {
  let t;
  try {
    return await Promise.race([promise, new Promise((_,reject) => {
      t = setTimeout(() => reject(Error(name + " timed out after " + time + " ms")), time);
    })]);
  } finally { clearTimeout(t); }
}
function validateOwnedAddress(bound) {
  assert.ok(bound?.address === loop && bound.family === "IPv4" &&
    Number.isInteger(bound.port) && bound.port > 0 && bound.port <= 65_535,
    "Owned listener must be bound to an assigned IPv4 loopback port");
}
async function closeOwnedListener(listener) {
  await bounded(new Promise((resolve, reject) => {
    listener.close(error => error ? reject(error) : resolve());
    listener.closeAllConnections();
  }), 5000, "owned listener close");
  assert.equal(listener.listening, false);
  assert.equal(listener.address(), null);
}
function probeOwnedListener(bound) {
  validateOwnedAddress(bound);
  return new Promise(resolve => {
    // A new TCP socket proves listener state, regardless of pooled HTTP connections.
    const socket = new net.Socket();
    let done = false;
    const finish = result => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      socket.destroy();
      resolve(result);
    };
    const timer = setTimeout(() => finish({ outcome: "timeout" }), 900);
    socket.once("connect", () => finish({ outcome: "connected" }));
    socket.once("error", ({ code, syscall, address, port }) => {
      finish({ outcome: "socket-error", code, syscall, address, port });
    });
    try { socket.connect({ host: bound.address, port: bound.port, family: 4, autoSelectFamily: false }); }
    catch (error) { finish({ outcome: "connect-threw", code: error.code }); }
  });
}
function isTargetRefused(result, bound) {
  return result.outcome === "socket-error" && result.code === "ECONNREFUSED" &&
    result.syscall === "connect" && result.address === bound.address && result.port === bound.port;
}
function recordCloseError(error) {
  observed.closeError = [observed.closeError, error.message].filter(Boolean).join("; ");
  process.exitCode = 1;
}
function readChart() {
  const el = document.querySelector('[data-testid="rendered-chart-series"]');
  if (!el) return null;
  return { mode: el.dataset.chartView, actual: JSON.parse(el.dataset.actualValues),
    forecast: Number(el.dataset.forecastCount), plotted: JSON.parse(el.dataset.predictedValues) };
}
async function chartAt(page, tag) {
  await page.waitForFunction(() => {
    const el = document.querySelector('[data-testid="rendered-chart-series"]');
    return el?.dataset.forecastCount === "7" && [...el.querySelectorAll("canvas")].some(c => c.width > 200 && c.height > 160);
  }, null, { timeout: 35_000 });
  const current = await page.evaluate(readChart);
  assert.equal(current.mode, "current");
  assert.deepEqual(current.actual, [{ time: anchor, value: 90 }]);
  assert.equal(current.plotted.at(-1).value, 97);
  const backtest = page.getByRole("button", { name: "Historical backtest", exact: true }).first();
  await backtest.focus();
  assert.equal(await backtest.evaluate(el => document.activeElement === el), true);
  const counted = observed.archiveFixture;
  await backtest.press("Enter");
  await page.waitForFunction(() => {
    const el = document.querySelector('[data-testid="rendered-chart-series"]');
    return el?.dataset.chartView === "archive" && JSON.parse(el.dataset.predictedValues).length === 2;
  }, null, { timeout: 12_000 });
  const past = await page.evaluate(readChart);
  assert.equal(past.forecast, 0);
  assert.deepEqual(past.actual, knownArchive.points.map(p => ({ time: p.targetDate, value: p.actual })));
  assert.deepEqual(past.plotted, knownArchive.points.map(p => ({ time: p.targetDate, value: p.predicted })));
  assert.equal(await backtest.getAttribute("aria-pressed"), "true");
  const chart = page.getByTestId("rendered-chart-series").first();
  const panel = chart.locator("xpath=../..");
  assert.equal(await panel.getByText("Actual Price", { exact: true }).isVisible(), true);
  assert.equal(await panel.getByText("Backtested prediction", { exact: true }).isVisible(), true);
  assert.equal(await panel.getByText(/not a record of what was published then/).isVisible(), true);
  assert.ok(observed.archiveFixture > counted);
  const filename = "synthetic-" + tag + "-route-backtest.png";
  const label = page.getByText("Synthetic QA Lentil", { exact: true }).first();
  if (await label.count()) assert.equal(await label.isVisible(), true);
  await panel.screenshot({ path: path.join(out, filename), animations: "disabled", timeout: 12_000 });
  await page.getByRole("button", { name: "Current forecast", exact: true }).first().press("Enter");
  await page.waitForFunction(() => document.querySelector('[data-testid="rendered-chart-series"]')?.dataset.chartView === "current");
  assert.deepEqual(await page.evaluate(readChart), current);
  observed.passed.push({ route: tag, render: "Next App Router route in owned Chromium", current, past, screenshot: filename, screenshotSHA256: digest(path.join(out, filename)) });
  console.log("PASS real " + tag + " route: seven current points, keyboard archive and restore, distinct rendered replay, identity-scoped mock.");
}

(async () => {
  const { chromium } = require("playwright-core");
  server = http.createServer((request,response) => {
    delete request.headers.cookie;
    delete request.headers.authorization;
    const url = new URL(request.url, ownOrigin);
    const prefix = "/functions/v1/foodcast/";
    if (url.pathname.startsWith(prefix)) {
      const name = url.pathname.slice(prefix.length);
      observed.providers[name] = (observed.providers[name] ?? 0) + 1;
      json(response, 200, Object.hasOwn(providers,name) ? providers[name] : []);
      return;
    }
    if (isSyntheticArchiveRequest(url, request.method)) {
      observed.archiveFixture++;
      json(response, 200, knownArchive);
      return;
    }
    if (!handle) { json(response,503,{ ready: false }); return; }
    if (url.pathname === "/Predict" || url.pathname.startsWith("/Product/")) {
      const key = url.pathname === "/Predict" ? "Predict" : "Product";
      observed.requestRoutes[key] = (observed.requestRoutes[key] ?? 0) + 1;
    }
    response.setHeader("Content-Security-Policy", "default-src 'self'; connect-src 'self' " + ownOrigin.replace("http:", "ws:") + "; img-src 'self' data: blob:; font-src 'self' data:; object-src 'none'; media-src 'self'; frame-src 'none'; form-action 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline' 'unsafe-eval'");
    response.setHeader("X-Foodcast-QA", "owned-synthetic-loopback");
    Promise.resolve(handle(request,response)).catch(error => {
      console.error("Owned Next handler error: " + error.message);
      if (!response.headersSent) json(response,500,{error:"Isolated Next handler failed"});
      else response.end();
    });
  });
  await new Promise((resolve,reject) => {
    server.once("error", reject);
    server.listen(0, loop, resolve);
  });
  ownedAddress = server.address();
  validateOwnedAddress(ownedAddress);
  port = ownedAddress.port;
  ownOrigin = "http://" + ownedAddress.address + ":" + port;
  process.env.NEXT_PUBLIC_SUPABASE_URL = ownOrigin;
  console.log("Loopback mock bound; importing installed Next " + atApp("next/package.json").version + " request handler.");
  const makeNext = atApp("next");
  nextApp = makeNext({ dev: true, dir: appDir, hostname: loop, port, webpack: true, httpServer: server });
  console.log("Preparing the actual Next App Router in this owned process.");
  await bounded(nextApp.prepare(), 60_000, "Next in-process prepare");
  handle = nextApp.getRequestHandler();
  console.log("Next in-process prepare passed; beginning actual route test.");
  edgeContext = await chromium.launchPersistentContext(path.join(out,"edge-profile"), {
    ...(browserPath ? { executablePath: browserPath } : {}),
    headless: true, chromiumSandbox: true, timeout: 20_000, serviceWorkers: "block",
    viewport: { width: 390, height: 840 }, deviceScaleFactor: 1,
    args: ["--disable-background-networking", "--disable-component-update", "--disable-sync", "--no-first-run",
      "--no-default-browser-check", "--host-resolver-rules=EXCLUDE 127.0.0.1, EXCLUDE localhost, MAP * ~NOTFOUND"],
  });
  assert.deepEqual(await edgeContext.cookies(), []);
  console.log("Fresh owned browser context; all page requests are restricted to " + ownOrigin + ".");
  await edgeContext.route("**/*", route => {
    if (new URL(route.request().url()).origin === ownOrigin) return route.continue();
    observed.blockedBrowser++;
    return route.abort();
  });
  const page = await edgeContext.newPage();
  page.setDefaultTimeout(15_000);
  page.on("pageerror", error => { observed.errors.push(error.message); console.error("Browser page error: " + error.message); });
  const response = await page.goto(ownOrigin + "/Predict", { waitUntil: "domcontentloaded", timeout: 100_000 });
  assert.equal(response.status(),200);
  assert.equal(await response.headerValue("x-foodcast-qa"),"owned-synthetic-loopback");
  await chartAt(page,"Predict");
  const link = page.locator('a[href^="/Product/"]').filter({ hasText: "Synthetic QA Lentil" }).first();
  const href = await link.getAttribute("href");
  assert.match(href, /^\/Product\/[^/]+$/);
  await Promise.all([page.waitForURL(url => url.origin===ownOrigin && url.pathname===href, { timeout: 100_000 }), link.click()]);
  await chartAt(page,"Product");
  assert.ok(observed.providers.products >= 1);
  assert.ok(observed.requestRoutes.Predict > 0 && observed.requestRoutes.Product > 0);
  assert.deepEqual(observed.errors, []);
  const real = await fetch(ownOrigin + "/api/forecast/backtest?" + new URLSearchParams({
    category: "Corn", name: "Corn", variant: "White", origin: "Local", unit: "kg",
  }), { signal: AbortSignal.timeout(35_000) });
  assert.equal(real.status,200);
  const archive = await real.json();
  assert.equal(archive.identity,"Corn||Corn||White||Local||kg");
  assert.deepEqual(archive.points[0], { targetDate: "2024-08-28", asOf: "2024-08-27", latestFeatureDate: "2024-08-26", actual: 80, predicted: 78.88 });
  console.log("PASS actual Next archive endpoint separately returned the pinned public CSV sample.");
})().catch(error => {
  observed.failure = error.stack ?? error.message;
  console.error(observed.failure);
  process.exitCode = 1;
}).finally(async () => {
  try { if (edgeContext) await bounded(edgeContext.close(), 8000, "owned Chromium close"); }
  catch (error) { recordCloseError(error); }
  try { if (nextApp) await bounded(nextApp.close(), 8000, "owned Next close"); }
  catch (error) { recordCloseError(error); }
  let listenerClosed = false;
  if (server?.listening || ownedAddress) {
    try { await closeOwnedListener(server); listenerClosed = true; }
    catch (error) { recordCloseError(error); }
  }
  if (ownedAddress) {
    try {
      const probe = await probeOwnedListener(ownedAddress);
      observed.loopbackProbe = probe;
      const refused = isTargetRefused(probe, ownedAddress);
      observed.loopbackClosed = listenerClosed && refused;
      if (!refused) recordCloseError(Error("Owned loopback closure not proved: " + JSON.stringify(probe)));
    } catch (error) { recordCloseError(error); }
  }
  fs.writeFileSync(path.join(out,"route-verification.json"), JSON.stringify(observed,null,2) + "\n");
  console.log("Owned fixture used no personal session; loopback closed: " + observed.loopbackClosed + "; routes passed: " + observed.passed.length);
  console.log(JSON.stringify(observed));
  process.exit(process.exitCode ?? 0);
});
