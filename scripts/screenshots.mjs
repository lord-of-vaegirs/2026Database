import { chromium } from "playwright";
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

const BASE = process.env.BASE_URL || "http://127.0.0.1:8000";
const OUT = path.resolve("docs", "screenshots");
const RECORD = process.argv.includes("--record");
const VIEWPORT = { width: 1440, height: 950 };

const ACCOUNTS = {
  alice: { username: "alice", password: "Alice123!" },
  bob: { username: "bob", password: "Bob123!" },
  admin: { username: "admin", password: "Admin123!" },
};

fs.mkdirSync(OUT, { recursive: true });

const problems = [];

// Chromium 在跨文档 View Transition 被重定向打断时抛出的内部提示，非应用错误
//（与 tests/e2e/app.spec.mjs 的 BROWSER_NOISE 同一份判断）。
const BROWSER_NOISE = [
  "Transition was aborted because of invalid state. ViewTransition opt-in disabled",
];

function watch(page, label, ignoreConsole) {
  page.on("console", (message) => {
    if (message.type() === "error") {
      if (ignoreConsole && ignoreConsole(message.text())) return;
      const where = message.location()?.url;
      problems.push(`${label} console: ${message.text()}${where ? ` (${where})` : ""}`);
    }
  });
  page.on("pageerror", (error) => {
    if (BROWSER_NOISE.some((text) => error.message.includes(text))) return;
    problems.push(`${label} pageerror: ${error.message}`);
  });
}

async function settle(page) {
  await page.waitForLoadState("networkidle");
  await page.evaluate(() => document.fonts.ready);
  await page.waitForTimeout(120);
}

async function shot(page, name, options = {}) {
  await settle(page);
  const file = path.join(OUT, name);
  await page.screenshot({ path: file, fullPage: true, animations: "disabled", ...options });
  console.log(`  ✓ ${name}`);
}

async function login(browser, key, watchOptions = {}) {
  const account = ACCOUNTS[key];
  if (!account) throw new Error(`未知账号 ${key}`);
  const context = await browser.newContext({ viewport: VIEWPORT, deviceScaleFactor: 1 });
  const page = await context.newPage();
  watch(page, key, watchOptions.ignoreConsole);
  await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  await page.fill('input[name="username"]', account.username);
  await page.fill('input[name="password"]', account.password);
  await Promise.all([
    page.waitForURL("**/dashboard"),
    page.click('button[type="submit"]'),
  ]);
  await settle(page);
  return { context, page };
}

