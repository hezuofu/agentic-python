import { expect, test, type Page } from '@playwright/test';
import { resetConfig } from './reset-config';

test.beforeEach(async ({ request }) => {
  await resetConfig(request);
});

async function unlock(page: Page) {
  await page.goto('/');
  const nav = page.getByRole('navigation', { name: '功能导航' });
  await expect(nav).toBeVisible();
  await expect(page.getByRole('dialog')).toBeHidden();
  return nav;
}

test('replaces background tasks with scheduled tasks in navigation', async ({ page }) => {
  const nav = await unlock(page);
  await expect(nav.getByRole('link', { name: '后台任务', exact: true })).toHaveCount(0);
  await nav.getByRole('link', { name: '定时任务', exact: true }).click();
  await expect(page).toHaveURL(/#\/schedules$/);
  await expect(
    page.getByRole('main').getByRole('heading', { name: '定时任务', exact: true }),
  ).toBeVisible();
  await expect(page.getByRole('button', { name: '新建定时任务' })).toBeVisible();
});

test('creates, pauses, edits and deletes a scheduled task', async ({ page }) => {
  const nav = await unlock(page);
  await nav.getByRole('link', { name: '定时任务', exact: true }).click();

  const name = `每日汇总-${Date.now()}`;
  await page.getByRole('button', { name: '新建定时任务' }).click();
  const form = page.locator('.schedule-form');
  await form.getByLabel('任务名称').fill(name);
  await form.getByLabel('任务内容').fill('汇总今天的项目进展');
  await form.getByLabel('执行频率').selectOption('daily');
  await form.getByLabel('执行时间').fill('09:30');
  await form.getByRole('button', { name: '创建定时任务' }).click();
  await expect(page.getByText('已创建定时任务', { exact: true })).toBeVisible();

  const card = page.locator('.schedule-card').filter({ hasText: name });
  await expect(card).toBeVisible();
  await expect(card.locator('.schedule-meta')).toContainText('每天 09:30');
  await expect(card.locator('.schedule-state')).toHaveText('已启用');

  const toggle = card.getByRole('switch', { name: `启用定时任务 ${name}` });
  await expect(toggle).toHaveAttribute('aria-checked', 'true');
  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-checked', 'false');
  await expect(card.locator('.schedule-state')).toHaveText('已暂停');
  await expect(card.locator('.schedule-meta')).toContainText('已暂停');
  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-checked', 'true');

  await card.getByRole('button', { name: '编辑' }).click();
  await form.getByLabel('执行频率').selectOption('weekly');
  await form.getByLabel('执行时间').fill('10:15');
  await form.getByLabel('周三').check();
  await form.getByRole('button', { name: '保存修改' }).click();
  await expect(page.getByText('已更新定时任务', { exact: true })).toBeVisible();
  await expect(card.locator('.schedule-meta')).toContainText('每周一、三 10:15');

  await card.getByRole('button', { name: '删除' }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toContainText(`删除定时任务「${name}」`);
  await dialog.getByRole('button', { name: '删除', exact: true }).click();
  await expect(page.locator('.schedule-card').filter({ hasText: name })).toHaveCount(0);
});

test('runs a scheduled task now and opens its background run', async ({ page }) => {
  const nav = await unlock(page);
  await nav.getByRole('link', { name: '定时任务', exact: true }).click();

  const name = `立即执行-${Date.now()}`;
  await page.getByRole('button', { name: '新建定时任务' }).click();
  const form = page.locator('.schedule-form');
  await form.getByLabel('任务名称').fill(name);
  await form.getByLabel('任务内容').fill('检查今日待办');
  await form.getByRole('button', { name: '创建定时任务' }).click();
  await expect(page.getByText('已创建定时任务', { exact: true })).toBeVisible();

  const card = page.locator('.schedule-card').filter({ hasText: name });
  await expect(card).toBeVisible();
  await card.getByRole('button', { name: '立即运行' }).click();
  await expect(page.getByText('已提交运行', { exact: true })).toBeVisible();

  const run = card.locator('.schedule-run').first();
  await expect(run).toContainText('已完成', { timeout: 15000 });
  await expect(run).toContainText('手动运行');
  await expect(card.locator('.schedule-meta')).toContainText('已完成');

  await run.getByRole('button', { name: '查看运行' }).click();
  await expect(page).toHaveURL(/#\/tasks$/);
  await expect(page.getByRole('main').getByRole('heading', { name: '后台任务' })).toBeVisible();
  await expect(page.getByText('echo: 检查今日待办').first()).toBeVisible();
});

test('rejects a one-time schedule in the past', async ({ page }) => {
  const nav = await unlock(page);
  await nav.getByRole('link', { name: '定时任务', exact: true }).click();
  await page.getByRole('button', { name: '新建定时任务' }).click();
  const form = page.locator('.schedule-form');
  await form.getByLabel('任务名称').fill('过去时间');
  await form.getByLabel('任务内容').fill('不会执行');
  await form.getByLabel('执行频率').selectOption('once');
  await form.getByLabel('单次执行时间').fill('2020-01-01T09:00');
  await form.getByRole('button', { name: '创建定时任务' }).click();
  await expect(form.getByRole('alert')).toHaveText('单次执行时间必须晚于当前时间');
  await form.getByRole('button', { name: '取消' }).click();
  await expect(page.locator('.schedule-form')).toHaveCount(0);
});
