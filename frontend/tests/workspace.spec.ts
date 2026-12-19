import { expect, test, type Page } from '@playwright/test';

async function unlock(page: Page) {
  const dialog = page.getByRole('dialog');
  if (!(await dialog.isVisible()))
    await page.getByRole('button', { name: 'Connect', exact: true }).click();
  await dialog.getByLabel('Access token').fill('workspace-test-token');
  await dialog.getByRole('button', { name: 'Connect', exact: true }).click();
  await expect(page.getByRole('navigation', { name: 'Application' })).toBeVisible();
}

async function createSession(page: Page, title: string) {
  const library = page.getByRole('button', { name: 'Library', exact: true });
  if (await library.isVisible()) await library.click();
  await page.getByText('Projects', { exact: true }).click();
  await page.getByLabel('Project title').fill(`${title} project`);
  await page.getByRole('button', { name: 'Add project' }).click();
  await page.getByLabel('Session title', { exact: true }).fill(title);
  await page.getByRole('button', { name: 'Add session' }).click();
  await expect(page.getByRole('heading', { name: title, exact: true })).toBeVisible();
}

test('edits and executes a plan, previews its output, and continues from a checkpoint', async ({
  page,
}) => {
  await page.goto('/workspace/');
  await page.getByRole('button', { name: 'Connect', exact: true }).click();
  await page.getByLabel('Access token').fill('incorrect');
  await page.getByRole('dialog').getByRole('button', { name: 'Connect', exact: true }).click();
  await expect(page.getByRole('status')).toHaveText('unauthorized');
  await unlock(page);
  await createSession(page, 'Plan session');
  await page.getByLabel('Message', { exact: true }).fill('plan this');
  await page.getByRole('button', { name: 'Plan', exact: true }).click();
  await expect(page.getByLabel('Plan step 1')).toHaveValue('Draft a reply');
  await page.getByLabel('Plan step 1').fill('Edited step');
  await page.getByRole('button', { name: 'Execute plan' }).click();
  await expect(page.getByRole('status')).toContainText('Completed');
  await expect(page.getByText('input tokens', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'output.txt' }).click();
  await expect(page.getByRole('complementary').locator('pre')).toContainText('Edited step');
  await page.getByRole('link', { name: 'Artifacts', exact: true }).click();
  await expect(page).toHaveURL(/#\/artifacts$/);
  await page.getByRole('button', { name: 'output.txt' }).click();
  await expect(page.getByRole('complementary').locator('pre')).toContainText('Edited step');
  await page.getByRole('link', { name: 'Chats', exact: true }).click();
  page.once('dialog', (dialog) => dialog.accept('Continued branch'));
  await page.getByRole('button', { name: 'Branch & continue' }).click();
  await expect(page.getByRole('heading', { name: 'Continued branch', exact: true })).toBeVisible();
  await expect(page.getByRole('status')).toContainText('Completed');
  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
    .toBeLessThanOrEqual(1280);
  await page.screenshot({ path: 'test-results/workspace-desktop.png' });
});

test('reloads a pending approval and keeps mobile controls within the viewport', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/workspace/');
  await unlock(page);
  await createSession(page, 'Approval session');
  await page.getByLabel('Message', { exact: true }).fill('review this');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Tool approval' })).toBeVisible();
  await expect(page.getByText('agent updated / chat')).toBeVisible();
  await page.reload();
  await unlock(page);
  await expect(page.getByRole('heading', { name: 'Tool approval' })).toBeVisible();
  await page.getByRole('button', { name: 'Approve tool' }).click();
  await expect(page.getByText('echo: recorded')).toBeVisible();
  await expect(page.getByText('Tool called / record')).toBeVisible();
  await expect(page.getByText('Tool completed / record')).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Tool approval' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Details', exact: true }).click();
  await expect(page.getByRole('complementary', { name: 'Run details' })).toBeVisible();
  await page.getByRole('button', { name: 'Details', exact: true }).click();
  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
    .toBeLessThanOrEqual(390);
  await page.screenshot({ path: 'test-results/workspace-mobile.png', fullPage: true });
});

test('opens and cancels a paused background task', async ({ page }) => {
  await page.goto('/workspace/');
  await unlock(page);
  await createSession(page, 'Background session');
  await page.getByLabel('Message', { exact: true }).fill('review this');
  await page.getByRole('button', { name: 'Run in background' }).click();
  await expect(page.getByRole('heading', { name: 'Tool approval' })).toBeVisible();
  await page.getByRole('button', { name: 'Stop', exact: true }).click();
  await expect(page).toHaveURL(/#\/tasks$/);
  await page.getByLabel('Filter tasks by status').selectOption('cancelled');
  await expect(page.getByRole('button', { name: /cancelled/i }).first()).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Tool approval' })).toHaveCount(0);
  await page.getByRole('link', { name: 'Chats', exact: true }).click();
  await expect(
    page.getByRole('heading', { name: 'Background session', exact: true }),
  ).toBeVisible();
});

test('starts a chat from the first message and retains it in history', async ({ page }) => {
  await page.goto('/workspace/');
  await expect(page.getByRole('heading', { name: 'What can I help you with?' })).toBeVisible();
  await page.getByLabel('Message', { exact: true }).fill('First chat from home');
  await page.getByLabel('Message', { exact: true }).press('Enter');
  await expect(page.getByRole('dialog')).toBeVisible();
  await unlock(page);
  await expect(page.getByText('echo: First chat from home', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'New chat', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'What can I help you with?' })).toBeVisible();
  await expect(page.getByRole('complementary')).toHaveCount(0);
  await page.getByRole('button', { name: 'First chat from home', exact: true }).click();
  await expect(page.getByText('echo: First chat from home', { exact: true })).toBeVisible();
});
