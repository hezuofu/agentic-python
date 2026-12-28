export type SyncMessage =
  | { kind: 'sessions'; projectId?: string }
  | { kind: 'session-renamed'; id: string; title: string }
  | { kind: 'session-deleted'; id: string }
  | { kind: 'projects' };

const channelName = 'agentic.workspace.v1';

let shared: BroadcastChannel | null | undefined;

const channel = (): BroadcastChannel | null => {
  if (shared === undefined) {
    shared = typeof BroadcastChannel === 'undefined' ? null : new BroadcastChannel(channelName);
  }
  return shared;
};

/** Best-effort cross-tab notification: tabs stay usable when the API is missing. */
export function broadcast(message: SyncMessage): void {
  try {
    channel()?.postMessage(message);
  } catch {
    // A closed or unsupported channel must never break the local action.
  }
}

export function subscribeSync(listener: (message: SyncMessage) => void): () => void {
  const bus = channel();
  if (!bus) return () => {};
  const handler = (event: MessageEvent<SyncMessage>) => {
    const data = event.data;
    if (!data || typeof data !== 'object' || typeof data.kind !== 'string') return;
    listener(data);
  };
  bus.addEventListener('message', handler);
  return () => bus.removeEventListener('message', handler);
}

export function closeSync(): void {
  shared?.close();
  shared = undefined;
}
