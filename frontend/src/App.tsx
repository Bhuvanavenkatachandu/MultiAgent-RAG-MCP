import { useCallback, useEffect, useRef, useState } from 'react';
import { ArrowDown, Menu, Plus } from 'lucide-react';
import { Sidebar } from './components/Sidebar';
import { ChatMessage, Message } from './components/ChatMessage';
import { ChatInput } from './components/ChatInput';
import { BrandMark } from './components/BrandMark';
import { DEFAULT_THEME, ThemeId, getTheme, resolveStoredTheme } from './theme';
import {
  checkHealth,
  fetchDocuments,
  sendChatMessageStream,
  DocumentItem,
  ChatMessageItem,
} from './services/api';

const SUGGESTED_QUERIES = [
  {
    title: 'Revenue by service',
    prompt:
      'What is the total revenue and job item count for each printing service? Display as a comparison table.',
  },
  {
    title: 'Where jobs stand',
    prompt:
      'What is the distribution of print jobs by their status (DELIVERED, READY, PRINTING, DESIGNING, RECEIVED, CANCELLED)? Provide a breakdown table.',
  },
  {
    title: 'Biggest customers',
    prompt:
      'Who are the top 5 customers by total print job value? Show their names and total amount.',
  },
  {
    title: 'Business rules',
    prompt: 'What business rules are defined in the knowledge base documents?',
  },
];

const DISCONNECT_DISTANCE = 96;

function newId(suffix = '') {
  return `${Date.now()}-${Math.random().toString(36).slice(2, 8)}${suffix}`;
}

function toHistory(messages: Message[]): ChatMessageItem[] {
  return messages
    .filter((m) => !m.isError)
    .map((m) => ({ role: m.role, content: m.content }));
}

