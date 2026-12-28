import { Download, RotateCcw, Settings, Upload } from 'lucide-react';
import { useRef, useState } from 'react';
import {
  defaultSettings,
  initialPreferences,
  parsePreferences,
  type Preferences,
  type Settings as SettingsData,
} from '../../preferences';
import type { WorkspaceStore } from '../../workspaceStore';
import { ListRow, Overlay, SectionHeading } from '../Overlay';
import { ModelsManager } from './ModelsPage';

type Section = 'general' | 'appearance' | 'models' | 'keybinds' | 'data';

const sections: { id: Section; label: string }[] = [
  { id: 'general', label: '通用' },
  { id: 'appearance', label: '外观' },
  { id: 'models', label: '模型' },
  { id: 'keybinds', label: '快捷键' },
  { id: 'data', label: '数据' },
];

const shortcuts = [
  { action: '打开命令面板', keys: 'Ctrl / ⌘ + K' },
  { action: '新建对话', keys: 'Ctrl / ⌘ + Shift + N' },
  { action: '打开设置', keys: 'Ctrl / ⌘ + ,' },
  { action: '切换运行详情', keys: 'Ctrl / ⌘ + J' },
  { action: '切换深色主题', keys: 'Ctrl / ⌘ + Shift + D' },
  { action: '关闭最上层浮层', keys: 'Esc' },
];

