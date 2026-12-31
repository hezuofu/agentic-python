import {
  ChevronRight,
  Layers,
  Pencil,
  Play,
  Plug,
  Plus,
  Puzzle,
  RefreshCw,
  Search,
  Trash2,
  Wrench,
} from 'lucide-react';
import { useCallback, useEffect, useState, type FormEvent } from 'react';
import type {
  ConnectorServer,
  ConnectorServerPayload,
  Json,
  PluginInfo,
  Skill,
  SkillDetail,
} from '../contracts';
import type { Route } from '../routes';
import type { WorkspaceStore } from '../workspaceStore';
import { display } from '../workspaceStore';
import { EmptyState } from './Overlay';

type ExtTab = 'skills' | 'connectors' | 'plugins';

type ConfirmRequest = {
  title: string;
  description?: string;
  confirmLabel?: string;
  destructive?: boolean;
  onConfirm: () => void | Promise<void>;
};

type Notify = (message: string, tone?: 'info' | 'success' | 'warn' | 'error') => void;

const tabs: { id: ExtTab; label: string; icon: typeof Puzzle }[] = [
  { id: 'skills', label: '技能', icon: Puzzle },
  { id: 'connectors', label: 'MCP 连接器', icon: Plug },
  { id: 'plugins', label: '插件', icon: Layers },
];

const statusLabels: Record<ConnectorServer['status'], string> = {
  connected: '已连接',
  idle: '未连接',
  disabled: '已停用',
  error: '连接失败',
};

const sourceLabels: Record<ConnectorServer['source'], string> = {
  builtin: '内置',
  custom: '自定义',
  plugin: '插件',
};

export function ExtensionsPage({
  route,
  store,
  onNotify,
  onConfirm,
}: {
  route: Route;
  store: WorkspaceStore;
  onNotify?: Notify;
  onConfirm?: (request: ConfirmRequest) => void;
}) {
  const tab: ExtTab =
    route === 'connectors' ? 'connectors' : route === 'plugins' ? 'plugins' : 'skills';
  const [skills, setSkills] = useState<Skill[]>([]);
  const [servers, setServers] = useState<ConnectorServer[]>([]);
  const [plugins, setPlugins] = useState<PluginInfo[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [query, setQuery] = useState('');

  const reload = useCallback(async () => {
    try {
      const [nextSkills, nextServers, nextPlugins] = await Promise.all([
        store.client.skills(),
        store.client.mcpServers(),
        store.client.plugins(),
      ]);
      setSkills(nextSkills);
      setServers(nextServers);
      setPlugins(nextPlugins);
      setError('');
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '扩展信息加载失败');
    } finally {
      setLoading(false);
    }
  }, [store]);

  useEffect(() => {
    void reload();
  }, [reload]);

  const needle = query.trim().toLowerCase();
  const matches = (...fields: (string | null | undefined)[]) =>
    !needle || fields.some((value) => value?.toLowerCase().includes(needle));
  const visibleSkills = skills.filter((skill) =>
    matches(skill.name, skill.description, skill.author, skill.plugin_id),
  );
  const visibleServers = servers.filter((server) =>
    matches(
      server.name,
      server.description,
      server.url,
      server.plugin_id,
      ...server.tools.flatMap((tool) => [tool.name, tool.description]),
    ),
  );
  const visiblePlugins = plugins.filter((plugin) =>
    matches(plugin.name, plugin.description, plugin.id, ...plugin.skills, ...plugin.connectors),
  );
  const visibleTotal =
    tab === 'skills'
      ? visibleSkills.length
      : tab === 'connectors'
        ? visibleServers.length
        : visiblePlugins.length;
  const total =
    tab === 'skills' ? skills.length : tab === 'connectors' ? servers.length : plugins.length;

  return (
    <main className="page ext-page">
      <header className="page-head">
        <div>
          <h1>
            <span className="page-icon">
              <Puzzle />
            </span>
            扩展
          </h1>
          <p className="muted">技能 · MCP 连接器 · 插件统一管理</p>
        </div>
        <button
          type="button"
          className="icon-btn"
          title="刷新"
          aria-label="刷新"
          onClick={() => void reload()}
        >
          <RefreshCw />
        </button>
      </header>

      <nav className="ext-tabs" role="tablist" aria-label="扩展分类">
        {tabs.map(({ id, label, icon: Icon }) => (
          <a
            key={id}
            href={`#/${id}`}
            role="tab"
            aria-selected={tab === id}
            className={`ext-tab ${tab === id ? 'is-active' : ''}`}
          >
            <Icon aria-hidden="true" />
            <span>{label}</span>
            <span className="ext-count">
              {id === 'skills'
                ? skills.length
                : id === 'connectors'
                  ? servers.length
                  : plugins.length}
            </span>
          </a>
        ))}
      </nav>

      {error && (
        <p className="app-notice" role="alert">
          {error}
        </p>
      )}

      <div className="toolbar ext-toolbar">
        <div className="search-bar">
          <Search aria-hidden="true" />
          <input
            type="search"
            aria-label="搜索扩展"
            placeholder="搜索技能、连接器或插件"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </div>
        {needle && (
          <span className="muted small">
            {visibleTotal} / {total} 项匹配
          </span>
        )}
      </div>

      {needle && visibleTotal === 0 ? (
        <EmptyState
          icon={Search}
          title="没有匹配的扩展"
          description="换个关键词试试，或清空搜索查看全部技能、MCP 连接器与插件。"
          action={
            <button type="button" className="ghost-btn" onClick={() => setQuery('')}>
              清空搜索
            </button>
          }
        />
      ) : tab === 'skills' ? (
        <SkillsTab
          skills={visibleSkills}
          loading={loading}
          store={store}
          reload={reload}
          onNotify={onNotify}
        />
      ) : tab === 'connectors' ? (
        <McpTab
          servers={visibleServers}
          loading={loading}
          store={store}
          reload={reload}
          onNotify={onNotify}
          onConfirm={onConfirm}
        />
      ) : (
        <PluginsTab plugins={visiblePlugins} store={store} reload={reload} onNotify={onNotify} />
      )}
    </main>
  );
}

