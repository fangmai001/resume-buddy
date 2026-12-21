// Talks to the FastAPI backend.

export type ChatEvent =
  | { type: 'text'; text: string }
  | { type: 'note'; text: string } // the AI saved or changed a note
  | { type: 'done' }
  | { type: 'error'; message: string }

export type Note = {
  id: number
  kind: string
  content: string
  quote: string // the user's own words this note is based on
  status: string // 確認 / 待補
  edited: boolean // changed by hand in the notes panel
}
export type Experience = { id: number; title: string; notes: Note[] }
export type NotesData = { experiences: Experience[]; kinds: string[]; statuses: string[] }
export type NoteChange = Partial<Pick<Note, 'kind' | 'content' | 'status'>>

// There are no accounts. The first visit makes up a random owner id and keeps it in
// localStorage, so the same browser finds its notes again next time. It is sent in a
// header with every request; whoever has it can read the notes, so it stays private.
function ownerId(): string {
  let id = localStorage.getItem('owner_id')
  if (!id) {
    id = crypto.randomUUID()
    localStorage.setItem('owner_id', id)
  }
  return id
}

// A visitor may use their own Claude API key instead of the demo's daily allowance. It
// lives in sessionStorage (gone when the tab closes) and goes along with each request.
export const getOwnKey = () => sessionStorage.getItem('api_key')
export function setOwnKey(key: string | null): void {
  if (key) sessionStorage.setItem('api_key', key)
  else sessionStorage.removeItem('api_key')
}

function headers(usesAi: boolean): Record<string, string> {
  const key = usesAi ? getOwnKey() : null // only sent where it is needed
  return {
    'Content-Type': 'application/json',
    'X-Owner-Id': ownerId(),
    ...(key ? { 'X-Api-Key': key } : {}),
  }
}

// FastAPI puts the reason for an error in `detail`.
async function errorMessage(res: Response): Promise<string> {
  const data = (await res.json().catch(() => ({}))) as { detail?: unknown }
  return typeof data.detail === 'string' ? data.detail : `伺服器回應錯誤（${res.status}）`
}

async function call<T>(path: string, method = 'GET', body?: unknown, usesAi = false): Promise<T> {
  const res = await fetch(path, {
    method,
    headers: headers(usesAi),
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!res.ok) throw new Error(await errorMessage(res))
  return (await res.json()) as T
}

export type Limits = {
  remaining: number | null // free uses left today; null = unlimited
  write_cost: number // uses taken by writing one experience's resume sentences
  notes_ttl_seconds: number // notes are deleted after this long without a visit; 0 = never
}
export const getLimits = () => call<Limits>('/api/limits')

export async function getGreeting(): Promise<string> {
  return (await call<{ text: string }>('/api/greeting')).text
}

export async function resetConversation(conversationId: string): Promise<void> {
  await call('/api/reset', 'POST', { conversation_id: conversationId })
}

export const getNotes = () => call<NotesData>('/api/notes')
export const editNote = (id: number, change: NoteChange) => call<Note>(`/api/notes/${id}`, 'PATCH', change)
export const deleteNote = (id: number) => call(`/api/notes/${id}`, 'DELETE')
export const renameExperience = (id: number, title: string) =>
  call(`/api/experiences/${id}`, 'PATCH', { title })
export const deleteExperience = (id: number) => call(`/api/experiences/${id}`, 'DELETE')

// --- resume sentences (stage 3) ---

export type Version = 'technical' | 'impact' | 'concise'
export const VERSIONS: { key: Version; label: string }[] = [
  { key: 'technical', label: '技術深度' },
  { key: 'impact', label: '業務影響' },
  { key: 'concise', label: '精簡' },
]
// One point of an experience, written three ways. note_ids are its sources.
export type Point = {
  id: number
  topic: string
  note_ids: number[]
  technical: string
  impact: string
  concise: string
  chosen: Version | null // which version goes into the resume; null = left out
}
export type DraftExperience = Experience & {
  points: Point[]
  outdated: boolean // notes changed after the points were written
}

export const getDrafts = () => call<{ experiences: DraftExperience[] }>('/api/drafts')
// Takes 30–60 seconds: the AI writes all points of the experience at once.
export const writeDrafts = (experienceId: number) =>
  call<{ points: Point[] }>(`/api/experiences/${experienceId}/drafts`, 'POST', undefined, true)
export const chooseVersion = (pointId: number, chosen: Version | null) =>
  call(`/api/drafts/${pointId}`, 'PATCH', { chosen })
export const getResume = async () => (await call<{ markdown: string }>('/api/resume')).markdown

// Deletes everything the server holds for this browser, then starts over with a new id.
export async function forgetMe(): Promise<void> {
  await call('/api/me', 'DELETE')
  localStorage.removeItem('owner_id')
  setOwnKey(null)
}

// Sends one message and calls onEvent for every Server-Sent Event that comes back.
//
// The browser's built-in EventSource only supports GET, and we need to POST the
// message, so we read the response body as a stream and split it ourselves:
// each event is a "data: {...}" line, and events are separated by a blank line.
export async function streamChat(
  conversationId: string,
  message: string,
  onEvent: (event: ChatEvent) => void,
): Promise<void> {
  const res = await fetch('/api/chat', {
    method: 'POST',
    headers: headers(true),
    body: JSON.stringify({ conversation_id: conversationId, message }),
  })
  if (!res.ok || !res.body) {
    onEvent({ type: 'error', message: res.ok ? '伺服器沒有回應內容。' : await errorMessage(res) })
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
