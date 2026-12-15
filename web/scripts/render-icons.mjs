// Renders public/icon.svg to the PNG icons the manifest and Safari/iOS need.
// Uses the Playwright Chromium already installed for E2E: `node scripts/render-icons.mjs`.
import { readFileSync } from "node:fs";
import { chromium } from "@playwright/test";

const svg = readFileSync(new URL("../public/icon.svg", import.meta.url), "utf8");
// Maskable: full-bleed background, the face inside the 80 % safe zone.
const maskable = svg.replace('rx="28"', 'rx="0"').replace("scale(1.3)", "scale(1.05)");
// iOS rounds the corners itself: full-bleed background, the face at full size.
const apple = svg.replace('rx="28"', 'rx="0"');

const targets = [
  { file: "icon-192.png", size: 192, source: svg },
  { file: "icon-512.png", size: 512, source: svg },
  { file: "icon-maskable-512.png", size: 512, source: maskable },
  { file: "apple-touch-icon.png", size: 180, source: apple },
];

const browser = await chromium.launch();
try {
  for (const { file, size, source } of targets) {
    const page = await browser.newPage({ viewport: { width: size, height: size } });
    const sized = source.replace("<svg ", `<svg width="${size}" height="${size}" `);
    await page.setContent(
      `<html><body style="margin:0;background:transparent">${sized}</body></html>`,
    );
    await page.screenshot({
      path: new URL(`../public/${file}`, import.meta.url).pathname,
      omitBackground: true,
      clip: { x: 0, y: 0, width: size, height: size },
    });
    await page.close();
    console.log(`public/${file} (${size}px)`);
  }
} finally {
  await browser.close();
}
