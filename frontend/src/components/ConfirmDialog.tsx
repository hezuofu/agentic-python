import { useEffect, useId, useRef, useState } from 'react';

export interface ConfirmRequest {
  title: string;
  description?: string;
  confirmLabel?: string;
  cancelLabel?: string;
  destructive?: boolean;
  secondaryLabel?: string;
  input?: { label: string; value: string; maxLength: number };
  onConfirm: (value: string) => void | Promise<void>;
  onSecondary?: () => void;
}

export function ConfirmDialog({
  request,
  onClose,
}: {
  request: ConfirmRequest | null;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const headingId = useId();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    const node = dialog.current;
    if (request && node && !node.open) {
      setError('');
      node.showModal();
      node.querySelector('input')?.select();
    } else if (!request && node?.open) {
      node.close();
    }
  }, [request]);

  if (!request) return null;

  return (
    <dialog
      className="confirm-dialog"
      ref={dialog}
      aria-labelledby={headingId}
      onClose={onClose}
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) onClose();
      }}
    >
      <form
        className="confirm-card"
        onSubmit={async (event) => {
          event.preventDefault();
          if (busy) return;
          const value = String(new FormData(event.currentTarget).get('value') ?? '').trim();
          if (request.input && !value) {
            setError('请输入标题');
            return;
          }
          setBusy(true);
          setError('');
          try {
            await request.onConfirm(value);
            onClose();
          } catch (cause) {
            setError(cause instanceof Error ? cause.message : '操作失败');
          } finally {
            setBusy(false);
          }
        }}
      >
        <h2 id={headingId}>{request.title}</h2>
        {request.description && <p className="confirm-desc">{request.description}</p>}
        {request.input && (
          <label className="confirm-input">
            {request.input.label}
            <input
              name="value"
              defaultValue={request.input.value}
              maxLength={request.input.maxLength}
              disabled={busy}
            />
          </label>
        )}
        {error && (
          <p className="confirm-error" role="alert">
            {error}
          </p>
        )}
        <div className="confirm-actions">
          {request.secondaryLabel && (
            <button
              type="button"
              className="text-btn"
              disabled={busy}
              onClick={() => {
                onClose();
                request.onSecondary?.();
              }}
            >
              {request.secondaryLabel}
            </button>
          )}
          <button type="button" className="btn-quiet" onClick={onClose} disabled={busy}>
            {request.cancelLabel ?? '取消'}
          </button>
          <button
            type="submit"
            className={request.destructive ? 'btn-danger' : 'primary'}
            disabled={busy}
          >
            {busy ? '处理中…' : (request.confirmLabel ?? '确认')}
          </button>
        </div>
      </form>
    </dialog>
  );
}
