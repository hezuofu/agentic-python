import type { HistoryMessage } from './contracts';
import { messageText } from './transcript';

export type DiffKind = 'same' | 'added' | 'removed' | 'gap';

export interface DiffRow {
  kind: DiffKind;
  role: string;
  label: string;
  text: string;
  count?: number;
}

const roleLabels: Record<string, string> = {
  user: '我',
  assistant: 'Agentic',
  tool: '工具结果',
  system: '系统',
};

const previewLength = 60;

function roleOf(message: HistoryMessage): string {
  return roleLabels[message.role] ?? message.role;
}

function signature(message: HistoryMessage): string {
  const calls = (message.metadata?.tool_calls ?? [])
    .map((call) => `${call.name}(${JSON.stringify(call.arguments ?? {})})`)
    .join(' ');
  return [message.role, message.name ?? '', messageText(message.content), calls].join('\u0000');
}

function preview(text: string): string {
  const flat = text.replace(/\s+/g, ' ').trim();
  if (!flat) return '（空）';
  return flat.length > previewLength
    ? `${Array.from(flat).slice(0, previewLength).join('')}…`
    : flat;
}

function table(before: string[], after: string[]): number[][] {
  const rows = before.length + 1;
  const columns = after.length + 1;
  const matrix: number[][] = Array.from({ length: rows }, () => new Array<number>(columns).fill(0));
  for (let i = before.length - 1; i >= 0; i -= 1) {
    for (let j = after.length - 1; j >= 0; j -= 1) {
      matrix[i][j] =
        before[i] === after[j]
          ? matrix[i + 1][j + 1] + 1
          : Math.max(matrix[i + 1][j], matrix[i][j + 1]);
    }
  }
  return matrix;
}

function row(kind: DiffKind, message: HistoryMessage): DiffRow {
  const text = messageText(message.content);
  return { kind, role: roleOf(message), label: preview(text), text };
}

/** Collapse long runs of unchanged messages so the diff stays readable. */
function collapse(rows: DiffRow[]): DiffRow[] {
  const result: DiffRow[] = [];
  let index = 0;
  while (index < rows.length) {
    const current = rows[index];
    if (current.kind !== 'same') {
      result.push(current);
      index += 1;
      continue;
    }
    let end = index;
    while (end + 1 < rows.length && rows[end + 1].kind === 'same') end += 1;
    const length = end - index + 1;
    if (length <= 4) {
      for (let cursor = index; cursor <= end; cursor += 1) result.push(rows[cursor]);
    } else {
      result.push(rows[index]);
      result.push({
        ...current,
        kind: 'gap',
        count: length - 2,
        label: `…省略 ${length - 2} 条相同消息`,
      });
      result.push(rows[end]);
    }
    index = end + 1;
  }
  return result;
}

/** Compare two versions of the same conversation message by message. */
export function conversationDiff(before: HistoryMessage[], after: HistoryMessage[]): DiffRow[] {
  const left = before.filter((message) => message.role !== 'system');
  const right = after.filter((message) => message.role !== 'system');
  const leftKeys = left.map(signature);
  const rightKeys = right.map(signature);
  const matrix = table(leftKeys, rightKeys);
  const rows: DiffRow[] = [];
  let i = 0;
  let j = 0;
  while (i < left.length && j < right.length) {
    if (leftKeys[i] === rightKeys[j]) {
      rows.push(row('same', right[j]));
      i += 1;
      j += 1;
    } else if (matrix[i + 1][j] >= matrix[i][j + 1]) {
      rows.push(row('removed', left[i]));
      i += 1;
    } else {
      rows.push(row('added', right[j]));
      j += 1;
    }
  }
  while (i < left.length) {
    rows.push(row('removed', left[i]));
    i += 1;
  }
  while (j < right.length) {
    rows.push(row('added', right[j]));
    j += 1;
  }
  return collapse(rows);
}
