import { chromium } from 'playwright';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const outDir = process.argv[2] || path.resolve('demo-record');
const baseUrl = process.argv[3] || 'http://127.0.0.1:8765';
const exportDir = process.argv[4] || path.join(os.tmpdir(), 'robodata_so101_clean_v3');

fs.mkdirSync(outDir, { recursive: true });
fs.rmSync(exportDir, { recursive: true, force: true });

async function launchBrowser() {
  for (const channel of ['msedge', 'chrome', undefined]) {
    try {
      const browser = await chromium.launch({
        headless: true,
        ...(channel ? { channel } : {}),
        args: ['--autoplay-policy=no-user-gesture-required'],
      });
      console.log('BROWSER_CHANNEL:', channel || 'bundled-chromium');
      return browser;
    } catch {
      // try next channel
    }
  }
  throw new Error('Could not launch any Chromium/Edge browser');
}

const browser = await launchBrowser();

// First, ensure the live session starts completely unreviewed before recording
{
  const prepCtx = await browser.newContext({ viewport: { width: 1440, height: 810 } });
  const prepPage = await prepCtx.newPage();
  await prepPage.goto(baseUrl, { waitUntil: 'networkidle' });
  const demoBtn = prepPage.getByRole('button', { name: /一键体验演示数据/ });
  if (await demoBtn.isVisible({ timeout: 2500 }).catch(() => false)) {
    await demoBtn.click();
  }
  await prepPage.waitForSelector('text=四维具身数据健康评分', { timeout: 20000 });
  const resetBtn = prepPage.getByRole('button', { name: /一键还原|撤销自动修好/ }).first();
  if (await resetBtn.isVisible({ timeout: 1000 }).catch(() => false)) {
    await resetBtn.click();
    await prepPage.waitForTimeout(450);
  }
  await prepCtx.close();
}

// Record at crisp 1440x810 (exact 16:9 so full 17-Rule Board + Histogram fit cleanly)
const t0 = Date.now();
const context = await browser.newContext({
  viewport: { width: 1440, height: 810 },
  deviceScaleFactor: 1,
  recordVideo: {
    dir: outDir,
    size: { width: 1440, height: 810 },
  },
});
const page = await context.newPage();

await page.goto(baseUrl, { waitUntil: 'networkidle' });

const demoBtn = page.getByRole('button', { name: /一键体验演示数据/ });
if (await demoBtn.isVisible({ timeout: 1500 }).catch(() => false)) {
  await demoBtn.click();
}
await page.waitForSelector('text=四维具身数据健康评分', { timeout: 20000 });

// Wait until background deep scan completes & initial toast clears for an ultra-clean opening frame
await page.waitForFunction(
  () => !document.body.innerText.includes('视频深度扫描'),
  { timeout: 10000 },
).catch(() => {});
await page.waitForTimeout(400);

const trimStartSec = Math.max(0, (Date.now() - t0) / 1000);
console.log('TRIM_START_SEC:', trimStartSec.toFixed(3));

// 1) Step 2 Health Overview (Before Clean: ring 83, full 17-Rule Board, Score Histogram)
await page.waitForTimeout(1600);

// 2) Click 1-Click Auto-Clean -> ring jumps 83 -> 98 (+14), rules flip to cleared
const autoCleanBtn = page.getByRole('button', { name: /一键自动修好/ });
await autoCleanBtn.hover();
await page.waitForTimeout(200);
await autoCleanBtn.click();
await page.waitForSelector('button:has-text("已自动修好")', { timeout: 10000 });
await page.waitForTimeout(1500);

// 3) Click Video Review -> real SO-101 4:3 dual cameras (up + side)
const reviewBtn = page.getByRole('button', { name: /看视频人工抽查/ });
await reviewBtn.hover();
await page.waitForTimeout(150);
await reviewBtn.click();
await page.waitForSelector('[aria-label="视频智能彩色进度条"]', { timeout: 15000 });

// Select #0 (clean trimmed trajectory where SO-101 picks & places the red block)
const ep0Btn = page.locator('aside button', { hasText: '#0' }).first();
if (await ep0Btn.isVisible({ timeout: 1500 }).catch(() => false)) {
  await ep0Btn.click();
  await page.waitForTimeout(300);
}

await page.waitForFunction(() => {
  const vids = Array.from(document.querySelectorAll('video'));
  if (vids.length > 0) return vids.every((v) => v.readyState >= 2);
  const imgs = Array.from(document.querySelectorAll('img'));
  return imgs.length > 0 && imgs.every((img) => img.complete && img.naturalWidth > 0);
}, { timeout: 10000 }).catch(() => {});
await page.waitForTimeout(350);

// 4) Switch speed to 5x & press Play -> smooth full grasp-and-place motion across both 4:3 cameras
const speed5Btn = page.getByRole('button', { name: '5x', exact: true });
await speed5Btn.click();
await page.waitForTimeout(150);

const playBtn = page.getByRole('button', { name: '播放' });
await playBtn.click();
// 1.7s at 5x covers ~8.5s of the 10.1s trajectory (reach -> pick red cube -> move to orange box!)
await page.waitForTimeout(1700);

// 5) 1-click solo zoom on top camera for ~0.95s while arm continues moving
const zoomBtn = page.getByRole('button', { name: /放大/ }).first();
if (await zoomBtn.isVisible({ timeout: 1000 }).catch(() => false)) {
  await zoomBtn.click();
  await page.waitForTimeout(950);
}

const pauseBtn = page.getByRole('button', { name: '暂停' });
if (await pauseBtn.isVisible({ timeout: 500 }).catch(() => false)) {
  await pauseBtn.click();
}

// 6) Jump to Step 4 Final Check & Export
const step4Btn = page.locator('header nav button', { hasText: '终检导出' }).first();
await step4Btn.click();
await page.waitForSelector('text=LeRobot v3.0 交付包结构', { timeout: 10000 });
await page.waitForTimeout(650);

const dirInput = page.locator('input[placeholder*="默认自动保存"]');
await dirInput.fill(exportDir);
await page.waitForTimeout(120);

const exportBtn = page.getByRole('button', { name: /一键导出/ });
await exportBtn.click();
await page.waitForSelector('text=导出成功', { timeout: 20000 });
await page.waitForTimeout(1750);

const totalSec = (Date.now() - t0) / 1000;
console.log('TOTAL_SEC:', totalSec.toFixed(3));
console.log('CLIP_DURATION_SEC:', (totalSec - trimStartSec).toFixed(3));

const videoPath = await page.video()?.path();
await context.close();
await browser.close();

if (videoPath) {
  console.log('VIDEO_PATH:', videoPath);
}
