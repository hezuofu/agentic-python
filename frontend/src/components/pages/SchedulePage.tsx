import {
  CalendarClock,
  CalendarPlus,
  History,
  Pencil,
  Play,
  RefreshCw,
  Trash2,
  X,
} from 'lucide-react';
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type FormEvent,
} from 'react';
import { ApiError } from '../../api';
import type {
  Schedule,
  ScheduleKind,
  SchedulePayload,
  ScheduleRun,
  ScheduleTrigger,
} from '../../contracts';
import type { WorkspaceStore } from '../../workspaceStore';
import { Conversation } from '../Conversation';
import type { ConfirmRequest } from '../ConfirmDialog';
import { Inspector } from '../Inspector';
import { EmptyState } from '../Overlay';

type Notify = (message: string, tone?: 'info' | 'success' | 'warn' | 'error') => void;

const WEEKDAYS = [
  { value: 0, label: '周一' },
  { value: 1, label: '周二' },
  { value: 2, label: '周三' },
  { value: 3, label: '周四' },
  { value: 4, label: '周五' },
  { value: 5, label: '周六' },
  { value: 6, label: '周日' },
];
const KIND_OPTIONS: { value: ScheduleKind; label: string }[] = [
  { value: 'daily', label: '每天' },
  { value: 'weekly', label: '每周' },
  { value: 'monthly', label: '每月' },
  { value: 'interval', label: '按间隔' },
  { value: 'once', label: '单次' },
];
const STATUS_LABELS: Record<string, string> = {
  queued: '排队中',
  running: '运行中',
  paused: '等待审批',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消',
};
const ERROR_MESSAGES: Record<string, string> = {
  schedule_in_past: '单次执行时间必须晚于当前时间',
  schedule_limit: '定时任务数量已达上限（100 个）',
  schedule_not_found: '定时任务已不存在',
  invalid_schedule: '触发规则不完整或无效',
  schedule_unavailable: '调度服务尚未就绪，请稍后重试',
  schedule_dispatch_failed: '任务提交失败，请稍后重试',
  task_capacity: '任务并发已满，请稍后重试',
  model_unavailable: '所选模型不可用，请重新选择模型',
};

const pad = (value: number) => String(value).padStart(2, '0');

function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  const value = new Date(iso);
  if (Number.isNaN(value.getTime())) return iso;
  return `${value.getFullYear()}-${pad(value.getMonth() + 1)}-${pad(value.getDate())} ${pad(
    value.getHours(),
  )}:${pad(value.getMinutes())}`;
}

function relativeUntil(iso: string | null | undefined): string {
  if (!iso) return '';
  const time = new Date(iso).getTime();
  if (Number.isNaN(time)) return '';
  const diff = time - Date.now();
  if (diff <= 0) return '即将运行';
  const minutes = Math.round(diff / 60_000);
  if (minutes < 60) return `${Math.max(1, minutes)} 分钟后`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} 小时后`;
  return `${Math.round(hours / 24)} 天后`;
}

function formatTrigger(trigger: ScheduleTrigger): string {
  if (trigger.kind === 'once') return `单次 · ${formatDateTime(trigger.run_at)}`;
  if (trigger.kind === 'interval') {
    const minutes = trigger.interval_minutes ?? 0;
    return minutes >= 60 && minutes % 60 === 0 ? `每 ${minutes / 60} 小时` : `每 ${minutes} 分钟`;
  }
  if (trigger.kind === 'daily') return `每天 ${trigger.time_of_day ?? ''}`;
  if (trigger.kind === 'weekly') {
    const days = (trigger.weekdays ?? [])
      .map((day) => WEEKDAYS.find((item) => item.value === day)?.label.replace('周', '') ?? '')
      .join('、');
    return `每周${days} ${trigger.time_of_day ?? ''}`;
  }
  return `每月 ${trigger.day_of_month ?? 1} 日 ${trigger.time_of_day ?? ''}`;
}

function scheduleState(schedule: Schedule): { label: string; state: string } {
  if (schedule.enabled) return { label: '已启用', state: 'active' };
  if (schedule.trigger.kind === 'once' && schedule.last_run_at) {
    return { label: '已完成', state: 'done' };
  }
  return { label: '已暂停', state: 'paused' };
}

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    const code = error.message.replaceAll(' ', '_');
    return ERROR_MESSAGES[code] ?? '操作失败，请稍后重试';
  }
  return error instanceof Error ? error.message : '操作失败，请稍后重试';
}

function toLocalInput(date: Date): string {
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(
    date.getHours(),
  )}:${pad(date.getMinutes())}`;
}

