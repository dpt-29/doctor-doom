// --viewer kiểm tra OHIF chỉ đọc. --seeded có ghi, chỉ dùng trên PACS demo cách ly.
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright");
const base = "http://localhost:3000/";
const seeded = process.argv.includes("--seeded");
const captures = process.env.LUNGASSIST_CAPTURES;
const capture = async (page, name) => {
  if (captures) await page.screenshot({ path: path.join(captures, name + ".png"), fullPage: true });
};

async function checkMock(page) {
  const calls = [];
  const record = request => { if (request.url().includes("/api/")) calls.push(request.url()); };
  page.on("request", record);
  await page.goto(base + "?mock=1");
  await page.locator(".identity").first().waitFor();
  assert.equal(await page.locator(".identity").count(), 4);
  assert.equal(await page.locator("progress").getAttribute("value"), "3");
  await page.locator(".identity").first().click();
  assert.equal(await page.locator(".findings tbody tr").count(), 2);
  assert.equal(await page.locator("#ai-toggle:visible,.reanalyze,.review button").count(), 0);
  await capture(page, "dashboard-mock");
  await page.setViewportSize({width: 390, height: 844});
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await capture(page, "dashboard-mobile");
  await page.setViewportSize({width: 1440, height: 960});
  await page.fill("#search", "CT-002");
  assert.equal(await page.locator(".identity").count(), 1);
  await page.fill("#search", "");
  await page.selectOption("#status", "RETRY");
  assert(await page.locator("#empty").isVisible());
  await page.selectOption("#status", "");
  assert(await page.locator(".findings").isVisible());
  await page.click('[data-page="audit"]');
  await page.waitForSelector("#events tr");
  await page.click('[data-page="performance"]');
  await page.waitForSelector(".chart");
  assert.equal(await page.locator(".track").count(), 5);
  assert.deepEqual(calls, []);
  page.off("request", record);
  console.log("PASS mock, mobile, filters and read-only mode");
}

async function checkDegraded(page) {
  await page.route("**/api/system/status", r => r.fulfill({json:{enabled:true,redis_ok:false,orthanc_ok:true}}));
  await page.route("**/api/studies", r => r.fulfill({json:{studies:[]}}));
  await page.goto(base);
  await page.waitForSelector("#warning");
  assert(await page.isDisabled("#ai-toggle"));
  assert.equal(await page.innerText("#ai-label"), "AI chưa rõ");
  await page.unroute("**/api/studies");
  await page.route("**/api/studies", r => r.fulfill({status:502}));
  await page.click("#refresh");
  await page.waitForSelector('#warning a[href="?mock=1"]');
  await page.unroute("**/api/studies");
  await page.unroute("**/api/system/status");
  console.log("PASS Redis and API offline handling");
}

async function checkSeed(page) {
  await page.goto(base);
  await page.waitForSelector("#ai-toggle:enabled");
  assert.equal(await page.getAttribute("#ai-toggle", "aria-checked"), "true");
  const studies = (await (await page.request.get(base + "api/studies")).json()).studies;
  assert(studies.length && studies.every(s => /^(SEED-CT-|BENCH-)/.test(s.patient_id)),
    "Chỉ kiểm thử ghi trong môi trường riêng với dữ liệu tổng hợp.");
  await page.click("#pause");
  assert.equal(await page.innerText("#pause"), "Tiếp tục");
  await page.click("#pause");
  const target = page.locator(".identity").filter({hasText:"SEED-CT-OK"}).first();
  await target.click();
  await page.waitForSelector(".review button:enabled");
  await capture(page, "dashboard-live");
  const btn = page.locator(".review button").first();
  for (const index of [0, 1]) {
    const action = page.locator(".review button").nth(index);
    await action.click();
    await page.waitForSelector(".review button:nth-child(" + (index+1) + ")[aria-pressed=true]");
  }
  assert.equal(await btn.getAttribute("aria-pressed"), "false");
  await page.click("#ai-toggle");
  try {
    await page.waitForSelector('#ai-toggle[aria-checked="false"]:enabled');
    assert(await page.locator(".reanalyze").first().isDisabled());
  } finally {
    await page.request.post(base + "api/system/toggle", {data:{enabled:true}});
    await page.click("#refresh");
    await page.waitForSelector('#ai-toggle[aria-checked="true"]:enabled');
  }
  const row = page.locator("#rows > tr").filter({hasText:"SEED-CT-PAUSED"}).first();
  const [sent] = await Promise.all([
    page.waitForResponse(r => r.url().endsWith("/analyze") && r.request().method() === "POST"),
    row.locator(".reanalyze").click(),
  ]);
  const task = await sent.json();
  assert(sent.ok() && task.task_id);
  const result = await page.waitForResponse(async r => {
    if (!r.url().endsWith("/api/studies") || !r.ok()) return false;
    const { studies } = await r.json();
    return studies.some(s => s.run_id === task.task_id && ["COMPLETED", "SKIPPED", "FAILED"].includes(s.status));
  }, {timeout:90000});
  const latest = (await result.json()).studies.find(s => s.run_id === task.task_id);
  assert.equal(latest.status, "COMPLETED", latest.reason);
  assert.equal(latest.findings.length, 2);
  assert.deepEqual(latest.review, {});
  await row.locator(".completed").waitFor({timeout:90000});
  assert(await page.locator(".findings").isVisible());
  await page.click('[data-page="audit"]');
  await page.waitForSelector("#events .reviewed");
  await page.click('[data-page="performance"]');
  await page.waitForSelector(".track");
  await capture(page, "performance");
  await page.click('[data-page="studies"]');
  const href = await page.locator("#rows > tr").filter({has:page.locator(".identity",{hasText:"SEED-CT-OK"})})
    .first().locator(".open").getAttribute("href");
  console.log("PASS live review, toggle, reanalysis, audit, performance");
  return href;
}

