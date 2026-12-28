import { X } from 'lucide-react';
import { useEffect, useRef } from 'react';
import { shortcutGroups } from '../shortcuts';

export function ShortcutsSheet({ open, onClose }: { open: boolean; onClose: () => void }) {
  const close = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    const timer = window.setTimeout(() => close.current?.focus(), 0);
    return () => window.clearTimeout(timer);
  }, [open]);

  if (!open) return null;

  return (
    <div
      className="overlay-layer shortcuts-layer"
      role="presentation"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div className="shortcuts-sheet" role="dialog" aria-modal="true" aria-label="键盘快捷键">
        <header className="shortcuts-head">
          <div>
            <h2>键盘快捷键</h2>
            <p className="muted small">输入框获得焦点时，按键优先由输入区处理</p>
          </div>
          <button
            ref={close}
            type="button"
            className="icon-btn"
            aria-label="关闭快捷键速查"
            title="关闭"
            onClick={onClose}
          >
            <X />
          </button>
        </header>
        <div className="shortcuts-grid">
          {shortcutGroups.map((group) => (
            <section key={group.title} className="shortcuts-group">
              <h3>{group.title}</h3>
              <ul>
                {group.items.map((item) => (
                  <li key={`${group.title}-${item.action}`}>
                    <span>{item.action}</span>
                    <kbd>{item.keys}</kbd>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
      </div>
    </div>
  );
}