async function run() {
  fs.mkdirSync(OUT, { recursive: true });
  const browser = await chromium.launch();

  try {
    // 未登录：登录页
    const anon = await browser.newContext({ viewport: VIEWPORT, deviceScaleFactor: 1 });
    const loginPage = await anon.newPage();
    watch(loginPage, "anonymous");
    await loginPage.goto(`${BASE}/login`, { waitUntil: "networkidle" });
    await shot(loginPage, "00-login.png");
    await anon.close();

    // 手机端先跑，避免桌面端上传预览批次污染“最近导入”截图。
    await mobilePass(browser);

    // alice：主流程
    const { context: aliceCtx, page: alice } = await login(browser, "alice");
    await shot(alice, "01-dashboard.png");

    await alice.goto(`${BASE}/courses`, { waitUntil: "networkidle" });
    await shot(alice, "02-courses.png");

    await alice.goto(`${BASE}/courses/1`, { waitUntil: "networkidle" });
    await shot(alice, "03-course-detail.png");

    await alice.goto(`${BASE}/conversations`, { waitUntil: "networkidle" });
    await shot(alice, "04-conversations.png");

    await alice.goto(`${BASE}/conversations/7`, { waitUntil: "networkidle" });
    await shot(alice, "05-conversation-detail.png");

    await alice.goto(`${BASE}/tags`, { waitUntil: "networkidle" });
    await shot(alice, "06-tags.png");

    await alice.goto(`${BASE}/tokens`, { waitUntil: "networkidle" });
    await alice.fill('input[name="name"]', "MCP 客户端");
    await alice.check('input[name="allow_annotate"]');
    await alice.click('form[action="/tokens"] button[type="submit"]');
    await alice.waitForSelector(".token-reveal");
    await alice.goto(`${BASE}/tokens`, { waitUntil: "networkidle" });
    await shot(alice, "22-tokens.png");

    await alice.goto(`${BASE}/search?q=${encodeURIComponent("事务")}`, { waitUntil: "networkidle" });
    await shot(alice, "23-search.png");

    await alice.goto(`${BASE}/dashboard`, { waitUntil: "networkidle" });
    await alice.keyboard.press("Control+k");
    await alice.waitForSelector("dialog[open]");
    await alice.fill("[data-search-input]", "事务");
    await alice.waitForTimeout(180);
    await shot(alice, "23b-search-dialog.png", { fullPage: false });

    await alice.goto(`${BASE}/imports`, { waitUntil: "networkidle" });
    await shot(alice, "07-imports.png");

    await alice.goto(`${BASE}/imports?mode=paste`, { waitUntil: "networkidle" });
    await shot(alice, "20-import-paste.png");

    await alice.goto(`${BASE}/inbox`, { waitUntil: "networkidle" });
    await shot(alice, "17-inbox.png");

    await alice.goto(`${BASE}/share`, { waitUntil: "networkidle" });
    await shot(alice, "18-share.png");

    await alice.goto(`${BASE}/imports/result/1`, { waitUntil: "networkidle" });
    await shot(alice, "19-import-result.png");

    // 上传样例 → 预览页；确认前不写入会话/消息
    await alice.goto(`${BASE}/imports`, { waitUntil: "networkidle" });
    await alice.setInputFiles('input[type="file"]', path.resolve("data", "samples", "qoder_ml.json"));
    await Promise.all([
      alice.waitForURL("**/imports/preview/**"),
      alice.click('form[action="/imports/preview"] button[type="submit"]'),
    ]);
    await shot(alice, "08-import-preview.png");

    // 平台原生导出：DeepSeek Markdown → 统一格式预览
    await alice.goto(`${BASE}/imports`, { waitUntil: "networkidle" });
    await alice.setInputFiles('input[type="file"]', path.resolve("data", "samples", "deepseek_export.md"));
    await Promise.all([
      alice.waitForURL("**/imports/preview/**"),
      alice.click('form[action="/imports/preview"] button[type="submit"]'),
    ]);
    await shot(alice, "26-platform-import.png");

    await alice.goto(`${BASE}/annotations`, { waitUntil: "networkidle" });
    await shot(alice, "09-annotations.png");

    await alice.goto(`${BASE}/reviews`, { waitUntil: "networkidle" });
    await shot(alice, "10-reviews.png");
    await alice.locator(".review-heatmap").screenshot({
      path: path.join(OUT, "10b-review-heatmap.png"),
      animations: "disabled",
    });
    console.log("  ✓ 10b-review-heatmap.png");

    await alice.goto(`${BASE}/conversations/7`, { waitUntil: "networkidle" });
    await alice.click("[data-offline-save]");
    await alice.waitForFunction(() =>
      String(document.querySelector("[data-offline-save]").textContent).includes("已保存")
    );
    await alice.goto(`${BASE}/offline`, { waitUntil: "networkidle" });
    await alice.waitForSelector("#list .item");
    await shot(alice, "24-offline-saved.png");
    await alice.click("#list .item");
    await alice.waitForSelector("#reader:not([hidden])");
    await shot(alice, "24b-offline-reader.png");
    await alice.click("#back");
    await alice.click("#tab-reviews");
    await alice.waitForSelector("#review-view:not([hidden])");
    await shot(alice, "25-offline-review.png", { fullPage: false });

    await alice.goto(`${BASE}/stats`, { waitUntil: "networkidle" });
    await shot(alice, "11-stats.png");

    await alice.goto(`${BASE}/text2sql`, { waitUntil: "networkidle" });
    await shot(alice, "12-text2sql.png");

    const chip = alice.locator("[data-example]").first();
    await chip.click();
    await Promise.all([
      alice.waitForFunction(() => {
        const meta = document.querySelector("#t2s-meta");
        const box = document.querySelector("#t2s-result");
        return box && !box.hidden && meta && meta.textContent.includes("行");
      }),
      alice.click("#t2s-submit"),
    ]);
    await shot(alice, "13-text2sql-result.png");
    await aliceCtx.close();

    // admin：仅聚合数据
    const { context: adminCtx, page: admin } = await login(browser, "admin");
    await shot(admin, "14-admin.png");
    await admin.goto(`${BASE}/admin`, { waitUntil: "networkidle" });
    await shot(admin, "14b-admin-audit.png");

    await admin.goto(`${BASE}/admin/observability`, { waitUntil: "networkidle" });
    await admin.selectOption('select[name="plan"]', "due_reviews");
    await Promise.all([
      admin.waitForURL(/plan=due_reviews/),
      admin.locator('form[action="/admin/observability"] button[type="submit"]').click(),
    ]);
    await shot(admin, "28-observability.png");
    await adminCtx.close();

    await adminMobilePass(browser);

    await groupPass(browser);

    // bob：viewer 越权被拒（DB 课程为 viewer）；403 资源错误是预期行为
    const { context: bobCtx, page: bob } = await login(browser, "bob", {
      ignoreConsole: (text) => text.includes("403 (Forbidden)"),
    });
    const response = await bob.goto(`${BASE}/courses/1/edit`, { waitUntil: "networkidle" });
    await shot(bob, "15-permission-denied.png");
    if (!response || response.status() !== 403) {
      problems.push(`bob 越权页状态码异常：${response ? response.status() : "无响应"}`);
    }
    await bobCtx.close();

    // E-R 图：SVG → PNG，便于直接插入报告
    const erContext = await browser.newContext({
      viewport: { width: 1480, height: 1250 },
      deviceScaleFactor: 1,
    });
    const erPage = await erContext.newPage();
    watch(erPage, "er");
    await erPage.goto(pathToFileURL(path.resolve("docs", "er-chen.svg")).href);
    await erPage.waitForTimeout(300);
    await erPage.locator("svg").screenshot({
      path: path.join(OUT, "16-er-chen.png"),
      timeout: 90000,
    });
    console.log("  ✓ 16-er-chen.png");
    await erContext.close();

    if (RECORD) await recordTour(browser);
  } finally {
    await browser.close();
  }

  if (problems.length) {
    console.error("\n发现前端错误：");
    for (const item of problems) console.error(`  - ${item}`);
    process.exitCode = 1;
  } else {
    console.log("\n全部页面截图完成，控制台无报错。");
  }
}