export function App() {
  const [messages, setMessages] = useState<Message[]>([]);
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [isLoadingDocs, setIsLoadingDocs] = useState(false);
  const [isChatLoading, setIsChatLoading] = useState(false);
  const [isWaitingForFirstToken, setIsWaitingForFirstToken] = useState(false);
  const [streamingMessageId, setStreamingMessageId] = useState<string | null>(null);
  const [streamStatus, setStreamStatus] = useState('');
  const [isSidebarOpen, setIsSidebarOpen] = useState(false);
  const [backendHealthy, setBackendHealthy] = useState(false);
  const [isAtBottom, setIsAtBottom] = useState(true);
  const [theme, setTheme] = useState<ThemeId>(() => {
    try {
      const stored = resolveStoredTheme(localStorage.getItem('theme'));
      if (stored) return stored;
    } catch {
      /* ignore storage access errors */
    }
    const prefersDark = window.matchMedia?.('(prefers-color-scheme: dark)').matches;
    return prefersDark ? 'ink' : DEFAULT_THEME;
  });

  const chatContainerRef = useRef<HTMLDivElement>(null);
  const abortControllerRef = useRef<AbortController | null>(null);
  const isChatLoadingRef = useRef(false);
  const assistantIdRef = useRef<string | null>(null);
  const assistantCreatedRef = useRef(false);
  const streamBufferRef = useRef('');
  const flushRafRef = useRef<number | null>(null);

  // Apply and persist the selected theme.
  useEffect(() => {
    const meta = getTheme(theme);
    document.documentElement.setAttribute('data-theme', theme);
    document.documentElement.classList.toggle('dark', meta.dark);
    try {
      localStorage.setItem('theme', theme);
    } catch {
      /* ignore storage access errors */
    }
  }, [theme]);

  const loadHealthAndDocs = useCallback(async () => {
    setIsLoadingDocs(true);
    try {
      const health = await checkHealth();
      setBackendHealthy(health.status === 'healthy');
      const docs = await fetchDocuments();
      setDocuments(docs);
    } catch (e) {
      console.warn('Backend connection warning:', e);
      setBackendHealthy(false);
    } finally {
      setIsLoadingDocs(false);
    }
  }, []);

  useEffect(() => {
    void loadHealthAndDocs();
  }, [loadHealthAndDocs]);

  const flushStreamingContent = useCallback(() => {
    flushRafRef.current = null;
    const id = assistantIdRef.current;
    if (!id) return;
    const content = streamBufferRef.current;
    setMessages((prev) => prev.map((msg) => (msg.id === id ? { ...msg, content } : msg)));
  }, []);

  const scheduleStreamingFlush = useCallback(() => {
    if (flushRafRef.current != null) return;
    flushRafRef.current = requestAnimationFrame(flushStreamingContent);
  }, [flushStreamingContent]);

  const cancelScheduledFlush = useCallback(() => {
    if (flushRafRef.current != null) {
      cancelAnimationFrame(flushRafRef.current);
      flushRafRef.current = null;
    }
  }, []);

  // Only auto-scroll when the user is already near the bottom.
  useEffect(() => {
    if (!isAtBottom) return;
    const el = chatContainerRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages, isChatLoading, isAtBottom]);

  const handleScroll = () => {
    const el = chatContainerRef.current;
    if (!el) return;
    const distance = el.scrollHeight - el.scrollTop - el.clientHeight;
    setIsAtBottom(distance < DISCONNECT_DISTANCE);
  };

  const scrollToBottom = () => {
    const el = chatContainerRef.current;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' });
    setIsAtBottom(true);
  };

  const runChat = async (text: string, history: ChatMessageItem[]) => {
    if (isChatLoadingRef.current) return;

    isChatLoadingRef.current = true;
    setIsChatLoading(true);
    setIsWaitingForFirstToken(true);
    setStreamingMessageId(null);
    setStreamStatus('Reading your question…');

    const assistantId = newId('-assistant');
    assistantIdRef.current = assistantId;
    assistantCreatedRef.current = false;
    streamBufferRef.current = '';

    const controller = new AbortController();
    abortControllerRef.current = controller;

    try {
      await sendChatMessageStream(text, history, {
        signal: controller.signal,
        onStatus: (status) => setStreamStatus(status),
        onToken: (token) => {
          streamBufferRef.current += token;

          if (!assistantCreatedRef.current) {
            assistantCreatedRef.current = true;
            setIsWaitingForFirstToken(false);
            setStreamingMessageId(assistantId);
            setMessages((prev) => [
              ...prev,
              {
                id: assistantId,
                role: 'assistant',
                content: streamBufferRef.current,
                createdAt: Date.now(),
              },
            ]);
          } else {
            scheduleStreamingFlush();
          }
        },
      });

      cancelScheduledFlush();
      if (assistantCreatedRef.current) {
        flushStreamingContent();
      } else {
        setMessages((prev) => [
          ...prev,
          {
            id: assistantId,
            role: 'assistant',
            content:
              streamBufferRef.current ||
              'No answer came back. Try rephrasing the question, or name the table or document you mean.',
            createdAt: Date.now(),
          },
        ]);
      }
    } catch (err: any) {
      cancelScheduledFlush();

      if (err?.name === 'AbortError') {
        if (!assistantCreatedRef.current) {
          setMessages((prev) => [
            ...prev,
            {
              id: assistantId,
              role: 'assistant',
              content: 'Generation stopped.',
              createdAt: Date.now(),
            },
          ]);
        }
      } else if (!assistantCreatedRef.current) {
        setMessages((prev) => [
          ...prev,
          {
            id: assistantId,
            role: 'assistant',
            content: `Error: ${err?.message || 'The backend did not respond.'}`,
            isError: true,
            createdAt: Date.now(),
          },
        ]);
      } else {
        setMessages((prev) => [
          ...prev,
          {
            id: newId('-error'),
            role: 'assistant',
            content: `Error: ${err?.message || 'The answer stopped partway. Ask again to get the full result.'}`,
            isError: true,
            createdAt: Date.now(),
          },
        ]);
      }
    } finally {
      abortControllerRef.current = null;
      isChatLoadingRef.current = false;
      setIsChatLoading(false);
      setIsWaitingForFirstToken(false);
      setStreamingMessageId(null);
      setStreamStatus('');
    }
  };

  const handleSendMessage = (text: string) => {
    if (isChatLoadingRef.current) return;

    const userMessage: Message = {
      id: newId('-user'),
      role: 'user',
      content: text,
      createdAt: Date.now(),
    };

    const history = toHistory(messages);
    setMessages((prev) => [...prev, userMessage]);
    setIsAtBottom(true);
    void runChat(text, history);
  };

  const handleRegenerate = () => {
    if (isChatLoadingRef.current) return;

    let lastUserIndex = -1;
    for (let i = messages.length - 1; i >= 0; i--) {
      if (messages[i].role === 'user' && !messages[i].isError) {
        lastUserIndex = i;
        break;
      }
    }
    if (lastUserIndex === -1) return;

    const lastUser = messages[lastUserIndex];
    const history = toHistory(messages.slice(0, lastUserIndex));
    setMessages(messages.slice(0, lastUserIndex + 1));
    setIsAtBottom(true);
    void runChat(lastUser.content, history);
  };

  const handleStop = () => {
    abortControllerRef.current?.abort();
  };

  const handleNewChat = () => {
    abortControllerRef.current?.abort();
    cancelScheduledFlush();
    isChatLoadingRef.current = false;
    assistantCreatedRef.current = false;
    assistantIdRef.current = null;
    streamBufferRef.current = '';
    setMessages([]);
    setStreamStatus('');
    setIsChatLoading(false);
    setIsWaitingForFirstToken(false);
    setStreamingMessageId(null);
    setIsAtBottom(true);
  };

  const handleUploadSuccess = () => {
    loadHealthAndDocs();
  };

  const hasMessages = messages.length > 0;

  return (
    <div className="flex h-[100dvh] w-full overflow-hidden bg-canvas font-sans text-fg">
      <a
        href="#chat-input"
        className="sr-only focus:not-sr-only focus:absolute focus:left-3 focus:top-3 focus:z-[60] focus:rounded-md focus:bg-accent focus:px-3 focus:py-2 focus:text-accent-fg"
      >
        Skip to the question box
      </a>

      <Sidebar
        documents={documents}
        isLoadingDocs={isLoadingDocs}
        onRefreshDocs={loadHealthAndDocs}
        onNewChat={handleNewChat}
        onUploadSuccess={handleUploadSuccess}
        isOpen={isSidebarOpen}
        onClose={() => setIsSidebarOpen(false)}
        theme={theme}
        onThemeChange={setTheme}
        backendHealthy={backendHealthy}
      />

      {/* The sheet: where the work is proofed. Trim marks sit in the margin on wide screens. */}
      <div className="crop-marks relative flex min-w-0 flex-1 lg:m-6 lg:ml-2">
        <main className="relative flex h-full min-w-0 flex-1 flex-col overflow-hidden bg-surface lg:border lg:border-line">
          <header className="flex items-center justify-between border-b border-line px-3 py-2 lg:hidden">
            <button
              onClick={() => setIsSidebarOpen(true)}
              className="rounded-md p-2 text-fg-muted hover:bg-surface-2 hover:text-fg"
              aria-label="Open menu"
            >
              <Menu className="h-5 w-5" />
            </button>
            <div className="flex items-center gap-2">
              <BrandMark size={22} />
              <span className="font-serif text-lg font-semibold leading-none">AutonomIQ</span>
            </div>
            <button
              onClick={handleNewChat}
              className="rounded-md p-2 text-fg-muted hover:bg-surface-2 hover:text-fg"
              aria-label="New analysis"
            >
              <Plus className="h-5 w-5" />
            </button>
          </header>

          {!backendHealthy && (
            <div
              role="alert"
              className="flex flex-wrap items-center justify-between gap-2 border-b border-line border-l-2 border-l-warn bg-surface-2 px-4 py-2 text-meta text-fg sm:px-6"
            >
              <span>Can’t reach the backend. Start the API server on port 8001, then retry.</span>
              <button
                onClick={loadHealthAndDocs}
                className="rounded-md px-2 py-1 font-medium text-accent underline underline-offset-2 hover:bg-accent-soft"
              >
                Retry
              </button>
            </div>
          )}

          <div
            ref={chatContainerRef}
            onScroll={handleScroll}
            className="flex-1 overflow-y-auto overscroll-contain"
            aria-live="polite"
            aria-busy={isChatLoading}
          >
            {!hasMessages ? (
              <div className="mx-auto flex min-h-full max-w-3xl flex-col justify-center px-4 py-10 sm:px-6">
                <h1 className="max-w-[18ch] font-serif text-4xl font-medium leading-[1.1] tracking-tight text-fg sm:text-5xl">
                  What do you want to know about the shop?
                </h1>
                <p className="mt-4 max-w-[52ch] text-ui text-fg-muted">
                  Questions are answered from the live PostgreSQL database and the documents in the
                  sidebar. Ask in plain language; results come back with the table and a chart.
                </p>

                <ul className="mt-10 border-t border-fg/80">
                  {SUGGESTED_QUERIES.map((item) => (
                    <li key={item.title} className="border-b border-line">
                      <button
                        onClick={() => handleSendMessage(item.prompt)}
                        className="group flex w-full items-baseline gap-4 px-1 py-3.5 text-left hover:bg-surface-2 sm:px-3"
                      >
                        <span className="w-44 shrink-0 font-serif text-lg font-medium text-fg group-hover:text-accent">
                          {item.title}
                        </span>
                        <span className="min-w-0 flex-1 text-meta text-fg-muted line-clamp-2">
                          {item.prompt}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            ) : (
              <div className="py-4">
                {messages.map((msg) => (
                  <ChatMessage
                    key={msg.id}
                    message={msg}
                    isStreaming={msg.id === streamingMessageId}
                    onRegenerate={msg.role === 'assistant' ? handleRegenerate : undefined}
                  />
                ))}

                {isWaitingForFirstToken && (
                  <div className="px-4 pb-8 pt-2 sm:px-6" role="status">
                    <div className="mx-auto max-w-3xl border-l border-line pl-5">
                      <p className="text-meta text-fg-muted">
                        {streamStatus || 'Checking the database and documents…'}
                      </p>
                      <div className="relative mt-3 h-px w-48 overflow-hidden bg-line">
                        <span className="absolute inset-y-0 left-0 w-1/4 animate-sweep bg-accent" />
                      </div>
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>

          {!isAtBottom && hasMessages && (
            <button
              onClick={scrollToBottom}
              className="absolute bottom-36 left-1/2 z-20 inline-flex -translate-x-1/2 items-center gap-1.5 rounded-md border border-fg-subtle/50 bg-surface px-3 py-1.5 text-meta text-fg hover:bg-surface-2"
            >
              <ArrowDown className="h-4 w-4" aria-hidden="true" />
              Latest answer
            </button>
          )}

          {isChatLoading && !isWaitingForFirstToken && streamStatus && (
            <p className="border-t border-line px-4 py-1.5 text-meta text-fg-muted sm:px-6">
              <span className="mx-auto block max-w-3xl">{streamStatus}</span>
            </p>
          )}

          <ChatInput onSendMessage={handleSendMessage} onStop={handleStop} isLoading={isChatLoading} />
        </main>
      </div>
    </div>
  );
}

export default App;
