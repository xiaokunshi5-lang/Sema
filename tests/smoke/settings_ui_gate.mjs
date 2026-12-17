import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";
import { resolveBrowser } from "./smoke_browser.mjs";
import { verifyInterfaceLayout } from "./interface_locale_ui.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, "..", "..");
const require = createRequire(path.join(root, "frontend", "package.json"));
const { chromium } = require("playwright-core");

const baseUrl = process.argv[2];
const outputDir = process.argv[3] || path.join(root, ".tmp", "r07-artifacts");
if (!baseUrl) throw new Error("base url is required");
const executablePath = resolveBrowser(chromium);
const smokeAccountSession = {
  authenticated: true,
  account: { id: "smoke", username: "smoke", display_name: "Smoke Account" },
  credential: {
    assigned: true,
    key_mask: "sk-smoke****0000",
    credential_version: "smoke",
  },
  session_expires_at: "2099-01-01T00:00:00Z",
  offline: false,
  needs_setup: false,
};

fs.mkdirSync(outputDir, { recursive: true });

const browser = await chromium.launch({
  executablePath,
  headless: true,
  args: ["--no-sandbox"],
});

const results = [];
const consoleErrors = [];

try {
  for (const viewport of [
    { name: "desktop", width: 1440, height: 900 },
    { name: "tablet", width: 768, height: 640 },
    { name: "native-settings-min", width: 820, height: 580, native: true },
  ]) {
    const page = await browser.newPage({ viewport, locale: "zh-CN" });
    if (viewport.native) {
      await page.addInitScript(
        ({ baseUrl }) => {
          window.__TAURI_INTERNALS__ = {
            invoke: async (command) => {
              if (command === "get_backend_endpoint") {
                const endpoint = new URL(baseUrl);
                return {
                  host: endpoint.hostname,
                  port: Number(endpoint.port),
                  baseUrl: endpoint.origin,
                  wsBaseUrl: `ws://${endpoint.host}`,
                  pid: 42,
                };
              }
              return true;
            },
          };
        },
        { baseUrl },
      );
    }
    page.on("pageerror", (error) => consoleErrors.push(`${viewport.name}: ${error.message}`));
    page.on("console", (message) => {
      const location = message.location().url || "";
      if (
        message.type() === "error" &&
        !message.text().includes("favicon") &&
        !location.includes("favicon")
      ) {
        consoleErrors.push(`${viewport.name}: ${message.text()} (${location})`);
      }
    });
    await page.route("**/api/account/session*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(smokeAccountSession),
      }),
    );

    await page.goto(`${baseUrl}/settings`, { waitUntil: "networkidle" });
    await page.locator(".settings-shell").waitFor();

    const realtimeSwitch = page.getByRole("switch", { name: "实时翻译" });
    if ((await realtimeSwitch.count()) !== 1) {
      throw new Error(`${viewport.name}: expected exactly one realtime switch`);
    }
    const switchBox = await realtimeSwitch.boundingBox();
    if (!switchBox || switchBox.width < 44 || switchBox.height < 26) {
      throw new Error(
        `${viewport.name}: realtime switch target is too small: ${JSON.stringify(switchBox)}`,
      );
    }
    const legacyActions = await page
      .getByRole("button", { name: /启动实时翻译|隐藏暂停/ })
      .count();
    if (legacyActions !== 0) {
      throw new Error(`${viewport.name}: legacy dual realtime actions remain`);
    }

    if (viewport.native) {
      const nativeExit = page.locator(".settings-native-exit__button");
      const windowsNative = /\bWindows\b/i.test(
        await page.evaluate(() => navigator.userAgent),
      );
      if (windowsNative) {
        if ((await nativeExit.count()) !== 0) {
          throw new Error(
            `${viewport.name}: Windows sidebar quit duplicates native window and tray controls`,
          );
        }
      } else {
        if ((await nativeExit.count()) !== 1 || !(await nativeExit.isVisible())) {
          throw new Error(`${viewport.name}: native exit action is missing`);
        }
        const nativeExitBox = await nativeExit.boundingBox();
        if (
          !nativeExitBox ||
          nativeExitBox.x < 0 ||
          nativeExitBox.y < 0 ||
          nativeExitBox.x + nativeExitBox.width > viewport.width ||
          nativeExitBox.y + nativeExitBox.height > viewport.height
        ) {
          throw new Error(
            `${viewport.name}: native exit action is outside the viewport: ${JSON.stringify(
              nativeExitBox,
            )}`,
          );
        }
      }
      const auxiliaryButton = page.locator("button.settings-back--auxiliary");
      if ((await auxiliaryButton.count()) !== 1) {
        throw new Error(`${viewport.name}: native auxiliary opener is missing`);
      }
    }

    const navLabels = await page.locator(".settings-nav button").allInnerTexts();
    for (const expected of ["模型与服务", "声音与语言", "字幕与外观", "热词与总结", "通用与诊断"]) {
      if (!navLabels.some((label) => label.includes(expected))) {
        throw new Error(`${viewport.name}: missing settings tab ${expected}`);
      }
      await page.getByRole("tab", { name: expected, exact: true }).click();
      if ((await page.locator(".settings-panel").innerText()).trim().length === 0) {
        throw new Error(`${viewport.name}: empty settings tab ${expected}`);
      }
    }

    await page.getByRole("tab", { name: "模型与服务", exact: true }).click();
    const syncInHeading = page.locator(".settings-section__heading .settings-sync__status");
    if (!(await syncInHeading.isVisible()) || (await page.locator(".preview-stage").isVisible())) {
      throw new Error(`${viewport.name}: settings heading or default preview disclosure regressed`);
    }
    await page.getByText("预览字幕", { exact: true }).click();
    if (!(await page.locator(".preview-stage").isVisible())) {
      throw new Error(`${viewport.name}: preview disclosure did not open`);
    }

    await page.getByRole("tab", { name: "声音与语言", exact: true }).click();
    await page.getByRole("combobox", { name: "源语言" }).click();
    await page.getByRole("option", { name: "法语 · fr", exact: true }).click();
    await page.getByRole("combobox", { name: "目标语言" }).click();
    await page.getByRole("option", { name: "中文 · zh", exact: true }).click();

    await page.getByRole("tab", { name: "字幕与外观", exact: true }).click();
    await page.getByRole("slider", { name: "原文字号" }).fill("28");
    await page.getByRole("slider", { name: "译文字号" }).fill("20");
    await page.getByRole("button", { name: "原文为主" }).click();
    await page.getByRole("button", { name: "译文在上" }).click();
    const previewSourceSize = await page
      .locator(".preview-stage__subtitle p")
      .evaluate((node) => getComputedStyle(node).fontSize);
    const previewTargetSize = await page
      .locator(".preview-stage__subtitle strong")
      .evaluate((node) => getComputedStyle(node).fontSize);
    const previewFirstTag = await page
      .locator(".preview-stage__subtitle > div")
      .evaluate((node) => node.firstElementChild?.tagName);
    if (previewSourceSize !== "28px" || previewTargetSize !== "20px") {
      throw new Error(
        `${viewport.name}: independent preview sizes drifted: ${previewSourceSize}/${previewTargetSize}`,
      );
    }
    if (previewFirstTag !== "STRONG") {
      throw new Error(`${viewport.name}: target-top layout was not rendered`);
    }

    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth,
    );
    if (overflow) throw new Error(`${viewport.name}: horizontal overflow`);

    const storageLeak = await page.evaluate(() => {
      const values = [
        ...Object.keys(localStorage),
        ...Object.values(localStorage),
        ...Object.keys(sessionStorage),
        ...Object.values(sessionStorage),
      ];
      return values.some((value) => String(value).includes("sk-"));
    });
    if (storageLeak) throw new Error(`${viewport.name}: key material in browser storage`);

    const audioNodes = await page.locator("audio").count();
    if (audioNodes !== 0) throw new Error(`${viewport.name}: audio element exists`);

    const bodyText = await page.locator("body").innerText();
    if (/(Token|费用|花费|usage)/i.test(bodyText)) {
      throw new Error(`${viewport.name}: metering UI text exists`);
    }

    await page.screenshot({
      path: path.join(outputDir, `${viewport.name}-settings.png`),
      fullPage: true,
    });

    await page.goto(`${baseUrl}/`, { waitUntil: "networkidle" });
    await page.locator(".monitor-focus").waitFor();
    const monitorTitle = page.getByRole("heading", { level: 1, name: "实时同传控制台" });
    const toolbar = page.locator(".monitor-caption-frame__header");
    if (!(await monitorTitle.isVisible()) ||
        !(await toolbar.getByRole("combobox", { name: "目标语言快速切换" }).isVisible()) ||
        !(await toolbar.getByRole("button", { name: "全屏", exact: true }).isVisible())) {
      throw new Error(`${viewport.name}: title or presentation controls missing from stage toolbar`);
    }
    await page.getByText("连接详情", { exact: true }).click();
    if (!(await page.locator(".monitor-connection-details__body").isVisible())) {
      throw new Error(`${viewport.name}: connection diagnostics are unavailable`);
    }
    const dashboardOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth,
    );
    if (dashboardOverflow) throw new Error(`${viewport.name}: dashboard horizontal overflow`);
    await page.screenshot({
      path: path.join(outputDir, `${viewport.name}-dashboard.png`),
      fullPage: true,
    });

    for (const route of [
      { path: "/en", selector: ".monitor-focus" },
      { path: "/zh", selector: ".monitor-focus" },
      { path: "/split", selector: ".monitor-focus" },
    ]) {
      await page.goto(`${baseUrl}${route.path}`, { waitUntil: "networkidle" });
      await page.locator(route.selector).waitFor();
      const routeOverflow = await page.evaluate(
        () => document.documentElement.scrollWidth > window.innerWidth,
      );
      if (routeOverflow) {
        throw new Error(`${viewport.name}: ${route.path} horizontal overflow`);
      }
      await page.screenshot({
        path: path.join(outputDir, `${viewport.name}-${route.path.slice(1)}.png`),
        fullPage: true,
      });
    }

    results.push({
      viewport: viewport.name,
      navCount: navLabels.length,
      previewSourceSize,
      previewTargetSize,
      overflow,
      dashboardOverflow,
      audioNodes,
      native: viewport.native === true,
    });
    await page.close();
  }
  await verifyInterfaceLayout(browser, baseUrl, outputDir);
} catch (error) {
  if (consoleErrors.length) {
    throw new Error(
      `${error instanceof Error ? error.message : String(error)}\nBrowser errors:\n${consoleErrors.join("\n")}`,
    );
  }
  throw error;
} finally {
  await browser.close();
}

if (consoleErrors.length) throw new Error(consoleErrors.join("\n"));
console.log(JSON.stringify({ results, outputDir }, null, 2));
