import { expect, test } from "@playwright/test";

const ACCOUNTS = {
  alice: { username: "alice", password: "Alice123!" },
  bob: { username: "bob", password: "Bob123!" },
  admin: { username: "admin", password: "Admin123!" },
};

const BROWSER_NOISE = [
  // Chromium 在跨文档 View Transition 被重定向打断时抛出的内部提示，非应用错误。
  "Transition was aborted because of invalid state. ViewTransition opt-in disabled",
];

function trackErrors(page, { allow = () => false } = {}) {
  const errors = [];
  page.on("pageerror", (error) => {
    if (BROWSER_NOISE.some((text) => error.message.includes(text))) return;
    errors.push(`pageerror: ${error.message}`);
  });
  page.on("console", (message) => {
    if (message.type() !== "error") return;
    if (allow(message.text())) return;
    errors.push(`console: ${message.text()}`);
  });
  return errors;
}

async function login(page, key) {
  const account = ACCOUNTS[key];
  await page.goto("/login");
  await page.getByLabel("用户名").fill(account.username);
  await page.getByLabel("密码").fill(account.password);
  await Promise.all([
    page.waitForURL("**/dashboard"),
    page.getByRole("button", { name: "登录", exact: true }).click(),
  ]);
}

test("未登录访问概览会跳转到登录页", async ({ page }) => {
  const errors = trackErrors(page);
  const response = await page.goto("/dashboard");
  expect(response?.status()).toBe(200);
  await expect(page).toHaveURL(/\/login/);
  await expect(page.getByRole("heading", { name: "登录" })).toBeVisible();
  await expect(page.locator("[data-demo-login]")).toHaveCount(3);
  expect(errors).toEqual([]);
});

test("学生登录后看到学习概览与近期会话", async ({ page }) => {
  const errors = trackErrors(page);
  await login(page, "alice");
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(page.getByRole("heading", { name: "学习概览" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "最近会话" })).toBeVisible();
  await expect(page.locator(".record-list a").first()).toBeVisible();
  expect(errors).toEqual([]);
});

test("课程详情展示成员与课程会话", async ({ page }) => {
  const errors = trackErrors(page);
  await login(page, "alice");
  await page.goto("/courses");
  await expect(page.getByRole("heading", { name: "课程", exact: true })).toBeVisible();
  await page.goto("/courses/1");
  await expect(page.getByRole("heading", { name: "课程成员" })).toBeVisible();
  await expect(page.getByText("@alice").first()).toBeVisible();
  await expect(page.getByRole("heading", { name: "课程会话" })).toBeVisible();
  expect(errors).toEqual([]);
});

test("会话详情渲染消息，全局搜索返回结果", async ({ page }) => {
  const errors = trackErrors(page);
  await login(page, "alice");
  await page.goto("/conversations/7");
  await expect(page.locator(".msg").first()).toBeVisible();
  expect(await page.locator(".msg").count()).toBeGreaterThan(0);

  await page.keyboard.press("Control+k");
  const dialog = page.locator("dialog[open]");
  await expect(dialog).toBeVisible();
  await page.locator("[data-search-input]").fill("事务");
  await Promise.all([
    page.waitForURL(/\/search\?q=/),
    dialog.getByRole("button", { name: "搜索" }).click(),
  ]);
  await expect(page.getByRole("heading", { name: "全局搜索" })).toBeVisible();
  await expect(page.locator(".search-results a").first()).toBeVisible();
  expect(errors).toEqual([]);
});

test("会话列表用游标翻页且可返回上一页", async ({ page }) => {
  const errors = trackErrors(page);
  await login(page, "alice");
  await page.goto("/conversations");
  expect(await page.locator(".conv-card").count()).toBe(10);
  const firstTitle = await page.locator(".conv-card .conv-title").first().innerText();

  await page.locator('nav.pagination a[rel="next"]').click();
  await expect(page).toHaveURL(/[?&]after=/);
  expect(await page.locator(".conv-card").count()).toBe(10);
  expect(await page.locator(".conv-card .conv-title").first().innerText()).not.toBe(
    firstTitle,
  );

  await page.locator('nav.pagination a[rel="prev"]').click();
  await expect(page).toHaveURL(/[?&]before=/);
  expect(await page.locator(".conv-card .conv-title").first().innerText()).toBe(
    firstTitle,
  );
  expect(errors).toEqual([]);
});

