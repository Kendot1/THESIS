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
const paired = require("./legacy-render.cjs");

function pinnedVersionFromOutput(text) {
  const parsed=String(text).trim().match(/^(?:Chromium|Google Chrome for Testing|Google Chrome|Chrome|HeadlessChrome)(?:\s+|\/)(\d+\.\d+\.\d+\.\d+)(?:\s|$)/);
  assert.ok(parsed, "Unexpected Chromium version output"); return parsed[1];
}
function readFrozenChromium(chromium, cache, runnerTemp) {
  assert.equal(process.platform,"linux"); assert.equal(process.arch,"x64"); assert.equal(process.versions.node,"22.19.0");
  const pkg=require.resolve("playwright-core/package.json"),pkgDir=path.dirname(pkg);
  const pkgJson=JSON.parse(fs.readFileSync(pkg,"utf8")),lock=JSON.parse(fs.readFileSync(path.join(__dirname,"package-lock.json"),"utf8"));
  const locked=lock.packages["node_modules/playwright-core"];
  assert.equal(locked.version,"1.66.1"); assert.equal(pkgJson.version,locked.version);
  assert.equal(locked.integrity,"sha512-lP5efAl+gYWinAxY57w9Nmrx84KG5xTxwNkMp+wygEFVXHLLjSIoVqRqW0DgJlLcTdr4qOKjyiyMb3tLHxJBAg==");
  const entries=JSON.parse(fs.readFileSync(path.join(pkgDir,"browsers.json"),"utf8")).browsers.filter(x=>x.name==="chromium");
  assert.equal(entries.length,1);const {revision,browserVersion}=entries[0];
  assert.match(revision,/^[0-9]+$/);assert.match(browserVersion,/^\d+\.\d+\.\d+\.\d+$/);
  const root=fs.realpathSync(cache),tmp=fs.realpathSync(runnerTemp);
  assert.equal(path.dirname(root),tmp);assert.match(path.basename(root),/^foodcast-chromium\.[A-Za-z0-9]+$/);
  const expected=path.join(root,"chromium-"+revision),dir=fs.realpathSync(expected);
  assert.equal(dir,expected,"Browser revision directory may not point elsewhere");
  const executable=fs.realpathSync(chromium.executablePath());assert.ok(executable.startsWith(dir+path.sep),"Chromium must come from the locked revision directory");
  assert.ok(fs.statSync(executable).isFile());fs.accessSync(executable,fs.constants.X_OK);
  const reported=require("node:child_process").execFileSync(executable,["--version"],{encoding:"utf8",timeout:10000});
  assert.equal(pinnedVersionFromOutput(reported),browserVersion,"Chromium binary version differs from the locked browser manifest");
  return {revision,version:browserVersion,executable,relativePath:path.relative(root,executable)};
}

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
const manila = value => new Date(value + 8 * 3600000).toISOString().slice(0, 10);
const issue = manila(Date.now());
const ref = Date.parse(issue + "T00:00:00Z");
const cutoff = Date.parse(issue + "T16:00:00Z");
const before = Date.parse(issue + "T11:00:00Z");
const day = i => new Date(ref + i * M).toISOString().slice(0, 10);
const anchor = day(-1);
// Distinctive on the wire but deliberately the same currency amount in the UI.
const price = 731.2316942875306;
const actual = { date: anchor, name: anchor, actual: 90, predicted: null,
  horizon: "daily", target_period_start: anchor, target_period_end: anchor };
const savedPoint = (horizon, lead, start, end, predicted) => ({
  date: day(end), name: day(end), actual: null, predicted, horizon, forecast_step: lead,
  target_period_start: day(start), target_period_end: day(end), covered_days: end - start + 1, period_days: end - start + 1,
});
const dayRows = Array.from({length: 7},(_, i) => savedPoint("daily", i+1, i+1, i+1, price+i));
const weekRows = Array.from({length: 4},(_, i) => savedPoint("weekly", i+1, i*7+1, i*7+7, 800+i));
const monthRows = [savedPoint("monthly", 1, 0, 29, 830)];
const product = {
  id: "foodcast-route-qa-lentil", name: "Synthetic QA Lentil", category: "Vegetables", variant: "Standard", origin: "QA Fixture", unit: "kg",
  description: "Synthetic route test only; not production food prices.",
  image: "data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHdpZHRoPSIxNiIgaGVpZ2h0PSIxNiI+PC9zdmc+",
  currentPrice: 90, previousPrice: 88, predictedPrice: price, sentiment: "Bullish", volume: "0 kg",
  sparklineData: [{ value: 88 }, { value: 90 }],
  forecastData: [actual, ...dayRows, ...weekRows, ...monthRows],
  dailyForecast: dayRows.map(item => ({ date: item.date, predicted_price: item.predicted, reasoning: "Synthetic QA fixture" })),
  forecastOriginDate: issue, forecastAvailability: "current", lastActualDate: anchor,
  forecastSource: "model", forecastModelRunId: "synthetic-qa-only",
};
// Keep the old same-day DTO after browser rollover to exercise the browser's
// independent gate. Only this fixture's scope, never provider state, changes.
let published = false, missingDatedProvider = false;
function fixtureProduct() {
  return published ? product : { ...product, predictedPrice: null, sentiment: "Neutral", forecastData: [actual], dailyForecast: [],
    forecastAvailability: "stale", forecastOriginDate: anchor, forecastModelRunId: "synthetic-qa-prior" };
}
function fixtureDashboard() {
  const { forecastData: _data, dailyForecast: _daily, predictedPrice, ...summary } = fixtureProduct();
  return { ...summary, predictedPrice, forecastDate: published ? day(1) : null };
}
const providers = { "product-history": [actual], categories: ["Vegetables"], news: [],
  "trending-interactions": {}, "forecast-status": null };