export function SettingsPage({
  prefs,
  update,
  store,
  onClose,
  onNotify,
  onConfirm,
}: {
  prefs: Preferences;
  update: (mutate: (current: Preferences) => Preferences) => void;
  store: WorkspaceStore;
  onClose: () => void;
  onNotify: (message: string, tone?: 'info' | 'success' | 'warn' | 'error') => void;
  onConfirm: (request: {
    title: string;
    description?: string;
    confirmLabel?: string;
    destructive?: boolean;
    onConfirm: () => void | Promise<void>;
  }) => void;
}) {
  const [section, setSection] = useState<Section>('general');
  const fileInput = useRef<HTMLInputElement>(null);
  const state = store.snapshot();
  const settings = prefs.settings;
  const patch = (partial: Partial<SettingsData>) =>
    update((current) => ({ ...current, settings: { ...current.settings, ...partial } }));

  const exportPrefs = () => {
    const blob = new Blob([JSON.stringify(prefs, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = 'agentic-workspace-settings.json';
    anchor.click();
    URL.revokeObjectURL(url);
    onNotify('已导出工作区配置', 'success');
  };

  const importPrefs = async (file: File) => {
    try {
      const parsed = parsePreferences(JSON.parse(await file.text()));
      update((current) => ({
        ...current,
        ...parsed,
        settings: { ...current.settings, ...parsed.settings, approvalMode: 'ask' },
      }));
      onNotify('已导入工作区配置，默认审批设为逐项审批', 'success');
    } catch (cause) {
      onNotify(cause instanceof Error ? `导入失败：${cause.message}` : '导入失败', 'error');
    }
  };

  return (
    <Overlay
      title="设置"
      subtitle="桌面本地偏好 — 主题、外观、模型与快捷键"
      icon={Settings}
      breadcrumb={{ label: '工作台', onClick: onClose }}
      tabs={sections}
      activeTab={section}
      onTab={(id) => setSection(id as Section)}
      onClose={onClose}
    >
      {section === 'general' && (
        <div className="settings-body">
          <SectionHeading title="通用" description="配置默认工作行为与配置档" />
          <div className="list-group">
            <ListRow
              label="默认配置档"
              description="新对话的模型预设；模型页的偏好优先"
              control={
                <select
                  aria-label="默认配置档"
                  value={prefs.profiles.find((p) => p.isDefault)?.id ?? ''}
                  onChange={(event) => {
                    const profileId = event.currentTarget.value;
                    update((current) => ({
                      ...current,
                      profiles: current.profiles.map((p) => ({
                        ...p,
                        isDefault: p.id === profileId,
                      })),
                    }));
                  }}
                >
                  {prefs.profiles.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              }
            />
            <ListRow
              label="权限审批"
              description="仅设置新对话的首次前台执行；后续仍需逐项审批"
              control={
                <select
                  aria-label="权限审批"
                  value={settings.approvalMode}
                  onChange={(event) =>
                    patch({ approvalMode: event.target.value as 'ask' | 'auto' })
                  }
                >
                  <option value="ask">逐项审批</option>
                  <option value="auto">首次执行自动批准</option>
                </select>
              }
            />
            <ListRow
              label="工作目录"
              description="作为发给模型的提示，不改变服务端执行目录"
              control={
                <input
                  type="text"
                  aria-label="默认工作目录"
                  placeholder="/workspace"
                  value={settings.workdir}
                  maxLength={1024}
                  onChange={(event) => patch({ workdir: event.target.value })}
                />
              }
            />
            <ListRow
              label="桌面通知"
              description="任务完成或需要审批时显示提示"
              control={
                <button
                  type="button"
                  className={`switch ${settings.notifications ? 'on' : ''}`}
                  role="switch"
                  aria-label="桌面通知"
                  aria-checked={settings.notifications}
                  onClick={() => patch({ notifications: !settings.notifications })}
                >
                  <span />
                </button>
              }
            />
          </div>
        </div>
      )}

      {section === 'appearance' && (
        <div className="settings-body">
          <SectionHeading title="外观" description="主题、字体尺寸与窗口呈现" />
          <div className="list-group">
            <ListRow
              label="颜色模式"
              description="浅色 / 深色 / 跟随系统"
              control={
                <div className="segmented" role="group" aria-label="颜色模式">
                  <button
                    type="button"
                    aria-pressed={prefs.theme === 'light'}
                    onClick={() => update((current) => ({ ...current, theme: 'light' }))}
                  >
                    浅色
                  </button>
                  <button
                    type="button"
                    aria-pressed={prefs.theme === 'dark'}
                    onClick={() => update((current) => ({ ...current, theme: 'dark' }))}
                  >
                    深色
                  </button>
                  <button
                    type="button"
                    aria-pressed={prefs.theme === 'system'}
                    onClick={() => update((current) => ({ ...current, theme: 'system' }))}
                  >
                    跟随系统
                  </button>
                </div>
              }
            />
            <ListRow
              label="界面缩放"
              description={`整体界面比例 ${settings.uiScale}%`}
              control={
                <input
                  type="range"
                  aria-label="界面缩放"
                  min={90}
                  max={120}
                  step={5}
                  value={settings.uiScale}
                  onChange={(event) => patch({ uiScale: Number(event.target.value) })}
                />
              }
            />
            <ListRow
              label="聊天文字大小"
              description={`仅影响对话正文与输入区，${settings.chatTextSize}%`}
              control={
                <input
                  type="range"
                  aria-label="聊天文字大小"
                  min={90}
                  max={130}
                  step={5}
                  value={settings.chatTextSize}
                  onChange={(event) => patch({ chatTextSize: Number(event.target.value) })}
                />
              }
            />
            <ListRow
              label="侧栏玻璃质感"
              description="窗口背景透效"
              control={
                <select
                  aria-label="侧栏玻璃质感"
                  value={settings.glass}
                  onChange={(event) =>
                    patch({ glass: event.target.value as 'none' | 'tint' | 'frost' })
                  }
                >
                  <option value="none">关闭</option>
                  <option value="tint">淡色（默认）</option>
                  <option value="frost">磨砂</option>
                </select>
              }
            />
            <ListRow
              label="窗口布局"
              description="最小化时的行为"
              control={
                <select
                  aria-label="窗口布局"
                  value={settings.windowLayout}
                  onChange={(event) =>
                    patch({ windowLayout: event.target.value as 'standard' | 'minimize-to-tray' })
                  }
                >
                  <option value="standard">标准</option>
                  <option value="minimize-to-tray">最小化到托盘</option>
                </select>
              }
            />
            <ListRow
              label="工具调用展示"
              description="对话中工具调用的默认展开方式"
              control={
                <select
                  aria-label="工具调用展示"
                  value={settings.showToolCalls}
                  onChange={(event) =>
                    patch({ showToolCalls: event.target.value as 'compact' | 'expanded' })
                  }
                >
                  <option value="compact">紧凑</option>
                  <option value="expanded">展开</option>
                </select>
              }
            />
          </div>
        </div>
      )}

      {section === 'models' && (
        <>
          <ModelsManager store={store} embedded onNotify={onNotify} onConfirm={onConfirm} />
          <div className="settings-body">
            <SectionHeading title="对话默认偏好" description="新对话优先使用的模型名称" />
            <div className="list-group">
              <ListRow
                label="首选模型"
                description="偏好保存在配置表，实际可用性以服务端模型列表为准"
                control={
                  <select
                    aria-label="对话默认偏好"
                    value={settings.defaultModel}
                    onChange={(event) => patch({ defaultModel: event.target.value })}
                  >
                    <option value="">跟随服务端默认</option>
                    {state.models.map((model) => (
                      <option key={model.name} value={model.name}>
                        {model.name}
                      </option>
                    ))}
                  </select>
                }
              />
            </div>
          </div>
        </>
      )}

      {section === 'keybinds' && (
        <div className="settings-body">
          <SectionHeading title="快捷键" description="全局键盘操作，按键由活动输入区优先拥有" />
          <div className="list-group">
            {shortcuts.map((item) => (
              <ListRow key={item.action} label={item.action} control={<kbd>{item.keys}</kbd>} />
            ))}
          </div>
        </div>
      )}

      {section === 'data' && (
        <div className="settings-body">
          <SectionHeading title="本地数据" description="主题、外观与快捷键等本地偏好保存在浏览器" />
          <div className="list-group">
            <ListRow
              label="导出工作区配置"
              description="包含主题、外观与快捷键等本地偏好"
              action={
                <button type="button" className="btn-quiet" onClick={exportPrefs}>
                  <Download aria-hidden="true" /> 导出 JSON
                </button>
              }
            />
            <ListRow
              label="导入工作区配置"
              description="从先前导出的 JSON 恢复"
              action={
                <>
                  <input
                    ref={fileInput}
                    type="file"
                    accept="application/json"
                    hidden
                    onChange={(event) => {
                      const file = event.target.files?.[0];
                      if (file) void importPrefs(file);
                      event.target.value = '';
                    }}
                  />
                  <button
                    type="button"
                    className="btn-quiet"
                    onClick={() => fileInput.current?.click()}
                  >
                    <Upload aria-hidden="true" /> 导入 JSON
                  </button>
                </>
              }
            />
            <ListRow
              label="恢复默认设置"
              description="仅重置本地偏好，不影响服务端会话与记忆"
              action={
                <button
                  type="button"
                  className="btn-quiet"
                  onClick={() =>
                    onConfirm({
                      title: '恢复默认设置？',
                      description: '主题、外观与快捷键等本地偏好将恢复初始状态。',
                      confirmLabel: '恢复默认',
                      destructive: true,
                      onConfirm: () => {
                        update(() => initialPreferences());
                        onNotify('已恢复默认设置', 'success');
                      },
                    })
                  }
                >
                  <RotateCcw aria-hidden="true" /> 重置
                </button>
              }
            />
            <ListRow
              label="重置表单值"
              description={`恢复默认外观参数（UI ${defaultSettings.uiScale}% / 字号 ${defaultSettings.chatTextSize}%）`}
              action={
                <button
                  type="button"
                  className="btn-quiet"
                  onClick={() => patch({ ...defaultSettings })}
                >
                  恢复默认参数
                </button>
              }
            />
          </div>
          <div className="log-preview">
            <SectionHeading title="最近操作" description={`${prefs.logs.length} 条本地记录`} />
            {prefs.logs.length === 0 ? (
              <p className="hint-line">尚无本地操作记录</p>
            ) : (
              <ul className="log-lines">
                {prefs.logs.slice(0, 12).map((entry) => (
                  <li key={entry.id}>
                    <time>{new Date(entry.at).toLocaleTimeString('zh-CN')}</time>
                    <span className="log-src">{entry.source}</span>
                    <span>{entry.message}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}
    </Overlay>
  );
}