test("粘贴对话可预览解析结果且不直接入库", async ({ page }) => {
  const errors = trackErrors(page);
  await login(page, "alice");
  await page.goto("/imports?mode=paste");
  await page.locator('textarea[name="text"]').fill(
    "我：MVCC 是什么？\n助手：多版本并发控制，读操作不会阻塞写操作。",
  );
  await Promise.all([
    page.waitForURL("**/imports/preview/**"),
    page.locator('form[action="/imports/paste"] button[type="submit"]').click(),
  ]);
  await expect(page.getByText("已解析 1 个会话")).toBeVisible();
  await expect(page.locator(".mini-stats")).toContainText("2");
  await expect(page.getByRole("button", { name: "确认导入所选会话" })).toBeVisible();
  expect(errors).toEqual([]);
});

test("复习页提供四档评分并推进下次到期", async ({ page }) => {
  const errors = trackErrors(page);
  await login(page, "alice");
  await page.goto("/reviews");
  const card = page.locator(".review-card").first();
  for (const label of ["重来", "困难", "良好", "容易"]) {
    await expect(card.getByRole("button", { name: label, exact: true })).toBeVisible();
  }
  await card.getByRole("button", { name: "良好", exact: true }).click();
  await expect(page.locator(".flash-success")).toContainText("已记录「良好」");
  await expect(page.locator(".flash-success")).toContainText("间隔");
  expect(errors).toEqual([]);
});

test("Text2SQL 示例查询返回表格结果", async ({ page }) => {
  const errors = trackErrors(page);
  await login(page, "alice");
  await page.goto("/text2sql");
  await page.locator("[data-example]").first().click();
  await Promise.all([
    page.waitForFunction(() => {
      const box = document.querySelector("#t2s-result");
      const meta = document.querySelector("#t2s-meta");
      return Boolean(box && !box.hidden && meta && meta.textContent.includes("行"));
    }),
    page.locator("#t2s-submit").click(),
  ]);
  await expect(page.locator("#t2s-sql")).toContainText("SELECT");
  expect(await page.locator("#t2s-table tbody tr").count()).toBeGreaterThan(0);
  expect(errors).toEqual([]);
});

test("只读成员访问编辑页得到 403 说明页", async ({ page }) => {
  const errors = trackErrors(page, { allow: (text) => text.includes("403") });
  await login(page, "bob");
  const response = await page.goto("/courses/1/edit");
  expect(response?.status()).toBe(403);
  await expect(page.locator(".error-code")).toHaveText("403");
  await expect(page.getByText("只读成员").first()).toBeVisible();
  expect(errors).toEqual([]);
});

test("管理员查看数据库观测并切换执行计划", async ({ page }) => {
  const errors = trackErrors(page);
  await login(page, "admin");
  await expect(page.getByRole("heading", { name: "系统概览" })).toBeVisible();
  await page.goto("/admin");
  await expect(page.getByRole("heading", { name: "用户与系统" })).toBeVisible();
  await page.goto("/admin/observability");
  await expect(page.getByRole("heading", { name: "数据库观测" })).toBeVisible();
  await page.selectOption('select[name="plan"]', "due_reviews");
  await Promise.all([
    page.waitForURL(/plan=due_reviews/),
    page.getByRole("button", { name: "查看计划" }).click(),
  ]);
  await expect(page.getByRole("heading", { name: "执行计划" })).toBeVisible();
  expect(errors).toEqual([]);
});

test("统计页可下载全量数据 zip", async ({ page }) => {
  const errors = trackErrors(page);
  await login(page, "alice");
  await page.goto("/stats");
  await expect(page.getByRole("heading", { name: "学习统计" })).toBeVisible();
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("link", { name: "导出全部数据（zip）" }).click(),
  ]);
  expect(download.suggestedFilename()).toMatch(
    /^learning-space-all-alice-\d{8}\.zip$/,
  );
  expect(errors).toEqual([]);
});

test("手机端布局无横向溢出且注册 manifest", async ({ browser }) => {
  const context = await browser.newContext({
    viewport: { width: 390, height: 844 },
    isMobile: true,
    hasTouch: true,
  });
  const page = await context.newPage();
  const errors = trackErrors(page);
  await login(page, "alice");
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(1);
  await expect(page.locator('link[rel="manifest"]')).toHaveCount(1);
  await expect(page.locator(".mobile-bar")).toBeVisible();
  expect(errors).toEqual([]);
  await context.close();
});

