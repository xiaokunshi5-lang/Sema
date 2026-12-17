import assert from "node:assert/strict";
import path from "node:path";

const luminance = (color) => {
  const [r, g, b] = color.match(/[\d.]+/g).slice(0, 3).map(Number).map((channel) => {
    const normalized = channel / 255;
    return normalized <= 0.04045 ? normalized / 12.92 : ((normalized + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};

const contrast = (first, second) => {
  const [low, high] = [luminance(first), luminance(second)].sort((a, b) => a - b);
  return (high + 0.05) / (low + 0.05);
};

export async function verifyInterfaceLayout(browser, baseUrl, outputDir) {
  const context = await browser.newContext({ locale: "en-US", viewport: { width: 1440, height: 900 } });
  context.setDefaultTimeout(6_000);
  try {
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
    const allowSmokeAccountGate = (page) =>
      page.route("**/api/account/session*", (route) =>
        route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify(smokeAccountSession),
        }),
      );
    const openPreferences = (page, name = "Interface preferences") => page.getByRole("button", { name, exact: true }).click();
    const choosePreference = (page, name) => page.getByRole("dialog").getByText(name, { exact: true }).click();
    const closePreferences = (page) => page.keyboard.press("Escape");
    const settings = await context.newPage();
    await allowSmokeAccountGate(settings);
    await settings.goto(`${baseUrl}/settings?appearance=light&sidebarWidth=264`);
    await settings.getByRole("tab", { name: "Models & services" }).waitFor();
    const monitorLink = settings.getByRole("link", { name: "Browser monitor" });
    const monitor = await context.newPage();
    await allowSmokeAccountGate(monitor);
    await monitor.goto(new URL(await monitorLink.getAttribute("href"), baseUrl).href);
    await monitor.getByRole("heading", { name: "Live interpretation" }).waitFor();
    await monitor.locator('.monitor-shell[data-appearance="light"][data-theme="lime"]').waitFor();
    const targetBefore = await monitor.getByRole("combobox", { name: "Switch target language" }).innerText();
    await openPreferences(settings);
    await choosePreference(settings, "简体中文");
    await closePreferences(settings);
    await monitor.getByRole("heading", { name: "实时同传控制台" }).waitFor();
    const targetAfter = await monitor.getByRole("combobox", { name: "目标语言快速切换" }).innerText();
    assert.notEqual(targetBefore, targetAfter, "target language label should be localized");
    await settings.reload();
    await settings.getByRole("tab", { name: "字幕与外观" }).waitFor();
    assert.equal(await settings.locator("html").getAttribute("lang"), "zh-CN");
    await openPreferences(settings, "界面偏好");
    await choosePreference(settings, "English");
    await closePreferences(settings);
    assert.equal(await settings.locator("html").getAttribute("lang"), "en");
    await settings.getByRole("tab", { name: "Captions & appearance" }).click();
    const preview = settings.getByRole("region", { name: "Live caption preview" });
    await preview.waitFor();
    const samples = await preview.locator(".preview-stage__subtitle [lang]").all();
    assert.equal(samples.length, 2, "preview should show the original and interpreted text");
    for (const sample of samples) assert.ok(await sample.getAttribute("lang"));
    for (const name of ["Original text size", "Translation text size"]) {
      await settings.getByRole("slider", { name, exact: true }).fill("48");
    }
    assert.deepEqual(await preview.locator(".preview-stage__subtitle [lang]").evaluateAll(
      (rows) => rows.map((row) => getComputedStyle(row).fontSize),
    ), ["48px", "48px"]);

    const showPreview = settings.getByRole("button", { name: "Preview captions" });
    await settings.setViewportSize({ width: 520, height: 844 });
    await showPreview.waitFor();
    await preview.waitFor({ state: "hidden" });
    assert.equal(await showPreview.getAttribute("aria-expanded"), "false");
    const firstSetting = settings.getByRole("heading", { name: "Overlay & immersive mode" });
    await firstSetting.waitFor();
    assert.ok(
      (await firstSetting.boundingBox()).y < 640,
      "compact settings should reach the first control group promptly",
    );
    await settings.setViewportSize({ width: 521, height: 844 });
    await preview.waitFor();
    await settings.setViewportSize({ width: 390, height: 844 });
    await showPreview.click();
    await preview.waitFor();

    for (const [width, height, layout] of [
      [1920, 1080, "side"],
      [1440, 900, "side"], [1440, 580, "side"], [1051, 760, "stack"],
      [820, 580, "stack"],
      [819, 580, "stack"],
      [360, 580, "stack"], [390, 580, "stack"],
    ]) {
      await settings.setViewportSize({ width, height });
      await monitor.setViewportSize({ width, height });
      const geometry = await settings.evaluate(() => {
        const rail = document.querySelector(".settings-preview-rail");
        const form = document.querySelector(".settings-panel").getBoundingClientRect();
        const previewBounds = rail.getBoundingClientRect();
        const caption = document.querySelector(".preview-stage__subtitle");
        return {
          overflow: document.documentElement.scrollWidth > innerWidth || caption.scrollWidth > caption.clientWidth,
          widths: [document.documentElement.scrollWidth, innerWidth, caption.scrollWidth, caption.clientWidth],
          side: previewBounds.left >= form.right,
          above: previewBounds.bottom <= form.top,
          sticky: getComputedStyle(rail).position === "sticky",
        };
      });
      assert.equal(geometry.overflow, false, `settings overflow at ${width}×${height}: ${JSON.stringify(geometry)}`);
      assert.equal(layout === "side" ? geometry.side : geometry.above, true, `preview placement at ${width}×${height}`);
      assert.equal(geometry.sticky, layout === "side" && height >= 760);
      assert.equal(await monitor.evaluate(() => document.documentElement.scrollWidth > innerWidth), false,
        `monitor overflow at ${width}×${height}`);
    }

    await settings.screenshot({ path: path.join(outputDir, "settings-english-narrow.png"), timeout: 12000 });
    await monitor.screenshot({ path: path.join(outputDir, "monitor-english-narrow.png"), timeout: 12000 });
    await settings.setViewportSize({ width: 1440, height: 900 });
    await settings.locator(".settings-scroll").evaluate((el) => { el.scrollTop = 0; });
    const sidebarDivider = settings.getByRole("separator", { name: "Resize the settings sidebar" });
    const previewDivider = settings.getByRole("separator", { name: "Resize the caption preview" });
    const ratio = async (divider) => Number(await divider.getAttribute("aria-valuenow"));
    for (const [divider, delta] of [[sidebarDivider, 42], [previewDivider, -42]]) {
      const before = await ratio(divider);
      const box = await divider.boundingBox();
      assert.ok(box);
      const x = box.x + box.width / 2;
      const y = box.y + Math.min(60, box.height / 2);
      await settings.mouse.move(x, y);
      await settings.mouse.down();
      await settings.mouse.move(x + delta, y, { steps: 4 });
      await settings.mouse.up();
      assert.ok(await ratio(divider) > before, "drag should widen its pane");
    }
    const sidebarRatio = await ratio(sidebarDivider);
    const previewRatio = await ratio(previewDivider);
    for (const width of [1440, 1920]) {
      await settings.setViewportSize({ width, height: 940 });
      const widths = await settings.evaluate(() => {
        const widthOf = (selector) => document.querySelector(selector).getBoundingClientRect().width;
        return {
          sidebar: widthOf("#settings-sidebar") / widthOf(".settings-shell") * 100,
          preview: widthOf("#settings-preview") / widthOf(".settings-workspace") * 100,
        };
      });
      assert.ok(Math.abs(widths.sidebar - sidebarRatio) <= 0.1, "sidebar should scale with the viewport");
      assert.ok(Math.abs(widths.preview - previewRatio) <= 0.1, "preview ratio should scale with the workspace");
    }
    const columns = async () => settings.locator(".settings-workspace").evaluate((el) => getComputedStyle(el).gridTemplateColumns.split(" ").length);
    assert.equal(await columns(), 2);
    await settings.getByRole("button", { name: "Hide caption preview" }).click();
    assert.equal(await columns(), 1);
    assert.equal(await preview.isVisible(), false);
    assert.equal(await previewDivider.isVisible(), false);
    await settings.getByRole("button", { name: "Preview captions" }).click();
    assert.equal(await columns(), 2);
    assert.equal(await ratio(previewDivider), previewRatio);
    await settings.reload();
    await settings.getByRole("tab", { name: "Captions & appearance" }).click();
    assert.equal(await ratio(sidebarDivider), sidebarRatio);
    assert.equal(await ratio(previewDivider), previewRatio);
    await previewDivider.press("Enter");
    assert.equal(await ratio(previewDivider), 36);
    await sidebarDivider.press("Enter");
    assert.equal(await ratio(sidebarDivider), 17);
    await settings.setViewportSize({ width: 1440, height: 900 });
    await settings.evaluate(() => {
      localStorage.setItem("sema.interface-appearance", "dark");
      localStorage.setItem("sema.interface-theme", "ice");
      localStorage.setItem("sema.sidebar-contrast", "contrast");
    });
    await settings.goto(`${baseUrl}/settings?appearance=dark&theme=ice&sidebarContrast=contrast`);
    await settings.locator('.settings-shell[data-appearance="light"][data-theme="lime"]').waitFor();
    await settings.waitForFunction(() =>
      localStorage.getItem("sema.interface-appearance") === null &&
      localStorage.getItem("sema.interface-theme") === null &&
      localStorage.getItem("sema.sidebar-contrast") === null,
    );
    const fixedAppearance = await settings.evaluate(() => {
      const shell = document.querySelector(".settings-shell");
      const sidebar = document.querySelector("#settings-sidebar");
      const card = document.querySelector(".settings-section");
      const selected = document.querySelector(".settings-nav button[data-state='active']");
      const brand = document.querySelector(".settings-brand__mark");
      const notice = document.querySelector(".settings-notice");
      return {
        appearance: shell?.getAttribute("data-appearance"),
        theme: shell?.getAttribute("data-theme"),
        colorScheme: shell ? getComputedStyle(shell).colorScheme : null,
        shellBg: shell ? getComputedStyle(shell).backgroundColor : null,
        sidebarBg: sidebar ? getComputedStyle(sidebar).backgroundColor : null,
        cardBg: card ? getComputedStyle(card).backgroundColor : null,
        cardRadius: card ? getComputedStyle(card).borderRadius : null,
        selected: selected ? [getComputedStyle(selected).color, getComputedStyle(selected).backgroundColor] : null,
        brandBg: brand ? getComputedStyle(brand).backgroundColor : null,
        brandColor: brand ? getComputedStyle(brand).color : null,
        noticeBg: notice ? getComputedStyle(notice).backgroundColor : null,
        sidebarContrast: sidebar?.getAttribute("data-sidebar-contrast"),
        legacyKeys: [
          localStorage.getItem("sema.interface-appearance"),
          localStorage.getItem("sema.interface-theme"),
          localStorage.getItem("sema.sidebar-contrast"),
        ],
      };
    });
    assert.deepEqual(fixedAppearance, {
      appearance: "light",
      theme: "lime",
      colorScheme: "light",
      shellBg: "rgb(233, 236, 233)",
      sidebarBg: "rgb(233, 236, 233)",
      cardBg: "rgb(255, 255, 255)",
      cardRadius: "24px",
      selected: ["rgb(255, 255, 255)", "rgb(43, 54, 46)"],
      brandBg: "rgba(0, 0, 0, 0)",
      brandColor: "rgb(62, 130, 87)",
      noticeBg: "rgb(255, 243, 214)",
      sidebarContrast: null,
      legacyKeys: [null, null, null],
    });
    assert.ok(contrast("rgb(255, 255, 255)", "rgb(43, 54, 46)") >= 4.5);

    await settings.emulateMedia({ colorScheme: "dark" });
    await settings.reload();
    await settings.locator('.settings-shell[data-appearance="light"][data-theme="lime"]').waitFor();
    assert.equal(
      await settings.locator(".settings-shell").evaluate((shell) => getComputedStyle(shell).colorScheme),
      "light",
      "OS dark mode must not change the fixed interface appearance",
    );
    await openPreferences(settings);
    const dialog = settings.getByRole("dialog");
    assert.equal(await dialog.locator("fieldset").count(), 1);
    assert.deepEqual(await dialog.locator("legend").allTextContents(), ["Interface language"]);
    assert.equal(await dialog.locator('input[type="radio"]').count(), 2);
    for (const removed of ["System", "Dark mode", "Light mode", "Contrasting sidebar", "Blended sidebar", "Theme palette", "Greens", "Neutrals", "Cool colors", "Lime", "Pine", "Graphite", "Ice blue", "Iridescent glass"]) {
      assert.equal(await dialog.getByText(removed, { exact: true }).count(), 0);
    }
    assert.equal(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth && el.getBoundingClientRect().bottom <= innerHeight), true);
    await closePreferences(settings);
    assert.equal(await settings.locator(".workspace-preferences-trigger").evaluate((el) => el === document.activeElement), true);
    await settings.screenshot({ path: path.join(outputDir, "settings-english-light.png"), timeout: 15000 });
    await openPreferences(settings);
    await choosePreference(settings, "简体中文");
    await closePreferences(settings);
    await settings.getByRole("tab", { name: "字幕与外观" }).waitFor();
    await openPreferences(settings, "界面偏好");
    const chineseDialog = settings.getByRole("dialog");
    assert.equal(await chineseDialog.locator("fieldset").count(), 1);
    assert.deepEqual(await chineseDialog.locator("legend").allTextContents(), ["界面语言"]);
    assert.equal(await chineseDialog.locator('input[type="radio"]').count(), 2);
    for (const removed of ["跟随系统", "夜间模式", "浅色外观", "对比侧栏", "同色侧栏", "主题色系", "绿色系", "中性色", "冷色系", "青柠", "松绿", "石墨", "冰蓝", "虹彩玻璃"]) {
      assert.equal(await chineseDialog.getByText(removed, { exact: true }).count(), 0);
    }
    await closePreferences(settings);
    assert.equal(await settings.locator(".workspace-preferences-trigger").evaluate((el) => el === document.activeElement), true);
    await settings.screenshot({ path: path.join(outputDir, "settings-chinese-light.png"), timeout: 15000 });
    await settings.emulateMedia({ colorScheme: "light" });

    await openPreferences(settings, "界面偏好");
    await choosePreference(settings, "English");
    await closePreferences(settings);
    await settings.evaluate(() => localStorage.removeItem("sema.settings.layout.sidebar"));
    await settings.setViewportSize({ width: 1155, height: 1253 });
    await settings.goto(`${baseUrl}/settings?appearance=dark&sidebarWidth=152`);
    await settings.getByRole("button", { name: "Interface preferences" }).waitFor();
    const sidebar = settings.locator("#settings-sidebar");
    const railGeometry = await sidebar.evaluate((rail) => {
      const trigger = rail.querySelector(".workspace-preferences-trigger");
      return {
        railFits: rail.scrollWidth <= rail.clientWidth,
        buttonFits: trigger.scrollWidth <= trigger.clientWidth,
        tabHeights: [...new Set([...rail.querySelectorAll('[role="tab"]')].map((tab) => tab.offsetHeight))],
      };
    });
    assert.ok(railGeometry.railFits && railGeometry.buttonFits);
    assert.equal(railGeometry.tabHeights.length, 1, "compact English navigation should align");

    await settings.setViewportSize({ width: 1097, height: 977 });
    await settings.goto(`${baseUrl}/settings?appearance=dark&sidebarWidth=246`);
    await settings.getByRole("tab", { name: "Audio & languages" }).click();
    const topbarLayout = () => settings.locator(".settings-topbar").evaluate((header) => {
      const title = header.querySelector(".settings-topbar__title");
      const status = header.querySelector(".settings-engine-pill");
      const grid = getComputedStyle(header);
      return {
        areas: grid.gridTemplateAreas,
        grouped: !!status.closest(".settings-realtime-switch__heading"),
        fits: header.scrollWidth <= header.clientWidth && title.scrollWidth <= title.clientWidth,
      };
    });
    assert.deepEqual(await topbarLayout(), { areas: '"title realtime display"', grouped: true, fits: true });
    await settings.setViewportSize({ width: 640, height: 640 });
    assert.deepEqual(await topbarLayout(), { areas: '"title title" "realtime display"', grouped: true, fits: true });
    await settings.setViewportSize({ width: 390, height: 580 });
    assert.deepEqual(await topbarLayout(), { areas: '"title display" "realtime realtime"', grouped: true, fits: true });
    await openPreferences(settings);
    await choosePreference(settings, "简体中文");
    await closePreferences(settings);
    await settings.setViewportSize({ width: 874, height: 1009 });
    assert.deepEqual(await topbarLayout(), { areas: '"title realtime display"', grouped: true, fits: true });
    await openPreferences(settings, "界面偏好");
    await choosePreference(settings, "English");
    await closePreferences(settings);

    await monitor.route("**/api/health", async (route) => {
      const health = await route.fetch();
      await route.fulfill({ response: health, json: { ...await health.json(), needs_setup: false } });
    });
    await monitor.routeWebSocket("**/ws/main", (socket) => {
      socket.send(JSON.stringify({ type: "subtitle", source_text: "Conference begins now", target_text: "会议现在开始".repeat(18) + " extended caption sizing case".repeat(12) }));
    });
    await monitor.setViewportSize({ width: 390, height: 580 });
    await monitor.goto(`${baseUrl}/?appearance=light&theme=lime`);
    const captionFrame = monitor.locator(".monitor-caption-frame");
    const captionTools = captionFrame.locator(".monitor-caption-frame__tools");
    const captionTrigger = captionFrame.getByRole("button", { name: "Caption settings", exact: true });
    await captionTrigger.waitFor();
    const toolbarColors = await captionTools.evaluate((toolbar) => {
      const surface = getComputedStyle(toolbar.closest(".monitor-caption-frame")).backgroundColor;
      return [...toolbar.querySelectorAll("button")].map((button) => {
        const style = getComputedStyle(button);
        const ownSurface = style.backgroundColor === "rgba(0, 0, 0, 0)" ? surface : style.backgroundColor;
        return [style.color, ownSurface];
      });
    });
    assert.ok(
      toolbarColors.every(([ink, surface]) => contrast(ink, surface) >= 4.5),
      `Toolbar contrast: ${JSON.stringify(toolbarColors)}`,
    );
    assert.equal(await captionTools.evaluate((toolbar) => toolbar.scrollWidth <= toolbar.clientWidth), true);

    const translation = captionFrame.locator(".monitor-subtitle-row--target");
    const original = captionFrame.locator(".monitor-subtitle-row--source");
    await translation.waitFor();
    const baseSize = await translation.evaluate((row) => parseFloat(getComputedStyle(row).fontSize));
    const fullscreenButton = captionFrame.getByRole("button", { name: "Full screen", exact: true });
    const fullscreenContrast = async (button) => {
      const colors = await button.evaluate((el) => {
        const style = getComputedStyle(el);
        return [style.color, getComputedStyle(el.querySelector("svg")).color, style.backgroundColor];
      });
      assert.ok(contrast(colors[0], colors[2]) >= 4.5 && contrast(colors[1], colors[2]) >= 4.5,
        `Full-screen control contrast: ${JSON.stringify(colors)}`);
    };
    await fullscreenButton.hover();
    await fullscreenContrast(fullscreenButton);
    await fullscreenButton.click();
    await captionTrigger.click();
    const captionDialog = captionFrame.getByRole("dialog", { name: "Caption settings" });
    await captionDialog.getByText("Translation", { exact: true }).click();
    await captionDialog.getByText("Larger", { exact: true }).click();
    await captionDialog.getByRole("button", { name: "Close caption settings" }).click();
    assert.equal(await original.count(), 0);
    await monitor.waitForFunction((expectedSize) => {
      const row = document.querySelector(".monitor-subtitle-row--target");
      return row && parseFloat(getComputedStyle(row).fontSize) === expectedSize;
    }, baseSize * 1.5);
    assert.equal(await translation.evaluate((row) => row.scrollWidth <= row.clientWidth), true,
      "long captions should wrap at the larger size in full screen");
    const exitFullscreen = captionFrame.getByRole("button", { name: "Exit full screen", exact: true });
    await exitFullscreen.hover();
    await fullscreenContrast(exitFullscreen);
    await exitFullscreen.click();
  } finally {
    await context.close();
  }
}
