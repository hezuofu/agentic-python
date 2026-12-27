export const baseRoutes = [
  'sessions',
  'schedules',
  'tasks',
  'knowledge',
  'artifacts',
  'memory',
  'skills',
  'connectors',
  'plugins',
  'agents',
  'models',
] as const;

// Only settings remains as an overlay; every other former overlay had no
// backend endpoint and was removed to keep the sidebar honest.
export const overlayRoutes = ['settings'] as const;

export type BaseRoute = (typeof baseRoutes)[number];
export type OverlayRoute = (typeof overlayRoutes)[number];
export type Route = BaseRoute | OverlayRoute;

export const routes: readonly Route[] = [...baseRoutes, ...overlayRoutes];

export const pageTitles: Record<Route, string> = {
  sessions: '对话',
  schedules: '定时任务',
  tasks: '后台任务',
  knowledge: '知识库',
  artifacts: '产物',
  memory: '记忆',
  skills: '扩展',
  connectors: '扩展',
  plugins: '扩展',
  agents: '多智能体',
  models: '模型管理',
  settings: '设置',
};

export function isOverlayRoute(route: Route): route is OverlayRoute {
  return (overlayRoutes as readonly string[]).includes(route);
}

export function currentRoute(): Route {
  const hash = location.hash.slice(2);
  return routes.includes(hash as Route) ? (hash as Route) : 'sessions';
}