type FormState = {
  name: string;
  prompt: string;
  model: string;
  kind: ScheduleKind;
  timeOfDay: string;
  weekdays: number[];
  dayOfMonth: string;
  intervalValue: string;
  intervalUnit: 'minutes' | 'hours';
  runAt: string;
  enabled: boolean;
};

function blankForm(): FormState {
  const soon = new Date(Date.now() + 60 * 60 * 1000);
  soon.setMinutes(0, 0, 0);
  return {
    name: '',
    prompt: '',
    model: '',
    kind: 'daily',
    timeOfDay: '09:00',
    weekdays: [0],
    dayOfMonth: '1',
    intervalValue: '30',
    intervalUnit: 'minutes',
    runAt: toLocalInput(soon),
    enabled: true,
  };
}

function formFromSchedule(schedule: Schedule): FormState {
  const trigger = schedule.trigger;
  const minutes = trigger.interval_minutes ?? 30;
  const useHours = minutes >= 60 && minutes % 60 === 0;
  return {
    name: schedule.name,
    prompt: schedule.prompt,
    model: schedule.model ?? '',
    kind: trigger.kind,
    timeOfDay: trigger.time_of_day ?? '09:00',
    weekdays: trigger.weekdays?.length ? trigger.weekdays : [0],
    dayOfMonth: String(trigger.day_of_month ?? 1),
    intervalValue: String(useHours ? minutes / 60 : minutes),
    intervalUnit: useHours ? 'hours' : 'minutes',
    runAt: trigger.run_at ? toLocalInput(new Date(trigger.run_at)) : blankForm().runAt,
    enabled: schedule.enabled,
  };
}

function buildTrigger(form: FormState): ScheduleTrigger {
  if (form.kind === 'once') return { kind: 'once', run_at: form.runAt };
  if (form.kind === 'interval') {
    const raw = Math.max(1, Math.round(Number(form.intervalValue) || 0));
    return {
      kind: 'interval',
      interval_minutes: form.intervalUnit === 'hours' ? raw * 60 : raw,
    };
  }
  if (form.kind === 'weekly') {
    return { kind: 'weekly', time_of_day: form.timeOfDay, weekdays: [...form.weekdays].sort() };
  }
  if (form.kind === 'monthly') {
    return {
      kind: 'monthly',
      time_of_day: form.timeOfDay,
      day_of_month: Math.min(31, Math.max(1, Math.round(Number(form.dayOfMonth) || 1))),
    };
  }
  return { kind: 'daily', time_of_day: form.timeOfDay };
}

function RunDetail({
  runId,
  store,
  onClose,
}: {
  runId: string;
  store: WorkspaceStore;
  onClose: () => void;
}) {
  const [view] = useState(() => store.createTaskView());
  const state = useSyncExternalStore(view.subscribe, view.snapshot);
  const dialog = useRef<HTMLDialogElement>(null);
  const close = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const node = dialog.current;
    if (node && !node.open) {
      node.showModal();
      close.current?.focus();
    }
    const request = new AbortController();
    void view.action(() => view.openTaskById(runId, request.signal), false);
    return () => request.abort();
  }, [runId, view]);

  return (
    <dialog
      ref={dialog}
      className="run-modal-layer"
      aria-label="运行详情"
      onClose={onClose}
      onKeyDown={(event) => event.stopPropagation()}
      onClick={(event) => {
        if (event.target === event.currentTarget) event.currentTarget.close();
      }}
    >
      <section className="run-modal">
        <header className="run-modal-head">
          <div>
            <h2>运行详情</h2>
            {state.task && (
              <p className="muted small">
                #{state.task.run_id.slice(0, 8)} ·{' '}
                {STATUS_LABELS[state.task.status] ?? state.task.status}
              </p>
            )}
          </div>
          <button
            ref={close}
            type="button"
            className="icon-btn"
            aria-label="关闭运行详情"
            title="关闭运行详情"
            onClick={() => dialog.current?.close()}
          >
            <X aria-hidden="true" />
          </button>
        </header>
        {state.notice && <p role="status">{state.notice}</p>}
        {state.task ? (
          <div className="run-modal-body">
            <Conversation state={state} store={view} />
            <Inspector state={state} store={view} />
          </div>
        ) : (
          !state.notice && <p role="status">正在读取运行详情…</p>
        )}
      </section>
    </dialog>
  );
}

