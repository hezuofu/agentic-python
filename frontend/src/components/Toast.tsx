import { useEffect } from 'react';
import { X } from 'lucide-react';

export interface ToastItem {
  id: string;
  message: string;
  tone?: 'info' | 'success' | 'warn' | 'error';
}

export function Toasts({
  items,
  onDismiss,
}: {
  items: ToastItem[];
  onDismiss: (id: string) => void;
}) {
  useEffect(() => {
    if (!items.length) return;
    const timers = items.map((item) => window.setTimeout(() => onDismiss(item.id), 4200));
    return () => timers.forEach((timer) => window.clearTimeout(timer));
  }, [items, onDismiss]);

  if (!items.length) return null;

  return (
    <div className="toast-stack" aria-live="polite" data-toasts="true">
      {items.map((item) => (
        <div key={item.id} className="toast" data-tone={item.tone ?? 'info'}>
          <span>{item.message}</span>
          <button
            type="button"
            className="icon-btn icon-xs"
            aria-label="关闭通知"
            onClick={() => onDismiss(item.id)}
          >
            <X aria-hidden="true" />
          </button>
        </div>
      ))}
    </div>
  );
}
