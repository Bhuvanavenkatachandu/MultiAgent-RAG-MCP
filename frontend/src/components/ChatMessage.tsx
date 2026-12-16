import React, { useCallback, useMemo, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { Copy, Check, RefreshCw } from 'lucide-react';
import { parseAnalyticalReport } from '../utils/reportParser';
import { toRupees } from '../utils/numbers';
import { StructuredReportView } from './StructuredReportView';

export interface Message {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  isError?: boolean;
  createdAt?: number;
}

interface ChatMessageProps {
  message: Message;
  onRegenerate?: () => void;
  isStreaming?: boolean;
}

function formatTime(ts?: number): string {
  if (!ts) return '';
  try {
    return new Date(ts).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  } catch {
    return '';
  }
}

const ActionButton: React.FC<React.ButtonHTMLAttributes<HTMLButtonElement>> = (props) => (
  <button
    type="button"
    {...props}
    className="inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-meta text-fg-muted hover:bg-surface-2 hover:text-fg"
  />
);

const StreamingCaret: React.FC = () => (
  <span
    className="ml-0.5 inline-block h-[1.1em] w-[2px] translate-y-[0.15em] animate-caret-blink bg-accent"
    aria-hidden="true"
  />
);

export const ChatMessage: React.FC<ChatMessageProps> = ({ message, onRegenerate, isStreaming }) => {
  const isUser = message.role === 'user';
  const [copiedCode, setCopiedCode] = useState<string | null>(null);
  const [copiedResponse, setCopiedResponse] = useState(false);

  const handleCopyCode = useCallback((code: string) => {
    void navigator.clipboard.writeText(code);
    setCopiedCode(code);
    window.setTimeout(() => setCopiedCode(null), 2000);
  }, []);

  const handleCopyResponse = useCallback(() => {
    void navigator.clipboard.writeText(message.content);
    setCopiedResponse(true);
    window.setTimeout(() => setCopiedResponse(false), 2000);
  }, [message.content]);

  // Parse the structured report once per content change instead of every render.
  const displayContent = useMemo(() => toRupees(message.content), [message.content]);
  const report = useMemo(
    () => (!isUser && !message.isError ? parseAnalyticalReport(displayContent) : null),
    [isUser, message.isError, displayContent]
  );

  const time = formatTime(message.createdAt);

  // The question is the heading of its exchange; the answer sits under it.
  if (isUser) {
    return (
      <div className="border-t border-line px-4 pb-3 pt-8 first:border-t-0 first:pt-2 sm:px-6">
        <div className="mx-auto max-w-3xl">
          <h2 className="whitespace-pre-wrap break-words font-serif text-[1.65rem] font-medium leading-snug tracking-tight text-fg">
            {message.content}
          </h2>
          {time && <p className="mt-1 text-meta text-fg-subtle">Asked at {time}</p>}
        </div>
      </div>
    );
  }

  return (
    <div className="px-4 pb-8 pt-2 sm:px-6">
      <div className="mx-auto max-w-3xl">
        <div className="min-w-0 space-y-3 border-l border-line pl-5">
          {message.isError ? (
            <div role="alert" className="border-l-2 border-danger bg-danger-soft px-4 py-3">
              <p className="font-medium text-danger">The request failed</p>
              <p className="mt-1 text-meta text-fg">{message.content.replace(/^Error:\s*/, '')}</p>
              <p className="mt-1 text-meta text-fg-muted">
                Check that the backend is running, then ask again.
              </p>
            </div>
          ) : report && report.isStructuredReport ? (
            <div>
              <StructuredReportView report={report} />
              {isStreaming && <StreamingCaret />}
            </div>
          ) : (
            <div className="prose max-w-none leading-relaxed">
              <ReactMarkdown
                remarkPlugins={[remarkGfm]}
                components={{
                  a({ children, ...props }: any) {
                    return (
                      <a {...props} target="_blank" rel="noopener noreferrer" className="font-medium">
                        {children}
                      </a>
                    );
                  },
                  code({ className, children, ...props }: any) {
                    const match = /language-(\w+)/.exec(className || '');
                    const codeString = String(children).replace(/\n$/, '');
                    const isInline = !match && !String(children).includes('\n');

                    if (isInline) {
                      return (
                        <code
                          className="rounded-sm bg-surface-2 px-1 py-0.5 font-mono text-[0.85em] text-fg"
                          {...props}
                        >
                          {children}
                        </code>
                      );
                    }

                    return (
                      <div className="not-prose my-4 border border-line bg-surface-2">
                        <div className="flex items-center justify-between border-b border-line px-3 py-1.5 text-meta text-fg-muted">
                          <span>{match ? match[1] : 'Code'}</span>
                          <button
                            type="button"
                            onClick={() => handleCopyCode(codeString)}
                            className="inline-flex items-center gap-1.5 hover:text-fg"
                          >
                            {copiedCode === codeString ? (
                              <Check className="h-3.5 w-3.5 text-ok" aria-hidden="true" />
                            ) : (
                              <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                            )}
                            {copiedCode === codeString ? 'Copied' : 'Copy'}
                          </button>
                        </div>
                        <pre className="overflow-x-auto p-3 font-mono text-[13px] leading-relaxed text-fg">
                          <code>{codeString}</code>
                        </pre>
                      </div>
                    );
                  },
                }}
              >
                {displayContent}
              </ReactMarkdown>
              {isStreaming && <StreamingCaret />}
            </div>
          )}

          {!message.isError && message.content.trim().length > 0 && !isStreaming && (
            <div className="-ml-2 flex items-center gap-1 pt-1">
              <ActionButton onClick={handleCopyResponse}>
                {copiedResponse ? (
                  <Check className="h-4 w-4 text-ok" aria-hidden="true" />
                ) : (
                  <Copy className="h-4 w-4" aria-hidden="true" />
                )}
                {copiedResponse ? 'Copied' : 'Copy answer'}
              </ActionButton>
              {onRegenerate && (
                <ActionButton onClick={onRegenerate}>
                  <RefreshCw className="h-4 w-4" aria-hidden="true" />
                  Ask again
                </ActionButton>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

export default ChatMessage;
