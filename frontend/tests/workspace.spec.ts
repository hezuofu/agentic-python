import { expect, test, type Page } from '@playwright/test';
import { resetConfig } from './reset-config';

test.beforeEach(async ({ request }) => {
  await resetConfig(request);
});

async function unlock(page: Page) {
  const nav = page.getByRole('navigation', { name: '功能导航' });
  // The preview server auto-connects with a demo token on load; just wait for it.
  await expect(nav).toBeVisible();
  await expect(page.getByRole('dialog')).toBeHidden();
}

async function createProject(page: Page, title: string) {
  await page.getByRole('button', { name: '新建项目' }).click();
  await page.getByLabel('项目名称').fill(`${title} project`);
  await page.getByRole('button', { name: '创建', exact: true }).click();
  await expect(page.getByLabel('项目', { exact: true })).toContainText(`${title} project`);
}

test('searches persisted messages across projects and opens the matching conversation', async ({
  page,
  request,
}) => {
  const headers = { Authorization: 'Bearer workspace-test-token' };
  const project = await request.post('/v1/projects', {
    headers,
    data: { title: 'Archive project' },
  });
  expect(project.status()).toBe(201);
  const session = await request.post(`/v1/projects/${(await project.json()).id}/sessions`, {
    headers,
    data: { title: 'Quarterly notes' },
  });
  expect(session.status()).toBe(201);
  const sessionId = (await session.json()).id as string;
  const message = 'Archive-only keyword 8649';
  const chat = await request.post('/v1/chat', {
    headers,
    data: { input: message, session_id: sessionId },
  });
  expect(chat.ok()).toBe(true);
  await page.goto('/');
  await unlock(page);
  await createProject(page, 'Search origin');
  const originMessage = 'Keep the current conversation open';
  await page.getByLabel('消息', { exact: true }).fill(originMessage);
  await page.getByRole('button', { name: '发送', exact: true }).click();
  const conversation = page.getByRole('region', { name: '对话', exact: true });
  await expect(conversation.getByText(`echo: ${originMessage}`, { exact: true })).toBeVisible();

  const search = page.getByRole('searchbox', { name: '搜索对话' });
  const results = page.getByRole('region', { name: '搜索结果' });
  await page.route('**/v1/sessions/search', (route) => route.fulfill({ status: 503 }), {
    times: 1,
  });
  await search.fill('keyword 8649');
  await expect(results.getByText('搜索失败')).toBeVisible();
  await results.getByRole('button', { name: '重试搜索' }).click();
  await expect(
    results.getByRole('button', { name: /Quarterly notes.*Archive project/ }),
  ).toBeVisible();
  await search.fill('no matching conversation 8649');
  await expect(results.getByText('没有匹配的对话')).toBeVisible();
  await search.clear();
  await expect(page.getByRole('region', { name: '历史对话' })).toBeVisible();

  await search.fill('keyword 8649');
  const match = results.getByRole('button', { name: /Quarterly notes.*Archive project/ });
  await page.route(
    `**/v1/sessions/${sessionId}`,
    (route) => route.fulfill({ status: 404, json: { code: 'session_not_found' } }),
    { times: 1 },
  );
  await match.click();
  await expect(page.locator('.app-notice')).toHaveText('session not found');
  await expect(page.getByLabel('项目', { exact: true })).toContainText('Search origin project');
  await expect(conversation.getByText(`echo: ${originMessage}`, { exact: true })).toBeVisible();
  await match.click();
  await expect(page.getByLabel('项目', { exact: true })).toContainText('Archive project');
  await expect(
    page
      .getByRole('region', { name: '对话', exact: true })
      .getByText(`echo: ${message}`, { exact: true }),
  ).toBeVisible();
  await expect(search).toHaveValue('');
});

