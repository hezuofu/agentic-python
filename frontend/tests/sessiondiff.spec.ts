import { expect, test } from '@playwright/test';
import type { HistoryMessage } from '../src/contracts';
import { conversationDiff } from '../src/sessiondiff';

const message = (role: string, content: string): HistoryMessage => ({ role, content });

test('marks appended messages as additions and keeps shared history unchanged', () => {
  const before = [message('user', 'hello'), message('assistant', 'hi')];
  const after = [...before, message('user', 'follow up'), message('assistant', 'answer')];
  const rows = conversationDiff(before, after);
  expect(rows.map((row) => row.kind)).toEqual(['same', 'same', 'added', 'added']);
  expect(rows[2].role).toBe('我');
  expect(rows[3].text).toBe('answer');
});

test('reports removed messages when a branch drops the tail', () => {
  const before = [message('user', 'a'), message('assistant', 'b'), message('user', 'c')];
  const after = [message('user', 'a')];
  const rows = conversationDiff(before, after);
  expect(rows.map((row) => row.kind)).toEqual(['same', 'removed', 'removed']);
});

test('collapses long unchanged runs into a single gap row', () => {
  const before = Array.from({ length: 12 }, (_, index) => message('user', `turn ${index}`));
  const after = [...before, message('assistant', 'final')];
  const rows = conversationDiff(before, after);
  const gap = rows.find((row) => row.kind === 'gap');
  expect(gap?.count).toBe(10);
  expect(rows[rows.length - 1].kind).toBe('added');
  expect(conversationDiff([], before).every((row) => row.kind === 'added')).toBe(true);
});