async function groupPass(browser) {
  // 群组共享、组内讨论与群内 AI：组长建群拉人发帖提问，组员可见，非成员被拒。
  const GROUP_NAME = "数据库期末复习组";
  const POST_TEXT = "本章复习范围：把练习里出错的题按知识点归类，各自贴一条。";
  const REPLY_TEXT = "我在「并发控制」上的两题都错了，明天整理成卡片。";
  const AI_TITLE = "期末复习答疑";
  const AI_QUESTION = "按群组共享的内容，这次复习的重点是什么？请说明理由。";
  const AI_QUESTION_MEMBER = "补充一个：事务隔离级别这块，群里的资料里有相关讨论吗？";

  const { context: aliceCtx, page: alice } = await login(browser, "alice");
  await alice.goto(`${BASE}/groups`, { waitUntil: "networkidle" });
  await shot(alice, "29-groups.png");

  // 同名群存在就复用，避免重复跑时堆出一串群组
  const existing = alice.locator(`a.record-title:has-text("${GROUP_NAME}")`).first();
  if (await existing.count()) {
    await existing.click();
  } else {
    await alice.fill('form[action="/groups"] input[name="name"]', GROUP_NAME);
    await alice.fill('form[action="/groups"] input[name="description"]', "示例群组：共享课程与组内讨论");
    await Promise.all([
      alice.waitForURL(/\/groups\/\d+/),
      alice.click('form[action="/groups"] button[type="submit"]'),
    ]);
  }
  await alice.waitForURL(/\/groups\/\d+/);
  const groupUrl = alice.url();
  const groupId = groupUrl.match(/\/groups\/(\d+)/)[1];

  const membersPanel = alice.locator("section.panel", { hasText: "成员" }).first();
  if (!(await membersPanel.innerText()).includes("周博")) {
    const memberForm = alice.locator(`form[action="/groups/${groupId}/members"]`);
    await memberForm.locator('input[name="username"]').fill("bob");
    await Promise.all([
      alice.waitForURL(/\/groups\/\d+/),
      memberForm.locator('button[type="submit"]').click(),
    ]);
  }

  const courseForm = alice.locator(`form[action="/groups/${groupId}/shares/course"]`);
  if (await courseForm.locator("option").count()) {
    await courseForm.locator("select").selectOption({ index: 0 });
    await Promise.all([
      alice.waitForURL(/\/groups\/\d+/),
      courseForm.locator('button[type="submit"]').click(),
    ]);
  }

  if (!(await alice.locator(".discussion-note", { hasText: POST_TEXT }).count())) {
    await alice.fill(`form[action="/groups/${groupId}/discussion"] textarea[name="content"]`, POST_TEXT);
    await Promise.all([
      alice.waitForURL(/\/groups\/\d+/),
      alice.locator(`form[action="/groups/${groupId}/discussion"] button[type="submit"]`).click(),
    ]);
  }

  // 组员回帖，截图才能体现“多人讨论”
  const { context: bobCtx, page: bob } = await login(browser, "bob");
  await bob.goto(`${groupUrl}#discussion`, { waitUntil: "networkidle" });
  const thread = bob.locator(".discussion-note").filter({ hasText: POST_TEXT }).first();
  if (!(await thread.locator(".discussion-note.is-reply", { hasText: REPLY_TEXT }).count())) {
    await thread.locator('form.discussion-reply input[name="content"]').fill(REPLY_TEXT);
    await Promise.all([
      bob.waitForURL(/\/groups\/\d+/),
      thread.locator('form.discussion-reply button[type="submit"]').click(),
    ]);
  }

  // 群内 AI：开一个会话并提问
  await alice.goto(`${groupUrl}#ai`, { waitUntil: "networkidle" });
  const aiLink = alice.locator("#ai a.record-title").first();
  if (await aiLink.count()) {
    await Promise.all([alice.waitForURL(/\/groups\/\d+\/ai\/\d+/), aiLink.click()]);
  } else {
    await alice.fill(`form[action="/groups/${groupId}/ai"] input[name="title"]`, AI_TITLE);
    await Promise.all([
      alice.waitForURL(/\/groups\/\d+\/ai\/\d+/),
      alice.locator(`form[action="/groups/${groupId}/ai"] button[type="submit"]`).click(),
    ]);
  }
  const aiUrl = alice.url();
  const askedAlready = await alice.locator(".chat-log").innerText().catch(() => "");
  if (!askedAlready.includes(AI_QUESTION)) {
    await alice.fill('form[action$="/message"] textarea[name="content"]', AI_QUESTION);
    await Promise.all([
      alice.waitForURL(/\/groups\/\d+\/ai\/\d+/),
      alice.click('form[action$="/message"] button[type="submit"]'),
    ]);
  }

  await shot(alice, "30-group-detail.png");
  await alice.goto(aiUrl, { waitUntil: "networkidle" });
  await shot(alice, "31-group-ai.png");

  // 组员视角：讨论面板里能看到组长的帖和自己的回复
  await bob.goto(`${groupUrl}#discussion`, { waitUntil: "networkidle" });
  await settle(bob);
  await bob.locator("#discussion").screenshot({
    path: path.join(OUT, "32-group-discussion-member.png"),
    animations: "disabled",
  });
  console.log("  ✓ 32-group-discussion-member.png");

  // 组员在自己的 AI 会话里追加提问：同一个会话里两条提问 + 两条回答，
  // 证明问答对整个群组可见，而不是各问各的。
  await bob.goto(aiUrl, { waitUntil: "networkidle" });
  const bobAsked = await bob.locator(".chat-log").innerText().catch(() => "");
  if (!bobAsked.includes(AI_QUESTION_MEMBER)) {
    await bob.fill('form[action$="/message"] textarea[name="content"]', AI_QUESTION_MEMBER);
    await Promise.all([
      bob.waitForURL(/\/groups\/\d+\/ai\/\d+/),
      bob.click('form[action$="/message"] button[type="submit"]'),
    ]);
  }
  await shot(bob, "33-group-ai-member.png");
  await bobCtx.close();
  await aliceCtx.close();

  // 非成员（admin）访问群组页被拒
  const { context: adminCtx, page: admin } = await login(browser, "admin", {
    ignoreConsole: (text) => text.includes("403 (Forbidden)"),
  });
  const response = await admin.goto(groupUrl, { waitUntil: "networkidle" });
  await shot(admin, "34-group-forbidden.png");
  if (!response || response.status() !== 403) {
    problems.push(`非成员访问群组应为 403，实际 ${response ? response.status() : "无响应"}`);
  }
  await adminCtx.close();
}

