import { expect, test, type Page } from '@playwright/test';

async function unlock(page: Page) {
  const nav = page.getByRole('navigation', { name: '功能导航' });
  const dialog = page.getByRole('dialog');
  if (!(await page.evaluate(() => Boolean(localStorage.getItem('agentic.token'))))) {
    if (!(await dialog.isVisible()))
      await page.getByRole('button', { name: '连接', exact: true }).click();
    await dialog.getByLabel('访问令牌').fill('workspace-test-token');
    await dialog.getByRole('button', { name: '连接', exact: true }).click();
  }
  await expect(nav).toBeVisible();
}

async function createProject(page: Page, title: string) {
  await page.getByRole('button', { name: '新建项目' }).click();
  await page.getByLabel('项目名称').fill(`${title} project`);
  await page.getByRole('button', { name: '创建', exact: true }).click();
  await expect(page.getByLabel('项目', { exact: true })).toContainText(`${title} project`);
}

test('edits and executes a plan, previews its output, and continues from a checkpoint', async ({
  page,
}) => {
  await page.goto('/');
  await page.getByRole('button', { name: '连接', exact: true }).click();
  await page.getByLabel('访问令牌').fill('incorrect');
  await page.getByRole('dialog').getByRole('button', { name: '连接', exact: true }).click();
  await expect(page.getByRole('dialog').getByRole('status')).toHaveText('unauthorized');
  await unlock(page);
  await createProject(page, 'Plan');

  await page.getByLabel('消息', { exact: true }).fill('plan this');
  await page.getByRole('button', { name: '规划', exact: true }).click();
  await expect(page.getByLabel('计划步骤 1')).toHaveValue('Draft a reply');
  await page.getByLabel('计划步骤 1').fill('Edited step');
  await page.getByRole('button', { name: '执行计划' }).click();
  await expect(page.getByRole('status')).toContainText('已完成');
  await expect(page.getByText('输入 tokens', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'output.txt' }).click();
  await expect(page.locator('.preview')).toContainText('Edited step');

  await page.getByRole('link', { name: '产物', exact: true }).click();
  await expect(page).toHaveURL(/#\/artifacts$/);
  await page.getByRole('button', { name: 'output.txt' }).click();
  await expect(page.getByRole('region', { name: '产物预览' })).toContainText('Edited step');
  await page.getByRole('link', { name: '对话', exact: true }).click();
  await expect(page).toHaveURL(/#\/sessions$/);

  page.once('dialog', (dialog) => dialog.accept('Continued branch'));
  await page.getByRole('button', { name: '从检查点分支并继续' }).click();
  await expect(page.getByRole('heading', { name: 'Continued branch', exact: true })).toBeVisible();
  await expect(page.getByRole('status')).toContainText('已完成');
  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
    .toBeLessThanOrEqual(1280);
  await page.screenshot({ path: 'test-results/workspace-desktop.png' });
});

test('reloads a pending approval and keeps mobile controls within the viewport', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  await unlock(page);

  await page.getByLabel('消息', { exact: true }).fill('review this');
  await page.getByRole('button', { name: '发送', exact: true }).click();
  await expect(page.getByRole('heading', { name: '工具审批' })).toBeVisible();
  await expect(page.getByText('Agent · chat')).toBeVisible();
  await page.reload();
  await unlock(page);
  await expect(page.getByRole('heading', { name: '工具审批' })).toBeVisible();
  await page.getByRole('button', { name: '批准执行' }).click();
  await expect(
    page.getByRole('region', { name: '对话', exact: true }).getByText('echo: recorded'),
  ).toBeVisible();
  await expect(page.getByRole('heading', { name: '工具审批' })).toHaveCount(0);
  await page.locator('.tool-card summary').first().click();
  await expect(page.locator('.tool-card .tool-body').first()).toContainText('recorded');
  await page.getByRole('button', { name: '详情', exact: true }).click();
  await expect(page.getByRole('complementary', { name: '运行详情' })).toBeVisible();
  await page.getByRole('button', { name: '详情', exact: true }).click();
  await expect(page.getByRole('complementary', { name: '运行详情' })).toHaveCount(0);
  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
    .toBeLessThanOrEqual(390);
  await page.screenshot({ path: 'test-results/workspace-mobile.png', fullPage: true });
});

test('opens and cancels a paused background task', async ({ page }) => {
  await page.goto('/');
  await unlock(page);

  await page.getByLabel('消息', { exact: true }).fill('review this');
  await page.getByRole('button', { name: '后台运行' }).click();
  await expect(page.getByRole('heading', { name: '工具审批' })).toBeVisible();
  await page.getByRole('button', { name: '停止', exact: true }).click();
  await expect(page).toHaveURL(/#\/tasks$/);
  await page.getByRole('button', { name: '未完成', exact: true }).click();
  await expect(page.locator('.task-card[data-status="cancelled"]')).toContainText('已取消');
  await expect(page.getByRole('heading', { name: '工具审批' })).toHaveCount(0);
  await page.getByRole('link', { name: '对话', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'review this', exact: true })).toBeVisible();
});

test('starts a chat from the first message and retains it in history', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('heading', { name: '今天，想聊点什么？' })).toBeVisible();
  await page.getByLabel('消息', { exact: true }).fill('First chat from home');
  await page.getByLabel('消息', { exact: true }).press('Enter');
  await expect(page.getByRole('dialog')).toBeVisible();
  await unlock(page);
  await expect(
    page
      .getByRole('region', { name: '对话' })
      .getByText('echo: First chat from home', { exact: true }),
  ).toBeVisible();
  await page.getByRole('button', { name: '新对话', exact: true }).click();
  await expect(page.getByRole('heading', { name: '今天，想聊点什么？' })).toBeVisible();
  await expect(page.getByRole('complementary', { name: '运行详情' })).toHaveCount(0);
  await page.getByRole('button', { name: 'First chat from home', exact: true }).click();
  await expect(
    page
      .getByRole('region', { name: '对话' })
      .getByText('echo: First chat from home', { exact: true }),
  ).toBeVisible();
});

