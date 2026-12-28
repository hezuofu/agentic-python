import { expect, test, type APIRequestContext } from '@playwright/test';
import { resetConfig } from './reset-config';

const headers = { Authorization: 'Bearer workspace-test-token' };

test.beforeEach(async ({ request }) => {
  await resetConfig(request);
});

async function seedProject(request: APIRequestContext, title: string, sessions: string[]) {
  const project = await request.post('/v1/projects', { headers, data: { title } });
  expect(project.status()).toBe(201);
  const { id } = (await project.json()) as { id: string };
  const ids: string[] = [];
  for (const sessionTitle of sessions) {
    const session = await request.post(`/v1/projects/${id}/sessions`, {
      headers,
      data: { title: sessionTitle },
    });
    expect(session.status()).toBe(201);
    ids.push(((await session.json()) as { id: string }).id);
  }
  return { id, ids };
}

test('archives a conversation into its own group and restores it', async ({ page, request }) => {
  const stamp = Date.now().toString().slice(-6);
  const title = `待归档 ${stamp}`;
  const project = await seedProject(request, `治理 ${stamp}`, [title]);
  const [sessionId] = project.ids;
  await page.goto('/');
  const picker = page.getByLabel('项目', { exact: true });
  await picker.selectOption(project.id);
  const row = page.getByRole('button', { name: title, exact: true });
  await expect(row).toBeVisible();

  await page.getByRole('button', { name: `归档 ${title}` }).click();
  const archived = page.locator('.side-archived');
  await expect(archived.getByRole('button', { name: title, exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: `取消归档 ${title}` })).toBeVisible();

  const state = await request.get(`/v1/sessions/${sessionId}`, { headers });
  expect(((await state.json()) as { archived: boolean }).archived).toBe(true);

  await page.getByRole('button', { name: `取消归档 ${title}` }).click();
  await expect(page.locator('.side-archived')).toHaveCount(0);
  await expect(page.getByRole('button', { name: `归档 ${title}` })).toBeVisible();
});

test('switches sidebar grouping between projects and time buckets', async ({ page, request }) => {
  const stamp = Date.now().toString().slice(-6);
  const groupTitle = `分组 ${stamp}`;
  const project = await seedProject(request, groupTitle, [`新会话 ${stamp}`]);
  await page.goto('/');
  await page.getByLabel('项目', { exact: true }).selectOption(project.id);
  const byProject = page.getByRole('button', { name: '按项目分组' });
  const byTime = page.getByRole('button', { name: '按时间分组' });
  await expect(byProject).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('.side-group-toggle', { hasText: groupTitle })).toBeVisible();

  await byTime.click();
  await expect(byTime).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('.side-group-toggle', { hasText: '今天' })).toBeVisible();
  await expect(page.locator('.side-group-toggle', { hasText: groupTitle })).toHaveCount(0);

  await page.reload();
  await expect(page.getByRole('button', { name: '按时间分组' })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  await page.getByRole('button', { name: '按项目分组' }).click();
  await expect(page.locator('.side-group-toggle', { hasText: groupTitle })).toBeVisible();
});

test('renames then deletes a project from the sidebar footer', async ({ page, request }) => {
  const stamp = Date.now().toString().slice(-6);
  const title = `项目治理 ${stamp}`;
  const renamed = `${title} 改名`;
  const project = await seedProject(request, title, [`会话 ${stamp}`]);
  await page.goto('/');
  const picker = page.getByLabel('项目', { exact: true });
  await picker.selectOption(project.id);

  await page.getByRole('button', { name: `重命名项目 ${title}` }).click();
  await page.getByLabel('项目新名称').fill(renamed);
  await page.getByRole('button', { name: '保存', exact: true }).click();
  await expect(picker).toContainText(renamed);
  const listed = (await (await request.get('/v1/projects', { headers })).json()) as {
    id: string;
    title: string;
  }[];
  expect(listed.find((item) => item.id === project.id)?.title).toBe(renamed);

  await page.getByRole('button', { name: `删除项目 ${renamed}` }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByRole('button', { name: '删除项目', exact: true }).click();
  await expect(dialog).toBeHidden();
  await expect(dialog).toBeHidden();
  await expect(picker).not.toContainText(renamed);
  const gone = await request.get(`/v1/projects/${project.id}/sessions`, { headers });
  expect(gone.status()).toBe(404);
});

test('ignores a cross-tab refresh that completes after a project switch', async ({
  page,
  request,
}) => {
  const stamp = Date.now().toString();
  const oldTitle = `Old session ${stamp}`;
  const newTitle = `New session ${stamp}`;
  const previous = await seedProject(request, `Previous ${stamp}`, [oldTitle]);
  const next = await seedProject(request, `Next ${stamp}`, [newTitle]);
  await page.goto('/');
  const picker = page.getByLabel('项目', { exact: true });
  await picker.selectOption(previous.id);
  const previousRow = page.getByRole('button', { name: oldTitle, exact: true });
  await expect(previousRow).toBeVisible();

  const oldList = `**/v1/projects/${previous.id}/sessions?archived=active`;
  let release = () => {};
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route(oldList, async (route) => {
    const response = await route.fetch();
    await gate;
    await route.fulfill({ response });
  });
  try {
    const requested = page.waitForRequest(oldList);
    const finished = page.waitForEvent('requestfinished', (req) =>
      req.url().endsWith(oldList.slice(2)),
    );
    await page.evaluate((projectId) => {
      const channel = new BroadcastChannel('agentic.workspace.v1');
      channel.postMessage({ kind: 'sessions', projectId });
      channel.close();
    }, previous.id);
    await requested;
    await picker.selectOption(next.id);
    const nextRow = page.getByRole('button', { name: newTitle, exact: true });
    await expect(nextRow).toBeVisible();
    release();
    await finished;
    await page.evaluate(
      () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
    );
    await expect(nextRow).toBeVisible();
    await expect(previousRow).toHaveCount(0);
  } finally {
    release();
  }
});

test('opens a search hit at the message that matched', async ({ page, request }) => {
  const stamp = Date.now().toString().slice(-6);
  const keyword = `命中词 ${stamp}`;
  const project = await seedProject(request, `检索定位 ${stamp}`, [`定位会话 ${stamp}`]);
  const [sessionId] = project.ids;
  for (const input of [`第一句 ${stamp}`, keyword]) {
    const chat = await request.post('/v1/chat', {
      headers,
      data: { input, session_id: sessionId },
    });
    expect(chat.ok()).toBe(true);
  }
  await page.goto('/');
  await page.getByLabel('搜索对话').fill(keyword);
  const results = page.getByRole('region', { name: '搜索结果' });
  const hit = results.getByRole('button', { name: new RegExp(`定位会话 ${stamp}`) });
  await expect(hit).toContainText(keyword);
  await hit.click();
  await expect(page.getByLabel('查找关键词')).toHaveValue(keyword);
  await expect(page.locator('[data-message="2"]')).toBeInViewport();
});
