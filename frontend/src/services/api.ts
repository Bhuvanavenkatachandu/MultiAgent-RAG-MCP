export interface DocumentItem {
  name: string;
  size_bytes: number;
  modified: number;
  extension: string;
}

export interface ChatMessageItem {
  role: 'user' | 'assistant';
  content: string;
}

export interface StreamHandlers {
  onToken: (token: string) => void;
  onStatus?: (status: string) => void;
  signal?: AbortSignal;
}

const API_BASE = import.meta.env.VITE_API_URL || '';

export async function checkHealth(): Promise<{ status: string; mcp_connected: boolean }> {
  const res = await fetch(`${API_BASE}/api/health`);
  if (!res.ok) throw new Error('Backend health check failed');
  return res.json();
}

export async function fetchDocuments(): Promise<DocumentItem[]> {
  const res = await fetch(`${API_BASE}/api/documents`);
  if (!res.ok) throw new Error('Failed to fetch documents');
  const data = await res.json();
  return data.documents || [];
}

export async function uploadDocument(
  file: File
): Promise<{ filename: string; status: string; message: string }> {
  const formData = new FormData();
  formData.append('file', file);

  const res = await fetch(`${API_BASE}/api/upload`, {
    method: 'POST',
    body: formData,
  });

  if (!res.ok) {
    const errorData = await res.json().catch(() => ({ detail: 'Upload failed' }));
    throw new Error(errorData.detail || 'Upload failed');
  }

  return res.json();
}

function parseSseEvent(rawEvent: string): any | null {
  // An SSE event can contain multiple `data:` lines; join them.
  const dataLines = rawEvent
    .split('\n')
    .filter((line) => line.startsWith('data:'))
    .map((line) => line.replace(/^data:\s?/, ''));

  if (dataLines.length === 0) return null;
  const dataStr = dataLines.join('\n').trim();
  if (!dataStr || dataStr === '[DONE]') return null;

  try {
    return JSON.parse(dataStr);
  } catch {
    return null;
  }
}

export async function sendChatMessageStream(
  message: string,
  history: ChatMessageItem[] = [],
  handlers: StreamHandlers
): Promise<string> {
  const res = await fetch(`${API_BASE}/api/chat/stream`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      message,
      history: history.slice(-8),
    }),
    signal: handlers.signal,
  });

  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: 'Chat request failed' }));
    throw new Error(err.detail || 'Chat request failed');
  }

  if (!res.body) throw new Error('ReadableStream not supported');

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let fullText = '';

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });

      // SSE events are separated by a blank line.
      const events = buffer.split('\n\n');
      buffer = events.pop() || '';

      for (const rawEvent of events) {
        const payload = parseSseEvent(rawEvent);
        if (!payload) continue;

        if (payload.type === 'token' && payload.content) {
          fullText += payload.content;
          handlers.onToken(payload.content);
        } else if (payload.type === 'status' && payload.message && handlers.onStatus) {
          handlers.onStatus(payload.message);
        } else if (payload.type === 'error' && payload.message) {
          throw new Error(payload.message);
        }
      }
    }
  } finally {
    reader.releaseLock();
  }

  return fullText;
}
