import { expect, test, type Page } from '@playwright/test';
import { resetConfig } from './reset-config';

test.beforeEach(async ({ request }) => {
  await resetConfig(request);
});

async function unlock(page: Page) {
  const nav = page.getByRole('navigation', { name: '功能导航' });
  await expect(nav).toBeVisible();
  await expect(page.getByRole('dialog')).toBeHidden();
}

async function send(page: Page, text: string) {
  await page.getByLabel('消息', { exact: true }).fill(text);
  await page.getByRole('button', { name: '发送', exact: true }).click();
}

test('shows the shortcut sheet with ? and from the command palette', async ({ page }) => {
  await page.goto('/');
  await unlock(page);

  await page.keyboard.press('Shift+Slash');
  const sheet = page.getByRole('dialog', { name: '键盘快捷键' });
  await expect(sheet).toBeVisible();
  await expect(sheet.getByText('打开命令面板')).toBeVisible();

  await page.keyboard.press('Escape');
  await expect(sheet).toBeHidden();

  await page.keyboard.press('Control+k');
  await page.getByRole('option', { name: /键盘快捷键/ }).click();
  await expect(sheet).toBeVisible();
  await sheet.getByRole('button', { name: '关闭快捷键速查' }).click();
  await expect(sheet).toBeHidden();
});

test('carries the search keyword into the in-conversation find bar', async ({ page }) => {
  await page.goto('/');
  await unlock(page);
  await send(page, 'zebra marker');
  await expect(
    page
      .getByRole('region', { name: '对话', exact: true })
      .getByText('echo: zebra marker', { exact: true }),
  ).toBeVisible();
  await page.getByRole('button', { name: '新对话', exact: true }).click();

  await page.getByPlaceholder('搜索对话...').fill('zebra');
  await page
    .getByRole('button', { name: /zebra marker/ })
    .first()
    .click();

  const find = page.getByLabel('查找关键词');
  await expect(find).toHaveValue('zebra');
  await expect(page.locator('.find-count')).not.toHaveText('无匹配');
});

test('quotes a workspace file into the composer and opens git changes as files', async ({
  page,
}) => {
  await page.goto('/');
  await unlock(page);
  await send(page, 'Inspect links');
  await expect(
    page
      .getByRole('region', { name: '对话', exact: true })
      .getByText('echo: Inspect links', { exact: true }),
  ).toBeVisible();

  const inspector = page.getByRole('complementary', { name: '运行详情' });
  await inspector.getByRole('button', { name: '文件', exact: true }).click();
  await inspector.getByRole('button', { name: /README\.md/ }).click();
  await inspector.getByRole('button', { name: '把文件内容加入对话' }).click();
  await expect(page.locator('.attachment-chip')).toContainText('README.md');

  await inspector.getByRole('button', { name: 'Git', exact: true }).click();
  await inspector.getByRole('button', { name: '修改 README.md' }).click();
  await inspector.getByRole('button', { name: '在工作区打开 README.md' }).click();
  await expect(inspector.getByRole('heading', { name: '工作区文件' })).toBeVisible();
  await expect(inspector.getByText('# Demo workspace')).toBeVisible();
});

test('renders an HTML artifact inside a sandbox and a CSV artifact as a table', async ({
  page,
}) => {
  await page.goto('/');
  await unlock(page);
  await send(page, 'build page');
  await expect(
    page.getByRole('region', { name: '对话', exact: true }).getByText('Done', { exact: true }),
  ).toBeVisible();

  const inspector = page.getByRole('complementary', { name: '运行详情' });
  await inspector.getByRole('button', { name: '产物', exact: true }).click();
  await inspector.getByRole('button', { name: /index\.html/ }).click();
  const frame = inspector.frameLocator('iframe[title="预览 index.html"]');
  await expect(frame.getByRole('heading', { name: '沙箱页面' })).toBeVisible();
  await expect(inspector.getByRole('button', { name: '源码', exact: true })).toBeVisible();
  await expect(inspector.getByRole('button', { name: '存入知识库' })).toBeVisible();

  await page.getByRole('button', { name: '新对话', exact: true }).click();
  await send(page, 'build table');
  await expect(
    page.getByRole('region', { name: '对话', exact: true }).getByText('Done', { exact: true }),
  ).toBeVisible();
  const next = page.getByRole('complementary', { name: '运行详情' });
  await next.getByRole('button', { name: '产物', exact: true }).click();
  await next.getByRole('button', { name: /rows\.csv/ }).click();
  await expect(next.locator('.artifact-table')).toContainText('铅笔');
});
