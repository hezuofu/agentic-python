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
  const conversation = page.getByRole('region', { name: '对话', exact: true });
  await expect(conversation.getByText(`echo: ${text}`, { exact: true })).toBeVisible();
}

const highlightRegistered = (page: Page) =>
  page.evaluate(() =>
    Boolean(
      (
        window as unknown as {
          CSS?: { highlights?: { has(name: string): boolean } };
        }
      ).CSS?.highlights?.has('agentic-find'),
    ),
  );

test('finds text in the transcript with Ctrl+F and steps through matches', async ({ page }) => {
  await page.goto('/');
  await unlock(page);
  await send(page, 'Alpha needle 4711');
  await send(page, 'Beta needle 4711');

  await page.keyboard.press('Control+f');
  const bar = page.getByRole('search', { name: '在对话中查找' });
  await expect(bar).toBeVisible();
  const input = bar.getByLabel('查找关键词');
  await expect(input).toBeFocused();
  await input.fill('needle 4711');

  const count = bar.getByRole('status');
  await expect(count).toHaveText('1/4');
  await expect.poll(() => highlightRegistered(page)).toBe(true);

  await bar.getByRole('button', { name: '下一处' }).click();
  await expect(count).toHaveText('2/4');
  await input.press('Enter');
  await expect(count).toHaveText('3/4');

  await input.press('Escape');
  await expect(bar).toBeHidden();

  await page.keyboard.press('Control+f');
  await expect(bar).toBeVisible();
  await expect(bar.getByLabel('查找关键词')).toHaveValue('needle 4711');
});

test('inserts a prompt template into the composer from the template menu', async ({ page }) => {
  await page.goto('/');
  await unlock(page);

  const composer = page.getByLabel('消息', { exact: true });
  await page.getByRole('button', { name: '提示词模板' }).click();
  const menu = page.getByRole('menu', { name: '提示词模板' });
  await expect(menu).toBeVisible();
  await menu.getByRole('menuitem', { name: /周报整理/ }).click();
  await expect(composer).toHaveValue(/进展 \/ 风险 \/ 下周计划/);

  await page.getByRole('button', { name: '提示词模板' }).click();
  await page.getByRole('button', { name: '把当前输入存为模板' }).click();
  const menuAgain = page.getByRole('menu', { name: '提示词模板' });
  await expect(menuAgain.getByRole('button', { name: /^删除模板/ })).toBeVisible();
});

test('opens transcript find from the command palette', async ({ page }) => {
  await page.goto('/');
  await unlock(page);
  await send(page, 'Palette find source');

  await page.keyboard.press('Control+k');
  const palette = page.getByRole('dialog', { name: '命令面板' });
  await expect(palette).toBeVisible();
  await palette.getByLabel('搜索命令').fill('查找');
  await palette.getByRole('option', { name: /在对话中查找/ }).click();

  const bar = page.getByRole('search', { name: '在对话中查找' });
  await expect(bar).toBeVisible();
  await expect(bar.getByLabel('查找关键词')).toBeFocused();
});

test('shows a banner while browsing an older run version and returns to latest', async ({
  page,
}) => {
  await page.goto('/');
  await unlock(page);
  await send(page, 'First run');
  await send(page, 'Second run');

  const inspector = page.getByRole('complementary', { name: '运行详情' });
  await expect(inspector).toBeVisible();
  await inspector.getByRole('button', { name: '版本', exact: true }).click();
  await inspector.getByRole('button', { name: '版本 1', exact: true }).click();

  const conversation = page.getByRole('region', { name: '对话', exact: true });
  await expect(conversation.getByText(/正在查看历史版本 v1/)).toBeVisible();
  await conversation.getByRole('button', { name: '回到最新' }).click();
  await expect(conversation.getByText(/正在查看历史版本/)).toBeHidden();
});
