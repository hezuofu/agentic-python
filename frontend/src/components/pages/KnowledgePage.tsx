import {
  Clock,
  ExternalLink,
  FileCode2,
  FilePlus2,
  FileText,
  Folder,
  FolderOpen,
  FolderPlus,
  Image as ImageIcon,
  Inbox,
  LibraryBig,
  Link2,
  Pencil,
  Plug,
  RefreshCw,
  Save,
  Search,
  Star,
  Trash2,
  Upload,
  X,
  type LucideIcon,
} from 'lucide-react';
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type FormEvent,
} from 'react';
import type {
  Artifact,
  KnowledgeDocument,
  KnowledgeDocumentDetail,
  KnowledgeFolder,
  KnowledgeTaskGroup,
} from '../../contracts';
import type { PendingAttachment, WorkspaceStore } from '../../workspaceStore';
import { EmptyState } from '../Overlay';

type Section = 'recent' | 'mine' | 'tasks' | 'external';
type ConfirmRequest = {
  title: string;
  description?: string;
  confirmLabel?: string;
  destructive?: boolean;
  input?: { label: string; value: string; maxLength: number };
  onConfirm: (value: string) => void | Promise<void>;
};
type Notify = (message: string, tone?: 'info' | 'success' | 'warn' | 'error') => void;

type Preview =
  | { kind: 'none' }
  | { kind: 'loading'; title: string }
  | { kind: 'error'; title: string; message: string }
  | { kind: 'document'; detail: KnowledgeDocumentDetail; text: string; image?: string }
  | { kind: 'artifact'; file: Artifact; text?: string; image?: string };

const TEXT_TYPES = new Set([
  'text/markdown',
  'text/plain',
  'text/csv',
  'application/json',
  'text/html',
]);
const TYPE_OPTIONS: { value: string; label: string }[] = [
  { value: '', label: '全部类型' },
  { value: 'text/markdown', label: 'Markdown' },
  { value: 'text/csv', label: 'CSV' },
  { value: 'text/html', label: 'HTML' },
  { value: 'text/plain', label: '文本' },
  { value: 'application/json', label: 'JSON' },
  { value: 'image/png', label: 'PNG 图片' },
  { value: 'image/jpeg', label: 'JPEG 图片' },
];
const UPLOAD_ACCEPT = '.md,.markdown,.txt,.csv,.json,.html,.htm,.png,.jpg,.jpeg';
const MAX_UPLOAD = 2_000_000;
const MAX_ATTACH_CHARS = 12_000;

const typeLabel = (media: string) =>
  TYPE_OPTIONS.find((option) => option.value === media)?.label ?? media;
const sourceLabel = (source: KnowledgeDocument['source']) =>
  ({ created: '新建', upload: '上传', link: '链接', artifact: '任务产物' })[source];
