import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { resetConfig } from './reset-config';

const headers = { Authorization: 'Bearer workspace-test-token' };

test.beforeEach(async ({ request }) => {
  await resetConfig(request);
});

async function seedThread(request: APIRequestContext, stamp: string, turns: number) {
  const project = await request.post('/v1/projects', {
    headers,
    data: { title: `刻度项目 ${stamp}` },
  });
  const projectId = ((await project.json()) as { id: string }).id;
  const session = await request.post(`/v1/projects/${projectId}/sessions`, {
    headers,
    data: { title: `刻度会话 ${stamp}` },
  });
  const sessionId = ((await session.json()) as { id: string }).id;
  for (let turn = 1; turn <= turns; turn += 1) {
    const chat = await request.post('/v1/chat', {
      headers,
      data: { input: `第 ${turn} 问 ${stamp}`, session_id: sessionId },
    });
    expect(chat.ok()).toBe(true);
  }
  return { projectId, sessionTitle: `刻度会话 ${stamp}` };
}

async function openThread(page: Page, request: APIRequestContext, turns: number) {
  const stamp = Date.now().toString();
  const { projectId, sessionTitle } = await seedThread(request, stamp, turns);
  await page.goto('/');
  await page.getByLabel('项目', { exact: true }).selectOption(projectId);
  await page.getByRole('button', { name: sessionTitle, exact: true }).click();
  return stamp;
}

test('draws a tick per message at the left edge of the thread and jumps on click', async ({
  page,
  request,
}) => {
  const stamp = await openThread(page, request, 6);

  const rail = page.getByRole('navigation', { name: '消息定位' });
  await expect(rail).toBeVisible();
  await expect(rail.locator('.rail-tick')).toHaveCount(12);

  const third = rail.locator('.rail-tick').nth(4);
  const tickSize = await third.evaluate((tick) => {
    const line = getComputedStyle(tick, '::after');
    return [line.width, line.height];
  });
  const expectUniformTicks = async () => {
    const sizes = await rail.locator('.rail-tick').evaluateAll((ticks) =>
      ticks.map((tick) => {
        const line = getComputedStyle(tick, '::after');
        return [line.width, line.height];
      }),
    );
    expect(sizes).toEqual(Array.from({ length: 12 }, () => tickSize));
  };
  await third.hover();
  await expect(rail.locator('.rail-pop')).toBeVisible();
  await expect(rail.locator('.rail-pop')).toContainText(`第 3 问 ${stamp}`);
  await expectUniformTicks();

  const target = page.locator('.msg.user[data-message="4"]');
  await third.click();
  await expect(target).toBeInViewport();
  await expect(third).toHaveAttribute('aria-current', 'true');
  await page.mouse.move(0, 0);
  await expectUniformTicks();

  const last = rail.getByRole('button', { name: '定位消息 12', exact: true });
  await last.click();
  await expect(page.locator('.msg.assistant').last()).toBeInViewport();
  await expect(last).toHaveAttribute('aria-current', 'true');

  const nextToLast = rail.getByRole('button', { name: '定位消息 11', exact: true });
  await nextToLast.click();
  await expect(nextToLast).toHaveAttribute('aria-current', 'true');
  await page.locator('.thread-scroll').evaluate((panel) => {
    panel.scrollTop = 0;
  });
  await expect(rail.getByRole('button', { name: '定位消息 1', exact: true })).toHaveAttribute(
    'aria-current',
    'true',
  );
});

test('scrolls through every tick in a long conversation', async ({ page, request }) => {
  await page.setViewportSize({ width: 1280, height: 600 });
  await openThread(page, request, 25);
  const rail = page.getByRole('navigation', { name: '消息定位' });
  const list = rail.locator('.rail-list');
  await expect(rail.locator('.rail-tick')).toHaveCount(50);
  const last = rail.getByRole('button', { name: '定位消息 50', exact: true });
  await expect(last).not.toBeInViewport();
  await list.hover();
  await page.mouse.wheel(0, 500);
  await expect(last).toBeInViewport({ ratio: 1 });
  await last.click();
  await expect(last).toHaveAttribute('aria-current', 'true');
  await expect(page.locator('.msg.assistant').last()).toBeInViewport();
});

test('opens a message list and jumps on a narrow viewport', async ({ page, request }) => {
  await openThread(page, request, 6);
  await page.getByRole('button', { name: '详情', pressed: true }).click();
  await page.setViewportSize({ width: 390, height: 740 });
  const rail = page.getByRole('navigation', { name: '消息定位' });
  const toggle = rail.getByRole('button', { name: '消息定位', exact: true });
  const third = rail.getByRole('button', { name: '定位消息 5', exact: true });
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
  await expect(third).toBeHidden();
  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
  await third.click();
  await expect(page.locator('.msg.user[data-message="4"]')).toBeInViewport();
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
  await expect(toggle).toBeFocused();
  await toggle.click();
  await expect(third).toHaveAttribute('aria-current', 'true');
  await page.keyboard.press('Escape');
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
});

test('keeps the rail out of the way for short chats', async ({ page, request }) => {
  await openThread(page, request, 2);
  await expect(page.locator('.msg.user')).toHaveCount(2);
  await expect(page.getByRole('navigation', { name: '消息定位' })).toHaveCount(0);
});
