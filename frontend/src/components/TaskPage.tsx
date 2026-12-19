import { CirclePause, ListTodo, RefreshCw, XCircle } from 'lucide-react';
import { useState } from 'react';
import type { Task } from '../contracts';
import type { WorkspaceStore } from '../workspaceStore';
import { Conversation, statusText } from './Conversation';
import { Inspector } from './Inspector';

type State = ReturnType<WorkspaceStore['snapshot']>;

const filters: { id: string; label: string; match: (status: string) => boolean }[] = [
  { id: 'all', label: '全部', match: () => true },
  { id: 'paused', label: '等待审批', match: (status) => status === 'paused' },
  {
    id: 'running',
    label: '进行中',
    match: (status) => status === 'queued' || status === 'running',
  },
  {
    id: 'completed',
    label: '已完成',
    match: (status) => status === 'completed',
  },
  {
    id: 'failed',
    label: '未完成',
    match: (status) => status === 'failed' || status === 'cancelled',
  },
];

const cancellable = (status: Task['status']) =>
  status === 'queued' || status === 'running' || status === 'paused';

export function TaskPage({
  state,
  store,
  awaiting,
}: {
  state: State;
  store: WorkspaceStore;
  awaiting: number;
}) {
  const [filter, setFilter] = useState('all');
  const [showList, setShowList] = useState(false);
  const tasks = [...state.tasks].sort(
    (a, b) => Number(b.status === 'paused') - Number(a.status === 'paused'),
  );
  const active = filters.find((item) => item.id === filter) ?? filters[0];
  const visible = tasks.filter(({ status }) => active.match(status));
  const open = (task: Task) =>
    void store
      .action(() => store.openTask(task))
      .then((opened) => {
        if (opened) setShowList(false);
      });

  return (
    <main className="page task-page" data-detail={state.task && !showList ? 'true' : 'false'}>
      <section className="task-board" aria-label="任务列表">
        <header className="page-head">
          <div>
            <h1>后台任务</h1>
            <p className="muted">
              {tasks.length} 个任务{awaiting > 0 ? ` · ${awaiting} 个等待审批` : ''}
            </p>
          </div>
          <button
            type="button"
            className="icon-btn"
            title="刷新任务"
            aria-label="刷新任务"
            onClick={() => void store.action(() => store.refreshTasks(), false)}
          >
            <RefreshCw />
          </button>
        </header>
        <div className="filter-chips" role="group" aria-label="按状态筛选">
          {filters.map((item) => (
            <button
              key={item.id}
              type="button"
              className="chip"
              aria-pressed={filter === item.id}
              onClick={() => setFilter(item.id)}
            >
              {item.label}
            </button>
          ))}
        </div>
        <ul className="task-cards">
          {visible.map((task) => (
            <li key={task.run_id} className="task-card" data-status={task.status}>
              <button
                type="button"
                className="task-open"
                disabled={state.busy}
                aria-current={state.task?.run_id === task.run_id ? 'true' : undefined}
                onClick={() => open(task)}
              >
                <span className="task-card-top">
                  <code>#{task.run_id.slice(0, 8)}</code>
                  <span className="status-pill" data-status={task.status}>
                    {statusText(task.status)}
                  </span>
                </span>
                <span className="task-card-sub muted small">
                  {task.status === 'paused'
                    ? '等待你批准工具调用'
                    : task.status === 'running'
                      ? '正在后台执行'
                      : task.status === 'queued'
                        ? '排队等待执行'
                        : '点击查看运行详情'}
                </span>
              </button>
              {cancellable(task.status) && (
                <button
                  type="button"
                  className="ghost-btn small danger"
                  aria-label={`取消任务 ${task.run_id.slice(0, 8)}`}
                  disabled={state.busy}
                  onClick={() => void store.action(() => store.cancelTask(task.run_id), false)}
                >
                  <XCircle /> 取消
                </button>
              )}
            </li>
          ))}
        </ul>
        {!visible.length && (
          <div className="empty-state small">
            {tasks.length ? <CirclePause /> : <ListTodo />}
            <p>{tasks.length ? '没有符合条件的任务' : '还没有后台任务'}</p>
          </div>
        )}
      </section>

      <section className="task-detail">
        {state.task ? (
          <>
            <button type="button" className="ghost-btn task-back" onClick={() => setShowList(true)}>
              返回任务列表
            </button>
            <div className="task-detail-body">
              <Conversation key={state.task.run_id} state={state} store={store} />
              <Inspector state={state} store={store} />
            </div>
          </>
        ) : (
          <div className="empty-state">
            <ListTodo />
            <p>从左侧选择一个任务查看详情</p>
          </div>
        )}
      </section>
    </main>
  );
}