const datedHeader = { "X-Foodcast-Publication-Contract": "dated-v2" };
const legacySummary = { id: "legacy-synthetic", name: "Synthetic legacy fixture", category: "Vegetables", image: "/FoodcastIcon.svg",
  variant: "Standard", origin: "Local", currentPrice: 100, predictedPrice: 115, unit: "kg",
  forecastSource: "model", lastActualDate: "2026-11-15", forecastDate: "2026-11-16" };
function resolveProviderPath(pathname) {
  for (const [prefix, version] of [["/functions/v1/foodcast-v2/",2],["/functions/v1/foodcast/",1]]) {
    if (pathname.startsWith(prefix)) return { version, name: pathname.slice(prefix.length) };
  }
  return null;
}
const aboutCountHeaders = {
  ...datedHeader,
  "X-Foodcast-Catalog-Product-Count": "43",
  "X-Foodcast-Forecast-Row-Count": "713",
};
const aboutForbiddenMetrics = "fixture-about-forbidden-full-run-metrics";
const oldAboutStatus = { rowCount: 998, metrics: { marker: aboutForbiddenMetrics, predictedPrice: price } };
function aboutProviderPath(pathname) {
  return /^\/(?:functions|rest|auth|storage|realtime|graphql)\/v1(?:\/|$)/.test(pathname)
    || pathname === "/api/dashboard/products" || pathname === "/api/v2/dashboard/products" || pathname === "/api/forecast/status";
}
function aboutCountsResponse(method, variant) {
  if (method !== "HEAD") return { status: 405, headers: { Allow: "HEAD", "Cache-Control": "no-store, max-age=0" } };
  if (variant === "older-provider") {
    // The previous function returned a generic successful response for an
    // unknown route. HTTP HEAD still has no body or count headers.
    return { status: 200, headers: { "Content-Type": "application/json" } };
  }
  return { status: 200, headers: { ...aboutCountHeaders, "Cache-Control": "no-store, max-age=0" } };
}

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
  assert.equal(dayRows.length, 7);
  assert.equal(weekRows.length, 4);
  assert.equal(monthRows.length, 1);
  assert.equal(dayRows[0].date, day(1));
  assert.equal(monthRows[0].target_period_end, day(29));
  assert.equal(manila(cutoff - 1), issue);
  assert.equal(manila(cutoff), day(1));
  assert.equal(fixtureDashboard().predictedPrice, null);
  published = true;
  assert.equal(fixtureProduct().forecastOriginDate, issue);
  assert.equal(fixtureDashboard().predictedPrice, price);
  assert.equal(String(price), "731.2316942875306");
  assert.equal(price.toFixed(2), "731.23");
  assert.equal(JSON.parse(JSON.stringify(fixtureDashboard())).predictedPrice, price);
  assert.deepEqual(
    JSON.parse(JSON.stringify(fixtureProduct())).forecastData
      .filter(point => point.horizon === "daily" && point.predicted !== null).map(point => point.predicted),
    dayRows.map(point => point.predicted),
  );
  neutralSsrSentinelSelfTest();
  assert.deepEqual(aboutCountsResponse("HEAD", "current").headers, {
    "X-Foodcast-Publication-Contract": "dated-v2",
    "X-Foodcast-Catalog-Product-Count": "43", "X-Foodcast-Forecast-Row-Count": "713",
    "Cache-Control": "no-store, max-age=0",
  });
  assert.deepEqual(aboutCountsResponse("HEAD", "older-provider"), {
    status: 200, headers: { "Content-Type": "application/json" },
  });
  assert.equal(aboutCountsResponse("GET", "current").status, 405);
  assert.deepEqual(resolveProviderPath("/functions/v1/foodcast-v2/products"), { version:2, name:"products" });
  assert.deepEqual(resolveProviderPath("/functions/v1/foodcast/dashboard-products"), { version:1, name:"dashboard-products" });
  assert.equal(resolveProviderPath("/functions/v1/other/products"), null);
  assert.equal((legacySummary.predictedPrice - legacySummary.currentPrice) / legacySummary.currentPrice * 100, 15);
  for (const endpoint of ["/functions/v1/foodcast/about-counts", "/functions/v1/foodcast-v2/about-counts", "/api/v2/dashboard/products", "/rest/v1/news_articles",
    "/auth/v1/user", "/storage/v1/object", "/realtime/v1/websocket", "/graphql/v1",
    "/api/dashboard/products", "/api/forecast/status"]) assert.equal(aboutProviderPath(endpoint), true);
  for (const local of ["/About", "/api/forecast/performance", "/_next/static/local.js"]) {
    assert.equal(aboutProviderPath(local), false);
  }
  const countWire = '8:{"catalogProductCount":43,"forecastRowCount":713}\n';
  const countFrame = "<script>self.__next_f.push([3," + JSON.stringify(Buffer.from(countWire).toString("base64")) + "])</script>";
  assert.deepEqual(neutralSsrSentinelEvidence(countFrame).aboutProps, {
    catalogProductCount: ["43"], forecastRowCount: ["713"],
  });
  const statusWire = '9:{"metrics":{"marker":"' + aboutForbiddenMetrics + '"}}\n';
  const statusFrame = "<script>self.__next_f.push([3," + JSON.stringify(Buffer.from(statusWire).toString("base64")) + "])</script>";
  assert.equal(neutralSsrSentinelEvidence(statusFrame).aboutStatusSeen, true);
  published = false;
  for (const p of knownArchive.points) {
    assert.equal(Date.parse(p.targetDate) - Date.parse(p.asOf), M);
    assert.ok(p.latestFeatureDate <= p.asOf && p.actual > 0 && p.predicted > 0);
  }
  assert.equal(pinnedVersionFromOutput("Google Chrome for Testing 123.4.56.7"),"123.4.56.7");
  assert.equal(pinnedVersionFromOutput("HeadlessChrome/123.4.56.7"),"123.4.56.7");
  assert.throws(()=>pinnedVersionFromOutput("Chromium not-a-version"));
  console.log("PASS: hermetic fixture shape, exact archive scope and browser version parsing; no app or browser started.");
  return;
}

