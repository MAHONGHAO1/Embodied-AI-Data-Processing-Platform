import { chromium } from 'playwright';
import fs from 'node:fs';
import path from 'node:path';

const outDir = process.argv[2];
const baseUrl = process.argv[3] || 'http://127.0.0.1:8770';
fs.mkdirSync(outDir, { recursive: true });

let idx = 0;
async function snap(page, label, ms = 1200) {
  const file = path.join(outDir, `${String(idx).padStart(2, '0')}_${label}_${ms}.png`);
  await page.screenshot({ path: file });
  console.log('SNAP:', path.basename(file));
  idx += 1;
}

const browser = await chromium.launch({ headless: true });
const page = await browser.newPage({ viewport: { width: 1280, height: 760 } });

await page.goto(baseUrl, { waitUntil: 'networkidle' });
await page.waitForSelector('text=Episode #001', { timeout: 15000 });
// Ensure a clean initial unreviewed state so Before -> After transition is authentic
const resetBtn = page.getByRole('button', { name: /重置全部筛选与裁剪标记/ });
if (await resetBtn.isVisible()) {
  await resetBtn.click();
  await page.waitForTimeout(350);
  await page.locator('button', { hasText: '#001' }).first().click();
  await page.waitForSelector('text=Episode #001');
}
await page.waitForTimeout(800);
await snap(page, '01_auto_open_bad_first', 1600);

// Jump to exact spike frame @42f
const spikeBtn = page.locator('button', { hasText: '@42f' }).first();
if (await spikeBtn.isVisible()) {
  await spikeBtn.click();
  await page.waitForTimeout(450);
  await snap(page, '02_jump_spike_frame42', 1500);
}

// Press X to drop #001 -> switches to #002
await page.keyboard.press('x');
await page.waitForTimeout(500);
await snap(page, '03_drop_ep1_show_ep2', 1200);

// Click #003 (severe head/tail idle dead-zone)
await page.locator('button', { hasText: '#003' }).first().click();
await page.waitForSelector('text=Episode #003');
await page.waitForTimeout(600);
await snap(page, '04_ep3_idle_deadzone', 1600);

// Press A to adopt suggested trim [45-104]
await page.keyboard.press('a');
await page.waitForTimeout(450);
await snap(page, '05_ep3_trimmed', 1400);

// Press C to split into 2 subtask segments right at playhead!
await page.keyboard.press('c');
await page.waitForTimeout(450);
await snap(page, '05b_ep3_subtask_split', 1700);

// One-click batch drop <70 & batch adopt all trims
await page.getByRole('button', { name: /剔除 <70 分/ }).click();
await page.waitForTimeout(350);
await page.getByRole('button', { name: /全集掐头去尾/ }).click();
await page.waitForTimeout(450);
await snap(page, '06_batch_cleaned', 1400);

// Open Before/After Export Modal
await page.getByRole('button', { name: /导出干净数据集/ }).click();
await page.waitForSelector('text=清洗前后对比战报');
await page.waitForTimeout(400);
await snap(page, '07_export_before_after', 2200);

// Run 0.2s logical export
await page.getByRole('button', { name: /一键导出/ }).click();
await page.waitForSelector('text=导出成功', { timeout: 15000 });
await page.waitForTimeout(400);
await snap(page, '08_export_success', 2000);

// Close modal & briefly preview Light theme
await page.getByRole('button', { name: '关闭', exact: true }).click();
await page.waitForTimeout(300);
await page.getByRole('button', { name: '切换主题' }).click();
await page.waitForTimeout(450);
await snap(page, '09_light_theme', 1400);

// Back to Dark Studio
await page.getByRole('button', { name: '切换主题' }).click();
await page.waitForTimeout(350);
await snap(page, '10_dark_studio_final', 1500);

await browser.close();
