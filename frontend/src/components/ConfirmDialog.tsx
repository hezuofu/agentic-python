import { useEffect, useRef, useState } from 'react';

export interface ConfirmRequest {
  title: string;
  description?: string;
  confirmLabel?: string;
  cancelLabel?: string;
  destructive?: boolean;
  secondaryLabel?: string;
  onConfirm: () => void | Promise<void>;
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
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    const node = dialog.current;
    if (request && node && !node.open) {
      setError('');
      node.showModal();
    } else if (!request && node?.open) {
      node.close();
    }
  }, [request]);

  if (!request) return null;

  return (
    <dialog
      className="confirm-dialog"
      ref={dialog}
      onClose={onClose}
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) onClose();
      }}
    >
      <div className="confirm-card">
        <h2>{request.title}</h2>
        {request.description && <p className="confirm-desc">{request.description}</p>}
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
            type="button"
            className={request.destructive ? 'btn-danger' : 'primary'}
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              setError('');
              try {
                await request.onConfirm();
                onClose();
              } catch (cause) {
                setError(cause instanceof Error ? cause.message : '操作失败');
              } finally {
                setBusy(false);
              }
            }}
          >
            {busy ? '处理中…' : (request.confirmLabel ?? '确认')}
          </button>
        </div>
      </div>
    </dialog>
  );
}