test('paginates mobile search and ignores a superseded request', async ({ page, request }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const headers = { Authorization: 'Bearer workspace-test-token' };
  const project = await request.post('/v1/projects', { headers, data: { title: 'Paged archive' } });
  expect(project.status()).toBe(201);
  const projectId = (await project.json()).id as string;
  for (let i = 0; i < 21; i += 1) {
    const response = await request.post(`/v1/projects/${projectId}/sessions`, {
      headers,
      data: { title: `Paged history 6174 result ${i}` },
    });
    expect(response.status()).toBe(201);
  }
  await page.goto('/');
  await unlock(page);
  const search = page.getByRole('searchbox', { name: '搜索对话' });
  await page.getByRole('button', { name: '打开侧边栏' }).click();
  const results = page.getByRole('region', { name: '搜索结果' });
  const matches = results.getByRole('button', { name: /Paged history 6174/ });

  let releaseOld!: () => void;
  const oldGate = new Promise<void>((resolve) => (releaseOld = resolve));
  let finishOld!: () => void;
  const oldFinished = new Promise<void>((resolve) => (finishOld = resolve));
  await page.route('**/v1/sessions/search', async (route) => {
    if (route.request().postDataJSON().query !== 'slow obsolete query 6174') {
      await route.continue();
      return;
    }
    const oldResponse = await route.fetch();
    await oldGate;
    try {
      await route.fulfill({ response: oldResponse });
    } catch {
      // The browser may have already aborted the superseded request.
    } finally {
      finishOld();
    }
  });
  const oldStarted = page.waitForRequest(
    (req) =>
      req.url().endsWith('/sessions/search') && req.postData()?.includes('slow obsolete') === true,
  );
  try {
    await search.fill('slow obsolete query 6174');
    await oldStarted;
    await search.fill('Paged history 6174');
    await expect(matches).toHaveCount(20);
  } finally {
    releaseOld();
  }
  await oldFinished;
  await expect(matches).toHaveCount(20);
  await results.getByRole('button', { name: '下一页' }).click();
  await expect(matches).toHaveCount(1);
  await expect(results.getByRole('button', { name: '下一页' })).toHaveCount(0);
  await results.getByRole('button', { name: '上一页' }).click();
  await expect(matches).toHaveCount(20);
  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
    .toBeLessThanOrEqual(390);
  const title = await matches.first().getAttribute('title');
  await matches.first().click();
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(title ?? '');
});