test('composer chooses model, permission, workdir, attachment and exposes voice input', async ({
  page,
}) => {
  await page.goto('/');
  await unlock(page);

  await expect(page.getByRole('button', { name: '模型选择' })).toContainText('agnes-3.0-flash');
  await page.getByRole('button', { name: '模型选择' }).click();
  await page.getByRole('menuitemradio', { name: /fast-mini/ }).click();
  await expect(page.getByRole('button', { name: '模型选择' })).toContainText('fast-mini');

  await page.getByRole('button', { name: '权限审批' }).click();
  await page.getByRole('menuitemradio', { name: /自动批准/ }).click();
  await expect(page.getByRole('button', { name: '权限审批' })).toContainText('自动批准');
  await page.getByRole('button', { name: '权限审批' }).click();
  await page.getByRole('menuitemradio', { name: /逐项审批/ }).click();
  await expect(page.getByRole('button', { name: '权限审批' })).toContainText('需审批');

  await page.getByRole('button', { name: '工作目录' }).click();
  await page.getByLabel('工作目录路径').fill('/workspace/demo');
  await page.getByRole('button', { name: '应用', exact: true }).click();
  await expect(page.getByRole('button', { name: '工作目录' })).toContainText('demo');

  await page.locator('input[type="file"]').setInputFiles({
    name: 'notes.txt',
    mimeType: 'text/plain',
    buffer: Buffer.from('附件里的关键结论'),
  });
  await expect(page.locator('.attachment-chip')).toContainText('notes.txt');
  await expect(page.getByRole('button', { name: '语音输入' })).toBeVisible();

  const pending = page.waitForRequest(
    (request) => request.url().includes('/v1/chat/stream') && request.method() === 'POST',
  );
  await page.getByLabel('消息', { exact: true }).fill('check controls');
  await page.getByRole('button', { name: '发送', exact: true }).click();
  const body = JSON.parse((await pending).postData() ?? '{}') as {
    model?: string;
    input?: string;
  };
  expect(body.model).toBe('fast-mini');
  expect(body.input).toContain('[工作目录: /workspace/demo]');
  expect(body.input).toContain('<附件 name="notes.txt">');
  expect(body.input).toContain('附件里的关键结论');
  await expect(page.locator('.msg-workdir')).toContainText('/workspace/demo');
  await expect(page.locator('.msg-attachment summary')).toContainText('notes.txt');
});

test('remembers the connection across reloads and lock clears it', async ({ page }) => {
  await page.goto('/');
  await unlock(page);
  await page.reload();
  await expect(page.getByRole('navigation', { name: '功能导航' })).toBeVisible();
  await expect(page.getByRole('dialog')).toBeHidden();
  await page.getByRole('link', { name: '记忆', exact: true }).click();
  await expect(page).toHaveURL(/#\/memory$/);
  await page.getByRole('banner').getByRole('button', { name: '锁定工作区' }).click();
  await expect(page.getByRole('button', { name: '连接', exact: true })).toBeVisible();
  await expect(page.getByRole('navigation', { name: '功能导航' })).toHaveCount(0);
});

test('auto-approve permission mode approves pending tool calls', async ({ page }) => {
  await page.goto('/');
  await unlock(page);
  await page.getByRole('button', { name: '权限审批' }).click();
  await page.getByRole('menuitemradio', { name: /自动批准/ }).click();
  await page.getByLabel('消息', { exact: true }).fill('review this');
  await page.getByRole('button', { name: '发送', exact: true }).click();
  await expect(
    page.getByRole('region', { name: '对话', exact: true }).getByText('echo: recorded'),
  ).toBeVisible();
});