export function SchedulePage({
  store,
  onNotify,
  onConfirm,
}: {
  store: WorkspaceStore;
  onNotify: Notify;
  onConfirm: (request: ConfirmRequest) => void;
}) {
  const [schedules, setSchedules] = useState<Schedule[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [panel, setPanel] = useState<'create' | 'edit' | null>(null);
  const [editing, setEditing] = useState<Schedule | null>(null);
  const [form, setForm] = useState<FormState>(blankForm);
  const [saving, setSaving] = useState(false);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [runs, setRuns] = useState<Record<string, ScheduleRun[]>>({});
  const [running, setRunning] = useState<string | null>(null);
  const [openRunId, setOpenRunId] = useState<string | null>(null);
  const sequence = useRef(0);
  const models = Array.from(new Set(store.snapshot().models.map((item) => item.name)));

  const load = useCallback(async () => {
    const request = ++sequence.current;
    try {
      const list = await store.client.schedules();
      if (request === sequence.current) {
        setSchedules(list);
        setError('');
      }
    } catch (failure) {
      if (request === sequence.current) setError(errorMessage(failure));
    } finally {
      if (request === sequence.current) setLoading(false);
    }
  }, [store]);

  const loadRuns = useCallback(
    async (id: string) => {
      try {
        const list = await store.client.scheduleRuns(id);
        setRuns((current) => ({ ...current, [id]: list }));
      } catch (failure) {
        setError(errorMessage(failure));
      }
    },
    [store],
  );

  useEffect(() => {
    void load();
  }, [load]);

  const refresh = useCallback(() => {
    void load();
    if (expanded) void loadRuns(expanded);
  }, [load, loadRuns, expanded]);

  const orderedSchedules = [...schedules].sort((a, b) => {
    if (a.enabled !== b.enabled) return a.enabled ? -1 : 1;
    const nextA = a.next_run_at ? new Date(a.next_run_at).getTime() : Number.POSITIVE_INFINITY;
    const nextB = b.next_run_at ? new Date(b.next_run_at).getTime() : Number.POSITIVE_INFINITY;
    return nextA - nextB;
  });
  const expandedRuns = expanded ? runs[expanded] : undefined;
  const hasActiveRun = Boolean(
    expandedRuns?.some((run) => ['queued', 'running', 'paused'].includes(run.status)),
  );

  useEffect(() => {
    if (!expanded || !hasActiveRun) return;
    const timer = window.setTimeout(() => {
      void load();
      void loadRuns(expanded);
    }, 1500);
    return () => window.clearTimeout(timer);
  }, [expanded, hasActiveRun, load, loadRuns, runs]);

  const openCreate = () => {
    setEditing(null);
    setForm(blankForm());
    setError('');
    setPanel('create');
  };

  const openEdit = (schedule: Schedule) => {
    setEditing(schedule);
    setForm(formFromSchedule(schedule));
    setError('');
    setPanel('edit');
  };

  const closePanel = () => {
    setPanel(null);
    setEditing(null);
  };

  const valid = (() => {
    if (!form.name.trim() || !form.prompt.trim()) return false;
    if (form.kind === 'weekly' && form.weekdays.length === 0) return false;
    if (form.kind === 'once' && !form.runAt) return false;
    if (form.kind === 'interval' && Number(form.intervalValue) < 1) return false;
    return true;
  })();

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!valid || saving) return;
    setSaving(true);
    setError('');
    const payload: SchedulePayload = {
      name: form.name.trim(),
      prompt: form.prompt.trim(),
      model: form.model ? form.model : panel === 'edit' ? null : undefined,
      trigger: buildTrigger(form),
      enabled: form.enabled,
    };
    try {
      if (panel === 'edit' && editing) {
        await store.client.updateSchedule(editing.id, payload);
        onNotify('已更新定时任务', 'success');
      } else {
        await store.client.createSchedule(payload);
        onNotify('已创建定时任务', 'success');
      }
      closePanel();
      await load();
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setSaving(false);
    }
  };

  const toggle = async (schedule: Schedule) => {
    try {
      await store.client.updateSchedule(schedule.id, { enabled: !schedule.enabled });
      onNotify(schedule.enabled ? '已暂停定时任务' : '已启用定时任务', 'success');
      await load();
    } catch (failure) {
      onNotify(errorMessage(failure), 'error');
    }
  };

  const runNow = async (schedule: Schedule) => {
    if (running) return;
    setRunning(schedule.id);
    try {
      await store.client.runSchedule(schedule.id);
      onNotify('已提交运行', 'success');
      setExpanded(schedule.id);
      await Promise.all([load(), loadRuns(schedule.id)]);
    } catch (failure) {
      onNotify(errorMessage(failure), 'error');
    } finally {
      setRunning(null);
    }
  };

  const toggleRuns = async (schedule: Schedule) => {
    if (expanded === schedule.id) {
      setExpanded(null);
      return;
    }
    setExpanded(schedule.id);
    await loadRuns(schedule.id);
  };

  const remove = (schedule: Schedule) => {
    onConfirm({
      title: `删除定时任务「${schedule.name}」？`,
      description: '删除后不再按计划触发，运行记录也会一并移除。已提交的运行不受影响。',
      confirmLabel: '删除',
      destructive: true,
      onConfirm: async () => {
        await store.client.deleteSchedule(schedule.id);
        if (expanded === schedule.id) setExpanded(null);
        setRuns((current) => {
          const next = { ...current };
          delete next[schedule.id];
          return next;
        });
        onNotify(`已删除定时任务：${schedule.name}`, 'success');
        await load();
      },
    });
  };

  return (
    <main className="page schedule-page">
      <header className="page-head">
        <div>
          <h1>定时任务</h1>
          <p className="muted">
            {schedules.length
              ? `${schedules.length} 个定时任务 · 已启用 ${schedules.filter((item) => item.enabled).length} 个`
              : '按计划自动执行 Agent 任务，运行结果与审批都保留在运行记录中'}
          </p>
        </div>
        <div className="schedule-head-actions">
          <button
            type="button"
            className="icon-btn"
            title="刷新定时任务"
            aria-label="刷新定时任务"
            onClick={() => refresh()}
          >
            <RefreshCw />
          </button>
          <button
            type="button"
            className="primary"
            onClick={() => {
              if (panel) closePanel();
              else openCreate();
            }}
          >
            <CalendarPlus /> 新建定时任务
          </button>
        </div>
      </header>

      {panel && (
        <form className="form-card schedule-form" onSubmit={(event) => void submit(event)}>
          <div className="schedule-form-grid">
            <label className="field">
              <span>任务名称</span>
              <input
                aria-label="任务名称"
                placeholder="例如 每日早报"
                maxLength={100}
                required
                value={form.name}
                onChange={(event) => setForm({ ...form, name: event.target.value })}
              />
            </label>
            <label className="field">
              <span>执行频率</span>
              <select
                aria-label="执行频率"
                value={form.kind}
                onChange={(event) => setForm({ ...form, kind: event.target.value as ScheduleKind })}
              >
                {KIND_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <label className="field">
            <span>任务内容</span>
            <textarea
              aria-label="任务内容"
              rows={4}
              maxLength={16_000}
              required
              placeholder="描述要定时交给 Agent 执行的任务，例如：整理今天的待办并生成日报"
              value={form.prompt}
              onChange={(event) => setForm({ ...form, prompt: event.target.value })}
            />
          </label>

          {form.kind === 'daily' && (
            <label className="field schedule-form-narrow">
              <span>执行时间</span>
              <input
                type="time"
                aria-label="执行时间"
                required
                value={form.timeOfDay}
                onChange={(event) => setForm({ ...form, timeOfDay: event.target.value })}
              />
            </label>
          )}

          {form.kind === 'weekly' && (
            <div className="schedule-form-row">
              <label className="field schedule-form-narrow">
                <span>执行时间</span>
                <input
                  type="time"
                  aria-label="执行时间"
                  required
                  value={form.timeOfDay}
                  onChange={(event) => setForm({ ...form, timeOfDay: event.target.value })}
                />
              </label>
              <fieldset className="field schedule-weekdays">
                <legend>执行日（可多选）</legend>
                <div className="schedule-weekday-options" role="group" aria-label="每周执行日">
                  {WEEKDAYS.map((day) => {
                    const checked = form.weekdays.includes(day.value);
                    return (
                      <label
                        key={day.value}
                        className={`schedule-weekday${checked ? ' is-checked' : ''}`}
                      >
                        <input
                          type="checkbox"
                          aria-label={day.label}
                          checked={checked}
                          onChange={(event) =>
                            setForm({
                              ...form,
                              weekdays: event.target.checked
                                ? [...form.weekdays, day.value]
                                : form.weekdays.filter((item) => item !== day.value),
                            })
                          }
                        />
                        <span>{day.label}</span>
                      </label>
                    );
                  })}
                </div>
              </fieldset>
            </div>
          )}

          {form.kind === 'monthly' && (
            <div className="schedule-form-row">
              <label className="field schedule-form-narrow">
                <span>执行时间</span>
                <input
                  type="time"
                  aria-label="执行时间"
                  required
                  value={form.timeOfDay}
                  onChange={(event) => setForm({ ...form, timeOfDay: event.target.value })}
                />
              </label>
              <label className="field schedule-form-narrow">
                <span>每月日期（1–31）</span>
                <input
                  type="number"
                  aria-label="每月日期"
                  min={1}
                  max={31}
                  required
                  value={form.dayOfMonth}
                  onChange={(event) => setForm({ ...form, dayOfMonth: event.target.value })}
                />
              </label>
            </div>
          )}

          {form.kind === 'interval' && (
            <div className="schedule-form-row">
              <label className="field schedule-form-narrow">
                <span>间隔数值</span>
                <input
                  type="number"
                  aria-label="间隔数值"
                  min={1}
                  max={form.intervalUnit === 'hours' ? 168 : 10_080}
                  required
                  value={form.intervalValue}
                  onChange={(event) => setForm({ ...form, intervalValue: event.target.value })}
                />
              </label>
              <label className="field schedule-form-narrow">
                <span>间隔单位</span>
                <select
                  aria-label="间隔单位"
                  value={form.intervalUnit}
                  onChange={(event) =>
                    setForm({
                      ...form,
                      intervalUnit: event.target.value as 'minutes' | 'hours',
                    })
                  }
                >
                  <option value="minutes">分钟</option>
                  <option value="hours">小时</option>
                </select>
              </label>
            </div>
          )}

          {form.kind === 'once' && (
            <label className="field schedule-form-narrow">
              <span>单次执行时间</span>
              <input
                type="datetime-local"
                aria-label="单次执行时间"
                required
                value={form.runAt}
                onChange={(event) => setForm({ ...form, runAt: event.target.value })}
              />
            </label>
          )}

          <div className="schedule-form-row">
            <label className="field schedule-form-narrow">
              <span>模型（可选）</span>
              <select
                aria-label="任务模型"
                value={form.model}
                onChange={(event) => setForm({ ...form, model: event.target.value })}
              >
                <option value="">跟随默认模型</option>
                {models.map((name) => (
                  <option key={name} value={name}>
                    {name}
                  </option>
                ))}
              </select>
            </label>
            <label className="schedule-check">
              <input
                type="checkbox"
                aria-label="创建后立即启用"
                checked={form.enabled}
                onChange={(event) => setForm({ ...form, enabled: event.target.checked })}
              />
              <span>启用定时任务</span>
            </label>
          </div>

          {error && (
            <p className="schedule-error" role="alert">
              {error}
            </p>
          )}

          <div className="form-actions">
            <button type="button" className="ghost-btn" onClick={closePanel}>
              取消
            </button>
            <button type="submit" className="primary" disabled={saving || !valid}>
              {panel === 'edit' ? '保存修改' : '创建定时任务'}
            </button>
          </div>
        </form>
      )}

      {loading && !schedules.length ? (
        <p className="hint-line">正在加载定时任务…</p>
      ) : !schedules.length ? (
        <EmptyState
          icon={CalendarClock}
          title="还没有定时任务"
          description="新建定时任务，让 Agent 按天、按周、按月或按间隔自动执行，例如每日早报、每周汇总"
        />
      ) : (
        <ul className="schedule-list" aria-label="定时任务列表">
          {orderedSchedules.map((schedule) => {
            const state = scheduleState(schedule);
            const isExpanded = expanded === schedule.id;
            const list = runs[schedule.id];
            return (
              <li
                key={schedule.id}
                className="schedule-card"
                data-enabled={schedule.enabled ? 'true' : 'false'}
              >
                <div className="schedule-card-head">
                  <div className="schedule-card-title">
                    <h2>{schedule.name}</h2>
                    <span className="schedule-state" data-state={state.state}>
                      {state.label}
                    </span>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    className="schedule-switch"
                    aria-checked={schedule.enabled}
                    aria-label={`启用定时任务 ${schedule.name}`}
                    onClick={() => void toggle(schedule)}
                  >
                    <span />
                  </button>
                </div>
                <p className="schedule-prompt">{schedule.prompt}</p>
                <dl className="schedule-meta">
                  <div>
                    <dt>执行计划</dt>
                    <dd>
                      {formatTrigger(schedule.trigger)}
                      {schedule.model ? ` · ${schedule.model}` : ''}
                    </dd>
                  </div>
                  <div>
                    <dt>下次运行</dt>
                    <dd>
                      {schedule.enabled ? (
                        <>
                          {formatDateTime(schedule.next_run_at)}
                          {schedule.next_run_at && (
                            <span className="schedule-relative">
                              {' '}
                              · {relativeUntil(schedule.next_run_at)}
                            </span>
                          )}
                        </>
                      ) : state.state === 'done' ? (
                        '已完成，不再触发'
                      ) : (
                        '已暂停'
                      )}
                    </dd>
                  </div>
                  <div>
                    <dt>上次运行</dt>
                    <dd>
                      {schedule.last_run_at
                        ? `${formatDateTime(schedule.last_run_at)} · ${
                            STATUS_LABELS[schedule.last_status ?? ''] ?? '已提交'
                          }`
                        : '尚未运行'}
                    </dd>
                  </div>
                </dl>
                <div className="schedule-actions">
                  <button
                    type="button"
                    className="ghost-btn small"
                    disabled={running === schedule.id}
                    onClick={() => void runNow(schedule)}
                  >
                    <Play /> 立即运行
                  </button>
                  <button
                    type="button"
                    className="ghost-btn small"
                    aria-expanded={isExpanded}
                    onClick={() => void toggleRuns(schedule)}
                  >
                    <History /> 运行记录
                  </button>
                  <button
                    type="button"
                    className="ghost-btn small"
                    onClick={() => openEdit(schedule)}
                  >
                    <Pencil /> 编辑
                  </button>
                  <button
                    type="button"
                    className="ghost-btn small danger"
                    onClick={() => remove(schedule)}
                  >
                    <Trash2 /> 删除
                  </button>
                </div>
                {isExpanded && (
                  <div className="schedule-runs">
                    {!list ? (
                      <p className="hint-line">正在加载运行记录…</p>
                    ) : list.length === 0 ? (
                      <p className="hint-line">还没有运行记录，可点击「立即运行」手动触发一次。</p>
                    ) : (
                      <ul className="schedule-run-list" aria-label={`运行记录 ${schedule.name}`}>
                        {list.map((run) => (
                          <li key={run.id} className="schedule-run">
                            <span className="status-pill" data-status={run.status}>
                              {STATUS_LABELS[run.status] ?? run.status}
                            </span>
                            <span className="schedule-run-time">
                              {formatDateTime(run.created_at)}
                            </span>
                            <span className="schedule-run-trigger">
                              {run.trigger === 'manual' ? '手动运行' : '定时触发'}
                            </span>
                            {run.run_id && (
                              <button
                                type="button"
                                className="ghost-btn small"
                                onClick={(event) => {
                                  event.currentTarget.focus();
                                  setOpenRunId(run.run_id);
                                }}
                              >
                                查看运行
                              </button>
                            )}
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {openRunId && (
        <RunDetail
          key={openRunId}
          runId={openRunId}
          store={store}
          onClose={() => setOpenRunId(null)}
        />
      )}
    </main>
  );
}