async function checkViewer(page, href, mode) {
  const prefix = mode === "viewer" ? "ohif" : "ohif-" + mode;
  await page.goto(href);
  await page.getByText("SR", {exact:true}).first().waitFor();
  await page.getByText("Skip all", {exact:true}).first().click({timeout:2500}).catch(() => {});
  await page.getByText("Confirm and hide", {exact:true}).first().click({timeout:1500}).catch(() => {});
  const sr = await page.evaluate(() => {
    const set = window.services.displaySetService.getActiveDisplaySets()
      .find(item => item.Modality === "SR" && Number(item.SeriesNumber) === 902);
    return { handler: set?.SOPClassHandlerId, series: set?.SeriesInstanceUID };
  });
  assert.match(sr.handler, /\.dicom-sr-3d$/, mode + " must support SR 902");
  await page.getByText("SEG",{exact:true}).first().dblclick();
  await page.getByText("Yes",{exact:true}).first().click();
  await page.waitForFunction(() => !document.body.innerText.includes("Do you want to open this Segmentation?"));
  await page.waitForTimeout(1000);
  await capture(page, prefix + "-seg");
  await page.getByText("SR",{exact:true}).first().dblclick();
  const report = page.frameLocator('iframe[title*="SR"]');
  await report.locator("#reports section").first().waitFor();
  const source = new URL(await page.locator('iframe[title*="SR"]').getAttribute("src"), href);
  assert.equal(source.searchParams.get("study"), new URL(href).searchParams.get("StudyInstanceUIDs"));
  assert.equal(source.searchParams.get("series"), sr.series);
  assert.equal(await report.locator("#reports section").count(), 2);
  assert.match(await report.locator("#reports").innerText(), /8.4 mm/);
  assert.equal(await page.getByText("Show Details", {exact:true}).count(), 0);
  await capture(page, prefix + "-sr");
  console.log("PASS " + mode + ", SEG 901 and embedded SR 902");
}

(async () => {
  const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || "chrome",
    headless:true, args:["--enable-unsafe-swiftshader"] });
  try {
    const page = await browser.newPage({viewport:{width:1440,height:960}});
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    page.setDefaultTimeout(18000);
    const conf = await page.request.get(base + "nginx.conf");
    assert.equal(conf.status(), 404);
    const config = await page.request.get(base + "config.js");
    assert.match(config.headers()["cache-control"], /no-store/);
    await checkMock(page);
    await checkDegraded(page);
    if (seeded || process.argv.includes("--viewer")) {
      const href = seeded ? await checkSeed(page) :
        (await (await page.request.get(base + "api/studies")).json()).studies
          .find(s => s.patient_id === "SEED-CT-OK")?.ohif_url;
      assert(href, "Missing SEED-CT-OK study");
      for (const mode of ["segmentation", "viewer"]) {
        const dest = new URL(href);
        dest.pathname = "/" + mode;
        await checkViewer(page, dest.href, mode);
      }
    }
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