const formatSize = (size: number) => {
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / 1048576).toFixed(1)} MB`;
};
const formatTime = (iso: string) => iso.slice(0, 16).replace('T', ' ');
const docIcon = (doc: KnowledgeDocument): LucideIcon => {
  if (doc.source === 'link') return Link2;
  if (doc.media_type.startsWith('image/')) return ImageIcon;
  if (doc.media_type === 'text/html' || doc.media_type === 'application/json') return FileCode2;
  return FileText;
};

function toBase64(bytes: Uint8Array): string {
  let binary = '';
  const chunk = 0x8000;
  for (let offset = 0; offset < bytes.length; offset += chunk) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + chunk));
  }
  return btoa(binary);
}

export function KnowledgePage({
  store,
  onNotify,
  onConfirm,
  onAddToChat,
}: {
  store: WorkspaceStore;
  onNotify?: Notify;
  onConfirm?: (request: ConfirmRequest) => void;
  onAddToChat?: (file: PendingAttachment) => void;
}) {
  const [section, setSection] = useState<Section>('recent');
  const [recentTab, setRecentTab] = useState<'visited' | 'favorites'>('visited');
  const [folderFilter, setFolderFilter] = useState('all');
  const [query, setQuery] = useState('');
  const [typeFilter, setTypeFilter] = useState('');
  const [folders, setFolders] = useState<KnowledgeFolder[]>([]);
  const [docs, setDocs] = useState<KnowledgeDocument[]>([]);
  const [groups, setGroups] = useState<KnowledgeTaskGroup[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [tick, setTick] = useState(0);
  const [panel, setPanel] = useState<'doc' | 'folder' | 'link' | null>(null);
  const [formName, setFormName] = useState('');
  const [formValue, setFormValue] = useState('');
  const [saving, setSaving] = useState(false);
  const [preview, setPreview] = useState<Preview>({ kind: 'none' });
  const [selectedId, setSelectedId] = useState<string>();
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState('');
  const fileInput = useRef<HTMLInputElement>(null);
  const objectUrl = useRef<string | undefined>(undefined);
  const previewSeq = useRef(0);

  const refresh = useCallback(() => setTick((value) => value + 1), []);
  const folderName = useMemo(
    () => new Map(folders.map((folder) => [folder.id, folder.name])),
    [folders],
  );
  const targetFolder =
    section === 'mine' && /^[0-9a-f]{32}$/.test(folderFilter) ? folderFilter : null;

  const releaseObjectUrl = () => {
    if (objectUrl.current) {
      URL.revokeObjectURL(objectUrl.current);
      objectUrl.current = undefined;
    }
  };
  useEffect(() => releaseObjectUrl, []);

  useEffect(() => {
    let cancelled = false;
    store.client
      .knowledgeFolders()
      .then((list) => {
        if (!cancelled) setFolders(list);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [store, tick]);

  useEffect(() => {
    if (section === 'tasks' || section === 'external') return;
    let cancelled = false;
    setLoading(true);
    const timer = window.setTimeout(() => {
      const params: {
        folder_id?: string;
        q?: string;
        filter?: 'recent' | 'favorite';
        media_type?: string;
      } = {};
      if (query.trim()) params.q = query.trim();
      if (typeFilter) params.media_type = typeFilter;
      if (section === 'recent') params.filter = recentTab === 'favorites' ? 'favorite' : 'recent';
      else if (folderFilter !== 'all') params.folder_id = folderFilter;
      store.client
        .knowledgeDocuments(params)
        .then((list) => {
          if (cancelled) return;
          setDocs(list);
          setError('');
        })
        .catch((cause: unknown) => {
          if (!cancelled) setError(cause instanceof Error ? cause.message : '资料加载失败');
        })
        .finally(() => {
          if (!cancelled) setLoading(false);
        });
    }, 150);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [store, tick, section, recentTab, folderFilter, query, typeFilter]);

  useEffect(() => {
    if (section !== 'tasks') return;
    let cancelled = false;
    setLoading(true);
    store.client
      .knowledgeTasks()
      .then((list) => {
        if (!cancelled) setGroups(list);
      })
      .catch((cause: unknown) => {
        if (!cancelled) setError(cause instanceof Error ? cause.message : '任务产物加载失败');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [store, tick, section]);

  const switchSection = (next: Section) => {
    setSection(next);
    setSelectedId(undefined);
    setPreview({ kind: 'none' });
    setEditing(false);
    setPanel(null);
    setError('');
  };

  const openPanel = (next: 'doc' | 'folder' | 'link') => {
    setPanel((current) => (current === next ? null : next));
    setFormName('');
    setFormValue('');
    setError('');
  };

  const openDocument = async (doc: KnowledgeDocument) => {
    const seq = ++previewSeq.current;
    setSelectedId(doc.id);
    setEditing(false);
    setPreview({ kind: 'loading', title: doc.name });
    try {
      const detail = await store.client.knowledgeDocument(doc.id);
      if (seq !== previewSeq.current) return;
      if (detail.source !== 'link' && detail.media_type.startsWith('image/')) {
        const response = await store.client.knowledgeContent(doc.id);
        const url = URL.createObjectURL(await response.blob());
        if (seq !== previewSeq.current) return;
        releaseObjectUrl();
        objectUrl.current = url;
        setPreview({ kind: 'document', detail, text: '', image: url });
      } else {
        setPreview({ kind: 'document', detail, text: detail.text });
      }
    } catch (cause) {
      if (seq !== previewSeq.current) return;
      setPreview({
        kind: 'error',
        title: doc.name,
        message: cause instanceof Error ? cause.message : '资料加载失败',
      });
    }
  };

  const openArtifact = async (file: Artifact) => {
    const seq = ++previewSeq.current;
    setSelectedId(file.id);
    setEditing(false);
    setPreview({ kind: 'loading', title: file.name });
    try {
      const response = await store.client.fileContent(file.id);
      if (seq !== previewSeq.current) return;
      if (file.media_type.startsWith('image/')) {
        const url = URL.createObjectURL(await response.blob());
        if (seq !== previewSeq.current) return;
        releaseObjectUrl();
        objectUrl.current = url;
        setPreview({ kind: 'artifact', file, image: url });
      } else {
        setPreview({ kind: 'artifact', file, text: await response.text() });
      }
    } catch (cause) {
      if (seq !== previewSeq.current) return;
      setPreview({
        kind: 'error',
        title: file.name,
        message: cause instanceof Error ? cause.message : '产物加载失败',
      });
    }
  };

  const runAction = async (work: () => Promise<void>, fallback: string) => {
    setError('');
    try {
      await work();
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : fallback;
      setError(message);
      onNotify?.(message, 'error');
    }
  };

  const createDocument = async (event: FormEvent) => {
    event.preventDefault();
    const name = formName.trim();
    if (!name) return;
    setSaving(true);
    await runAction(async () => {
      const created = await store.client.createKnowledgeDocument({
        name,
        content: formValue,
        folder_id: targetFolder,
      });
      setPanel(null);
      setFormName('');
      setFormValue('');
      refresh();
      onNotify?.(`已创建文档 ${created.name}`, 'success');
      void openDocument(created);
    }, '创建文档失败');
    setSaving(false);
  };

  const createFolder = async (event: FormEvent) => {
    event.preventDefault();
    const name = formName.trim();
    if (!name) return;
    setSaving(true);
    await runAction(async () => {
      const created = await store.client.createKnowledgeFolder({
        name,
        parent_id: targetFolder,
      });
      setPanel(null);
      setFormName('');
      refresh();
      onNotify?.(`已创建文件夹 ${created.name}`, 'success');
    }, '创建文件夹失败');
    setSaving(false);
  };

  const createLink = async (event: FormEvent) => {
    event.preventDefault();
    const url = formValue.trim();
    if (!url) return;
    setSaving(true);
    await runAction(async () => {
      const created = await store.client.addKnowledgeLink({
        url,
        ...(formName.trim() ? { name: formName.trim() } : {}),
        folder_id: targetFolder,
      });
      setPanel(null);
      setFormName('');
      setFormValue('');
      refresh();
      onNotify?.(`已添加链接 ${created.name}`, 'success');
    }, '添加链接失败');
    setSaving(false);
  };

  const uploadFiles = async (event: ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(event.target.files ?? []);
    event.target.value = '';
    if (!files.length) return;
    let uploaded = 0;
    await runAction(async () => {
      for (const file of files) {
        if (file.size > MAX_UPLOAD) {
          throw new Error(`${file.name} 超过 2MB 上限`);
        }
        const bytes = new Uint8Array(await file.arrayBuffer());
        await store.client.uploadKnowledgeDocument({
          name: file.name,
          content_base64: toBase64(bytes),
          folder_id: targetFolder,
        });
        uploaded += 1;
      }
      onNotify?.(`已上传 ${uploaded} 个文件`, 'success');
    }, '上传失败');
    if (uploaded) refresh();
  };

  const renameDocument = (doc: KnowledgeDocument) => {
    onConfirm?.({
      title: '重命名资料',
      input: { label: '资料名称', value: doc.name, maxLength: 200 },
      confirmLabel: '保存',
      onConfirm: async (name) => {
        const trimmed = name.trim();
        if (!trimmed || trimmed === doc.name) return;
        await store.client.updateKnowledgeDocument(doc.id, { name: trimmed });
        refresh();
        setPreview((current) =>
          current.kind === 'document'
            ? { ...current, detail: { ...current.detail, name: trimmed } }
            : current,
        );
        onNotify?.('已重命名', 'success');
      },
    });
  };

  const moveDocument = (doc: KnowledgeDocument, folderId: string | null) =>
    runAction(async () => {
      const updated = await store.client.updateKnowledgeDocument(doc.id, { folder_id: folderId });
      setPreview((current) =>
        current.kind === 'document'
          ? { ...current, detail: { ...current.detail, folder_id: updated.folder_id } }
          : current,
      );
      refresh();
      onNotify?.('已移动资料', 'success');
    }, '移动失败');

  const toggleFavorite = (doc: KnowledgeDocument, favorite: boolean) =>
    runAction(async () => {
      await store.client.updateKnowledgeDocument(doc.id, { favorite });
      setPreview((current) =>
        current.kind === 'document'
          ? { ...current, detail: { ...current.detail, favorite } }
          : current,
      );
      refresh();
    }, '收藏失败');

  const removeDocument = (doc: KnowledgeDocument) => {
    const run = async () => {
      await runAction(async () => {
        await store.client.deleteKnowledgeDocument(doc.id);
        if (selectedId === doc.id) {
          setSelectedId(undefined);
          setPreview({ kind: 'none' });
        }
        refresh();
        onNotify?.(`已删除 ${doc.name}`, 'success');
      }, '删除失败');
    };
    if (onConfirm) {
      onConfirm({
        title: `删除资料「${doc.name}」？`,
        description: '会同时删除资料库中的存储内容，操作不可恢复。',
        confirmLabel: '删除',
        destructive: true,
        onConfirm: run,
      });
    } else {
      void run();
    }
  };

  const renameFolder = (folder: KnowledgeFolder) => {
    onConfirm?.({
      title: '重命名文件夹',
      input: { label: '文件夹名称', value: folder.name, maxLength: 100 },
      confirmLabel: '保存',
      onConfirm: async (name) => {
        const trimmed = name.trim();
        if (!trimmed || trimmed === folder.name) return;
        await store.client.updateKnowledgeFolder(folder.id, { name: trimmed });
        refresh();
      },
    });
  };

  const removeFolder = (folder: KnowledgeFolder) => {
    const run = async () => {
      await runAction(async () => {
        await store.client.deleteKnowledgeFolder(folder.id);
        if (folderFilter === folder.id) setFolderFilter('all');
        refresh();
        onNotify?.(`已删除文件夹 ${folder.name}`, 'success');
      }, '删除文件夹失败');
    };
    if (onConfirm) {
      onConfirm({
        title: `删除文件夹「${folder.name}」？`,
        description: '仅可删除空文件夹，请先移走其中的资料与子文件夹。',
        confirmLabel: '删除',
        destructive: true,
        onConfirm: run,
      });
    } else {
      void run();
    }
  };

  const saveText = async (event: FormEvent) => {
    event.preventDefault();
    if (preview.kind !== 'document') return;
    const id = preview.detail.id;
    setSaving(true);
    await runAction(async () => {
      const updated = await store.client.writeKnowledgeDocument(id, draft);
      setPreview({ kind: 'document', detail: updated, text: updated.text });
      setEditing(false);
      refresh();
      onNotify?.('已保存内容', 'success');
    }, '保存失败');
    setSaving(false);
  };

  const addToChat = async (doc: KnowledgeDocumentDetail) => {
    await runAction(async () => {
      let content = doc.source === 'link' ? (doc.url ?? '') : doc.text;
      if (!content && doc.media_type !== 'image/png' && doc.media_type !== 'image/jpeg') {
        const response = await store.client.knowledgeContent(doc.id);
        content = await response.text();
      }
      if (!content) throw new Error('该资料没有可加入对话的文本内容');
      const body =
        content.length > MAX_ATTACH_CHARS
          ? `${content.slice(0, MAX_ATTACH_CHARS)}\n…（内容已截断）`
          : content;
      onAddToChat?.({
        id: `knowledge-${doc.id}-${Date.now()}`,
        name: doc.name,
        size: new Blob([body]).size,
        content: body,
      });
      onNotify?.(`已将「${doc.name}」添加到对话附件`, 'success');
    }, '添加到对话失败');
  };

  const saveArtifact = (file: Artifact) =>
    runAction(async () => {
      const created = await store.client.saveKnowledgeArtifact(file.id);
      refresh();
      onNotify?.(`已保存到知识库：${created.name}`, 'success');
    }, '保存到知识库失败');

  const renderFolderTree = (parentId: string | null, depth: number) =>
    folders
      .filter((folder) => folder.parent_id === parentId)
      .map((folder) => (
        <div key={folder.id} className="knowledge-folder-branch">
          <div className="knowledge-folder-row">
            <button
              type="button"
              className={`knowledge-folder-btn${folderFilter === folder.id ? ' is-active' : ''}`}
              style={{ paddingLeft: 10 + depth * 14 }}
              aria-current={folderFilter === folder.id ? 'true' : undefined}
              aria-label={`文件夹 ${folder.name}`}
              onClick={() => setFolderFilter(folder.id)}
            >
              <Folder aria-hidden="true" />
              <span>{folder.name}</span>
              <span className="count">{folder.document_count}</span>
            </button>
            <button
              type="button"
              className="icon-btn ghost"
              title="重命名文件夹"
              aria-label={`重命名文件夹 ${folder.name}`}
              onClick={() => renameFolder(folder)}
            >
              <Pencil />
            </button>
            <button
              type="button"
              className="icon-btn ghost danger"
              title="删除文件夹"
              aria-label={`删除文件夹 ${folder.name}`}
              onClick={() => removeFolder(folder)}
            >
              <Trash2 />
            </button>
          </div>
          {renderFolderTree(folder.id, depth + 1)}
        </div>
      ));

  const isMine = section === 'mine';
  const isRecent = section === 'recent';
  const showBrowser = isMine || isRecent;
  const selectedDoc = preview.kind === 'document' ? preview.detail : null;
  const docEditable =
    Boolean(selectedDoc) &&
    selectedDoc?.source !== 'link' &&
    TEXT_TYPES.has(selectedDoc?.media_type ?? '');

  return (
    <main className="page knowledge-page">
      <header className="page-head">
        <div>
          <h1>
            <span className="page-icon">
              <LibraryBig />
            </span>
            知识库
          </h1>
          <p className="muted">统一管理个人资料与任务产物，可添加到对话上下文供 Agent 读取</p>
        </div>
        <button
          type="button"
          className="icon-btn"
          title="刷新"
          aria-label="刷新知识库"
          onClick={refresh}
        >
          <RefreshCw />
        </button>
      </header>

      {error && (
        <p className="app-notice" role="alert">
          {error}
        </p>
      )}

      <div className={`knowledge-layout${preview.kind !== 'none' ? ' has-preview' : ''}`}>
        <nav className="knowledge-nav" aria-label="知识库分区">
          <button
            type="button"
            className={`knowledge-nav-btn${isRecent ? ' is-active' : ''}`}
            aria-current={isRecent ? 'page' : undefined}
            onClick={() => switchSection('recent')}
          >
            <Clock aria-hidden="true" />
            <span>最近</span>
          </button>
          <button
            type="button"
            className={`knowledge-nav-btn${isMine ? ' is-active' : ''}`}
            aria-current={isMine ? 'page' : undefined}
            onClick={() => switchSection('mine')}
          >
            <FolderOpen aria-hidden="true" />
            <span>我的资料</span>
          </button>
          <button
            type="button"
            className={`knowledge-nav-btn${section === 'tasks' ? ' is-active' : ''}`}
            aria-current={section === 'tasks' ? 'page' : undefined}
            onClick={() => switchSection('tasks')}
          >
            <Inbox aria-hidden="true" />
            <span>来自任务</span>
            {groups.length > 0 && <span className="count">{groups.length}</span>}
          </button>
          <button
            type="button"
            className={`knowledge-nav-btn${section === 'external' ? ' is-active' : ''}`}
            aria-current={section === 'external' ? 'page' : undefined}
            onClick={() => switchSection('external')}
          >
            <Plug aria-hidden="true" />
            <span>外部知识源</span>
          </button>
        </nav>

        <section className="knowledge-main" aria-label="知识库内容">
          {isRecent && (
            <div className="knowledge-subtabs">
              <div className="segmented" role="group" aria-label="最近筛选">
                <button
                  type="button"
                  aria-pressed={recentTab === 'visited'}
                  onClick={() => setRecentTab('visited')}
                >
                  最近访问
                </button>
                <button
                  type="button"
                  aria-pressed={recentTab === 'favorites'}
                  onClick={() => setRecentTab('favorites')}
                >
                  我的收藏
                </button>
              </div>
            </div>
          )}

          {showBrowser && (
            <>
              <div className="toolbar">
                <div className="search-bar">
                  <Search aria-hidden="true" />
                  <input
                    type="search"
                    aria-label="搜索知识库资料"
                    placeholder="搜索名称或内容…"
                    maxLength={200}
                    value={query}
                    onChange={(event) => setQuery(event.target.value)}
                  />
                </div>
                <select
                  className="knowledge-type-filter"
                  aria-label="文件类型"
                  value={typeFilter}
                  onChange={(event) => setTypeFilter(event.target.value)}
                >
                  {TYPE_OPTIONS.map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>
                <button type="button" className="primary" onClick={() => openPanel('doc')}>
                  <FilePlus2 /> 新建文档
                </button>
                <button type="button" className="btn-quiet" onClick={() => openPanel('folder')}>
                  <FolderPlus /> 新建文件夹
                </button>
                <button
                  type="button"
                  className="btn-quiet"
                  onClick={() => fileInput.current?.click()}
                >
                  <Upload /> 上传文件
                </button>
                <input
                  ref={fileInput}
                  type="file"
                  className="sr-only"
                  aria-label="选择要上传的文件"
                  multiple
                  accept={UPLOAD_ACCEPT}
                  onChange={(event) => void uploadFiles(event)}
                />
                <button type="button" className="btn-quiet" onClick={() => openPanel('link')}>
                  <Link2 /> 添加链接
                </button>
              </div>

              {panel === 'doc' && (
                <form className="form-card" onSubmit={(event) => void createDocument(event)}>
                  <label className="field">
                    <span>文档名称（.md / .txt / .csv / .html）</span>
                    <input
                      aria-label="文档名称"
                      placeholder="例如 上线方案.md"
                      maxLength={200}
                      required
                      value={formName}
                      onChange={(event) => setFormName(event.target.value)}
                    />
                  </label>
                  <label className="field">
                    <span>初始内容</span>
                    <textarea
                      aria-label="文档内容"
                      rows={6}
                      maxLength={200_000}
                      value={formValue}
                      onChange={(event) => setFormValue(event.target.value)}
                    />
                  </label>
                  <div className="form-actions">
                    <button type="button" className="ghost-btn" onClick={() => setPanel(null)}>
                      取消
                    </button>
                    <button type="submit" className="primary" disabled={saving || !formName.trim()}>
                      创建文档
                    </button>
                  </div>
                </form>
              )}
              {panel === 'folder' && (
                <form className="form-card" onSubmit={(event) => void createFolder(event)}>
                  <label className="field">
                    <span>文件夹名称</span>
                    <input
                      aria-label="文件夹名称"
                      placeholder="例如 项目资料"
                      maxLength={100}
                      required
                      value={formName}
                      onChange={(event) => setFormName(event.target.value)}
                    />
                  </label>
                  <div className="form-actions">
                    <button type="button" className="ghost-btn" onClick={() => setPanel(null)}>
                      取消
                    </button>
                    <button type="submit" className="primary" disabled={saving || !formName.trim()}>
                      创建文件夹
                    </button>
                  </div>
                </form>
              )}
              {panel === 'link' && (
                <form className="form-card" onSubmit={(event) => void createLink(event)}>
                  <label className="field">
                    <span>网页链接</span>
                    <input
                      aria-label="链接地址"
                      placeholder="https://example.com/docs"
                      maxLength={2000}
                      required
                      value={formValue}
                      onChange={(event) => setFormValue(event.target.value)}
                    />
                  </label>
                  <label className="field">
                    <span>显示名称（可选）</span>
                    <input
                      aria-label="链接名称"
                      placeholder="例如 接入指南"
                      maxLength={200}
                      value={formName}
                      onChange={(event) => setFormName(event.target.value)}
                    />
                  </label>
                  <div className="form-actions">
                    <button type="button" className="ghost-btn" onClick={() => setPanel(null)}>
                      取消
                    </button>
                    <button
                      type="submit"
                      className="primary"
                      disabled={saving || !formValue.trim()}
                    >
                      保存链接
                    </button>
                  </div>
                </form>
              )}
            </>
          )}

          {isMine ? (
            <div className="knowledge-browser">
              <aside className="knowledge-folders" aria-label="文件夹">
                <button
                  type="button"
                  className={`knowledge-folder-btn${folderFilter === 'all' ? ' is-active' : ''}`}
                  aria-current={folderFilter === 'all' ? 'true' : undefined}
                  onClick={() => setFolderFilter('all')}
                >
                  <LibraryBig aria-hidden="true" />
                  <span>全部资料</span>
                </button>
                <button
                  type="button"
                  className={`knowledge-folder-btn${folderFilter === 'root' ? ' is-active' : ''}`}
                  aria-current={folderFilter === 'root' ? 'true' : undefined}
                  onClick={() => setFolderFilter('root')}
                >
                  <Inbox aria-hidden="true" />
                  <span>未分类</span>
                </button>
                <div className="knowledge-folder-tree">{renderFolderTree(null, 0)}</div>
                {folders.length === 0 && (
                  <p className="hint-line">还没有文件夹，可在工具栏「新建文件夹」整理资料。</p>
                )}
              </aside>
              <div className="knowledge-list-pane">
                {loading && !docs.length ? (
                  <p className="hint-line">正在加载资料…</p>
                ) : docs.length === 0 ? (
                  <EmptyState
                    icon={FilePlus2}
                    title={query ? '没有匹配的资料' : '这里还没有资料'}
                    description={
                      query ? '换个关键词试试' : '新建文档、上传本地文件或添加网页链接开始沉淀资料'
                    }
                  />
                ) : (
                  <ul className="knowledge-list" aria-label="资料列表">
                    {docs.map((doc) => {
                      const Icon = docIcon(doc);
                      return (
                        <li key={doc.id} className="knowledge-row-item">
                          <button
                            type="button"
                            className={`knowledge-row${selectedId === doc.id ? ' is-active' : ''}`}
                            aria-current={selectedId === doc.id ? 'true' : undefined}
                            onClick={() => void openDocument(doc)}
                          >
                            <span className="knowledge-row-icon">
                              <Icon aria-hidden="true" />
                            </span>
                            <span className="knowledge-row-main">
                              <span className="knowledge-row-name">{doc.name}</span>
                              <small>
                                {typeLabel(doc.media_type)} · {formatSize(doc.size)}
                                {doc.folder_id
                                  ? ` · ${folderName.get(doc.folder_id) ?? '文件夹'}`
                                  : ' · 未分类'}
                                {' · '}
                                {formatTime(doc.updated_at)}
                              </small>
                            </span>
                          </button>
                          <button
                            type="button"
                            className={`icon-btn ghost knowledge-fav${doc.favorite ? ' is-active' : ''}`}
                            aria-label={doc.favorite ? `取消收藏 ${doc.name}` : `收藏 ${doc.name}`}
                            title={doc.favorite ? '取消收藏' : '收藏'}
                            onClick={() => void toggleFavorite(doc, !doc.favorite)}
                          >
                            <Star aria-hidden="true" />
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>
            </div>
          ) : isRecent ? (
            loading && !docs.length ? (
              <p className="hint-line">正在加载资料…</p>
            ) : docs.length === 0 ? (
              <EmptyState
                icon={recentTab === 'favorites' ? Star : Clock}
                title={recentTab === 'favorites' ? '还没有收藏的资料' : '最近没有访问记录'}
                description={
                  recentTab === 'favorites'
                    ? '在资料预览中点击收藏，常用内容会出现在这里'
                    : '新建或打开资料后，会在这里按访问时间排列'
                }
              />
            ) : (
              <ul className="knowledge-list" aria-label="资料列表">
                {docs.map((doc) => {
                  const Icon = docIcon(doc);
                  return (
                    <li key={doc.id} className="knowledge-row-item">
                      <button
                        type="button"
                        className={`knowledge-row${selectedId === doc.id ? ' is-active' : ''}`}
                        aria-current={selectedId === doc.id ? 'true' : undefined}
                        onClick={() => void openDocument(doc)}
                      >
                        <span className="knowledge-row-icon">
                          <Icon aria-hidden="true" />
                        </span>
                        <span className="knowledge-row-main">
                          <span className="knowledge-row-name">{doc.name}</span>
                          <small>
                            {typeLabel(doc.media_type)} · {sourceLabel(doc.source)} ·{' '}
                            {formatTime(recentTab === 'favorites' ? doc.updated_at : doc.opened_at)}
                          </small>
                        </span>
                      </button>
                      <button
                        type="button"
                        className={`icon-btn ghost knowledge-fav${doc.favorite ? ' is-active' : ''}`}
                        aria-label={doc.favorite ? `取消收藏 ${doc.name}` : `收藏 ${doc.name}`}
                        title={doc.favorite ? '取消收藏' : '收藏'}
                        onClick={() => void toggleFavorite(doc, !doc.favorite)}
                      >
                        <Star aria-hidden="true" />
                      </button>
                    </li>
                  );
                })}
              </ul>
            )
          ) : section === 'tasks' ? (
            loading && !groups.length ? (
              <p className="hint-line">正在加载任务产物…</p>
            ) : groups.length === 0 ? (
              <EmptyState
                icon={Inbox}
                title="还没有任务产物"
                description="在对话中让 Agent 生成文件后，产物会按任务归集到这里，可一键保存到知识库"
              />
            ) : (
              <div className="knowledge-task-groups">
                {groups.map((group) => (
                  <section key={group.run_id} className="knowledge-task-group">
                    <header>
                      <strong>{group.title}</strong>
                      <small>
                        运行 #{group.run_id.slice(0, 8)} · {group.artifacts.length} 个产物
                        {group.session_id ? ' · 已关联对话' : ' · 未关联对话'}
                      </small>
                    </header>
                    <ul className="knowledge-list">
                      {group.artifacts.map((file) => (
                        <li key={file.id} className="knowledge-task-row">
                          <button
                            type="button"
                            className={`knowledge-row${selectedId === file.id ? ' is-active' : ''}`}
                            aria-current={selectedId === file.id ? 'true' : undefined}
                            onClick={() => void openArtifact(file)}
                          >
                            <span className="knowledge-row-icon">
                              {file.media_type.startsWith('image/') ? (
                                <ImageIcon aria-hidden="true" />
                              ) : (
                                <FileText aria-hidden="true" />
                              )}
                            </span>
                            <span className="knowledge-row-main">
                              <span className="knowledge-row-name">{file.name}</span>
                              <small>
                                {typeLabel(file.media_type)} · {formatSize(file.size)}
                              </small>
                            </span>
                          </button>
                          <button
                            type="button"
                            className="btn-quiet"
                            aria-label={`保存到知识库 ${file.name}`}
                            onClick={() => void saveArtifact(file)}
                          >
                            <Save /> 保存到知识库
                          </button>
                        </li>
                      ))}
                    </ul>
                  </section>
                ))}
              </div>
            )
          ) : (
            <div className="knowledge-external">
              <EmptyState
                icon={Plug}
                title="外部知识源通过 MCP 连接器接入"
                description="当前服务不内置第三方知识平台授权；可在「扩展 → MCP 连接器」接入自建或兼容的远程资料服务。"
                action={
                  <a className="primary" href="#/connectors">
                    前往 MCP 连接器
                  </a>
                }
              />
            </div>
          )}
        </section>

        {preview.kind !== 'none' && (
          <aside className="knowledge-preview" aria-label="资料预览">
            <header className="knowledge-preview-head">
              <strong>
                {preview.kind === 'loading' || preview.kind === 'error'
                  ? preview.title
                  : preview.kind === 'document'
                    ? preview.detail.name
                    : preview.file.name}
              </strong>
              <button
                type="button"
                className="icon-btn ghost"
                title="关闭预览"
                aria-label="关闭资料预览"
                onClick={() => {
                  previewSeq.current += 1;
                  setSelectedId(undefined);
                  setPreview({ kind: 'none' });
                  setEditing(false);
                }}
              >
                <X />
              </button>
            </header>

            {preview.kind === 'loading' && <p className="hint-line">正在加载内容…</p>}
            {preview.kind === 'error' && (
              <p className="app-notice" role="alert">
                {preview.message}
              </p>
            )}

            {preview.kind === 'document' && (
              <>
                <div className="knowledge-meta">
                  <span className="tag">{typeLabel(preview.detail.media_type)}</span>
                  <span className="tag">{sourceLabel(preview.detail.source)}</span>
                  {preview.detail.source !== 'link' && (
                    <span className="muted small">{formatSize(preview.detail.size)}</span>
                  )}
                  <span className="muted small">
                    更新于 {formatTime(preview.detail.updated_at)}
                  </span>
                </div>
                <div className="knowledge-preview-actions">
                  <button
                    type="button"
                    className="primary"
                    disabled={
                      preview.detail.media_type === 'image/png' ||
                      preview.detail.media_type === 'image/jpeg'
                    }
                    onClick={() => void addToChat(preview.detail)}
                  >
                    添加到对话
                  </button>
                  <button
                    type="button"
                    className="btn-quiet"
                    aria-label={preview.detail.favorite ? '取消收藏' : '收藏资料'}
                    onClick={() => void toggleFavorite(preview.detail, !preview.detail.favorite)}
                  >
                    <Star /> {preview.detail.favorite ? '已收藏' : '收藏'}
                  </button>
                  <button
                    type="button"
                    className="btn-quiet"
                    onClick={() => renameDocument(preview.detail)}
                  >
                    <Pencil /> 重命名
                  </button>
                  <button
                    type="button"
                    className="btn-quiet"
                    onClick={() => removeDocument(preview.detail)}
                  >
                    <Trash2 /> 删除
                  </button>
                </div>
                <label className="knowledge-move">
                  <span>移动到</span>
                  <select
                    aria-label="移动到文件夹"
                    value={preview.detail.folder_id ?? ''}
                    onChange={(event) =>
                      void moveDocument(preview.detail, event.target.value || null)
                    }
                  >
                    <option value="">未分类</option>
                    {folders.map((folder) => (
                      <option key={folder.id} value={folder.id}>
                        {folder.name}
                      </option>
                    ))}
                  </select>
                </label>

                {preview.detail.source === 'link' && preview.detail.url && (
                  <a
                    className="knowledge-link-card"
                    href={preview.detail.url}
                    target="_blank"
                    rel="noreferrer"
                  >
                    <Link2 aria-hidden="true" />
                    <span>{preview.detail.url}</span>
                    <ExternalLink aria-hidden="true" />
                  </a>
                )}
                {preview.image && (
                  <img className="knowledge-image" src={preview.image} alt={preview.detail.name} />
                )}
                {!preview.image && preview.detail.source !== 'link' && docEditable && (
                  <>
                    {!editing ? (
                      <>
                        <pre className="knowledge-text">{preview.text || '（空文档）'}</pre>
                        <button
                          type="button"
                          className="btn-quiet"
                          onClick={() => {
                            setDraft(preview.text);
                            setEditing(true);
                          }}
                        >
                          <Pencil /> 编辑内容
                        </button>
                      </>
                    ) : (
                      <form className="knowledge-editor" onSubmit={(event) => void saveText(event)}>
                        <textarea
                          aria-label="资料内容"
                          rows={12}
                          maxLength={200_000}
                          value={draft}
                          onChange={(event) => setDraft(event.target.value)}
                        />
                        <div className="form-actions">
                          <button
                            type="button"
                            className="ghost-btn"
                            onClick={() => setEditing(false)}
                          >
                            取消
                          </button>
                          <button type="submit" className="primary" disabled={saving}>
                            保存内容
                          </button>
                        </div>
                      </form>
                    )}
                  </>
                )}
              </>
            )}

            {preview.kind === 'artifact' && (
              <>
                <div className="knowledge-meta">
                  <span className="tag">{typeLabel(preview.file.media_type)}</span>
                  <span className="tag">任务产物</span>
                  <span className="muted small">{formatSize(preview.file.size)}</span>
                </div>
                <div className="knowledge-preview-actions">
                  <button
                    type="button"
                    className="primary"
                    onClick={() => void saveArtifact(preview.file)}
                  >
                    <Save /> 保存到知识库
                  </button>
                </div>
                {preview.image ? (
                  <img className="knowledge-image" src={preview.image} alt={preview.file.name} />
                ) : (
                  <pre className="knowledge-text">{preview.text || '（空）'}</pre>
                )}
              </>
            )}
          </aside>
        )}
      </div>
    </main>
  );
}
