export interface PromptTemplate {
  id: string;
  title: string;
  text: string;
  builtin?: boolean;
}

const storageKey = 'agentic.prompts';

export const builtinPrompts: PromptTemplate[] = [
  {
    id: 'builtin-weekly',
    title: '周报整理',
    text: '把下面这些本周的零散记录整理成周报，按「进展 / 风险 / 下周计划」三段，进展要写清结果而不是过程。\n\n',
    builtin: true,
  },
  {
    id: 'builtin-review',
    title: '代码审查',
    text: '审查下面这段代码，重点看正确性、边界条件、错误处理与可读性，按「必须改 / 建议改 / 可以忽略」三档列出问题，每条给出具体改法。\n\n```\n\n```\n',
    builtin: true,
  },
  {
    id: 'builtin-spec',
    title: '需求拆解',
    text: '把下面这个需求拆成可执行的任务清单：先写清目标与验收标准，再按依赖顺序列出任务，每个任务标注产出物和风险点。\n\n',
    builtin: true,
  },
  {
    id: 'builtin-minutes',
    title: '会议纪要',
    text: '把下面的会议记录整理成纪要：结论先行，列出决议、待办（负责人 + 截止时间）和未决问题，去掉重复与寒暄。\n\n',
    builtin: true,
  },
  {
    id: 'builtin-polish',
    title: '润色改写',
    text: '润色下面这段文字：保持原意与信息量，去掉空话和重复，句子改短，语气保持专业。改完再说明主要改了哪些地方。\n\n',
    builtin: true,
  },
  {
    id: 'builtin-data',
    title: '数据分析',
    text: '分析下面这份数据：先描述整体分布与异常值，再给出三条可以行动的结论，每条结论必须有数据支撑，最后说明这次分析的不确定性。\n\n',
    builtin: true,
  },
];

export function loadPrompts(): PromptTemplate[] {
  const custom = readCustom();
  return [...builtinPrompts, ...custom];
}

export function addPrompt(title: string, text: string): PromptTemplate[] {
  const custom = readCustom();
  const entry: PromptTemplate = {
    id: `custom-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`,
    title: title.slice(0, 40),
    text,
  };
  const next = [...custom, entry];
  writeCustom(next);
  return [...builtinPrompts, ...next];
}

export function removePrompt(id: string): PromptTemplate[] {
  const next = readCustom().filter((item) => item.id !== id);
  writeCustom(next);
  return [...builtinPrompts, ...next];
}

function readCustom(): PromptTemplate[] {
  try {
    const raw = localStorage.getItem(storageKey);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.flatMap((item) => {
      if (!item || typeof item !== 'object') return [];
      const { id, title, text } = item as Partial<PromptTemplate>;
      if (typeof id !== 'string' || typeof title !== 'string' || typeof text !== 'string')
        return [];
      return [{ id, title, text }];
    });
  } catch {
    return [];
  }
}

function writeCustom(list: PromptTemplate[]): void {
  try {
    localStorage.setItem(storageKey, JSON.stringify(list));
  } catch {
    // Storage can be unavailable; the in-memory list still works for this session.
  }
}
