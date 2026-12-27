import { expect, test, type Page } from '@playwright/test';

async function unlock(page: Page) {
  await page.goto('/');
  const nav = page.getByRole('navigation', { name: '功能导航' });
  // The preview server auto-connects with a demo token on load; just wait for it.
  await expect(nav).toBeVisible();
  await expect(page.getByRole('dialog')).toBeHidden();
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

test('manages models from the sidebar and settings', async ({ page }) => {
  await unlock(page);
  await page.getByRole('link', { name: '模型', exact: true }).click();
  await expect(page).toHaveURL(/#\/models$/);
  await expect(page.getByRole('main').getByRole('heading', { name: '模型管理' })).toBeVisible();

  const name = `ui-model-${Date.now()}`;
  await page.getByRole('button', { name: '新增模型' }).click();
  await page.getByLabel('模型名称').fill(name);
  await page.getByLabel('模型 Base URL').fill('https://example.com/v1');
  await page.getByLabel('模型 API Key').fill('sk-ui-test');
  await page.getByLabel('模型参数 JSON').fill('{"temperature":0.2}');
  await page.getByRole('button', { name: '保存模型' }).click();
  const card = page.locator('.item-card').filter({ hasText: name });
  await expect(card).toBeVisible();
  await expect(card).toContainText('temperature');

  await card.getByRole('button', { name: `编辑模型 ${name}` }).click();
  await page.getByLabel('模型 Base URL').fill('https://second.example.com/v1');
  await page.getByRole('button', { name: '保存模型' }).click();
  await expect(page.getByText('更换模型端点需要重新填写 API Key')).toBeVisible();
  await page.getByLabel('模型 API Key').fill('replacement-test-key');
  await page.getByLabel('模型参数 JSON').fill('{"temperature":0.7}');
  await page.getByRole('button', { name: '保存模型' }).click();
  await expect(card).toContainText('0.7');
  await card.getByRole('button', { name: `停用模型 ${name}` }).click();
  await expect(card).toContainText('已停用');
  await card.getByRole('button', { name: `启用模型 ${name}` }).click();

  await page.getByRole('link', { name: '设置', exact: true }).click();
  await page.getByRole('button', { name: '模型', exact: true }).click();
  await expect(card).toBeVisible();
  await page.getByRole('button', { name: '关闭设置' }).click();

  await page.getByRole('link', { name: '模型', exact: true }).click();
  await card.getByRole('button', { name: `删除模型 ${name}` }).click();
  await page.getByRole('dialog').getByRole('button', { name: '删除', exact: true }).click();
  await expect(card).toHaveCount(0);
});