test("320px 视口下知识先修图不横向溢出", async ({ browser }) => {
  // 先修图卡片曾经用固定 320px 最小列宽，窄屏时把整页撑宽。
  const context = await browser.newContext({
    viewport: { width: 320, height: 720 },
    isMobile: true,
    hasTouch: true,
  });
  const page = await context.newPage();
  const errors = trackErrors(page);
  await login(page, "alice");
  await page.goto("/tags/graph");
  await expect(page.locator(".graph-grid")).toHaveCount(1);
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(1);
  expect(errors).toEqual([]);
  await context.close();
});

async function offlineDraftCount(page) {
  return page.evaluate(
    () =>
      new Promise((resolve, reject) => {
        const req = indexedDB.open("ls-offline", 2);
        req.onupgradeneeded = () => {
          const db = req.result;
          for (const name of ["conversations", "drafts", "outbox", "queue"]) {
            if (!db.objectStoreNames.contains(name)) {
              db.createObjectStore(name, { keyPath: "id" });
            }
          }
        };
        req.onerror = () => reject(req.error);
        req.onsuccess = () => {
          const db = req.result;
          const tx = db.transaction("drafts", "readonly");
          const count = tx.objectStore("drafts").count();
          count.onsuccess = () => {
            db.close();
            resolve(count.result);
          };
          count.onerror = () => reject(count.error);
        };
      }),
  );
}

async function putOfflineDraft(page, id) {
  await page.evaluate(
    (draftId) =>
      new Promise((resolve, reject) => {
        const req = indexedDB.open("ls-offline", 2);
        req.onupgradeneeded = () => {
          const db = req.result;
          for (const name of ["conversations", "drafts", "outbox", "queue"]) {
            if (!db.objectStoreNames.contains(name)) {
              db.createObjectStore(name, { keyPath: "id" });
            }
          }
        };
        req.onerror = () => reject(req.error);
        req.onsuccess = () => {
          const db = req.result;
          const tx = db.transaction("drafts", "readwrite");
          tx.objectStore("drafts").put({
            id: draftId,
            message_id: 1,
            kind: "note",
            content: "E2E 离线草稿",
            created_at: new Date().toISOString(),
          });
          tx.oncomplete = () => {
            db.close();
            resolve();
          };
          tx.onerror = () => reject(tx.error);
        };
      }),
    id,
  );
}

test("离线同步遇到 401 时保留草稿，成功后才删除", async ({ browser }) => {
  // Service Worker 的请求不经过 page.route；这个用例只验证页面同步逻辑。
  const context = await browser.newContext({ serviceWorkers: "block" });
  const page = await context.newPage();
  await login(page, "alice");
  await page.goto("/conversations/7");
  const draftId = `e2e-draft-${Date.now()}`;
  await putOfflineDraft(page, draftId);
  expect(await offlineDraftCount(page)).toBe(1);

  await page.route("**/api/annotations", (route) =>
    route.fulfill({
      status: 401,
      contentType: "application/json",
      body: JSON.stringify({ detail: "请先登录" }),
    }),
  );
  await page.reload();
  await expect(page.getByText("登录已失效，离线操作已保留").first()).toBeVisible();
  expect(await offlineDraftCount(page)).toBe(1);

  await page.unroute("**/api/annotations");
  await page.route("**/api/annotations", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ ok: true }),
    }),
  );
  await page.reload();
  await expect.poll(() => offlineDraftCount(page), { timeout: 5_000 }).toBe(0);
  await page.unroute("**/api/annotations");
  await context.close();
});

test("群组页可以创建群组并看到成员面板", async ({ page }) => {
  const errors = trackErrors(page);
  await login(page, "alice");
  await page.goto("/groups");
  await expect(page.getByRole("heading", { name: "创建群组" })).toBeVisible();

  const name = `E2E 小组 ${Date.now()}`;
  await page.locator('form[action="/groups"] input[name="name"]').fill(name);
  await Promise.all([
    page.waitForURL(/\/groups\/\d+/),
    page.getByRole("button", { name: "创建群组" }).click(),
  ]);
  await expect(page.getByRole("heading", { name: "成员" })).toBeVisible();
  await expect(page.getByText(name).first()).toBeVisible();
  await expect(page.getByRole("heading", { name: "组内掌握度" })).toBeVisible();
  expect(errors).toEqual([]);
});