const out = fs.mkdtempSync(path.join(process.env.RUNNER_TEMP ?? os.tmpdir(), "foodcast-route-qa-"));
const browserCache = process.env.PLAYWRIGHT_BROWSERS_PATH;
assert.ok(browserCache && path.isAbsolute(browserCache), "Locked Playwright Chromium directory required");
assert.ok(!process.env.FOODCAST_QA_CHROME,"System browser overrides are forbidden");
const browserSpec = readFrozenChromium(require("playwright-core").chromium, browserCache, process.env.RUNNER_TEMP);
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

const observed = { providers: {}, aboutProviderCalls: {}, archiveFixture: 0, blockedBrowser: 0, errors: [], passed: [], requestRoutes: {}, loopbackClosed: false };
let server, nextApp, edgeContext, coldContext, ownOrigin, handle, port, ownedAddress, aboutProbe;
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
async function layout(page, tag, viewportWidth = 390) {
  const sizes = await page.evaluate(() => ({ width: window.innerWidth, scroll: document.documentElement.scrollWidth }));
  assert.equal(sizes.width,viewportWidth,tag + " viewport");
  assert.ok(sizes.scroll <= sizes.width + 1, tag + " page root overflow: " + JSON.stringify(sizes));
}
async function currentChart(page, count, tag) {
  await page.waitForFunction(expected => {
    const el = document.querySelector('[data-testid="rendered-chart-series"]');
    return el?.dataset.chartView === "current" && Number(el.dataset.forecastCount) === expected
      && (JSON.parse(el.dataset.actualValues || "[]")).some(p => p.value === 90)
      && [...el.querySelectorAll("canvas")].some(c => c.width > 200 && c.height > 160);
  }, count, { timeout: 40_000 });
  const current = await page.evaluate(readChart);
  assert.deepEqual(current.actual, [{ time: anchor, value: 90 }], tag);
  assert.equal(current.forecast, count, tag);
  assert.equal(current.mode, "current");
  if (count === 7) {
    assert.equal(current.plotted.at(-1).value, price + 6);
    assert.ok(current.plotted.some(p => p.time === day(1) && p.value === price), tag);
  }
  await layout(page, tag);
  return current;
}
async function archiveAt(page, tag, count) {
  await page.bringToFront();
  const current = await currentChart(page, count, tag);
  const backtest = page.getByRole("button", { name: "Historical backtest", exact: true }).first();
  await backtest.focus();
  assert.equal(await backtest.evaluate(el => document.activeElement === el), true);
  const fetched = observed.archiveFixture;
  await Promise.all([
    page.waitForResponse(response => response.ok() && isSyntheticArchiveRequest(new URL(response.url()), response.request().method()), {timeout:20_000}),
    backtest.press("Enter"),
  ]);
  await page.waitForFunction(() => {
    const el = document.querySelector('[data-testid="rendered-chart-series"]');
    return el?.dataset.chartView === "archive" && JSON.parse(el.dataset.predictedValues).length === 2;
  }, null, { timeout: 15_000 });
  const past = await page.evaluate(readChart);
  assert.equal(past.forecast, 0);
  assert.deepEqual(past.actual, knownArchive.points.map(p => ({ time: p.targetDate, value: p.actual })));
  assert.deepEqual(past.plotted, knownArchive.points.map(p => ({ time: p.targetDate, value: p.predicted })));
  assert.equal(await backtest.getAttribute("aria-pressed"), "true");
  const panel = page.getByTestId("rendered-chart-series").first().locator("xpath=../..");
  assert.equal(await panel.getByText("Actual Price", { exact: true }).isVisible(), true);
  assert.equal(await panel.getByText("Backtested prediction", { exact: true }).isVisible(), true);
  assert.equal(await panel.getByText(/not a record of what was published then/).isVisible(), true);
  assert.ok(observed.archiveFixture > fetched);
  const filename = "synthetic-" + tag + "-archived.png";
  await panel.screenshot({ path: path.join(out, filename), animations: "disabled", timeout: 12_000 });
  await page.getByRole("button", { name: "Current forecast", exact: true }).first().press("Enter");
  assert.deepEqual(await currentChart(page, count, tag), current);
  observed.passed.push({ route: tag, currentCount: count, replay: past.plotted.length, screenshot: filename,
    screenshotSHA256: digest(path.join(out, filename)) });
}
async function openProfile(chromium, profile) {
  const context = await chromium.launchPersistentContext(path.join(out, profile), {
    executablePath:browserSpec.executable,
    headless: true, chromiumSandbox: true, timeout: 20_000, serviceWorkers: "block",
    locale: "en-US", timezoneId: "Asia/Manila", viewport: { width: 390, height: 840 }, deviceScaleFactor: 1,
    args: ["--disable-background-networking", "--disable-component-update", "--disable-sync", "--no-first-run",
      "--no-default-browser-check", "--host-resolver-rules=EXCLUDE 127.0.0.1, EXCLUDE localhost, MAP * ~NOTFOUND"],
  });
  try {
    const probePage=context.pages()[0]??await context.newPage();
    const session=await context.newCDPSession(probePage);
    try {
      const actual=await session.send("Browser.getVersion");
      assert.equal(pinnedVersionFromOutput(actual.product),browserSpec.version,"Launched browser differs from packaged binary");
      observed.browser={revision:browserSpec.revision,version:browserSpec.version,path:browserSpec.relativePath};
    } finally { await session.detach(); }
    assert.deepEqual(await context.cookies(), []);
    await context.route("**/*", route => {
      if (new URL(route.request().url()).origin === ownOrigin) return route.continue();
      observed.blockedBrowser++;
      return route.abort();
    });
    return context;
  } catch (error) { await bounded(context.close(), 8000, "profile setup recovery"); throw error; }
}
async function newPage(context) {
  const page = await context.newPage();
  page.setDefaultTimeout(15_000);
  page.on("pageerror", error => { observed.errors.push(error.message); console.error("Browser page error: " + error.message); });
  return page;
}
async function goto(page, route) {
  const response = await page.goto(ownOrigin + route, { waitUntil: "domcontentloaded", timeout: 100_000 });
  assert.equal(response.status(), 200, route);
  assert.equal(await response.headerValue("x-foodcast-qa"), "owned-synthetic-loopback");
  return response;
}
const staleNotice = page => page.getByText("Older forecast only. No current forecast.", {exact:true}).first();
function fixtureRead(page) {
  return page.waitForResponse(response => {
    const url = new URL(response.url());
    return url.origin === ownOrigin && url.pathname === "/functions/v1/foodcast-v2/products" && response.ok();
  }, {timeout: 40_000});
}
function neutralSsrSentinelEvidence(html) {
  const precise = String(price);
  const [integer, decimal] = precise.split(".");
  const rounded = new Set([price]);
  for (let n = 0; n <= decimal.length; n++) {
    rounded.add(Number(price.toFixed(n)));
    rounded.add(Number(integer + "." + decimal.slice(0, n)));
  }

  // This only adds search surfaces. No scripts, markup, or Flight row are
  // removed or exempted. Parse string-array arguments, not executable HTML.
  const segments = [];
  const frames = /self\.__next_f\.push\((\[(?:1|3),"(?:\\[\s\S]|[^"\\])*"\])\)/g;
  const quoteChecks = new Set();
  for (const match of html.matchAll(frames)) {
    let frame;
    try { frame = JSON.parse(match[1]); }
    catch { quoteChecks.add("malformed-inline-string-frame"); continue; }
    const bytes = Buffer.from(frame[1], frame[0] === 3 ? "base64" : "utf8");
    if (frame[0] === 3 && bytes.toString("base64") !== frame[1]) {
      quoteChecks.add("malformed-inline-binary-frame");
      continue;
    }
    segments.push(bytes);
  }

  let nameSeen = false, idSeen = false, aboutStatusSeen = false;
  const aboutProps = { catalogProductCount: [], forecastRowCount: [] };
  for (const [channel, text] of [["raw", html], ["inline-string-data", Buffer.concat(segments).toString("utf8")]]) {
    const searchable = text.replace(/\\+u(00(?:22|2[d-f]|3[0-9a]|45|65)|20b1)/gi,
      (_, code) => String.fromCharCode(Number.parseInt(code, 16)))
      .replace(/\\+"/g, '"').replace(/&quot;|&#0*34;|&#x0*22;/gi, '"')
      .replace(/&#0*8369;|&#x0*20b1;/gi, "₱").replace(/&#0*46;|&#x0*2e;/gi, ".");
    nameSeen ||= searchable.includes(product.name);
    idSeen ||= searchable.includes(product.id);
    aboutStatusSeen ||= searchable.includes(aboutForbiddenMetrics);
    if (channel === "inline-string-data") {
      for (const [, prop, value] of searchable.matchAll(/"(catalogProductCount|forecastRowCount)"\s*:\s*(null|\d+)(?=\s*[,}])/g)) {
        if (!aboutProps[prop].includes(value)) aboutProps[prop].push(value);
      }
    }
    if (text.includes(precise) || searchable.includes(precise)) quoteChecks.add(channel + ":full-precision");
    const prices = /"(predictedPrice|predicted_price|predicted|forecastPrice|forecast_price|currentPrice|current_price|value)"\s*:\s*(?:"(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?)"|(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?)(?=\s*(?:[,}\]]|$)))/gi;
    for (const [, , quoted, numeric] of searchable.matchAll(prices)) {
      const token = quoted ?? numeric;
      if (rounded.has(Number(token))) {
        quoteChecks.add(channel + ":forecast-field");
      }
    }
    for (const [, amount] of searchable.matchAll(/(?:₱|\bPHP)(?:\s|&nbsp;|<!--\s*-->)*(\d+(?:\.\d+)?)(?![\d.])/gi)) {
      if (rounded.has(Number(amount))) quoteChecks.add(channel + ":currency-display");
    }
    for (const [, amount] of searchable.matchAll(/>(?:\s|<!--\s*-->)*(\d+\.\d+)(?=\s*<)/g)) {
      if (rounded.has(Number(amount))) quoteChecks.add(channel + ":numeric-display");
    }
  }
  return { quoteChecks: [...quoteChecks], nameSeen, idSeen, aboutStatusSeen, aboutProps, inlineFrames: segments.length };
}

