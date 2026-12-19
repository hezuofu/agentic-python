import {
  CircleCheck,
  CirclePause,
  Clock,
  ListTodo,
  LoaderCircle,
  RefreshCw,
  XCircle,
} from 'lucide-react';
import { useState } from 'react';
import type { Task } from '../contracts';
import type { WorkspaceStore } from '../workspaceStore';
import { Conversation } from './Conversation';
import { Inspector } from './Inspector';

type State = ReturnType<WorkspaceStore['snapshot']>;
const statuses = {
  queued: { label: 'Queued', icon: Clock },
  running: { label: 'Running', icon: LoaderCircle },
  paused: { label: 'Needs approval', icon: CirclePause },
  completed: { label: 'Completed', icon: CircleCheck },
  failed: { label: 'Failed', icon: XCircle },
  cancelled: { label: 'Cancelled', icon: XCircle },
};

export function TaskPage({ state, store }: { state: State; store: WorkspaceStore }) {
  const [filter, setFilter] = useState('all');
  const [showList, setShowList] = useState(false);
  const tasks = [...state.tasks].sort(
    (a, b) => Number(b.status === 'paused') - Number(a.status === 'paused'),
  );
  const filtered = tasks.filter(({ status }) => filter === 'all' || status === filter);
  const open = (task: Task) =>
    void store
      .action(() => store.openTask(task))
      .then((opened) => {
        if (opened) setShowList(false);
      });
  return (
    <main className="task-page" data-detail={Boolean(state.task && !showList)}>
      <section className="task-index" aria-label="Task list">
        <div className="heading page-heading">
          <div>
            <h1>Tasks</h1>
            <p className="muted">{tasks.length} runs</p>
          </div>
          <button
            className="icon-button"
            title="Refresh tasks"
            aria-label="Refresh tasks"
            onClick={() => void store.action(() => store.refreshTasks(), false)}
          >
            <RefreshCw />
          </button>
        </div>
        <select
          aria-label="Filter tasks by status"
          value={filter}
          onChange={(event) => setFilter(event.target.value)}
        >
          <option value="all">All statuses</option>
          {Object.entries(statuses).map(([id, { label }]) => (
            <option value={id} key={id}>
              {label}
            </option>
          ))}
        </select>
        <div className="task-list-header">
          <span>Run ID</span>
          <span>Status</span>
        </div>
        <ul className="task-list">
          {filtered.map((task) => {
            const { label, icon: Icon } = statuses[task.status];
            return (
              <li key={task.run_id}>
                <button
                  disabled={state.busy}
                  aria-current={state.task?.run_id === task.run_id}
                  onClick={() => open(task)}
                >
                  <code>{task.run_id.slice(0, 10)}</code>
                  <span className="task-status" data-status={task.status}>
                    <Icon />
                    {label}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
        {!filtered.length && (
          <div className="blank-state">
            <ListTodo />
            <h2>{tasks.length ? 'No matching tasks' : 'No background tasks'}</h2>
          </div>
        )}
      </section>
      {state.task ? (
        <div className="task-detail">
          <button className="task-back" onClick={() => setShowList(true)}>
            Back to tasks
          </button>
          <Conversation key={state.task.run_id} state={state} store={store} />
          <Inspector state={state} store={store} />
        </div>
      ) : (
        <div className="task-detail-empty blank-state">
          <ListTodo />
          <h2>Select a run</h2>
        </div>
      )}
    </main>
  );
}
