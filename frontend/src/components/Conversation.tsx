import {
  Bot,
  ClipboardList,
  Clock,
  MessageSquare,
  Plus,
  RefreshCw,
  Send,
  Square,
  Trash2,
  X,
} from 'lucide-react';
import { useLayoutEffect, useRef, useState } from 'react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { display, type WorkspaceStore } from '../workspaceStore';

type State = ReturnType<WorkspaceStore['snapshot']>;

export function Conversation({
  state,
  store,
  onSend,
}: {
  state: State;
  store: WorkspaceStore;
  onSend?: (text: string, mode: 'execute' | 'plan_only' | 'background') => Promise<boolean>;
}) {
  const { history, task, run, draft, busy } = state;
  const [message, setMessage] = useState('');
  const scroll = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  const blocked = busy || Boolean(run?.approval);
  const isHome = !history && !task;
  const activeTask = task && ['queued', 'running', 'paused'].includes(task.status);
  useLayoutEffect(() => {
    const panel = scroll.current;
    if (panel && follow.current) panel.scrollTop = panel.scrollHeight;
  }, [history, run, draft]);
  return (
    <section className={`conversation${isHome ? ' chat-home' : ''}`} aria-label="Conversation">
      {!isHome && (
        <div className="heading thread-header">
          <h2>
            {history
              ? `${history.title}${history.version !== state.versions[0]?.version ? ` / Version ${history.version}` : ''}`
              : task
                ? `Task / ${task.run_id.slice(0, 10)}`
                : 'New chat'}
          </h2>
          {history && (
            <div className="actions">
              <button
                className="icon-button"
                aria-label="Refresh session"
                title="Refresh session"
                disabled={busy}
                onClick={() => void store.action(() => store.openSession(history.id))}
              >
                <RefreshCw />
              </button>
              <button
                className="icon-button"
                aria-label="Delete session"
                title="Delete session"
                disabled={busy}
                onClick={() => {
                  if (window.confirm(`Delete "${history.title}"?`))
                    void store.action(() => store.deleteSession());
                }}
              >
                <Trash2 />
              </button>
            </div>
          )}
        </div>
      )}
      {isHome && (
        <div className="chat-welcome">
          <h1>What can I help you with?</h1>
        </div>
      )}
      {!isHome && (
        <div
          className="thread-scroll"
          ref={scroll}
          onScroll={(event) => {
            const panel = event.currentTarget;
            follow.current = panel.scrollHeight - panel.scrollTop - panel.clientHeight < 72;
          }}
        >
          <div className="thread-content">
            {!run &&
              !draft &&
              !history?.history.some(({ role }) => role === 'user' || role === 'assistant') && (
                <div className="blank-state thread-empty">
                  <MessageSquare aria-hidden="true" />
                  <h3>Start the conversation</h3>
                </div>
              )}
            <div className="history">
              {history?.history.flatMap(({ role, content }, index) =>
                (role === 'user' || role === 'assistant') && content !== null
                  ? [
                      <article key={index} className="message-row" data-role={role}>
                        <span className="message-avatar">
                          {role === 'user' ? <MessageSquare /> : <Bot />}
                        </span>
                        <div className="message-content">
                          <h3>{role === 'user' ? 'You' : 'Agent'}</h3>
                          {typeof content === 'string' && role === 'assistant' ? (
                            <div className="markdown">
                              <Markdown
                                skipHtml
                                disallowedElements={['img']}
                                remarkPlugins={[remarkGfm]}
                              >
                                {content}
                              </Markdown>
                            </div>
                          ) : (
                            <pre>{display(content)}</pre>
                          )}
                        </div>
                      </article>,
                    ]
                  : [],
              )}
            </div>
            {run && (
              <section className="live" aria-label="Selected run">
                <div className="heading">
                  <h3>Run activity</h3>
                  {(run.controllable || activeTask) && (
                    <button onClick={() => void store.action(() => store.stop(), false)}>
                      <Square /> Stop
                    </button>
                  )}
                </div>
                <p role="status" className="muted">
                  {run.status}
                </p>
                {run.transcript && (
                  <div className="markdown">
                    <Markdown skipHtml disallowedElements={['img']} remarkPlugins={[remarkGfm]}>
                      {run.transcript}
                    </Markdown>
                  </div>
                )}
                {run.events.length > 0 && (
                  <details open>
                    <summary>Activity</summary>
                    <ol className="activity">
                      {run.events.map((label, index) => (
                        <li key={index}>{label}</li>
                      ))}
                    </ol>
                  </details>
                )}
                {run.controllable && (
                  <form
                    onSubmit={(event) => {
                      event.preventDefault();
                      const field = event.currentTarget.elements.namedItem(
                        'guidance',
                      ) as HTMLInputElement;
                      if (field.value.trim())
                        void store
                          .action(() => store.steer(field.value.trim()), false)
                          .then(() => {
                            field.value = '';
                          });
                    }}
                  >
                    <input
                      name="guidance"
                      aria-label="Steering message"
                      placeholder="Guide this run"
                      required
                      maxLength={16000}
                    />
                    <button>Queue guidance</button>
                  </form>
                )}
                {run.approval && (
                  <form
                    className="decision"
                    key={run.approval.request_id}
                    onSubmit={(event) => {
                      event.preventDefault();
                      const approved =
                        (event.nativeEvent as SubmitEvent).submitter?.getAttribute('value') ===
                        'approve';
                      const reason = String(new FormData(event.currentTarget).get('reason') ?? '');
                      void store.action(() => store.decide(approved, reason.trim()));
                    }}
                  >
                    <h3>Tool approval</h3>
                    <p>
                      <code>{run.approval.tool_name}</code>
                      {run.approval.reason && ` · ${run.approval.reason}`}
                    </p>
                    <pre>{display(run.approval.arguments)}</pre>
                    <input
                      name="reason"
                      placeholder="Decision reason (optional)"
                      aria-label="Decision reason"
                      maxLength={2000}
                    />
                    <div className="actions">
                      <button disabled={busy} value="reject">
                        Reject
                      </button>
                      <button disabled={busy} className="primary" value="approve">
                        Approve tool
                      </button>
                    </div>
                  </form>
                )}
              </section>
            )}
            {draft && (
              <form
                className="decision"
                onSubmit={(event) => {
                  event.preventDefault();
                  if (draft.steps.length && draft.steps.every((step) => step.trim()))
                    void store.action(() =>
                      store.execute({
                        mode: 'execute',
                        input: draft.input,
                        session_id: draft.sessionId,
                        plan: { steps: draft.steps.map((step) => step.trim()) },
                      }),
                    );
                }}
              >
                <h3>Execution plan</h3>
                <ol>
                  {draft.steps.map((step, index) => (
                    <li key={index}>
                      <div>
                        <textarea
                          aria-label={`Plan step ${index + 1}`}
                          value={step}
                          disabled={blocked}
                          required
                          rows={2}
                          maxLength={2000}
                          onChange={(event) =>
                            store.updateDraft(
                              draft.steps.map((text, position) =>
                                index === position ? event.target.value : text,
                              ),
                            )
                          }
                        />
                        <button
                          type="button"
                          disabled={blocked}
                          aria-label={`Remove step ${index + 1}`}
                          title="Remove step"
                          onClick={() =>
                            store.updateDraft(
                              draft.steps.filter((_, position) => index !== position),
                            )
                          }
                        >
                          <X />
                        </button>
                      </div>
                    </li>
                  ))}
                </ol>
                <div className="actions">
                  <button
                    type="button"
                    disabled={blocked || draft.steps.length >= 20}
                    onClick={() => store.updateDraft([...draft.steps, ''])}
                  >
                    <Plus /> Add step
                  </button>
                  <button type="button" disabled={blocked} onClick={() => store.updateDraft()}>
                    Discard
                  </button>
                  <button
                    className="primary"
                    disabled={
                      blocked || !draft.steps.length || !draft.steps.every((step) => step.trim())
                    }
                  >
                    Execute plan
                  </button>
                </div>
              </form>
            )}
          </div>
        </div>
      )}
      {onSend && (
        <form
          className="composer"
          onSubmit={(event) => {
            event.preventDefault();
            const choice = (event.nativeEvent as SubmitEvent).submitter?.getAttribute('value');
            if (!message.trim()) return;
            follow.current = true;
            void onSend(
              message.trim(),
              choice === 'background' || choice === 'plan_only' ? choice : 'execute',
            ).then((sent) => {
              if (sent) setMessage('');
            });
          }}
        >
          <label className="sr-only" htmlFor="message">
            Message
          </label>
          <textarea
            id="message"
            value={message}
            onChange={(event) => setMessage(event.target.value)}
            required
            disabled={blocked}
            maxLength={16000}
            rows={3}
            placeholder="Ask Agentic"
            onKeyDown={(event) => {
              if (
                event.key !== 'Enter' ||
                event.shiftKey ||
                event.nativeEvent.isComposing ||
                event.keyCode === 229
              )
                return;
              event.preventDefault();
              if (!blocked && message.trim()) {
                const send =
                  event.currentTarget.form?.querySelector<HTMLButtonElement>(
                    'button[value="execute"]',
                  );
                if (send) event.currentTarget.form?.requestSubmit(send);
              }
            }}
          />
          <div className="actions">
            <button value="plan_only" disabled={blocked || !message.trim()}>
              <ClipboardList /> Plan
            </button>
            <button value="background" disabled={blocked || !message.trim()}>
              <Clock /> <span>Run in background</span>
            </button>
            <button value="execute" className="primary" disabled={blocked || !message.trim()}>
              <Send /> Send
            </button>
          </div>
        </form>
      )}
    </section>
  );
}
