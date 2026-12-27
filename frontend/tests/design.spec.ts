import { expect, test, type Page } from '@playwright/test';
import { resetConfig } from './reset-config';

test.beforeEach(async ({ request }) => {
  await resetConfig(request);
});

async function unlock(page: Page) {
  const nav = page.getByRole('navigation', { name: '功能导航' });
  // Wait for auto-connect before testing commands guarded by connection state.
  await expect(nav).toBeVisible();
  await expect(page.getByText('Gateway ready', { exact: true })).toBeVisible();
  await expect(page.getByRole('dialog')).toBeHidden();
}

test('shows the hero brand and keeps the chosen theme across reloads', async ({ page }) => {
  await page.goto('/');
  await expect(page.locator('.home-brand')).toHaveText('AGENTIC');
  await expect(page.getByRole('heading', { name: '今天，想聊点什么？' })).toBeVisible();
  await unlock(page);
  await expect(page.locator('html')).not.toHaveAttribute('data-theme', 'dark');

  await page.getByRole('button', { name: '切换主题' }).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  await page.reload();
  await unlock(page);
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');

  await page.getByRole('button', { name: '切换主题' }).click();
  await expect(page.locator('html')).not.toHaveAttribute('data-theme', 'dark');
});

test('opens the command palette with Ctrl+K and executes filtered commands', async ({ page }) => {
  await page.goto('/');
  await unlock(page);
  await page.keyboard.press('Control+k');

  const palette = page.getByRole('dialog', { name: '命令面板' });
  await expect(palette).toBeVisible();
  await expect(palette.getByRole('option', { name: /新建对话/ })).toBeVisible();

  await palette.getByLabel('搜索命令').fill('记忆');
  await expect(palette.getByRole('option', { name: '记忆' })).toBeVisible();
  await palette.getByLabel('搜索命令').press('Enter');
  await expect(page).toHaveURL(/#\/memory$/);
  await expect(palette).toHaveCount(0);

  await page.keyboard.press('Control+k');
  await expect(palette).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(palette).toHaveCount(0);
});

test('pins a session into the 置顶 group and persists it across reloads', async ({ page }) => {
  await page.goto('/');
  await unlock(page);
  await page.getByLabel('消息', { exact: true }).fill('pin this conversation');
  await page.getByRole('button', { name: '发送', exact: true }).click();
  await expect(
    page.getByRole('heading', { name: 'pin this conversation', exact: true }),
  ).toBeVisible();

  const history = page.getByRole('region', { name: '历史对话' });
  await page.getByRole('button', { name: '置顶 pin this conversation' }).click();
  await expect(history.getByText('置顶', { exact: true })).toBeVisible();
  await expect(
    history.getByRole('button', { name: '取消置顶 pin this conversation' }),
  ).toBeVisible();

  await page.reload();
  await unlock(page);
  await expect(history.getByText('置顶', { exact: true })).toBeVisible();
  await history.getByRole('button', { name: '取消置顶 pin this conversation' }).click();
  await expect(history.getByText('置顶', { exact: true })).toHaveCount(0);
});
test('renames a conversation, retries a failed save, and persists the title', async ({ page }) => {
  await page.goto('/');
  await unlock(page);
  await page.getByLabel('消息', { exact: true }).fill('Original thread title');
  await page.getByRole('button', { name: '发送', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Original thread title' })).toBeVisible();
  await page.getByRole('button', { name: '会话菜单' }).click();
  await page.getByRole('menuitem', { name: '重命名对话' }).click();
  const dialog = page.getByRole('dialog', { name: '重命名对话' });
  const input = dialog.getByLabel('对话标题');
  await expect(input).toBeFocused();
  await expect(input).toHaveValue('Original thread title');
  await input.fill('   ');
  await input.press('Enter');
  await expect(dialog.getByRole('alert')).toHaveText('请输入标题');
  const sessionPath = new RegExp('/v1/sessions/[^/]+$');
  await page.route(sessionPath, async (route) => {
    if (route.request().method() !== 'PATCH') return route.fallback();
    await route.fulfill({ status: 503, json: { code: 'try_again' } });
  });
  await input.fill('Renamed thread title');
  await dialog.getByRole('button', { name: '保存' }).click();
  await expect(dialog.getByRole('alert')).toHaveText('try again');
  await expect(input).toHaveValue('Renamed thread title');
  await page.unroute(sessionPath);
  await dialog.getByRole('button', { name: '保存' }).click();
  await expect(dialog).toHaveCount(0);
  const heading = page.getByRole('heading', { name: 'Renamed thread title' });
  await expect(heading).toBeVisible();
  await expect(
    page.getByRole('button', { name: 'Renamed thread title', exact: true }),
  ).toBeVisible();
  await page.reload();
  await unlock(page);
  await expect(heading).toBeVisible();
});

test('rejects invalid preferences without losing valid preferences', async ({ page }) => {
  await page.goto('/#/settings');
  await page.getByRole('button', { name: '数据', exact: true }).click();
  const input = page.locator('.settings-body input[type=file]');
  const upload = (value: unknown) =>
    input.setInputFiles({
      name: 'preferences.json',
      mimeType: 'application/json',
      buffer: Buffer.from(JSON.stringify(value)),
    });
  await upload({
    theme: 'dark',
    settings: { workdir: '/workspace/imported', approvalMode: 'auto' },
  });
  await expect(page.getByText(/已导入工作区配置/)).toBeVisible();
  await upload({ theme: 'light', profiles: [null] });
  await expect(page.getByText(/导入失败.*profiles/)).toBeVisible();
  await page.reload();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  await expect(page.getByLabel('默认工作目录')).toHaveValue('/workspace/imported');
  await expect(page.getByLabel('权限审批', { exact: true })).toHaveValue('ask');
});

test('applies new-chat defaults to the first foreground run', async ({ page }) => {
  await page.goto('/#/settings');
  await page.getByLabel('默认工作目录').fill('/workspace/defaults');
  await page.getByLabel('权限审批', { exact: true }).selectOption('auto');
  await page.getByRole('button', { name: '模型', exact: true }).click();
  await page.getByLabel('对话默认偏好').selectOption('fast-mini');
  await page.getByRole('button', { name: '关闭设置' }).click();
  await page.getByRole('button', { name: '新对话', exact: true }).click();
  await expect(page.getByRole('button', { name: '模型选择' })).toContainText('fast-mini');
  await expect(page.getByRole('button', { name: '权限审批' })).toContainText('自动批准');
  const request = page.waitForRequest((item) => new URL(item.url()).pathname === '/v1/chat/stream');
  await page.getByLabel('消息', { exact: true }).fill('Use chat defaults');
  await page.getByRole('button', { name: '发送', exact: true }).click();
  expect((await request).postDataJSON()).toMatchObject({
    model: 'fast-mini',
    input: expect.stringContaining('[工作目录: /workspace/defaults]'),
  });
  await expect(page.getByRole('button', { name: '权限审批' })).toContainText('需审批');
});

test('uses the selected profile model unless the model preference overrides it', async ({
  page,
}) => {
  const profile = { description: '', approvalMode: 'ask', soul: '', createdAt: '2026-01-01' };
  await page.goto('/#/settings');
  await page.getByRole('button', { name: '数据', exact: true }).click();
  await page.locator('.settings-body input[type=file]').setInputFiles({
    name: 'profiles.json',
    mimeType: 'application/json',
    buffer: Buffer.from(
      JSON.stringify({
        profiles: [
          { ...profile, id: 'default', name: 'Default', model: '', isDefault: true },
          { ...profile, id: 'compact', name: 'Compact', model: 'fast-mini', isDefault: false },
        ],
      }),
    ),
  });
  await expect(page.getByText(/已导入工作区配置/)).toBeVisible();
  await page.getByRole('button', { name: '通用', exact: true }).click();
  const profileSelect = page.getByLabel('默认配置档');
  await profileSelect.selectOption('compact');
  await expect(profileSelect).toHaveValue('compact');
  await page.getByRole('button', { name: '关闭设置' }).click();
  await page.getByRole('button', { name: '新对话', exact: true }).click();
  await expect(page.getByRole('button', { name: '模型选择' })).toContainText('fast-mini');
  await page.goto('/#/settings');
  await page.getByRole('button', { name: '模型', exact: true }).click();
  await page.getByLabel('对话默认偏好').selectOption('agnes-3.0-flash');
  await page.getByRole('button', { name: '关闭设置' }).click();
  await expect(page.getByRole('button', { name: '模型选择' })).toContainText('agnes-3.0-flash');
});
