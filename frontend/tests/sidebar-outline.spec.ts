import { expect, test, type APIRequestContext } from '@playwright/test';
import { resetConfig } from './reset-config';

const headers = { Authorization: 'Bearer workspace-test-token' };

test.beforeEach(async ({ request }) => {
  await resetConfig(request);
});

async function seedThread(request: APIRequestContext, stamp: string, turns: number) {
  const project = await request.post('/v1/projects', {
    headers,
    data: { title: `目录项目 ${stamp}` },
  });
  const projectId = ((await project.json()) as { id: string }).id;
  const session = await request.post(`/v1/projects/${projectId}/sessions`, {
    headers,
    data: { title: `目录会话 ${stamp}` },
  });
  const sessionId = ((await session.json()) as { id: string }).id;
  for (let turn = 1; turn <= turns; turn += 1) {
    const chat = await request.post('/v1/chat', {
      headers,
      data: { input: `第 ${turn} 问 ${stamp}`, session_id: sessionId },
    });
    expect(chat.ok()).toBe(true);
  }
  return { projectId, sessionTitle: `目录会话 ${stamp}` };
}

test('lists the questions of the open chat and jumps to one', async ({ page, request }) => {
  const stamp = Date.now().toString().slice(-6);
  const { projectId, sessionTitle } = await seedThread(request, stamp, 6);
  await page.goto('/');
  await page.getByLabel('项目', { exact: true }).selectOption(projectId);
  await page.getByRole('button', { name: sessionTitle, exact: true }).click();

  const outline = page.getByRole('region', { name: '本对话目录' });
  await expect(outline).toBeVisible();
  await expect(outline.locator('.side-outline-item')).toHaveCount(6);
  await expect(outline.locator('.side-outline-item').nth(2)).toContainText(`第 3 问`);

  const target = page.locator('.msg.user[data-message="4"]');
  await outline.locator('.side-outline-item').nth(2).click();
  await expect(target).toBeInViewport();
  await expect(target).toHaveClass(/msg-anchor/, { timeout: 1500 });
});

test('keeps the outline out of the way for short chats', async ({ page, request }) => {
  const stamp = Date.now().toString().slice(-6);
  const { projectId, sessionTitle } = await seedThread(request, stamp, 2);
  await page.goto('/');
  await page.getByLabel('项目', { exact: true }).selectOption(projectId);
  await page.getByRole('button', { name: sessionTitle, exact: true }).click();
  await expect(page.locator('.msg.user')).toHaveCount(2);
  await expect(page.getByRole('region', { name: '本对话目录' })).toHaveCount(0);
});