async function mobilePass(browser) {
  const dir = path.join(OUT, "mobile");
  fs.mkdirSync(dir, { recursive: true });

  const context = await browser.newContext({
    viewport: { width: 390, height: 844 },
    deviceScaleFactor: 2,
    isMobile: true,
    hasTouch: true,
  });
  const page = await context.newPage();
  watch(page, "mobile");

  const mobileShot = async (name, options = {}) => {
    await settle(page);
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth
    );
    if (overflow > 1) problems.push(`mobile/${name} 横向溢出 ${overflow}px`);
    await page.screenshot({
      path: path.join(dir, name),
      fullPage: true,
      animations: "disabled",
      ...options,
    });
    console.log(`  ✓ mobile/${name}`);
  };

  await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  await mobileShot("00-login.png");

  await page.fill('input[name="username"]', ACCOUNTS.alice.username);
  await page.fill('input[name="password"]', ACCOUNTS.alice.password);
  await Promise.all([
    page.waitForURL("**/dashboard"),
    page.click('button[type="submit"]'),
  ]);

  await mobileShot("01-dashboard.png");

  await page.goto(`${BASE}/conversations`, { waitUntil: "networkidle" });
  await mobileShot("02-conversations.png");

  await page.goto(`${BASE}/courses/1`, { waitUntil: "networkidle" });
  await mobileShot("03-course-detail.png");

  await page.goto(`${BASE}/conversations/7`, { waitUntil: "networkidle" });
  await mobileShot("04-reading.png");

  await page.goto(`${BASE}/imports`, { waitUntil: "networkidle" });
  await mobileShot("05-imports.png");

  await page.goto(`${BASE}/inbox`, { waitUntil: "networkidle" });
  await mobileShot("08-inbox.png");

  await page.goto(`${BASE}/share`, { waitUntil: "networkidle" });
  await mobileShot("09-share.png");

  await page.goto(`${BASE}/reviews`, { waitUntil: "networkidle" });
  await mobileShot("06-reviews.png");

  await page.goto(`${BASE}/dashboard`, { waitUntil: "networkidle" });
  await page.click(".mobile-bar [data-nav-toggle]");
  await page.waitForTimeout(260);
  await page.screenshot({
    path: path.join(dir, "07-drawer.png"),
    fullPage: false,
    animations: "disabled",
  });
  console.log("  ✓ mobile/07-drawer.png");

  const manifestLinked = await page.evaluate(
    () => Boolean(document.querySelector('link[rel="manifest"]'))
  );
  if (!manifestLinked) problems.push("mobile: 页面缺少 manifest 链接");

  let swReady = false;
  try {
    await page.waitForFunction(
      async () => Boolean(await navigator.serviceWorker.getRegistration()),
      undefined,
      { timeout: 5000 }
    );
    swReady = true;
  } catch {
    swReady = false;
  }
  if (!swReady) problems.push("mobile: Service Worker 未注册（需 localhost 或 HTTPS）");

  await context.close();
}