function neutralSsrSentinelSelfTest() {
  const check = html => neutralSsrSentinelEvidence(html).quoteChecks;
  const frame = value => "<script>self.__next_f.push(" + JSON.stringify(value) + ")</script>";
  // An old substring coincidence is not the new persisted fixture value.
  assert.deepEqual(check(frame([1, '7:D{"time":731.23}\n']) + '<path d="M731.23 10"/>'), []);
  assert.ok(check(frame([1, '7:D{"time":' + price + '}\n'])).includes("raw:full-precision"));
  assert.ok(check('<script>self.__next_f.push([1,"6:J{\\"value\\":{\\"predictedPrice\\":731.23}}\\n"])</script>')
    .includes("raw:forecast-field"));
  assert.ok(check('<script>{"predicted_price":"731.23169"}</script>').includes("raw:forecast-field"));
  assert.ok(check('<span>&#8369;<!-- -->731.23</span>').includes("raw:currency-display"));
  assert.ok(check('<span>PHP 731.23</span>').includes("raw:currency-display"));
  assert.ok(check('<span>731.23</span>').includes("raw:numeric-display"));
  assert.ok(check(frame([1, '1:J{"value":731}\n'])).includes("raw:forecast-field"));
  const quote = String(price);
  const split = frame([1, '1:{"predictedPrice":' + quote.slice(0, 8)])
    + frame([3, Buffer.from(quote.slice(8) + '}\n').toString("base64")]);
  assert.ok(check(split).includes("inline-string-data:full-precision"));
  assert.ok(check("<!--" + frame([1, '1:{"predicted":' + quote + '}\n']) + "-->").includes("raw:full-precision"));
  assert.ok(neutralSsrSentinelEvidence(frame([3, Buffer.from(product.name + " " + product.id).toString("base64")])).idSeen);
  assert.ok(neutralSsrSentinelEvidence("<p>" + product.name + "</p>").nameSeen);
  assert.deepEqual(check('<p>Latest recorded price: ₱90.00</p>'), []);
  console.log("PASS: distinctive forecast survives raw/inline transport; rounded currency and quoted fields remain part of SSR refusal.");
}

