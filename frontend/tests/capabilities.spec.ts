import { expect, test, type Page } from '@playwright/test';

async function unlock(page: Page) {
  await page.goto('/');
  const nav = page.getByRole('navigation', { name: '功能导航' });
  if (!(await page.evaluate(() => Boolean(localStorage.getItem('agentic.token'))))) {
    await page.getByRole('button', { name: '连接', exact: true }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('访问令牌').fill('workspace-test-token');
    await dialog.getByRole('button', { name: '连接', exact: true }).click();
  }
  await expect(nav).toBeVisible();
}

test('browses the four capability screens', async ({ page }) => {
  await unlock(page);

  await page.getByRole('link', { name: '记忆', exact: true }).click();
  await expect(page).toHaveURL(/#\/memory$/);
  await page.getByRole('button', { name: '记住一条' }).click();
  await page.getByLabel('记忆键').fill('preference.tone');
  await page.getByLabel('记忆值').fill('concise');
  await page.getByRole('button', { name: '保存', exact: true }).click();
  await expect(page.locator('.cap-list')).toContainText('preference.tone');

  await page.getByRole('link', { name: '技能', exact: true }).click();
  await expect(page).toHaveURL(/#\/skills$/);

  await page.getByRole('link', { name: '连接器', exact: true }).click();
  await expect(page).toHaveURL(/#\/connectors$/);
  await expect(page.locator('.cap-list')).toContainText('lookup');

  await page.getByRole('link', { name: '多智能体', exact: true }).click();
  await expect(page).toHaveURL(/#\/agents$/);
  await expect(page.locator('.cc-agent-card')).toHaveCount(3);
});
