import { expect, test } from '@playwright/test';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const LIVE_URL = process.env.ROBODATA_LIVE_BACKEND_URL;

test.describe('Live Backend End-to-End Smoke (Zero Mocks)', () => {
  test.skip(!LIVE_URL, 'Set ROBODATA_LIVE_BACKEND_URL (e.g. http://127.0.0.1:18765) to run live-backend E2E');

  test('opens built-in Demo, verifies Toolbox, 2-tier Settings, post-open English Pro diagnostics, and real export with zero 5xx/console errors', async ({
    page,
  }) => {
    const consoleErrors: string[] = [];
    const serverErrors: string[] = [];
    const tempExportDir = path.join(
      os.tmpdir(),
      `robodata-live-e2e-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    );

    page.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text());
    });
    page.on('pageerror', (err) => {
      consoleErrors.push(err.message);
    });
    page.on('response', (res) => {
      if (res.status() >= 500) serverErrors.push(`${res.status()} ${res.url()}`);
    });

    try {
      await page.goto(LIVE_URL!, { waitUntil: 'networkidle' });

      // 1. Verify Toolbox dropdown holds all 4 advanced tools
      await page.getByTestId('toolbox-trigger').click();
      await expect(page.getByTestId('toolbox-item-catalog')).toBeVisible();
      await expect(page.getByTestId('toolbox-item-merge')).toBeVisible();
      await expect(page.getByTestId('toolbox-item-batch')).toBeVisible();
      await expect(page.getByTestId('toolbox-item-vlm')).toBeVisible();
      await page.keyboard.press('Escape');

      // 2. Open Settings Modal and verify General / Advanced tabs + live hardware probe
      await page.getByRole('button', { name: '全局设置' }).click();
      await expect(page.getByTestId('settings-tab-general')).toBeVisible();
      await expect(page.getByText(/本机硬件自检/)).toBeVisible();
      await page.getByTestId('settings-tab-custom-rules').click();
      await expect(page.getByTestId('custom-rules-enabled-checkbox')).toBeVisible();
      await page.getByTestId('settings-tab-advanced').click();
      await expect(page.getByText(/质检阈值与视频编码参数/)).toBeVisible();
      await expect(page.getByText(/HuggingFace 镜像与凭证/)).toBeVisible();
      await page.getByRole('button', { name: '关闭', exact: true }).click();

      // 3. Switch to English UI and verify full translation of key controls & modals
      await page.getByRole('button', { name: /切换语言|Switch language/ }).click();
      await expect(page.getByTestId('toolbox-trigger')).toContainText('Toolbox');
      await page.getByTestId('toolbox-trigger').click();
      await page.getByTestId('toolbox-item-merge').click();
      await expect(page.getByText(/Safely Merge Batches into Standard LeRobot v3\.0/)).toBeVisible();
      await page.keyboard.press('Escape');

      // Switch back to Chinese
      await page.getByRole('button', { name: /切换语言|Switch language/ }).click();
      await expect(page.getByTestId('toolbox-trigger')).toContainText('工具箱');

      // 4. Load real built-in Demo via live FastAPI backend & verify cohort hardware lag notice + Share Progress trigger
      await page.getByRole('button', { name: /一键体验演示数据/ }).click();
      await expect(page.getByText('四维具身数据健康评分')).toBeVisible({ timeout: 30_000 });
      await expect(page.getByTestId('hardware-lag-info-banner')).toBeVisible({ timeout: 10_000 });
      await expect(page.getByTestId('recipe-handoff-trigger')).toBeVisible();

      // 4b. Switch to Pro Mode AND English AFTER opening Demo -> verify English rule labels/diagnostics with zero Chinese leak!
      await page.getByRole('button', { name: /专业模式/ }).click();
      await expect(page.getByText(/Episode #\d+/)).toBeVisible({ timeout: 15_000 });
      await page.getByRole('button', { name: /切换语言|Switch language/ }).click();
      await expect(page.getByText('Overall Quality Score')).toBeVisible();
      await expect(page.getByText(/Diagnostics \(\d+\)/)).toBeVisible();

      const proEnglishPanelsText = await page.evaluate(() =>
        Array.from(document.querySelectorAll('aside, main'))
          .map((el) => (el as HTMLElement).innerText)
          .join('\n'),
      );
      expect(
        proEnglishPanelsText,
        `Unexpected Chinese leak in Pro English mode:\n${proEnglishPanelsText}`,
      ).not.toMatch(/[\u4e00-\u9fff]/);

      // Return to Guided Mode in Chinese for Step 4 Export verification
      await page.getByRole('button', { name: /切换语言|Switch language/ }).click();
      await page.getByRole('button', { name: /简洁模式/ }).click();

      // 5. Navigate to Step 4 Export and trigger a real logical export to a unique OS temp folder
      await page.getByRole('button', { name: /终检导出/ }).click();
      await expect(page.getByText(/后处理流水线执行总览/)).toBeVisible({ timeout: 10_000 });
      await page.getByPlaceholder(/默认自动保存到/).fill(tempExportDir);
      await page.getByRole('button', { name: /一键导出 .* 条干净数据集/ }).click();
      await expect(page.getByText(/导出成功！已生成 .* 条干净训练集/)).toBeVisible({ timeout: 60_000 });

      expect(serverErrors, `Unexpected HTTP 5xx: ${serverErrors.join('; ')}`).toEqual([]);
      expect(consoleErrors, `Unexpected console errors: ${consoleErrors.join('; ')}`).toEqual([]);
    } finally {
      fs.rmSync(tempExportDir, { recursive: true, force: true });
    }
  });
});
