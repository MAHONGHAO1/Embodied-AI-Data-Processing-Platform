import { defineConfig } from '@playwright/test';

const PW_PORT = Number(process.env.PW_PORT || 4173);

export default defineConfig({
  testDir: './e2e',
  use: {
    baseURL: `http://127.0.0.1:${PW_PORT}`,
    headless: true,
    locale: 'zh-CN',
    ...(process.env.PW_CHANNEL ? { channel: process.env.PW_CHANNEL } : {}),
  },
  webServer: {
    command: `npm run dev -- --host 127.0.0.1 --port ${PW_PORT}`,
    port: PW_PORT,
    reuseExistingServer: !process.env.CI,
  },
});
