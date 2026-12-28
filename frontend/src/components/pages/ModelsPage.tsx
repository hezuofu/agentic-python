import { Cpu, Pencil, Plus, RefreshCw, Star, Trash2 } from 'lucide-react';
import { useCallback, useEffect, useState, type FormEvent } from 'react';
import type { ModelDetail, ModelPayload, ModelProvider } from '../../api';
import type { Json } from '../../contracts';
import type { WorkspaceStore } from '../../workspaceStore';
import { display } from '../../workspaceStore';
import { EmptyState, SectionHeading } from '../Overlay';

const providerParams: Record<ModelProvider, string[]> = {
  chat_completions: [
    'temperature',
    'max_tokens',
    'timeout',
    'max_response_bytes',
    'extra_headers',
    'extra_body',
    'provider_name',
  ],
  anthropic: [
    'temperature',
    'max_tokens',
    'timeout',
    'max_response_bytes',
    'extra_headers',
    'extra_body',
    'anthropic_version',
  ],
  responses: [
    'temperature',
    'max_output_tokens',
    'timeout',
    'max_response_bytes',
    'extra_headers',
    'extra_body',
    'instructions',
  ],
};

const providerLabels: Record<ModelProvider, string> = {
  chat_completions: 'Chat Completions',
  anthropic: 'Anthropic Messages',
  responses: 'OpenAI Responses',
};

const providerHints: Record<ModelProvider, string> = {
  chat_completions: 'OpenAI 兼容端点，例如 https://api.example.com/v1',
  anthropic: 'Anthropic Messages，例如 https://api.anthropic.com/v1',
  responses: 'OpenAI Responses，例如 https://api.openai.com/v1',
};

const providerOf = (model: ModelDetail): ModelProvider => model.provider ?? 'chat_completions';

type Draft = {
  id?: string;
  name: string;
  model: string;
  base_url: string;
  api_key: string;
  params: string;
  is_default: boolean;
  enabled: boolean;
  provider: ModelProvider;
};

const emptyDraft: Draft = {
  name: '',
  model: '',
  base_url: 'https://',
  api_key: '',
  params: '{}',
  is_default: false,
  enabled: true,
  provider: 'chat_completions',
};

