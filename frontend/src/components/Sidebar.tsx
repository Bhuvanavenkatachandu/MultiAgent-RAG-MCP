import React from 'react';
import { Plus, RefreshCw, X } from 'lucide-react';
import { DocumentItem } from '../services/api';
import { FileUpload } from './FileUpload';
import { BrandMark } from './BrandMark';
import { ThemeSwitcher } from './ThemeSwitcher';
import { ThemeId } from '../theme';

interface SidebarProps {
  documents: DocumentItem[];
  isLoadingDocs: boolean;
  onRefreshDocs: () => void;
  onNewChat: () => void;
  onUploadSuccess: (filename: string) => void;
  isOpen: boolean;
  onClose: () => void;
  theme: ThemeId;
  onThemeChange: (theme: ThemeId) => void;
  backendHealthy: boolean;
}

function formatFileSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export const Sidebar: React.FC<SidebarProps> = ({
  documents,
  isLoadingDocs,
  onRefreshDocs,
  onNewChat,
  onUploadSuccess,
  isOpen,
  onClose,
  theme,
  onThemeChange,
  backendHealthy,
}) => (
  <>
    {isOpen && (
      <div onClick={onClose} className="fixed inset-0 z-40 bg-fg/40 lg:hidden" aria-hidden="true" />
    )}

    <aside
      aria-label="Workspace"
      className={`fixed inset-y-0 left-0 z-50 flex w-[19rem] flex-col border-r border-line bg-canvas transition-transform duration-200 lg:static lg:w-72 lg:shrink-0 lg:translate-x-0 lg:border-r-0 ${
        isOpen ? 'translate-x-0' : '-translate-x-full'
      }`}
    >
      <div className="flex items-center justify-between px-5 pb-4 pt-6">
        <div className="flex items-center gap-2.5">
          <BrandMark size={26} />
          <span className="font-serif text-[22px] font-semibold leading-none tracking-tight text-fg">
            AutonomIQ
          </span>
        </div>
        <button
          onClick={onClose}
          className="rounded-md p-1.5 text-fg-muted hover:bg-surface-2 hover:text-fg lg:hidden"
          aria-label="Close menu"
        >
          <X className="h-5 w-5" />
        </button>
      </div>

      <div className="px-5">
        <p className="flex items-center gap-2 text-meta text-fg-muted">
          <span
            className={`h-2 w-2 rounded-full ${backendHealthy ? 'bg-ok' : 'animate-pulse bg-warn'}`}
            aria-hidden="true"
          />
          {backendHealthy ? 'Printing press database connected' : 'Connecting to the backend…'}
        </p>

        <button
          onClick={() => {
            onNewChat();
            onClose();
          }}
          className="mt-4 flex w-full items-center justify-center gap-2 rounded-md bg-accent px-3 py-2 text-ui font-medium text-accent-fg hover:bg-accent-strong"
        >
          <Plus className="h-4 w-4" aria-hidden="true" />
          New analysis
        </button>
      </div>

      <div className="mt-6 flex min-h-0 flex-1 flex-col px-5">
        <div className="flex items-baseline justify-between border-b border-line pb-2">
          <h2 className="font-serif text-lg font-semibold text-fg">
            Documents <span className="font-sans text-meta font-normal text-fg-subtle">{documents.length}</span>
          </h2>
          <button
            onClick={onRefreshDocs}
            disabled={isLoadingDocs}
            className="rounded-md p-1 text-fg-subtle hover:text-fg disabled:opacity-50"
            aria-label="Refresh document list"
          >
            <RefreshCw className={`h-4 w-4 ${isLoadingDocs ? 'animate-spin' : ''}`} />
          </button>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto py-1">
          {documents.length === 0 ? (
            <p className="py-3 text-meta text-fg-muted">
              Nothing indexed yet. Add a PDF, DOCX, TXT or MD file and questions about policy can
              cite it.
            </p>
          ) : (
            <ul>
              {documents.map((doc) => (
                <li
                  key={doc.name}
                  className="flex items-baseline justify-between gap-3 border-b border-line/70 py-2 text-meta"
                >
                  <span className="min-w-0 truncate text-fg" title={doc.name}>
                    {doc.name}
                  </span>
                  <span className="shrink-0 text-fg-subtle">{formatFileSize(doc.size_bytes)}</span>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="py-4">
          <FileUpload onUploadSuccess={onUploadSuccess} />
        </div>
      </div>

      <div className="border-t border-line px-3 py-2">
        <ThemeSwitcher theme={theme} onThemeChange={onThemeChange} />
      </div>
    </aside>
  </>
);

export default Sidebar;