test("群组讨论与群内 AI：成员可见、非成员进不来", async ({ browser }) => {
  const stamp = Date.now();
  const groupName = `E2E 讨论组 ${stamp}`;
  const postText = `主帖内容 ${stamp}`;
  const replyText = `回复内容 ${stamp}`;
  const aiTitle = `E2E AI 会话 ${stamp}`;
  const aiQuestion = `群里共享了什么 ${stamp}`;

  // --- alice：建群、拉 bob、发帖、开群内 AI 会话 ---
  const aliceContext = await browser.newContext();
  const alice = await aliceContext.newPage();
  const aliceErrors = trackErrors(alice);
  await login(alice, "alice");
  await alice.goto("/groups");
  await alice.locator('form[action="/groups"] input[name="name"]').fill(groupName);
  await Promise.all([
    alice.waitForURL(/\/groups\/\d+$/),
    alice.getByRole("button", { name: "创建群组" }).click(),
  ]);
  const groupUrl = alice.url();

  await expect(alice.getByRole("heading", { name: "群组讨论" })).toBeVisible();
  await expect(alice.getByRole("heading", { name: "群内 AI" })).toBeVisible();

  await alice.locator('form[action$="/members"] input[name="username"]').fill("bob");
  await Promise.all([
    alice.waitForURL(/\/groups\/\d+/),
    alice.getByRole("button", { name: "加入群组" }).click(),
  ]);
  await expect(alice.getByText("周博").first()).toBeVisible();

  await alice.locator('form[action$="/discussion"] textarea[name="content"]').fill(postText);
  await Promise.all([
    alice.waitForURL(/#discussion$/),
    alice.getByRole("button", { name: "发帖" }).click(),
  ]);
  await expect(alice.getByText(postText)).toBeVisible();
  await expect(alice.getByText("林晓").first()).toBeVisible();

  const thread = alice.locator(".discussion-note").filter({ hasText: postText }).first();
  await thread.locator('input[name="content"]').fill(replyText);
  await Promise.all([
    alice.waitForURL(/#discussion$/),
    thread.getByRole("button", { name: "回复" }).click(),
  ]);
  await expect(alice.getByText(replyText)).toBeVisible();

  await alice.locator('form[action$="/ai"] input[name="title"]').fill(aiTitle);
  await Promise.all([
    alice.waitForURL(/\/groups\/\d+\/ai\/\d+/),
    alice.getByRole("button", { name: "开一个 AI 会话" }).click(),
  ]);
  const aiUrl = alice.url();
  await alice.locator('form[action$="/message"] textarea[name="content"]').fill(aiQuestion);
  await Promise.all([
    alice.waitForURL(/\/groups\/\d+\/ai\/\d+/),
    alice.getByRole("button", { name: "发送到群组" }).click(),
  ]);
  await expect(alice.getByText(aiQuestion)).toBeVisible();
  await expect(alice.locator(".chat-log")).toContainText("AI");
  expect(aliceErrors).toEqual([]);
  await aliceContext.close();

  // --- bob：看得到讨论与 AI 问答，也能回帖 ---
  const bobContext = await browser.newContext();
  const bob = await bobContext.newPage();
  const bobErrors = trackErrors(bob);
  await login(bob, "bob");
  await bob.goto(groupUrl);
  await expect(bob.getByText(postText)).toBeVisible();
  await expect(bob.getByText(replyText)).toBeVisible();
  await bob.goto(aiUrl);
  await expect(bob.getByText(aiQuestion)).toBeVisible();
  expect(bobErrors).toEqual([]);
  await bobContext.close();

  // --- admin：非成员，看不到群组内容 ---
  const adminContext = await browser.newContext();
  const admin = await adminContext.newPage();
  await login(admin, "admin");
  const response = await admin.goto(groupUrl);
  const body = await admin.content();
  const blocked = response === null || response.status() >= 400 || !body.includes(postText);
  expect(blocked, "非成员不应看到群组讨论内容").toBe(true);
  await adminContext.close();
});

test("会话页可以手动关联知识点", async ({ page }) => {
  const errors = trackErrors(page);
  await login(page, "alice");
  await page.goto("/conversations/7");
  await expect(page.getByRole("heading", { name: "本会话知识点" })).toBeVisible();

  const name = `E2E 知识点 ${Date.now()}`;
  await page
    .locator('form[action="/conversations/7/knowledge-points"] input[name="name"]')
    .fill(name);
  await page.getByRole("button", { name: "新建并关联" }).click();
  await expect(page.getByText(name).first()).toBeVisible();
  expect(errors).toEqual([]);
});
