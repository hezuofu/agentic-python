import { X, type LucideIcon } from 'lucide-react';
import type { ReactNode } from 'react';

export interface OverlayBreadcrumb {
  label: string;
  onClick?: () => void;
}

export function Overlay({
  title,
  subtitle,
  icon: Icon,
  breadcrumb,
  tabs,
  activeTab,
  onTab,
  actions,
  onClose,
  children,
}: {
  title: string;
  subtitle?: string;
  icon?: LucideIcon;
  breadcrumb?: OverlayBreadcrumb;
  tabs?: { id: string; label: string; count?: number }[];
  activeTab?: string;
  onTab?: (id: string) => void;
  actions?: ReactNode;
  onClose: () => void;
  children: ReactNode;
}) {
  return (
    <section className="overlay-view" aria-label={title} data-overlay="true">
      <header className="overlay-head">
        <div className="overlay-head-main">
          <div className="overlay-breadcrumb">
            {breadcrumb && (
              <>
                <button type="button" className="text-btn" onClick={breadcrumb.onClick}>
                  {breadcrumb.label}
                </button>
                <span aria-hidden="true">/</span>
              </>
            )}
            {Icon && <Icon aria-hidden="true" />}
            <h1>{title}</h1>
          </div>
          {subtitle && <p className="overlay-subtitle">{subtitle}</p>}
        </div>
        <div className="overlay-head-actions">
          {actions}
          <button type="button" className="icon-btn" aria-label={`关闭${title}`} onClick={onClose}>
            <X aria-hidden="true" />
          </button>
        </div>
      </header>
      {tabs && tabs.length > 0 && (
        <nav className="overlay-tabs" aria-label={`${title}分区`}>
          {tabs.map((tab) => (
            <button
              key={tab.id}
              type="button"
              className="overlay-tab"
              aria-current={activeTab === tab.id ? 'page' : undefined}
              onClick={() => onTab?.(tab.id)}
            >
              <span>{tab.label}</span>
              {tab.count !== undefined && <span className="tab-count">{tab.count}</span>}
            </button>
          ))}
        </nav>
      )}
      <div className="overlay-body">{children}</div>
    </section>
  );
}

export function OverlaySplit({ sidebar, main }: { sidebar: ReactNode; main: ReactNode }) {
  return (
    <div className="overlay-split">
      <aside className="overlay-split-side" aria-label="主列表">
        {sidebar}
      </aside>
      <div className="overlay-split-main">{main}</div>
    </div>
  );
}

export function EmptyState({
  icon: Icon,
  title,
  description,
  action,
}: {
  icon?: LucideIcon;
  title: string;
  description?: string;
  action?: ReactNode;
}) {
  return (
    <div className="empty-state">
      {Icon && <Icon aria-hidden="true" />}
      <h3>{title}</h3>
      {description && <p>{description}</p>}
      {action}
    </div>
  );
}

export function SectionHeading({
  title,
  description,
  actions,
}: {
  title: string;
  description?: string;
  actions?: ReactNode;
}) {
  return (
    <div className="section-heading">
      <div>
        <h2>{title}</h2>
        {description && <p>{description}</p>}
      </div>
      {actions && <div className="section-actions">{actions}</div>}
    </div>
  );
}

export function ListRow({
  label,
  description,
  control,
  action,
}: {
  label: string;
  description?: string;
  control?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="list-row">
      <div className="list-row-text">
        <span className="list-row-label">{label}</span>
        {description && <span className="list-row-desc">{description}</span>}
      </div>
      <div className="list-row-control">
        {control}
        {action}
      </div>
    </div>
  );
}