function SkillsTab({
  skills,
  loading,
  store,
  reload,
  onNotify,
}: {
  skills: Skill[];
  loading: boolean;
  store: WorkspaceStore;
  reload: () => Promise<void>;
  onNotify?: Notify;
}) {
  const [open, setOpen] = useState<string | null>(null);
  const [details, setDetails] = useState<Record<string, SkillDetail>>({});
  const [error, setError] = useState('');

  const showDetail = async (name: string) => {
    if (open === name) {
      setOpen(null);
      return;
    }
    setOpen(name);
    if (details[name]) return;
    try {
      const detail = await store.client.skillDetail(name);
      setDetails((current) => ({ ...current, [name]: detail }));
      setError('');
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '读取 SKILL.md 失败');
    }
  };

  const toggle = async (skill: Skill) => {
    setError('');
    try {
      await store.client.toggleSkill(skill.name, !skill.enabled);
      setDetails((current) => {
        const existing = current[skill.name];
        return existing
          ? { ...current, [skill.name]: { ...existing, enabled: !skill.enabled } }
          : current;
      });
      await reload();
      onNotify?.(
        skill.enabled ? `已停用技能 ${skill.name}` : `已启用技能 ${skill.name}`,
        'success',
      );
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '更新技能状态失败');
    }
  };

  if (loading && !skills.length) return <p className="hint-line">正在加载技能…</p>;

  return (
    <>
      {error && (
        <p className="app-notice" role="alert">
          {error}
        </p>
      )}
      {skills.length === 0 ? (
        <EmptyState
          icon={Puzzle}
          title="还没有可用技能"
          description="在 AGENTIC_SKILLS_DIR 放置 SKILL.md，或在插件目录的 skills/ 下加入技能后重新扫描。"
        />
      ) : (
        <ul className="card-list cap-list">
          {skills.map((skill) => {
            const isOpen = open === skill.name;
            const detail = details[skill.name];
            return (
              <li
                key={skill.name}
                className={`item-card ext-card ${skill.enabled ? '' : 'is-off'}`}
              >
                <div className="item-head">
                  <span className="item-icon">
                    <Puzzle />
                  </span>
                  <strong>{skill.name}</strong>
                  <span className="tag">
                    {skill.source === 'plugin' ? `插件 ${skill.plugin_id}` : '内置'}
                  </span>
                  {skill.version && <span className="tag">v{skill.version}</span>}
                  {!skill.enabled && <span className="tag">已停用</span>}
                  <button
                    type="button"
                    role="switch"
                    aria-checked={skill.enabled}
                    aria-label={`${skill.enabled ? '停用' : '启用'}技能 ${skill.name}`}
                    className={`switch ${skill.enabled ? 'is-on' : ''}`}
                    onClick={() => void toggle(skill)}
                  >
                    <span />
                  </button>
                </div>
                <p className="muted small">{skill.description}</p>
                <div className="model-actions">
                  <button
                    type="button"
                    className="btn-quiet"
                    aria-expanded={isOpen}
                    aria-label={`查看技能正文 ${skill.name}`}
                    onClick={() => void showDetail(skill.name)}
                  >
                    <ChevronRight className={isOpen ? 'chevron is-open' : 'chevron'} />
                    {isOpen ? '收起 SKILL.md' : '查看 SKILL.md'}
                  </button>
                </div>
                {isOpen && detail && (
                  <div className="item-body">
                    <div className="ext-meta muted small">
                      {detail.author && <span>作者 {detail.author}</span>}
                      {detail.version && <span>版本 {detail.version}</span>}
                      <span>
                        {detail.source === 'plugin' ? `插件 ${detail.plugin_id}` : '内置目录'}
                      </span>
                    </div>
                    <pre className="ext-skill-body">{detail.content}</pre>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
      <p className="hint-line">
        停用技能只写入服务端配置，不修改 SKILL.md；停用后运行时不再向模型提供该技能。
      </p>
    </>
  );
}

type ServerDraft = {
  id?: string;
  name: string;
  description: string;
  url: string;
  headers: string;
  allowedTools: string;
  timeout: string;
  enabled: boolean;
};

function newServerDraft(): ServerDraft {
  return {
    name: '',
    description: '',
    url: 'https://',
    headers: '',
    allowedTools: '',
    timeout: '',
    enabled: true,
  };
}

function draftFromServer(server: ConnectorServer): ServerDraft {
  return {
    id: server.id,
    name: server.name,
    description: server.description,
    url: server.url ?? '',
    headers: '',
    allowedTools: server.allowed_tools.join(', '),
    timeout: server.timeout_ms ? String(server.timeout_ms) : '',
    enabled: server.enabled,
  };
}

function splitTools(value: string): string[] {
  return value
    .split(/[,\n]/)
    .map((item) => item.trim())
    .filter(Boolean);
}

function McpTab({
  servers,
  loading,
  store,
  reload,
  onNotify,
  onConfirm,
}: {
  servers: ConnectorServer[];
  loading: boolean;
  store: WorkspaceStore;
  reload: () => Promise<void>;
  onNotify?: Notify;
  onConfirm?: (request: ConfirmRequest) => void;
}) {
  const [expanded, setExpanded] = useState<string | null>(null);
  const [draft, setDraft] = useState<ServerDraft | null>(null);
  const [args, setArgs] = useState<Record<string, string>>({});
  const [outputs, setOutputs] = useState<Record<string, string>>({});
  const [error, setError] = useState('');
  const [acting, setActing] = useState('');

  const patch = (change: Partial<ServerDraft>) =>
    setDraft((current) => (current ? { ...current, ...change } : current));

  const testConnection = async (server: ConnectorServer) => {
    setError('');
    setActing(server.id);
    try {
      const result = await store.client.testMcpServer(server.id);
      await reload();
      setExpanded(server.id);
      onNotify?.(
        result.status === 'connected'
          ? `${server.name} 连接成功，发现 ${result.tools.length} 个工具`
          : `${server.name} 连接失败：${result.error ?? '未知错误'}`,
        result.status === 'connected' ? 'success' : 'warn',
      );
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '连接测试失败');
    } finally {
      setActing('');
    }
  };

  const toggleEnabled = async (server: ConnectorServer) => {
    setError('');
    try {
      await store.client.updateMcpServer(server.id, { enabled: !server.enabled });
      await reload();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '更新连接器状态失败');
    }
  };

  const saveDraft = async (event: FormEvent) => {
    event.preventDefault();
    if (!draft) return;
    let headers: Record<string, string> | undefined;
    if (draft.headers.trim()) {
      try {
        const parsed: unknown = JSON.parse(draft.headers);
        if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
          setError('请求头必须是 JSON 对象，例如 {"Authorization":"Bearer ..."}');
          return;
        }
        headers = Object.fromEntries(
          Object.entries(parsed as Record<string, unknown>).map(([key, value]) => [
            key,
            String(value),
          ]),
        );
      } catch {
        setError('请求头不是合法的 JSON');
        return;
      }
    }
    let timeout: number | undefined;
    if (draft.timeout.trim()) {
      const parsed = Number(draft.timeout);
      if (!Number.isInteger(parsed)) {
        setError('超时时间必须是整数毫秒');
        return;
      }
      timeout = parsed;
    }
    const existing = servers.find(({ id }) => id === draft.id);
    if (existing?.has_auth && existing.url !== draft.url.trim() && headers === undefined) {
      setError('更换连接器地址时，请重新填写请求头，或输入 {} 清除旧请求头');
      return;
    }
    const common = {
      name: draft.name.trim(),
      description: draft.description.trim(),
      url: draft.url.trim(),
      allowed_tools: splitTools(draft.allowedTools),
      enabled: draft.enabled,
      ...(headers ? { headers } : {}),
      ...(timeout !== undefined ? { timeout_ms: timeout } : {}),
    };
    setError('');
    try {
      if (draft.id) {
        await store.client.updateMcpServer(draft.id, common);
        onNotify?.(`已更新连接器 ${common.name}`, 'success');
      } else {
        const payload: ConnectorServerPayload = common;
        await store.client.createMcpServer(payload);
        onNotify?.(`已添加连接器 ${common.name}`, 'success');
      }
      setDraft(null);
      await reload();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '保存连接器失败');
    }
  };

  const remove = (server: ConnectorServer) => {
    const run = async () => {
      try {
        await store.client.deleteMcpServer(server.id);
        await reload();
        onNotify?.(`已删除连接器 ${server.name}`, 'success');
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : '删除连接器失败');
      }
    };
    if (onConfirm) {
      onConfirm({
        title: `删除连接器「${server.name}」？`,
        description: '删除后保存的地址与请求头配置会一并移除。',
        confirmLabel: '删除',
        destructive: true,
        onConfirm: run,
      });
    } else {
      void run();
    }
  };

  const callTool = async (server: ConnectorServer, toolName: string) => {
    const key = `${server.id}:${toolName}`;
    setError('');
    let parsed: Record<string, Json>;
    try {
      const value: unknown = JSON.parse(args[key] ?? '{}');
      if (!value || typeof value !== 'object' || Array.isArray(value)) {
        setError('调用参数必须是 JSON 对象');
        return;
      }
      parsed = value as Record<string, Json>;
    } catch {
      setError('调用参数不是合法的 JSON');
      return;
    }
    try {
      const result = await store.client.callMcpTool(server.id, toolName, parsed);
      setOutputs((current) => ({ ...current, [key]: display(result) }));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '调用工具失败');
    }
  };

  if (loading && !servers.length) return <p className="hint-line">正在加载连接器…</p>;

  return (
    <>
      <div className="toolbar">
        <button
          type="button"
          className="primary"
          onClick={() => {
            setError('');
            setDraft(newServerDraft());
          }}
        >
          <Plus /> 自定义连接器
        </button>
        <button type="button" className="btn-quiet" onClick={() => void reload()}>
          <RefreshCw /> 刷新
        </button>
      </div>
      {error && (
        <p className="app-notice" role="alert">
          {error}
        </p>
      )}

      {draft && (
        <form className="form-card" onSubmit={(event) => void saveDraft(event)}>
          <div className="form-row">
            <label className="field">
              <span>连接器名称</span>
              <input
                aria-label="连接器名称"
                placeholder="例如 team-docs"
                value={draft.name}
                maxLength={64}
                required
                onChange={(event) => patch({ name: event.target.value })}
              />
            </label>
            <label className="field">
              <span>描述</span>
              <input
                aria-label="连接器描述"
                placeholder="这个连接器提供什么能力"
                value={draft.description}
                maxLength={256}
                onChange={(event) => patch({ description: event.target.value })}
              />
            </label>
          </div>
          <label className="field">
            <span>MCP 服务地址（Streamable HTTP）</span>
            <input
              aria-label="MCP 服务地址"
              placeholder="https://mcp.example.com/mcp"
              value={draft.url}
              required
              onChange={(event) => patch({ url: event.target.value })}
            />
          </label>
          <label className="field">
            <span>请求头（JSON）{draft.id ? '，留空保留已保存的请求头' : ''}</span>
            <textarea
              aria-label="连接器请求头"
              placeholder='{"Authorization":"Bearer ..."}'
              rows={3}
              value={draft.headers}
              onChange={(event) => patch({ headers: event.target.value })}
            />
          </label>
          <div className="form-row">
            <label className="field">
              <span>允许的工具（逗号分隔，留空表示全部）</span>
              <input
                aria-label="允许的工具"
                placeholder="search, fetch"
                value={draft.allowedTools}
                onChange={(event) => patch({ allowedTools: event.target.value })}
              />
            </label>
            <label className="field">
              <span>超时（毫秒，默认 15000）</span>
              <input
                aria-label="连接器超时"
                inputMode="numeric"
                placeholder="15000"
                value={draft.timeout}
                onChange={(event) => patch({ timeout: event.target.value })}
              />
            </label>
          </div>
          <p className="hint-line">
            当前仅支持 Streamable HTTP 传输。请求头会加密保存，接口只返回是否已配置。
          </p>
          <div className="model-flags">
            <label className="model-flag">
              <input
                type="checkbox"
                aria-label="启用连接器"
                checked={draft.enabled}
                onChange={(event) => patch({ enabled: event.target.checked })}
              />
              启用
            </label>
          </div>
          <div className="form-actions">
            <button type="button" className="ghost-btn" onClick={() => setDraft(null)}>
              取消
            </button>
            <button
              type="submit"
              className="primary"
              disabled={!draft.name.trim() || !draft.url.trim()}
            >
              保存连接器
            </button>
          </div>
        </form>
      )}

      {servers.length === 0 ? (
        <EmptyState
          icon={Plug}
          title="还没有连接器"
          description="点击「自定义连接器」接入一个 Streamable HTTP MCP 服务，或在插件目录的 mcp.json 中声明。"
        />
      ) : (
        <ul className="card-list cap-list">
          {servers.map((server) => {
            const isOpen = expanded === server.id;
            return (
              <li key={server.id} className="item-card mcp-card">
                <div className="item-head">
                  <span className={`status-dot status-${server.status}`} aria-hidden="true" />
                  <strong className="mono">{server.name}</strong>
                  <span className="tag">{sourceLabels[server.source]}</span>
                  {server.plugin_id && <span className="tag">插件 {server.plugin_id}</span>}
                  {server.has_auth && <span className="tag">已配置请求头</span>}
                  <span className="mcp-status muted small">{statusLabels[server.status]}</span>
                  {!server.read_only && (
                    <button
                      type="button"
                      role="switch"
                      aria-checked={server.enabled}
                      aria-label={`${server.enabled ? '停用' : '启用'}连接器 ${server.name}`}
                      className={`switch ${server.enabled ? 'is-on' : ''}`}
                      onClick={() => void toggleEnabled(server)}
                    >
                      <span />
                    </button>
                  )}
                </div>
                {server.description && <p className="muted small">{server.description}</p>}
                {server.url && <small className="muted small mono">{server.url}</small>}
                {server.error && <p className="app-notice small">连接失败：{server.error}</p>}
                <p className="muted small mcp-summary">
                  {server.tools.length
                    ? `${server.tools.length} 个工具：${server.tools.map((tool) => tool.name).join('、')}`
                    : server.builtin
                      ? '暂无可见工具'
                      : '尚未列出工具，点击「测试连接」获取工具清单'}
                </p>
                <div className="model-actions">
                  {!server.builtin && (
                    <button
                      type="button"
                      className="btn-quiet"
                      aria-label={`测试连接 ${server.name}`}
                      disabled={acting === server.id || !server.enabled}
                      onClick={() => void testConnection(server)}
                    >
                      <RefreshCw /> {acting === server.id ? '测试中…' : '测试连接'}
                    </button>
                  )}
                  {!server.read_only && (
                    <>
                      <button
                        type="button"
                        className="btn-quiet"
                        aria-label={`编辑连接器 ${server.name}`}
                        onClick={() => {
                          setError('');
                          setDraft(draftFromServer(server));
                        }}
                      >
                        <Pencil /> 编辑
                      </button>
                      <button
                        type="button"
                        className="icon-btn ghost danger"
                        title={`删除连接器 ${server.name}`}
                        aria-label={`删除连接器 ${server.name}`}
                        onClick={() => remove(server)}
                      >
                        <Trash2 />
                      </button>
                    </>
                  )}
                  {server.tools.length > 0 && (
                    <button
                      type="button"
                      className="btn-quiet"
                      aria-expanded={isOpen}
                      aria-label={`查看工具 ${server.name}`}
                      onClick={() => setExpanded(isOpen ? null : server.id)}
                    >
                      <ChevronRight className={isOpen ? 'chevron is-open' : 'chevron'} />
                      {isOpen ? '收起工具' : '查看工具'}
                    </button>
                  )}
                </div>
                {isOpen && (
                  <div className="item-body mcp-tools">
                    {server.tools.map((tool) => {
                      const key = `${server.id}:${tool.name}`;
                      return (
                        <details key={tool.name} className="mcp-tool">
                          <summary>
                            <Wrench aria-hidden="true" />
                            <strong className="mono">{tool.name}</strong>
                            <span className="muted small">{tool.description}</span>
                          </summary>
                          {tool.input_schema && (
                            <div className="tool-field">
                              <span className="tool-label">输入结构</span>
                              <pre>{display(tool.input_schema)}</pre>
                            </div>
                          )}
                          {tool.callable ? (
                            <>
                              <div className="tool-field">
                                <span className="tool-label">调用参数（JSON）</span>
                                <textarea
                                  aria-label={`调用参数 ${tool.name}`}
                                  rows={3}
                                  value={args[key] ?? '{}'}
                                  onChange={(event) =>
                                    setArgs((current) => ({
                                      ...current,
                                      [key]: event.target.value,
                                    }))
                                  }
                                />
                              </div>
                              <div className="form-actions">
                                <button
                                  type="button"
                                  className="primary small"
                                  onClick={() => void callTool(server, tool.name)}
                                >
                                  <Play /> 调用工具
                                </button>
                              </div>
                              {outputs[key] && (
                                <div className="tool-field">
                                  <span className="tool-label">返回结果</span>
                                  <pre className="cap-output">{outputs[key]}</pre>
                                </div>
                              )}
                            </>
                          ) : (
                            <p className="muted small">该工具未开放直接调用</p>
                          )}
                        </details>
                      );
                    })}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
      <p className="hint-line">
        状态灯：绿色已连接、灰色未连接、黄色已停用、红色连接失败。内置与插件来源的连接器为只读。
      </p>
    </>
  );
}

function PluginsTab({
  plugins,
  store,
  reload,
  onNotify,
}: {
  plugins: PluginInfo[];
  store: WorkspaceStore;
  reload: () => Promise<void>;
  onNotify?: Notify;
}) {
  const [error, setError] = useState('');
  const [scanning, setScanning] = useState(false);

  const rescan = async () => {
    setError('');
    setScanning(true);
    try {
      const next = await store.client.rescanPlugins();
      await reload();
      onNotify?.(`已重新扫描，共 ${next.length} 个插件`, 'success');
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '扫描插件目录失败');
    } finally {
      setScanning(false);
    }
  };

  const toggle = async (plugin: PluginInfo) => {
    setError('');
    try {
      await store.client.togglePlugin(plugin.id, !plugin.enabled);
      await reload();
      onNotify?.(
        plugin.enabled ? `已停用插件 ${plugin.name}` : `已启用插件 ${plugin.name}`,
        'success',
      );
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '更新插件状态失败');
    }
  };

  return (
    <>
      <div className="toolbar">
        <button
          type="button"
          className="btn-quiet"
          disabled={scanning}
          onClick={() => void rescan()}
        >
          <RefreshCw /> {scanning ? '扫描中…' : '重新扫描插件目录'}
        </button>
      </div>
      {error && (
        <p className="app-notice" role="alert">
          {error}
        </p>
      )}
      {plugins.length === 0 ? (
        <EmptyState
          icon={Layers}
          title="还没有安装插件"
          description="插件是本地目录包：AGENTIC_PLUGINS_DIR/{id}/ 下放置 plugin.json，可选 skills/ 与 mcp.json。放好后点击「重新扫描插件目录」。"
        />
      ) : (
        <ul className="card-grid cap-list">
          {plugins.map((plugin) => (
            <li
              key={plugin.id}
              className={`item-card plugin-card ${plugin.enabled ? '' : 'is-off'}`}
            >
              <div className="item-head">
                <span className="item-icon">
                  <Layers />
                </span>
                <strong>{plugin.name}</strong>
                {plugin.version && <span className="tag">v{plugin.version}</span>}
                {plugin.error ? (
                  <span className="tag">配置有误</span>
                ) : (
                  <span className="tag">{plugin.enabled ? '已启用' : '已停用'}</span>
                )}
                {plugin.error ? (
                  <button
                    type="button"
                    role="switch"
                    aria-checked={false}
                    aria-label={`启用插件 ${plugin.name}`}
                    className="switch"
                    disabled
                  >
                    <span />
                  </button>
                ) : (
                  <button
                    type="button"
                    role="switch"
                    aria-checked={plugin.enabled}
                    aria-label={`${plugin.enabled ? '停用' : '启用'}插件 ${plugin.name}`}
                    className={`switch ${plugin.enabled ? 'is-on' : ''}`}
                    onClick={() => void toggle(plugin)}
                  >
                    <span />
                  </button>
                )}
              </div>
              {plugin.description && <p className="muted small">{plugin.description}</p>}
              {plugin.error && <p className="app-notice small">加载失败：{plugin.error}</p>}
              <div className="plugin-parts">
                <span className="tool-label">技能</span>
                {plugin.skills.length ? (
                  plugin.skills.map((skill) => (
                    <span className="tag" key={skill}>
                      {skill}
                    </span>
                  ))
                ) : (
                  <span className="muted small">无</span>
                )}
              </div>
              <div className="plugin-parts">
                <span className="tool-label">连接器</span>
                {plugin.connectors.length ? (
                  plugin.connectors.map((connector) => (
                    <span className="tag" key={connector}>
                      {connector}
                    </span>
                  ))
                ) : (
                  <span className="muted small">无</span>
                )}
              </div>
              <small className="muted small mono">{plugin.id}</small>
            </li>
          ))}
        </ul>
      )}
      <p className="hint-line">
        插件是本地目录包：plugin.json 描述元信息，skills/ 提供技能，mcp.json 声明 MCP
        连接器；停用插件后其技能与连接器同时失效。
      </p>
    </>
  );
}
