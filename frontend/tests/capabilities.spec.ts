import { expect, test, type Page } from '@playwright/test';
import { resetConfig } from './reset-config';

test.beforeEach(async ({ request }) => {
  await resetConfig(request);
});

async function unlock(page: Page) {
  await page.goto('/');
  const nav = page.getByRole('navigation', { name: '功能导航' });
  // The preview server auto-connects with a demo token on load; just wait for it.
  await expect(nav).toBeVisible();
  await expect(page.getByRole('dialog')).toBeHidden();
}

test('browses the capability screens and extension tabs', async ({ page }) => {
  await unlock(page);

  await page.getByRole('link', { name: '记忆', exact: true }).click();
  await expect(page).toHaveURL(/#\/memory$/);
  await page.getByRole('button', { name: '记住一条' }).click();
  await page.getByLabel('记忆键').fill('preference.tone');
  await page.getByLabel('记忆值').fill('concise');
  await page.getByRole('button', { name: '保存', exact: true }).click();
  await expect(page.locator('.cap-list')).toContainText('preference.tone');

  await page.getByRole('link', { name: '扩展', exact: true }).click();
  await expect(page).toHaveURL(/#\/skills$/);
  await expect(page.getByRole('main').getByRole('heading', { name: '扩展' })).toBeVisible();
  await expect(page.locator('.cap-list')).toContainText('report-writer');

  await page.getByRole('tab', { name: /MCP 连接器/ }).click();
  await expect(page).toHaveURL(/#\/connectors$/);
  await expect(page.locator('.cap-list')).toContainText('内置连接器');
  await expect(page.locator('.cap-list')).toContainText('lookup');

  await page.getByRole('tab', { name: /插件/ }).click();
  await expect(page).toHaveURL(/#\/plugins$/);
  await expect(page.locator('.cap-list')).toContainText('演示套件');
  await expect(page.locator('.cap-list')).toContainText('demo-mcp');

  await page.getByRole('link', { name: '多智能体', exact: true }).click();
  await expect(page).toHaveURL(/#\/agents$/);
  await expect(page.locator('.cc-agent-card')).toHaveCount(3);
});

test('cancels superseded memory searches', async ({ page }) => {
  await unlock(page);
  await page.getByRole('link', { name: '记忆', exact: true }).click();
  const search = page.getByRole('searchbox', { name: '搜索记忆' });
  const slow = Promise.withResolvers<void>();
  await page.route('**/v1/memory/search', async (route) => {
    const query = route.request().postDataJSON().value;
    if (query === 'old') await slow.promise;
    await route.fulfill({ json: [{ key: `${query}.result`, value: query, metadata: {} }] });
  });

  try {
    const old = page.waitForRequest('**/v1/memory/search');
    await search.fill('old');
    const oldRequest = await old;
    const canceled = page.waitForEvent('requestfailed', (request) => request === oldRequest);
    await search.fill('new');
    await canceled;
    await expect(page.getByText('new.result', { exact: true })).toBeVisible();
  } finally {
    slow.resolve();
  }
  await expect(page.getByText('old.result', { exact: true })).toHaveCount(0);
  await search.clear();
  await expect(page.getByText('new.result', { exact: true })).toHaveCount(0);
});

test('inspects and toggles skills and plugins', async ({ page }) => {
  await unlock(page);
  await page.getByRole('link', { name: '扩展', exact: true }).click();

  const skillCard = page.locator('.item-card').filter({ hasText: 'report-writer' });
  await expect(skillCard).toBeVisible();
  await expect(skillCard).toContainText('插件 demo-kit');
  await skillCard.getByRole('button', { name: '查看技能正文 report-writer' }).click();
  await expect(skillCard.locator('.ext-skill-body')).toContainText('周报整理');

  await skillCard.getByRole('switch', { name: '停用技能 report-writer' }).click();
  await expect(skillCard).toContainText('已停用');
  await skillCard.getByRole('switch', { name: '启用技能 report-writer' }).click();
  await expect(skillCard).not.toContainText('已停用');

  await page.getByRole('tab', { name: /插件/ }).click();
  const pluginCard = page.locator('.plugin-card').filter({ hasText: '演示套件' });
  await expect(pluginCard).toContainText('report-writer');
  await expect(pluginCard).toContainText('demo-mcp');
  await pluginCard.getByRole('switch', { name: '停用插件 演示套件' }).click();
  await expect(pluginCard).toContainText('已停用');
  await pluginCard.getByRole('switch', { name: '启用插件 演示套件' }).click();

  await page.getByRole('button', { name: '重新扫描插件目录' }).click();
  await expect(page.locator('.plugin-card').filter({ hasText: '演示套件' })).toBeVisible();
});

test('manages custom MCP connectors and calls builtin tools', async ({ page }) => {
  await unlock(page);
  await page.getByRole('link', { name: '扩展', exact: true }).click();
  await page.getByRole('tab', { name: /MCP 连接器/ }).click();

  const builtinCard = page.locator('.item-card').filter({ hasText: '内置连接器' });
  await builtinCard.getByRole('button', { name: '查看工具 内置连接器' }).click();
  await builtinCard
    .locator('details.mcp-tool')
    .filter({ hasText: 'lookup' })
    .locator('summary')
    .click();
  await builtinCard.getByRole('button', { name: '调用工具' }).click();
  await expect(builtinCard.locator('.cap-output')).toContainText('ok');

  const name = `ui-mcp-${Date.now()}`;
  await page.getByRole('button', { name: '自定义连接器' }).click();
  await page.getByLabel('连接器名称').fill(name);
  await page.getByLabel('连接器描述').fill('浏览器回归用连接器');
  await page.getByLabel('MCP 服务地址').fill('https://mcp.example.com/mcp');
  await page.getByLabel('连接器请求头').fill('{"Authorization":"Bearer ui-token"}');
  await page.getByLabel('允许的工具').fill('search, fetch');
  await page.getByRole('button', { name: '保存连接器' }).click();

  const card = page.locator('.item-card').filter({ hasText: name });
  await expect(card).toBeVisible();
  await expect(card).toContainText('自定义');
  await expect(card).toContainText('已配置请求头');
  await expect(card).toContainText('未连接');

  await card.getByRole('button', { name: `编辑连接器 ${name}` }).click();
  await page.getByLabel('连接器描述').fill('已更新的描述');
  await page.getByLabel('MCP 服务地址').fill('https://second.example.com/mcp');
  await page.getByRole('button', { name: '保存连接器' }).click();
  await expect(page.getByText(/更换连接器地址时/)).toBeVisible();
  await page.getByLabel('连接器请求头').fill('{}');
  await page.getByRole('button', { name: '保存连接器' }).click();
  await expect(card).toContainText('已更新的描述');

  await card.getByRole('switch', { name: `停用连接器 ${name}` }).click();
  await expect(card).toContainText('已停用');
  await card.getByRole('switch', { name: `启用连接器 ${name}` }).click();

  await card.getByRole('button', { name: `删除连接器 ${name}` }).click();
  await page.getByRole('dialog').getByRole('button', { name: '删除', exact: true }).click();
  await expect(card).toHaveCount(0);

  const pluginServer = page.locator('.item-card').filter({ hasText: 'demo-mcp' });
  await expect(pluginServer).toContainText('插件 demo-kit');
  await expect(pluginServer.getByRole('button', { name: '编辑连接器 demo-mcp' })).toHaveCount(0);
});

test('manages models from settings only', async ({ page }) => {
  await unlock(page);
  await expect(page.getByRole('link', { name: '模型', exact: true })).toHaveCount(0);
  await page.getByRole('link', { name: '设置', exact: true }).click();
  await page.getByRole('button', { name: '模型', exact: true }).click();

  const name = `ui-model-${Date.now()}`;
  await page.getByRole('button', { name: '新增模型' }).click();
  await page.getByLabel('模型路由名').fill(name);
  await page.getByLabel('供应商模型名').fill('vendor-model-v1');
  await page.getByLabel('模型 Base URL').fill('https://example.com/v1');
  await page.getByLabel('模型 API Key').fill('sk-ui-test');
  await page.getByLabel('模型参数 JSON').fill('{"temperature":0.2}');
  await page.getByRole('button', { name: '保存模型' }).click();
  const card = page.locator('.item-card').filter({ hasText: name });
  await expect(card).toBeVisible();
  await expect(card).toContainText('temperature');
  await expect(card).toContainText('vendor-model-v1');

  await card.getByRole('button', { name: `编辑模型 ${name}` }).click();
  await expect(page.getByLabel('模型路由名')).toHaveValue(name);
  await expect(page.getByLabel('供应商模型名')).toHaveValue('vendor-model-v1');
  await page.getByLabel('供应商模型名').fill('vendor-model-v2');
  await page.getByLabel('模型 Base URL').fill('https://second.example.com/v1');
  await page.getByRole('button', { name: '保存模型' }).click();
  await expect(page.getByText('更换模型端点需要重新填写 API Key')).toBeVisible();
  await page.getByLabel('模型 API Key').fill('replacement-test-key');
  await page.getByLabel('模型参数 JSON').fill('{"temperature":0.7}');
  await page.getByRole('button', { name: '保存模型' }).click();
  await expect(card).toContainText('0.7');
  await expect(card).toContainText('vendor-model-v2');
  await card.getByRole('button', { name: `停用模型 ${name}` }).click();
  await expect(card).toContainText('已停用');
  await card.getByRole('button', { name: `启用模型 ${name}` }).click();
  await page.getByRole('button', { name: '关闭设置' }).click();

  // There is no standalone models route: `/models` falls back to the chat shell.
  await page.goto('/#/models');
  await expect(page.getByRole('heading', { name: /今天，想聊点什么/ })).toBeVisible();
  await expect(page.getByRole('heading', { name: '模型管理' })).toHaveCount(0);
  await page.getByRole('link', { name: '设置', exact: true }).click();
  await page.getByRole('button', { name: '模型', exact: true }).click();
  await expect(card).toBeVisible();
  await card.getByRole('button', { name: `删除模型 ${name}` }).click();
  await page.getByRole('dialog').getByRole('button', { name: '删除', exact: true }).click();
  await expect(card).toHaveCount(0);
});
