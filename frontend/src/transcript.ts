import type { Artifact, History, HistoryMessage, Json, ToolCallRecord } from './contracts';

export function messageText(content: Json | undefined): string {
  if (content == null) return '';
  if (typeof content === 'string') return content;
  if (Array.isArray(content)) {
    const parts = content
      .map((part) =>
        typeof part === 'string'
          ? part
          : part &&
              typeof part === 'object' &&
              !Array.isArray(part) &&
              typeof part.text === 'string'
            ? part.text
            : '',
      )
      .filter(Boolean);
    if (parts.length) return parts.join('\n');
  }
  return JSON.stringify(content, null, 2);
}

const fence = (language: string, body: string) => [
  '```' + language,
  body.replace(/```/g, '~~~'),
  '```',
];

function toolCalls(message: HistoryMessage): ToolCallRecord[] {
  const calls = message.metadata?.tool_calls;
  return Array.isArray(calls) ? calls : [];
}

function stamp(): string {
  return new Date().toLocaleString('zh-CN', { hour12: false });
}

export function sessionMarkdown(history: History, artifacts: Artifact[] = []): string {
  const lines = [`# ${history.title}`, '', `导出时间：${stamp()}`, ''];
  for (const message of history.history) {
    if (message.role === 'system') continue;
    if (message.role === 'tool') {
      lines.push(`> 工具结果 \`${message.tool_call_id ?? 'tool'}\``, '');
      lines.push(...fence('text', messageText(message.content)), '');
      continue;
    }
    if (message.role === 'assistant') {
      const text = messageText(message.content);
      if (text) lines.push('## Agentic', '', text, '');
      for (const call of toolCalls(message)) {
        lines.push(`**工具调用：** \`${call.name}\``, '');
        lines.push(...fence('json', JSON.stringify(call.arguments ?? {}, null, 2)), '');
      }
      continue;
    }
    lines.push('## 我', '', messageText(message.content), '');
  }
  if (artifacts.length) {
    lines.push('## 产物', '');
    for (const artifact of artifacts) {
      lines.push(`- \`${artifact.name}\`（${artifact.media_type}，${artifact.size} 字节）`);
    }
    lines.push('');
  }
  return (
    lines
      .join('\n')
      .replace(/\n{3,}/g, '\n\n')
      .trimEnd() + '\n'
  );
}

export function sessionJson(history: History, artifacts: Artifact[] = []): string {
  return JSON.stringify(
    {
      id: history.id,
      title: history.title,
      project_id: history.project_id,
      version: history.version,
      exported_at: new Date().toISOString(),
      artifacts: artifacts.map(({ id, name, media_type, size }) => ({
        id,
        name,
        media_type,
        size,
      })),
      messages: history.history,
    },
    null,
    2,
  );
}

export function downloadText(filename: string, mime: string, text: string): void {
  const url = URL.createObjectURL(new Blob([text], { type: `${mime};charset=utf-8` }));
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

export function safeFilename(title: string): string {
  const cleaned = title
    .replace(/[\\/:*?"<>|\r\n]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 80);
  return cleaned || 'conversation';
}
