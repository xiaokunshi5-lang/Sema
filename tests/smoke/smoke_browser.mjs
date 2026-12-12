import fs from "node:fs";
import os from "node:os";
import path from "node:path";

export function resolveBrowser(chromium) {
  const candidates = [chromium.executablePath()];
  if (process.platform === "darwin") {
    candidates.unshift(
      "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
      path.join(
        os.homedir(),
        "Library/Caches/ms-playwright/chromium_headless_shell-1254/chrome-headless-shell-mac-arm64/chrome-headless-shell",
      ),
    );
  } else if (process.platform === "win32") {
    const roots = [process.env.ProgramFiles, process.env["ProgramFiles(x86)"], process.env.LocalAppData];
    for (const root of roots.filter(Boolean)) {
      candidates.push(
        path.join(root, "Google", "Chrome", "Application", "chrome.exe"),
        path.join(root, "Microsoft", "Edge", "Application", "msedge.exe"),
      );
    }
  }
  const executable = candidates.find((candidate) => fs.existsSync(candidate));
  if (!executable) throw new Error("Install Playwright Chromium or a supported Chrome/Edge browser");
  return executable;
}