function inspectNeutralSsrHtml(bytes, route, hasProduct) {
  const html = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  const evidence = neutralSsrSentinelEvidence(html);
  assert.ok(evidence.quoteChecks.length === 0, route + " contains fixture price evidence: " + evidence.quoteChecks.join(", "));
  assert.equal(evidence.nameSeen, hasProduct, route + " fixture-name scope");
  if (!hasProduct) assert.ok(!evidence.idSeen, route + " exposed fixture product ID");
  return evidence;
}
async function assertNeutralSsr(routes) {
  for (const [route, hasProduct] of routes) {
    const response = await fetch(ownOrigin + route, { signal: AbortSignal.timeout(45_000) });
    assert.equal(response.status, 200, route);
    assert.equal(response.headers.get("x-foodcast-qa"), "owned-synthetic-loopback", route);
    inspectNeutralSsrHtml(await response.arrayBuffer(), route, hasProduct);
    observed.passed.push({ route, neutralServerPayload: true });
  }
}

async function assertAboutCards(page, countsAvailable) {
  const cards = [["Products in catalog", countsAvailable ? "43" : "—"],
    ["Forecast Points", countsAvailable ? "713" : "—"]];
  for (const [label, amount] of cards) {
    const name = page.getByText(label, { exact: true });
    await name.waitFor({state:"visible",timeout:30_000});
    await name.scrollIntoViewIfNeeded({timeout:30_000});
    assert.equal(await name.count(), 1, "About needs one " + label + " card");
    await name.locator("xpath=..").getByText(amount, {exact:true}).waitFor({state:"visible",timeout:30_000});
  }
  assert.equal(await page.getByText(product.name, {exact:true}).count(), 0);
}
async function assertAboutCountProvider(context, variant) {
  // Isolate one real About navigation at a time, before any chart tabs are
  // open. If old dashboard/model-status code runs, the fixtures deliberately
  // have the current distinctive quote and full-metrics marker available.
  const page = await newPage(context);
  const countsAvailable = variant === "current";
  const wasPublished = published;
  published = true;
  const probe = { variant, providerCalls: [] };
  observed.aboutProviderCalls[variant] = probe.providerCalls;
  aboutProbe = probe;
  try {
    const hydration = page.waitForResponse(response => {
      const url = new URL(response.url());
      return url.origin === ownOrigin && url.pathname === "/api/forecast/performance" && response.ok();
    }, {timeout: 80_000});
    const [response] = await Promise.all([goto(page, "/About"), hydration]);
    await assertAboutCards(page, countsAvailable);
    await layout(page, "about-" + variant);
    const proof = inspectNeutralSsrHtml(await response.body(), "/About " + variant, false);
    assert.ok(proof.inlineFrames > 0, "About must inspect real inline Next data as well as raw HTML");
    assert.equal(proof.aboutStatusSeen, false, "About exposed full run metrics in raw or inline data");
    assert.deepEqual(proof.aboutProps, {
      catalogProductCount: [countsAvailable ? "43" : "null"],
      forecastRowCount: [countsAvailable ? "713" : "null"],
    }, "About inline props must carry only the correct fixture scalar count state");
    await bounded(page.close(), 8000, "checked About page close");
    assert.ok(probe.providerCalls.length >= 1 && probe.providerCalls.length <= 2,
      "Each checked About request needs a bounded real HEAD count read");
    for (const call of probe.providerCalls) {
      assert.deepEqual(call, {path: "/functions/v1/foodcast-v2/about-counts", method: "HEAD", fixtureAuth: true, noQuery: true},
        "About cannot fall back to forecast quotes, full status or another provider route");
    }
    observed.passed.push({ route: "About", variant, visibleCounts: countsAvailable ? [43, 713] : null,
      headlineUnavailable: !countsAvailable, headCountReads: probe.providerCalls.length,
      rawAndInlineNeutral: true, hydratedHistoricalAggregate: true });
    console.log("PASS actual About " + variant + " HEAD/count and raw/inline checks.");
  } finally {
    try { if (!page.isClosed()) await bounded(page.close(), 8000, "About page close"); }
    catch (error) { recordCloseError(error); }
    finally { aboutProbe = null; published = wasPublished; }
  }
}