export function ModelsManager({
  store,
  embedded = false,
  onNotify,
  onConfirm,
}: {
  store: WorkspaceStore;
  embedded?: boolean;
  onNotify?: (message: string, tone?: 'info' | 'success' | 'warn' | 'error') => void;
  onConfirm?: (request: {
    title: string;
    description?: string;
    confirmLabel?: string;
    destructive?: boolean;
    onConfirm: () => void | Promise<void>;
  }) => void;
}) {
  const [models, setModels] = useState<ModelDetail[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [draft, setDraft] = useState<Draft | null>(null);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      setModels(await store.client.modelDetails());
      setError('');
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '模型列表加载失败');
    } finally {
      setLoading(false);
    }
  }, [store]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const patch = (change: Partial<Draft>) =>
    setDraft((current) => (current ? { ...current, ...change } : current));

  const startCreate = () => {
    setError('');
    setDraft({ ...emptyDraft, is_default: models.length === 0 });
  };

  const startEdit = (model: ModelDetail) => {
    setError('');
    setDraft({
      id: model.id,
      name: model.name,
      model: model.model ?? model.name,
      base_url: model.base_url,
      api_key: '',
      params: JSON.stringify(model.params, null, 2),
      is_default: model.is_default,
      enabled: model.enabled,
      provider: providerOf(model),
    });
  };

  const save = async (event: FormEvent) => {
    event.preventDefault();
    if (!draft) return;
    let params: Record<string, Json>;
    try {
      const parsed: unknown = JSON.parse(draft.params || '{}');
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        setError('模型参数必须是 JSON 对象');
        return;
      }
      params = parsed as Record<string, Json>;
    } catch {
      setError('模型参数不是合法的 JSON');
      return;
    }
    const apiKey = draft.api_key.trim();
    if (!draft.id && !apiKey) {
      setError('新增模型需要填写 API Key');
      return;
    }
    const existing = models.find(({ id }) => id === draft.id);
    if (existing && existing.base_url !== draft.base_url.trim() && !apiKey) {
      setError('更换模型端点需要重新填写 API Key');
      return;
    }
    const payload: ModelPayload = {
      name: draft.name.trim(),
      model: draft.model.trim() || draft.name.trim(),
      base_url: draft.base_url.trim(),
      params,
      is_default: draft.is_default,
      enabled: draft.enabled,
      provider: draft.provider,
      ...(apiKey ? { api_key: apiKey } : {}),
    };
    setError('');
    try {
      if (draft.id) await store.client.updateModel(draft.id, payload);
      else await store.client.createModel(payload);
      setDraft(null);
      await refresh();
      await store.loadModels();
      onNotify?.(draft.id ? '模型已更新' : '模型已添加', 'success');
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '保存模型失败');
    }
  };

  const mutate = async (model: ModelDetail, change: Partial<ModelPayload>) => {
    setError('');
    try {
      await store.client.updateModel(model.id, {
        name: model.name,
        model: model.model ?? model.name,
        base_url: model.base_url,
        params: model.params,
        is_default: model.is_default,
        enabled: model.enabled,
        provider: providerOf(model),
        ...change,
      });
      await refresh();
      await store.loadModels();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '更新模型失败');
    }
  };

  const remove = (model: ModelDetail) => {
    const run = async () => {
      try {
        await store.client.deleteModel(model.id);
        await refresh();
        await store.loadModels();
        onNotify?.(`已删除模型 ${model.name}`, 'success');
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : '删除模型失败');
      }
    };
    if (onConfirm) {
      onConfirm({
        title: `删除模型「${model.name}」？`,
        description: '删除后使用该模型的对话将回落到服务端默认模型。',
        confirmLabel: '删除',
        destructive: true,
        onConfirm: run,
      });
    } else {
      void run();
    }
  };

  const body = (
    <>
      {!embedded && (
        <SectionHeading
          title="模型管理"
          description="配置服务端模型端点、API Key 与推理参数，保存在服务端模型表"
          actions={
            <>
              <button
                type="button"
                className="icon-btn"
                title="刷新"
                aria-label="刷新"
                onClick={() => void refresh()}
              >
                <RefreshCw />
              </button>
              <button type="button" className="primary" onClick={startCreate}>
                <Plus /> 新增模型
              </button>
            </>
          }
        />
      )}
      {embedded && (
        <div className="toolbar">
          <button type="button" className="primary" onClick={startCreate}>
            <Plus /> 新增模型
          </button>
          <button type="button" className="btn-quiet" onClick={() => void refresh()}>
            <RefreshCw /> 刷新
          </button>
        </div>
      )}
      {error && (
        <p className="app-notice" role="alert">
          {error}
        </p>
      )}
      {draft && (
        <form className="form-card" onSubmit={(event) => void save(event)}>
          <div className="form-row">
            <label className="field">
              <span>协议</span>
              <select
                aria-label="模型协议"
                value={draft.provider}
                onChange={(event) => patch({ provider: event.target.value as ModelProvider })}
              >
                {(Object.keys(providerLabels) as ModelProvider[]).map((key) => (
                  <option key={key} value={key}>
                    {providerLabels[key]}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>模型路由名</span>
              <input
                aria-label="模型路由名"
                placeholder="例如 chat-default"
                value={draft.name}
                maxLength={200}
                required
                onChange={(event) => patch({ name: event.target.value })}
              />
            </label>
          </div>
          <label className="field">
            <span>供应商模型名</span>
            <input
              placeholder={draft.name.trim() || '例如 gpt-4o-mini'}
              value={draft.model}
              maxLength={200}
              onChange={(event) => patch({ model: event.target.value })}
            />
          </label>
          <label className="field">
            <span>Base URL</span>
            <input
              aria-label="模型 Base URL"
              placeholder={providerHints[draft.provider]}
              value={draft.base_url}
              required
              onChange={(event) => patch({ base_url: event.target.value })}
            />
          </label>
          <label className="field">
            <span>API Key{draft.id ? '（留空保留原密钥）' : ''}</span>
            <input
              type="password"
              aria-label="模型 API Key"
              autoComplete="off"
              placeholder={draft.id ? '留空则不修改已保存的密钥' : 'sk-...'}
              value={draft.api_key}
              required={!draft.id}
              onChange={(event) => patch({ api_key: event.target.value })}
            />
          </label>
          <label className="field">
            <span>模型参数（JSON）</span>
            <textarea
              aria-label="模型参数 JSON"
              rows={4}
              value={draft.params}
              onChange={(event) => patch({ params: event.target.value })}
            />
          </label>
          <p className="hint-line">
            支持参数：{providerParams[draft.provider].join('、')}
            。密钥加密落库，接口只返回是否已配置。
          </p>
          <div className="model-flags">
            <label className="model-flag">
              <input
                type="checkbox"
                aria-label="设为默认模型"
                checked={draft.is_default}
                onChange={(event) => patch({ is_default: event.target.checked })}
              />
              设为默认模型
            </label>
            <label className="model-flag">
              <input
                type="checkbox"
                aria-label="启用模型"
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
            <button type="submit" className="primary" disabled={!draft.name.trim()}>
              保存模型
            </button>
          </div>
        </form>
      )}
      {loading && !models.length ? (
        <p className="hint-line">正在加载模型…</p>
      ) : models.length === 0 ? (
        <EmptyState
          icon={Cpu}
          title="还没有配置模型"
          description="点击「新增模型」添加服务端模型端点与 API Key，或配置 AGENT_MODEL_* 环境变量自动播种。"
        />
      ) : (
        <ul className="card-grid cap-list">
          {models.map((model) => (
            <li key={model.id} className="item-card">
              <div className="item-head">
                <span className="item-icon">
                  <Cpu />
                </span>
                <strong className="mono">{model.name}</strong>
                <span className="tag">{providerLabels[providerOf(model)]}</span>
                {model.is_default && <span className="tag">默认</span>}
                {!model.enabled && <span className="tag">已停用</span>}
                {!model.has_key && <span className="tag">缺少密钥</span>}
              </div>
              {model.model && model.model !== model.name && (
                <small className="muted small mono">{model.model}</small>
              )}
              <small className="muted small mono">{model.base_url}</small>
              {Object.keys(model.params).length > 0 && <pre>{display(model.params)}</pre>}
              <div className="model-actions">
                {!model.is_default && (
                  <button
                    type="button"
                    className="btn-quiet"
                    aria-label={`设为默认 ${model.name}`}
                    onClick={() => void mutate(model, { is_default: true })}
                  >
                    <Star /> 设为默认
                  </button>
                )}
                <button
                  type="button"
                  className="btn-quiet"
                  aria-label={`编辑模型 ${model.name}`}
                  onClick={() => startEdit(model)}
                >
                  <Pencil /> 编辑
                </button>
                <button
                  type="button"
                  className="btn-quiet"
                  aria-label={model.enabled ? `停用模型 ${model.name}` : `启用模型 ${model.name}`}
                  onClick={() => void mutate(model, { enabled: !model.enabled })}
                >
                  {model.enabled ? '停用' : '启用'}
                </button>
                <button
                  type="button"
                  className="icon-btn ghost danger"
                  title={`删除模型 ${model.name}`}
                  aria-label={`删除模型 ${model.name}`}
                  onClick={() => remove(model)}
                >
                  <Trash2 />
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
      <p className="hint-line">
        停用或删除模型后，对话页模型列表会同步更新；实际请求仍以服务端可用模型为准。
      </p>
    </>
  );

  return embedded ? (
    <div className="settings-body">{body}</div>
  ) : (
    <main className="page">{body}</main>
  );
}

export function ModelsPage({
  store,
  onNotify,
  onConfirm,
}: {
  store: WorkspaceStore;
  onNotify?: (message: string, tone?: 'info' | 'success' | 'warn' | 'error') => void;
  onConfirm?: (request: {
    title: string;
    description?: string;
    confirmLabel?: string;
    destructive?: boolean;
    onConfirm: () => void | Promise<void>;
  }) => void;
}) {
  return <ModelsManager store={store} onNotify={onNotify} onConfirm={onConfirm} />;
}
