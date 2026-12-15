// Talks to the FastAPI backend.

export type ChatEvent =
  | { type: 'text'; text: string }
  | { type: 'done' }
  | { type: 'error'; message: string }

export async function getGreeting(): Promise<string> {
  const res = await fetch('/api/greeting')
  const data = (await res.json()) as { text: string }
  return data.text
}

export async function resetSession(sessionId: string): Promise<void> {
  await fetch('/api/reset', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId }),
  })
}

// Sends one message and calls onEvent for every Server-Sent Event that comes back.
//
// The browser's built-in EventSource only supports GET, and we need to POST the
// message, so we read the response body as a stream and split it ourselves:
// each event is a "data: {...}" line, and events are separated by a blank line.
export async function streamChat(
  sessionId: string,
  message: string,
  onEvent: (event: ChatEvent) => void,
): Promise<void> {
  const res = await fetch('/api/chat', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId, message }),
  })
  if (!res.ok || !res.body) {
    onEvent({ type: 'error', message: `伺服器回應錯誤（${res.status}）` })
    return
  }

  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += value
    // A network chunk can end in the middle of an event; keep the unfinished
    // part in the buffer until the rest arrives.
    const parts = buffer.split('\n\n')
    buffer = parts.pop() ?? ''
    for (const part of parts) {
      if (part.startsWith('data: ')) {
        onEvent(JSON.parse(part.slice(6)) as ChatEvent)
      }
    }
  }
}
