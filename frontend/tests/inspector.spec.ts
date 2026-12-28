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
  await expect(
    page
      .getByRole('region', { name: '对话', exact: true })
      .getByText(`echo: ${text}`, { exact: true }),
  ).toBeVisible();
}

test('browses workspace files and reads git changes from the inspector', async ({ page }) => {
  await page.goto('/');
  await unlock(page);
  await send(page, 'Inspect workspace');

  const inspector = page.getByRole('complementary', { name: '运行详情' });
  await inspector.getByRole('button', { name: '文件', exact: true }).click();
  await expect(inspector.getByRole('heading', { name: '工作区文件' })).toBeVisible();
  await expect(inspector.getByRole('button', { name: /notes/ })).toBeVisible();

  await inspector.getByRole('button', { name: /README\.md/ }).click();
  await expect(inspector.getByText('# Demo workspace')).toBeVisible();

  await inspector.getByRole('button', { name: 'Git', exact: true }).click();
  await expect(inspector.getByRole('heading', { name: 'Git 变动' })).toBeVisible();
  await inspector.getByRole('button', { name: '修改 README.md' }).click();
  await expect(inspector.getByText('+这是本地演示改动。')).toBeVisible();

  await inspector.getByRole('button', { name: '未暂存', exact: true }).click();
  await expect(inspector.getByText('+这是本地演示改动。')).toBeVisible();
});

test('remembers a closed inspector tab across reloads', async ({ page }) => {
  await page.goto('/');
  await unlock(page);
  await send(page, 'Tab memory');
  const inspector = page.getByRole('complementary', { name: '运行详情' });

  await expect(inspector.getByRole('button', { name: '日志', exact: true })).toBeVisible();
  await inspector.getByRole('button', { name: '关闭日志' }).click();
  await expect(inspector.getByRole('button', { name: '日志', exact: true })).toHaveCount(0);

  await page.reload();
  await unlock(page);
  const reopened = page.getByRole('complementary', { name: '运行详情' });
  await expect(reopened.getByRole('button', { name: '文件', exact: true })).toBeVisible();
  await expect(reopened.getByRole('button', { name: '日志', exact: true })).toHaveCount(0);

  await reopened.getByRole('button', { name: '新建标签页' }).click();
  await reopened.getByRole('menuitem', { name: '日志' }).click();
  await expect(reopened.getByRole('button', { name: '日志', exact: true })).toBeVisible();
});

test('renames, deletes and collapses sessions from the sidebar', async ({ page }) => {
  await page.goto('/');
  await unlock(page);
  await send(page, 'keep me');
  await page.getByRole('button', { name: '新对话', exact: true }).click();
  await expect(page.getByRole('heading', { name: '新对话' })).toBeVisible();
  await send(page, 'second chat');

  const sidebar = page.getByRole('complementary', { name: '侧边栏' });
  await sidebar.getByRole('button', { name: '重命名对话 keep me' }).click();
  const field = sidebar.getByLabel('重命名 keep me');
  await field.fill('renamed chat');
  await field.press('Enter');
  await expect(sidebar.getByRole('button', { name: 'renamed chat', exact: true })).toBeVisible();

  const group = sidebar.getByRole('button', { name: 'Personal', exact: true });
  await group.click();
  await expect(group).toHaveAttribute('aria-expanded', 'false');
  await expect(sidebar.getByRole('button', { name: 'renamed chat', exact: true })).toHaveCount(0);
  await page.reload();
  await unlock(page);
  const collapsed = page
    .getByRole('complementary', { name: '侧边栏' })
    .getByRole('button', { name: 'Personal', exact: true });
  await expect(collapsed).toHaveAttribute('aria-expanded', 'false');
  await collapsed.click();
  await expect(
    page
      .getByRole('complementary', { name: '侧边栏' })
      .getByRole('button', { name: 'renamed chat', exact: true }),
  ).toBeVisible();

  await page.getByRole('button', { name: 'second chat', exact: true }).click();
  await expect(
    page.getByRole('region', { name: '对话', exact: true }).getByText('echo: second chat', {
      exact: true,
    }),
  ).toBeVisible();

  await page.getByRole('button', { name: '删除对话 renamed chat' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByRole('button', { name: '删除', exact: true }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByRole('button', { name: 'renamed chat', exact: true })).toHaveCount(0);
  await expect(
    page.getByRole('region', { name: '对话', exact: true }).getByText('echo: second chat', {
      exact: true,
    }),
  ).toBeVisible();
});
