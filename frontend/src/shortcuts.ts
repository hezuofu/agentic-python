export type ShortcutEntry = { keys: string; action: string };
export type ShortcutGroup = { title: string; items: ShortcutEntry[] };

/** One source of truth for the keyboard map shown in settings and the help sheet. */
export const shortcutGroups: ShortcutGroup[] = [
  {
    title: '全局',
    items: [
      { keys: 'Ctrl / ⌘ + K', action: '打开命令面板' },
      { keys: 'Ctrl / ⌘ + ⇧ + N', action: '新建对话' },
      { keys: 'Ctrl / ⌘ + ,', action: '打开设置' },
      { keys: 'Ctrl / ⌘ + J', action: '切换运行详情' },
      { keys: 'Ctrl / ⌘ + F', action: '在对话中查找' },
      { keys: 'Ctrl / ⌘ + ⇧ + D', action: '切换主题' },
      { keys: '?', action: '打开快捷键速查' },
      { keys: 'Esc', action: '关闭面板、抽屉或浮层' },
    ],
  },
  {
    title: '输入框',
    items: [
      { keys: 'Enter', action: '发送消息' },
      { keys: '⇧ + Enter', action: '换行' },
      { keys: '⌘ / Ctrl + V', action: '粘贴文本或文件' },
    ],
  },
  {
    title: '查找',
    items: [
      { keys: 'Enter', action: '跳到下一处' },
      { keys: '⇧ + Enter', action: '跳到上一处' },
    ],
  },
  {
    title: '侧栏行内',
    items: [
      { keys: '行内重命名', action: '悬停会话行，点铅笔图标' },
      { keys: 'Enter', action: '提交重命名' },
      { keys: 'Esc', action: '取消重命名' },
    ],
  },
];