test('edits and executes a plan, previews its output, and continues from a checkpoint', async ({
  page,
}) => {
  await page.goto('/');
  await unlock(page);
  await createProject(page, 'Plan');

  await page.getByLabel('消息', { exact: true }).fill('plan this');
  await page.getByRole('button', { name: '规划', exact: true }).click();
  await expect(page.getByLabel('计划步骤 1')).toHaveValue('Draft a reply');
  await page.getByLabel('计划步骤 1').fill('Edited step');
  await page.getByRole('button', { name: '执行计划' }).click();
  await expect(page.getByRole('status')).toContainText('已完成');
  const inspector = page.getByRole('complementary', { name: '运行详情' });
  const details = page.getByRole('button', { name: '详情', exact: true });
  await expect(inspector).toBeVisible();
  await details.click();
  await expect(inspector).toHaveCount(0);
  await details.click();
  await expect(page.getByText('输入 tokens', { exact: true })).toBeVisible();
  await expect(inspector.getByRole('button', { name: 'output.txt' })).toHaveCount(0);
  await inspector.getByRole('button', { name: '产物', exact: true }).click();
  await expect(inspector.getByText('输入 tokens', { exact: true })).toHaveCount(0);
  await page.getByRole('button', { name: 'output.txt' }).click();
  await expect(page.locator('.preview')).toContainText('Edited step');

  await page.getByRole('link', { name: '产物', exact: true }).click();
  await expect(page).toHaveURL(/#\/artifacts$/);
  await page.getByRole('button', { name: 'output.txt' }).click();
  await expect(page.getByRole('region', { name: '产物预览' })).toContainText('Edited step');
  await page.getByRole('link', { name: 'Agentic 首页' }).click();
  await expect(page).toHaveURL(/#\/sessions$/);

  await inspector.getByRole('button', { name: '版本', exact: true }).click();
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
  await page.getByRole('button', { name: '关闭运行详情', exact: true }).click();
  await expect(page.getByRole('complementary', { name: '运行详情' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: '详情', exact: true })).toBeFocused();
  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
    .toBeLessThanOrEqual(390);
  await page.screenshot({ path: 'test-results/workspace-mobile.png', fullPage: true });
});

test('has no background-run entry or standalone tasks page', async ({ page }) => {
  await page.goto('/');
  await unlock(page);

  const conversation = page.getByRole('region', { name: '对话', exact: true });
  const backgroundButton = conversation.getByRole('button', { name: /后台任务|后台运行/ });
  const message = conversation.getByLabel('消息', { exact: true });
  const send = conversation.getByRole('button', { name: '发送', exact: true });
  const plan = conversation.getByRole('button', { name: '规划', exact: true });

  await expect(backgroundButton).toHaveCount(0);
  await message.fill('Foreground chat only');
  await expect(plan).toBeEnabled();
  await send.click();
  const reply = conversation.getByText('echo: Foreground chat only', { exact: true });
  await expect(reply).toBeVisible();
  await message.fill('Follow-up message');
  await expect(send).toBeEnabled();
  await expect(plan).toBeEnabled();
  await expect(backgroundButton).toHaveCount(0);

  await page.goto('/#/tasks');
  await expect(reply).toBeVisible();
  await expect(page.getByRole('heading', { name: '后台任务' })).toHaveCount(0);
});

test('starts a chat from the first message and retains it in history', async ({ page }) => {
  await page.goto('/');
  await unlock(page);
  await expect(page.getByRole('heading', { name: '今天，想聊点什么？' })).toBeVisible();
  await page.getByLabel('消息', { exact: true }).fill('First chat from home');
  await page.getByLabel('消息', { exact: true }).press('Enter');
  await expect(
    page
      .getByRole('region', { name: '对话' })
      .getByText('echo: First chat from home', { exact: true }),
  ).toBeVisible();
  await page.getByRole('button', { name: '新对话', exact: true }).click();
  await expect(page.getByRole('heading', { name: '今天，想聊点什么？' })).toBeVisible();
  // The run-details panel is contextual: an empty home stays uncluttered.
  await expect(page.getByRole('complementary', { name: '运行详情' })).toHaveCount(0);
  await page.getByRole('button', { name: 'First chat from home', exact: true }).click();
  await expect(
    page
      .getByRole('region', { name: '对话' })
      .getByText('echo: First chat from home', { exact: true }),
  ).toBeVisible();
  await expect(page.getByRole('complementary', { name: '运行详情' })).toBeVisible();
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

test('shows the submitted user message while the model response is pending', async ({ page }) => {
  await page.goto('/');
  await unlock(page);
  await createProject(page, 'Pending message');

  let releaseResponse!: () => void;
  const responseGate = new Promise<void>((resolve) => (releaseResponse = resolve));
  await page.route('**/v1/chat/stream*', async (route) => {
    await responseGate;
    await route.fulfill({
      status: 200,
      contentType: 'text/event-stream',
      body: [
        'event: error',
        'data: {"run_id":"pending-test","code":"model_unavailable"}',
        '',
        '',
      ].join('\n'),
    });
  });

  const message = 'Show this immediately while waiting';
  await page.getByLabel('消息', { exact: true }).fill(message);
  await page.locator('form.composer button.send-btn').click();
  const conversation = page.locator('.conversation');
  await expect(conversation.getByText(message, { exact: true })).toBeVisible();

  releaseResponse();
  await expect(conversation.getByRole('status')).toHaveText('model unavailable');
  await expect(conversation.getByText(message, { exact: true })).toBeVisible();
});

test('stays locked after reload until manually connected', async ({ page, request }) => {
  await page.goto('/');
  await unlock(page);
  await page.reload();
  await expect(page.getByRole('navigation', { name: '功能导航' })).toBeVisible();
  await expect(page.getByRole('dialog')).toBeHidden();
  await page.getByRole('link', { name: '记忆', exact: true }).click();
  await expect(page).toHaveURL(/#\/memory$/);
  const attempted = new Set<string>();
  page.on('request', (item) => {
    const path = new URL(item.url()).pathname;
    if (path.startsWith('/v1/')) attempted.add(path);
  });
  await Promise.all([
    page.waitForEvent('load'),
    page.getByRole('banner').getByRole('button', { name: '锁定工作区' }).click(),
  ]);
  await page.reload({ waitUntil: 'networkidle' });
  await expect(page.locator('.side-connect-cta')).toBeVisible();
  expect(attempted.has('/v1/local-session')).toBe(false);
  expect(await page.evaluate(() => localStorage.getItem('agentic.token') === null)).toBe(true);

  await page.locator('.side-connect-cta').click();
  const form = page.getByRole('dialog');
  await form.getByLabel('访问令牌').fill('incorrect');
  await form.getByRole('button', { name: '连接', exact: true }).click();
  await expect(form.getByRole('status')).toHaveText('unauthorized');
  const response = await request.get('/v1/local-session');
  await form.getByLabel('访问令牌').fill((await response.json()).token as string);
  await form.getByRole('button', { name: '连接', exact: true }).click();
  await expect(form).toBeHidden();
  await expect(page.getByRole('banner').getByRole('button', { name: '锁定工作区' })).toBeVisible();
});

test('keeps the delete confirmation open on failure and allows retry', async ({ page }) => {
  const title = 'Delete failure regression';
  await page.goto('/');
  await page.getByLabel('消息', { exact: true }).fill(title);
  await page.getByRole('button', { name: '发送', exact: true }).click();
  await expect(page.getByText(`echo: ${title}`, { exact: true })).toBeVisible();
  let rejected = false;
  await page.route(
    (url) => url.pathname.startsWith('/v1/sessions/'),
    async (route) => {
      if (route.request().method() !== 'DELETE' || rejected) return route.continue();
      rejected = true;
      await route.fulfill({ status: 503, json: { code: 'delete_failed' } });
    },
  );
  await page.getByRole('button', { name: `删除对话 ${title}` }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByRole('button', { name: '删除', exact: true }).click();
  await expect(dialog.getByRole('alert')).toHaveText('delete failed');
  await dialog.getByRole('button', { name: '删除', exact: true }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByRole('button', { name: title, exact: true })).toHaveCount(0);
});

test('keeps icon navigation usable with the desktop sidebar collapsed', async ({ page }) => {
  await page.goto('/');
  await unlock(page);
  const sidebar = page.getByRole('complementary', { name: '侧边栏' });
  await sidebar.getByRole('button', { name: '收起侧栏' }).click();
  const agents = sidebar.getByRole('link', { name: '多智能体' });
  await expect(agents).toBeInViewport();
  await expect(agents.getByText('多智能体')).toBeHidden();
  await expect(sidebar.getByRole('region', { name: '历史对话' })).toHaveCount(0);
  await agents.click();
  await expect(page).toHaveURL(/#\/agents$/);
  await expect(agents).toHaveAttribute('aria-current', 'page');
  await sidebar.getByRole('button', { name: '搜索对话' }).click();
  await expect(sidebar.getByRole('searchbox', { name: '搜索对话' })).toBeFocused();
  await expect(agents.getByText('多智能体')).toBeVisible();
});

test('keeps the mobile composer usable and dismisses a tool menu with Escape', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  await page.goto('/');
  await unlock(page);
  const field = page.getByRole('textbox', { name: '消息', exact: true });
  await field.fill('保留已有草稿');
  await page.getByRole('button', { name: '帮我规划' }).click();
  await expect(field).toHaveValue('保留已有草稿');
  await expect(field).toBeFocused();
  const workdir = page.getByRole('button', { name: '工作目录', exact: true });
  await workdir.click();
  const menu = page.locator('.tool-popover').filter({ has: page.getByLabel('工作目录路径') });
  await expect(menu).toBeVisible();
  const box = await menu.boundingBox();
  expect(box?.x).toBeGreaterThanOrEqual(0);
  expect((box?.x ?? 0) + (box?.width ?? 0)).toBeLessThanOrEqual(320);
  await page.getByLabel('工作目录路径').press('Escape');
  await expect(menu).toBeHidden();
  await expect(workdir).toBeFocused();
  await expect(page.getByRole('button', { name: '发送', exact: true })).toBeInViewport();
  await expect(page.getByRole('navigation', { name: '页面切换' })).toHaveCount(0);
  const memory = page
    .getByRole('navigation', { name: '功能导航' })
    .getByRole('link', { name: '记忆' });
  await expect(memory).toBeInViewport();
  await expect(memory.getByText('记忆')).toBeHidden();
  await page.getByRole('button', { name: '打开侧边栏' }).click();
  await expect(memory.getByText('记忆')).toBeVisible();
  await page
    .getByRole('navigation', { name: '功能导航' })
    .getByRole('link', { name: '记忆' })
    .click();
  await expect(page).toHaveURL(/#\/memory$/);
});

test('returns to the latest message and copies the original reply', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  await page.goto('/');
  await unlock(page);
  const input = Array.from({ length: 64 }, (_, index) => `Paragraph ${index + 1}`).join('\n\n');
  await page.getByRole('textbox', { name: '消息', exact: true }).fill(input);
  await page.getByRole('button', { name: '发送', exact: true }).click();
  const copy = page.getByRole('button', { name: '复制回复' });
  await expect(copy).toBeInViewport();
  const thread = page.locator('.thread-scroll');
  await thread.evaluate((node) => (node.scrollTop = 0));
  const latest = page.getByRole('button', { name: '回到最新消息' });
  await expect(latest).toBeVisible();
  await latest.click();
  await expect(latest).toHaveCount(0);
  await expect(copy).toBeInViewport();
  await copy.click();
  await expect
    .poll(() =>
      page.evaluate(async () => (await navigator.clipboard.readText()).replaceAll('\r\n', '\n')),
    )
    .toBe(`echo: ${input}`);
});

test('keeps wide Markdown inside the conversation on desktop and mobile', async ({
  page,
}, info) => {
  await page.setViewportSize({ width: 1100, height: 760 });
  await page.goto('/');
  await unlock(page);
  const cells = Array.from({ length: 24 }, (_, index) => `Field ${index + 1}`);
  const row = (items: string[]) => `| ${items.join(' | ')} |`;
  const input = [
    'Reading layout',
    '## Sample reply',
    ['```text', 'x'.repeat(300), '```'].join('\n'),
    [row(cells), row(cells.map(() => '---')), row(cells)].join('\n'),
  ].join('\n\n');
  await page.getByRole('textbox', { name: '消息', exact: true }).fill(input);
  await page.getByRole('button', { name: '发送', exact: true }).click();
  const reply = page.locator('.msg.assistant:not(.live)');
  await expect(reply.getByRole('heading', { name: 'Sample reply' })).toBeVisible();
  await expect(page.getByRole('complementary', { name: '运行详情' })).toBeVisible();
  const table = reply.getByRole('region', { name: '回复表格' });
  const code = reply.locator('pre');
  await expect(table.getByRole('columnheader')).toHaveCount(24);
  for (const width of [1100, 360]) {
    if (width === 360) {
      await page.getByRole('button', { name: '详情', exact: true }).click();
      await page.setViewportSize({ width, height: 760 });
    }
    for (const panel of [code, table]) {
      await expect
        .poll(() => panel.evaluate((node) => node.scrollWidth > node.clientWidth))
        .toBe(true);
    }
    await expect
      .poll(() =>
        page.locator('.thread-scroll').evaluate((node) => node.scrollWidth - node.clientWidth),
      )
      .toBeLessThanOrEqual(1);
    await reply.getByRole('heading', { name: 'Sample reply' }).scrollIntoViewIfNeeded();
    await page.screenshot({ path: info.outputPath(`conversation-${width}.png`) });
  }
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
