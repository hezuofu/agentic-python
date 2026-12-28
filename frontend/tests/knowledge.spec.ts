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
}

test('organizes knowledge base documents, folders, favorites and search', async ({ page }) => {
  await unlock(page);
  const nav = page.getByRole('navigation', { name: '功能导航' });
  await expect(nav.getByRole('link', { name: '对话', exact: true })).toHaveCount(0);
  await nav.getByRole('link', { name: '知识库', exact: true }).click();
  await expect(page).toHaveURL(/#\/knowledge$/);
  await expect(page.getByRole('main').getByRole('heading', { name: '知识库' })).toBeVisible();

  await page.getByRole('button', { name: '我的资料' }).click();
  const folderName = `回归文件夹-${Date.now()}`;
  await page.getByRole('button', { name: '新建文件夹' }).click();
  await page.getByLabel('文件夹名称').fill(folderName);
  await page.getByRole('button', { name: '创建文件夹', exact: true }).click();
  await expect(page.locator('.knowledge-folders')).toContainText(folderName);

  await page.getByRole('button', { name: `文件夹 ${folderName}`, exact: true }).click();
  const docName = `方案-${Date.now()}.md`;
  await page.getByRole('button', { name: '新建文档' }).click();
  await page.getByLabel('文档名称').fill(docName);
  await page.getByLabel('文档内容').fill('# 方案\n灰度发布步骤');
  await page.getByRole('button', { name: '创建文档', exact: true }).click();

  await expect(page.locator('.knowledge-list')).toContainText(docName);
  const preview = page.getByRole('complementary', { name: '资料预览' });
  await expect(preview).toContainText('灰度发布步骤');

  await preview.getByRole('button', { name: '编辑内容' }).click();
  await preview.getByLabel('资料内容').fill('# 方案\n已更新内容');
  await preview.getByRole('button', { name: '保存内容' }).click();
  await expect(preview).toContainText('已更新内容');

  await preview.getByRole('button', { name: '收藏资料' }).click();
  await expect(preview.getByRole('button', { name: '取消收藏' })).toBeVisible();

  await page.getByRole('button', { name: '最近', exact: true }).click();
  await page.getByRole('button', { name: '我的收藏' }).click();
  await expect(page.locator('.knowledge-list')).toContainText(docName);
  await page.getByLabel('搜索知识库资料').fill('已更新内容');
  await expect(page.locator('.knowledge-list')).toContainText(docName);
  await page.getByLabel('搜索知识库资料').fill('');
  await page.getByRole('button', { name: '最近访问' }).click();

  await page.getByRole('button', { name: '我的资料' }).click();
  await page.getByRole('button', { name: `文件夹 ${folderName}`, exact: true }).click();
  await page.getByRole('button', { name: `重命名文件夹 ${folderName}` }).click();
  const renamed = `${folderName}-改`;
  await page.getByRole('dialog').getByLabel('文件夹名称').fill(renamed);
  await page.getByRole('dialog').getByRole('button', { name: '保存' }).click();
  await expect(page.locator('.knowledge-folders')).toContainText(renamed);

  await page.getByRole('button', { name: '全部资料' }).click();
  await page.locator('.knowledge-row').filter({ hasText: docName }).click();
  await expect(preview).toContainText('已更新内容');
  await preview.getByRole('button', { name: '删除' }).click();
  await page.getByRole('dialog').getByRole('button', { name: '删除', exact: true }).click();
  await expect(page.locator('.knowledge-list')).toHaveCount(0);
  await expect(page.getByRole('heading', { name: '这里还没有资料' })).toBeVisible();

  await page.getByRole('button', { name: `删除文件夹 ${renamed}` }).click();
  await page.getByRole('dialog').getByRole('button', { name: '删除', exact: true }).click();
  await expect(page.locator('.knowledge-folders')).not.toContainText(renamed);
});

test('uploads local files and saves web links', async ({ page }) => {
  await unlock(page);
  await page.getByRole('link', { name: '知识库', exact: true }).click();
  await page.getByRole('button', { name: '我的资料' }).click();
  await page.getByRole('button', { name: '全部资料' }).click();

  const csvName = `清单-${Date.now()}.csv`;
  await page.getByLabel('选择要上传的文件').setInputFiles({
    name: csvName,
    mimeType: 'text/csv',
    buffer: Buffer.from('name,qty\nkeyboard,2\n'),
  });
  await expect(page.locator('.knowledge-list')).toContainText(csvName);
  await page.locator('.knowledge-row').filter({ hasText: csvName }).click();
  await expect(page.getByRole('complementary', { name: '资料预览' })).toContainText('keyboard,2');

  const linkName = `接入指南-${Date.now()}`;
  await page.getByRole('button', { name: '添加链接' }).click();
  await page.getByLabel('链接地址').fill('https://example.com/docs/guide');
  await page.getByLabel('链接名称').fill(linkName);
  await page.getByRole('button', { name: '保存链接' }).click();
  await expect(page.locator('.knowledge-list')).toContainText(linkName);
  await page.locator('.knowledge-row').filter({ hasText: linkName }).click();
  await expect(page.locator('.knowledge-link-card')).toHaveAttribute(
    'href',
    'https://example.com/docs/guide',
  );
});

test('collects task artifacts, saves them and adds knowledge docs to a chat', async ({ page }) => {
  await unlock(page);
  await page.getByLabel('消息', { exact: true }).fill('plan this');
  await page.getByRole('button', { name: '规划', exact: true }).click();
  await page.getByLabel('计划步骤 1').fill('Edited step');
  await page.getByRole('button', { name: '执行计划' }).click();
  await expect(page.getByRole('status')).toContainText('已完成');

  await page.getByRole('link', { name: '知识库', exact: true }).click();
  await page.getByRole('button', { name: '来自任务' }).click();
  await expect(page.locator('.knowledge-task-group', { hasText: 'output.txt' })).toBeVisible();
  await page.getByRole('button', { name: '保存到知识库 output.txt' }).last().click();
  await expect(page.getByText(/已保存到知识库：/)).toBeVisible();

  await page.getByRole('button', { name: '我的资料' }).click();
  await page.getByRole('button', { name: '全部资料' }).click();
  const docRow = page.locator('.knowledge-row').filter({ hasText: 'output.txt' }).last();
  await expect(docRow).toBeVisible();
  await docRow.click();
  const preview = page.getByRole('complementary', { name: '资料预览' });
  await expect(preview).toContainText('Edited step');

  await preview.getByRole('button', { name: '添加到对话' }).click();
  await expect(page).toHaveURL(/#\/sessions$/);
  const composer = page.locator('.composer');
  await expect(composer.locator('.attachment-chip')).toContainText('output.txt');
  await page.getByLabel('消息', { exact: true }).fill('参考知识库资料');
  await page.getByRole('button', { name: '发送', exact: true }).click();
  const thread = page.getByRole('region', { name: '对话', exact: true });
  await expect(thread.locator('.msg-attachment summary')).toContainText('output.txt');
  await thread.locator('.msg-attachment summary').click();
  await expect(thread.locator('.msg-attachment pre')).toContainText('Edited step');
});