async function adminMobilePass(browser) {
  const context = await browser.newContext({
    viewport: { width: 390, height: 844 },
    deviceScaleFactor: 2,
    isMobile: true,
    hasTouch: true,
  });
  const page = await context.newPage();
  watch(page, "admin-mobile");
  await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  await page.fill('input[name="username"]', ACCOUNTS.admin.username);
  await page.fill('input[name="password"]', ACCOUNTS.admin.password);
  await Promise.all([
    page.waitForURL("**/dashboard"),
    page.click('button[type="submit"]'),
  ]);
  await page.goto(`${BASE}/admin/observability`, { waitUntil: "networkidle" });
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth
  );
  if (overflow > 1) problems.push(`admin-mobile/observability 横向溢出 ${overflow}px`);
  await page.screenshot({
    path: path.join(OUT, "28b-observability-mobile.png"),
    fullPage: true,
    animations: "disabled",
  });
  console.log("  ✓ 28b-observability-mobile.png");
  await context.close();
}

async function recordTour(browser) {
  const videoDir = path.resolve("docs", "video-tmp");
  fs.mkdirSync(videoDir, { recursive: true });
  const context = await browser.newContext({
    viewport: { width: 1280, height: 720 },
    recordVideo: { dir: videoDir, size: { width: 1280, height: 720 } },
  });
  const page = await context.newPage();
  watch(page, "record");
  await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  await page.waitForTimeout(800);
  await page.fill('input[name="username"]', ACCOUNTS.alice.username);
  await page.fill('input[name="password"]', ACCOUNTS.alice.password);
  await page.click('button[type="submit"]');
  await page.waitForURL("**/dashboard");
  const stops = [
    "/dashboard",
    "/inbox",
    "/share",
    "/courses",
    "/conversations",
    "/conversations/7",
    "/imports",
    "/annotations",
    "/stats",
    "/text2sql",
  ];
  for (const stop of stops) {
    await page.goto(BASE + stop, { waitUntil: "networkidle" });
    await page.waitForTimeout(900);
  }
  const video = page.video();
  await context.close();
  if (video) {
    const raw = await video.path();
    const target = path.resolve("docs", "demo.webm");
    fs.copyFileSync(raw, target);
    fs.rmSync(videoDir, { recursive: true, force: true });
    console.log(`  ✓ docs/demo.webm`);
  }
}

run().catch((error) => {
  console.error(error);
  process.exit(1);
});