(async () => {
  const { chromium } = require("playwright-core");
  server = http.createServer((request,response) => {
    const fixtureAuth = request.headers.apikey === "synthetic-route-fixture-only"
      && request.headers.authorization === "Bearer synthetic-route-fixture-only";
    const historicalBrowser = request.headers["x-foodcast-qa-client"] === paired.marker;
    delete request.headers["x-foodcast-qa-client"];
    delete request.headers.cookie;
    delete request.headers.authorization;
    const url = new URL(request.url, ownOrigin);
    // Trace before routing: PostgREST and cached in-app quote/status fallbacks
    // are forbidden during About too, not just extra Edge function calls.
    if (aboutProbe && aboutProviderPath(url.pathname)) {
      aboutProbe.providerCalls.push({path: url.pathname, method: request.method, fixtureAuth, noQuery: !url.search});
    }
    const provider = resolveProviderPath(url.pathname);
    if (provider) {
      const { version, name } = provider;
      if (version === 2) {
        if (missingDatedProvider && (name==="products"||name==="dashboard-products")) {
          observed.providers.datedUnavailable=(observed.providers.datedUnavailable??0)+1;
          json(response,404,{error:"Synthetic missing v2 deployment"});return;
        }
        if (name === "about-counts") {
          observed.providers[name] = (observed.providers[name] ?? 0) + 1;
          const result = aboutCountsResponse(request.method, aboutProbe?.variant ?? "current");
          response.writeHead(result.status, { ...result.headers, "X-Foodcast-QA": "owned-synthetic-loopback" });
          response.end(); return;
        }
        if ((name !== "products" && name !== "dashboard-products") || request.method !== "GET") {
          json(response, 404, {error:"unexpected v2 route"}); return;
        }
        observed.providers[name] = (observed.providers[name] ?? 0) + 1;
        response.setHeader("X-Foodcast-Publication-Contract","dated-v2");
        response.setHeader("Cache-Control","no-store, max-age=0");
        json(response,200,name === "products" ? [fixtureProduct()] : [fixtureDashboard()]); return;
      }
      if (name === "dashboard-products" && request.method === "GET") {
        observed.providers.legacySummary = (observed.providers.legacySummary ?? 0) + 1;
        json(response,200,[legacySummary]); return;
      }
      if (!Object.hasOwn(providers,name) || request.method !== "GET") {
        json(response,404,{error:"unexpected v1 route"}); return;
      }
      observed.providers[name] = (observed.providers[name] ?? 0) + 1;
      json(response, 200, name === "forecast-status" && aboutProbe ? oldAboutStatus : providers[name]);
      return;
    }
    if (request.method === "GET" && ["/rest/v1/product_daily_views", "/rest/v1/news_articles"].includes(url.pathname)) {
      response.setHeader("Content-Range", "*/0");
      json(response, 200, []);
      return;
    }
    if (request.method === "POST" && url.pathname === "/rest/v1/rpc/increment_product_view") {
      request.resume();
      json(response, 200, null); // non-persistent synthetic counter, not the provider
      return;
    }
    if (isSyntheticArchiveRequest(url, request.method)) {
      observed.archiveFixture++;
      json(response, 200, knownArchive);
      return;
    }
    if (paired.proxy(request,response,url,historicalBrowser)) return;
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
  // The Next renderer uses real local time; browser rollover is simulated in
  // isolation. Avoid conflating a real host date change during this short fixture.
  assert.ok(cutoff - Date.now() > 480_000, "Start at least eight minutes before actual Manila midnight");
  await paired.start(ownOrigin,"main");
  await paired.renderedMatrix({chromium,openProfile,newPage,goto,bounded,ownOrigin,observed,
    setPrice:value=>{legacySummary.predictedPrice=value;}});
  await paired.close(probeOwnedListener,isTargetRefused);
  await paired.start(ownOrigin,"recovery");
  await paired.recoveryMatrix({chromium,openProfile,newPage,goto,bounded,ownOrigin,observed,
    setValues:(actual,predicted)=>{legacySummary.currentPrice=actual;legacySummary.predictedPrice=predicted;},
    setMissing:missing=>{missingDatedProvider=missing;}});
  await paired.close(probeOwnedListener,isTargetRefused);
  edgeContext = await openProfile(chromium,"warm-profile");
  await assertAboutCountProvider(edgeContext,"current");
  await assertAboutCountProvider(edgeContext,"older-provider");
  assert.equal(manila(Date.now()),issue,"Hosted Next clock changed during About QA");
  const predict = await newPage(edgeContext);
  await predict.clock.install({ time: new Date(before) });
  await Promise.all([fixtureRead(predict),goto(predict,"/Predict")]);
  await currentChart(predict,0,"predict-initial");
  await staleNotice(predict).waitFor({state:"visible"});
  const link = predict.locator('a[href^="/Product/"]').filter({ hasText: product.name }).first();
  const href = await link.getAttribute("href");
  assert.match(href, /^\/Product\/[^/]+$/);
  const detail = await newPage(edgeContext);
  await Promise.all([fixtureRead(detail),goto(detail,href)]);
  await currentChart(detail,0,"product-initial");
  await staleNotice(detail).waitFor({state:"visible"});
  assert.equal(await detail.getByTestId("forecast-analysis-row").count(), 0);
  const refreshes = observed.providers.products;
  await predict.bringToFront();
  published = true;
  await Promise.all([fixtureRead(predict),predict.clock.fastForward(75_000)]);
  await currentChart(predict,7,"predict-new");
  // Polling intentionally sleeps in hidden tabs. Test the second page in front.
  await detail.bringToFront();
  await detail.clock.fastForward(75_000);
  await currentChart(detail,7,"product-new");
  assert.ok(observed.providers.products > refreshes, "A saved publication requires a new fixture retrieval");
  assert.ok(await detail.getByTestId("forecast-analysis-row").count() >= 7);
  await archiveAt(predict,"predict-current",7);
  await archiveAt(detail,"product-current",7);
  assert.equal(manila(Date.now()),issue,"Hosted Next clock changed during the fixture");

  const legacy = await fetch(ownOrigin + "/api/dashboard/products", { signal: AbortSignal.timeout(60_000) });
  assert.equal(legacy.status,200); assert.equal(legacy.headers.has("X-Foodcast-Publication-Contract"),false);
  const [oldTab] = await legacy.json();
  assert.equal(oldTab.predictedPrice,115); assert.equal((oldTab.predictedPrice-oldTab.currentPrice)/oldTab.currentPrice*100,15);
  assert.equal(Object.hasOwn(oldTab,"forecastAvailability"),false); assert.ok(observed.providers.legacySummary>=4);
  const dashboard = await fetch(ownOrigin + "/api/v2/dashboard/products", { signal: AbortSignal.timeout(60_000) });
  assert.equal(dashboard.status,200);
  assert.equal(dashboard.headers.get("X-Foodcast-Publication-Contract"),"dated-v2");
  assert.match(dashboard.headers.get("cache-control") ?? "", /\bno-store\b/);
  assert.equal((await dashboard.json())[0]?.predictedPrice,price,"Dashboard model lead matches exact saved value");
  const home = await newPage(edgeContext);
  await home.setViewportSize({width:1280,height:900});
  const newDashboardRead=page=>page.waitForResponse(async r=>{
    const u=new URL(r.url());return u.origin===ownOrigin && u.pathname==="/api/v2/dashboard/products"
      && r.status()===200 && await r.headerValue("x-foodcast-publication-contract")==="dated-v2";
  },{timeout:55000});
  const [newWarm]=await Promise.all([newDashboardRead(home),goto(home,"/")]);
  assert.equal((await newWarm.json())[0].predictedPrice,price);
  await home.getByText("₱" + price.toFixed(2), { exact: true }).first().waitFor({state:"visible",timeout:35_000});
  await layout(home,"home-current",1280);
  await assertNeutralSsr([["/",true],["/Predict",true],[href,true],["/About",false],["/Map",false]]);

  const remaining = cutoff + 2_000 - await predict.evaluate(() => Date.now());
  assert.ok(remaining > 0 && remaining < M);
  await predict.clock.fastForward(remaining);
  for (const page of [predict,detail,home]) assert.equal(manila(await page.evaluate(() => Date.now())),day(1));
  await predict.bringToFront();
  await staleNotice(predict).waitFor({state:"visible"});
  await detail.bringToFront();
  await staleNotice(detail).waitFor({state:"visible"});
  assert.equal(await detail.getByTestId("forecast-analysis-row").count(),0);
  await home.bringToFront();
  await home.getByText("₱" + price.toFixed(2), { exact: true }).first().waitFor({state:"hidden",timeout:35_000});
  assert.ok(await home.getByText("Latest price recorded in FOODCAST:", { exact: false }).first().isVisible(), "Home keeps its recorded product");
  await layout(home,"home-expired",1280);
  await home.setViewportSize({width:390,height:840});
  await layout(home,"home-mobile");
  await archiveAt(predict,"predict-expired",0);
  await archiveAt(detail,"product-expired",0);
  observed.passed.push({ route: "Home", currentLeadChecked: price, staleWarmWithheld: true });

  coldContext = await openProfile(chromium,"cold-profile");
  const cold = await newPage(coldContext);
  await cold.clock.setFixedTime(new Date(cutoff + 2_000));
  await goto(cold,"/Predict");
  await currentChart(cold,0,"predict-cold");
  await staleNotice(cold).waitFor({state:"visible"});
  await goto(cold,href);
  await currentChart(cold,0,"product-cold");
  await staleNotice(cold).waitFor({state:"visible"});
  assert.equal(await cold.getByTestId("forecast-analysis-row").count(),0);
  const [newCold]=await Promise.all([newDashboardRead(cold),goto(cold,"/")]);
  const [coldTransport] = await newCold.json();
  assert.equal(coldTransport.forecastAvailability,"current","positive wire control: SSR host is still on the old Manila day");
  assert.deepEqual([coldTransport.currentPrice,coldTransport.unit,coldTransport.lastActualDate,coldTransport.predictedPrice,
    coldTransport.forecastOriginDate,coldTransport.forecastDate],[90,"kg",anchor,price,issue,day(1)],"genuine host-day dated-v2 control");
  assert.equal(manila(await cold.evaluate(()=>Date.now())),day(1));
  await layout(cold,"home-cold-expired-mobile",390);
  const emptyCarousel=cold.getByRole("region",{name:"Product carousel"});
  await emptyCarousel.getByText("No current forecast for this period.",{exact:true}).waitFor({state:"visible",timeout:35000});
  const expiredQuote=cold.getByText("₱"+price.toFixed(2),{exact:true});
  assert.equal(await expiredQuote.count(),0,"cold mobile Home must not render the server's prior-day forecast");
  const mounted=await cold.evaluate(()=>{
    window.__foodcastQaColdHome="mobile-settled";
    return {url:location.href,navigations:performance.getEntriesByType("navigation").length};
  });
  await cold.setViewportSize({width:1280,height:900});
  await layout(cold,"home-cold-expired-desktop",1280);
  const record=cold.locator("main#main-content > section").first().locator('div[aria-live="polite"]')
    .filter({has:cold.locator('time[datetime="'+anchor+'"]')}).filter({visible:true});
  await record.getByText("Latest price recorded in FOODCAST:",{exact:false}).waitFor({state:"visible",timeout:35000});
  assert.equal(await record.count(),1);
  const recordedDate=record.locator('time[datetime="'+anchor+'"]');
  await recordedDate.waitFor({state:"visible"});assert.equal(await recordedDate.innerText(),anchor);
  await record.getByText("₱90.00 / kg",{exact:true}).waitFor({state:"visible"});
  assert.equal(await expiredQuote.count(),0,"resizing must not resurrect the expired forecast");
  assert.deepEqual(await cold.evaluate(()=>({url:location.href,navigations:performance.getEntriesByType("navigation").length,
    marker:window.__foodcastQaColdHome})),{...mounted,marker:"mobile-settled"},"same mounted Home after resize");
  observed.passed.push({route:"new-Home",coldAfterRollover:true,provedVersion:"dated-v2",mobileEmptyVisible:true,
    desktopRecorded:{date:anchor,price:90,unit:"kg"},sameMountedPage:true,stalePriceRendered:false});
  await cold.setViewportSize({width:390,height:840});
  await goto(cold,"/About");
  await assertAboutCards(cold, true);
  await layout(cold,"about-neutral");
  observed.passed.push({ route: "About", coldAfterRolloverCounts: true });
  assert.ok(observed.requestRoutes.Predict > 0 && observed.requestRoutes.Product > 0);
  assert.deepEqual(observed.errors, []);
  assert.equal(observed.blockedBrowser,0,"No page should need outbound requests");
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
  try { if (coldContext) await bounded(coldContext.close(), 8000, "cold Chromium close"); }
  catch (error) { recordCloseError(error); }
  try { if (edgeContext) await bounded(edgeContext.close(), 8000, "owned Chromium close"); }
  catch (error) { recordCloseError(error); }
  try { await paired.close(probeOwnedListener,isTargetRefused); }
  catch(error) { recordCloseError(error); }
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
  console.log("Owned fixture used no personal session; loopback closed: " + observed.loopbackClosed + "; evidence entries: " + observed.passed.length);
  console.log(JSON.stringify(observed));
  process.exit(process.exitCode ?? 0);
});
