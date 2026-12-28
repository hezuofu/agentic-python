import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { resetConfig } from './reset-config';

const headers = { Authorization: 'Bearer workspace-test-token' };

test.beforeEach(async ({ request }) => {
  await resetConfig(request);
});

async function seedChat(request: APIRequestContext, stamp: string) {
  const project = await request.post('/v1/projects', {
    headers,
    data: { title: `菜单项目 ${stamp}` },
  });
  const projectId = ((await project.json()) as { id: string }).id;
  const session = await request.post(`/v1/projects/${projectId}/sessions`, {
    headers,
    data: { title: `菜单会话 ${stamp}` },
  });
  const sessionId = ((await session.json()) as { id: string }).id;
  const chat = await request.post('/v1/chat', {
    headers,
    data: { input: `菜单正文 ${stamp}`, session_id: sessionId },
  });
  expect(chat.ok()).toBe(true);
  return { projectId, projectTitle: `菜单项目 ${stamp}`, sessionTitle: `菜单会话 ${stamp}` };
}

async function openMenu(page: Page) {
  await page.getByRole('button', { name: '会话菜单' }).click();
  return page.getByRole('menu', { name: '会话菜单' });
}

test('closes the title menu on Escape and on an outside click', async ({ page, request }) => {
  const stamp = Date.now().toString().slice(-6);
  const { projectId } = await seedChat(request, stamp);
  await page.goto('/');
  await page.getByLabel('项目', { exact: true }).selectOption(projectId);
  const trigger = page.getByRole('button', { name: '会话菜单' });

  const menu = await openMenu(page);
  await expect(menu.getByRole('menuitem', { name: /新建对话/ })).toBeFocused();
  await expect(menu.getByRole('menuitem', { name: '重命名对话' })).toBeEnabled();
  await page.keyboard.press('ArrowDown');
  await expect(menu.getByRole('menuitem', { name: '重命名对话' })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(menu).toHaveCount(0);
  await expect(trigger).toBeFocused();

  const again = await openMenu(page);
  await page.getByLabel('消息', { exact: true }).click();
  await expect(again).toHaveCount(0);
  await expect(trigger).toHaveAttribute('aria-expanded', 'false');
});

test('groups the title menu and shows which chat is active', async ({ page, request }) => {
  const stamp = Date.now().toString().slice(-6);
  const { projectId, projectTitle, sessionTitle } = await seedChat(request, stamp);
  await page.goto('/');
  await page.getByLabel('项目', { exact: true }).selectOption(projectId);
  const menu = await openMenu(page);

  await expect(menu.getByRole('group', { name: '当前对话' })).toBeVisible();
  await expect(menu.getByRole('group', { name: '最近对话' })).toBeVisible();
  const current = menu.locator('.title-menu-session[aria-current="true"]');
  await expect(current).toContainText(sessionTitle);
  await expect(current).toContainText(projectTitle);
  await expect(menu.getByRole('menuitem', { name: /新建对话/ }).locator('kbd')).toHaveText(
    'Ctrl ⇧ N',
  );
});
