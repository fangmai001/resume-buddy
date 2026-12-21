import { useCallback, useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import NotesPanel from './NotesPanel'
import ResumeView from './ResumeView'
import UsageBar from './UsageBar'
import {
  forgetMe,
  getGreeting,
  getLimits,
  getNotes,
  resetConversation,
  streamChat,
  type Limits,
  type NotesData,
} from './api'

// 'notice' is a small line in the chat such as "已記下：…", shown when the AI saves a note.
type Message = { role: 'user' | 'assistant' | 'notice'; text: string }

// Each browser tab gets its own conversation. The id lives in sessionStorage, so a
// reload keeps it and closing the tab starts a new conversation. (The notes outlive
// it: they belong to the browser's owner id, see api.ts.)
function newConversationId(): string {
  const id = crypto.randomUUID()
  sessionStorage.setItem('conversation_id', id)
  return id
}
const loadConversationId = () => sessionStorage.getItem('conversation_id') ?? newConversationId()

export default function App() {
  const [conversationId, setConversationId] = useState(loadConversationId)
  const [messages, setMessages] = useState<Message[]>([])
  const [notes, setNotes] = useState<NotesData | null>(null)
  const [limits, setLimits] = useState<Limits | null>(null)
  const [showNotes, setShowNotes] = useState(false) // only matters on narrow screens
  const [view, setView] = useState<'chat' | 'resume'>('chat')
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const bottomRef = useRef<HTMLDivElement>(null)

  const loadNotes = useCallback(() => {
    getNotes()
      .then(setNotes)
      .catch((e: Error) => setError(e.message))
  }, [])

  // Not shown if it fails: the greeting below reports an unreachable server.
  const loadLimits = useCallback(() => {
    getLimits()
      .then(setLimits)
      .catch(() => {})
  }, [])

  useEffect(() => {
    getGreeting()
      .then((text) => setMessages([{ role: 'assistant', text }]))
      .catch(() => setError('連不上伺服器，請確認後端有在執行。'))
    loadNotes()
    loadLimits()
  }, [conversationId, loadNotes, loadLimits])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  async function send(e?: FormEvent) {
    e?.preventDefault()
    const text = input.trim()
    if (!text || busy) return

    setInput('')
    setError('')
    setBusy(true)
    const turnStart = messages.length // where this turn begins, to undo it on failure
    setMessages((m) => [...m, { role: 'user', text }])

    // Text pieces go into the last assistant bubble; after a notice, a new bubble starts.
    const appendToReply = (piece: string) =>
      setMessages((m) => {
        const last = m[m.length - 1]
        if (last.role === 'assistant') return [...m.slice(0, -1), { ...last, text: last.text + piece }]
        return [...m, { role: 'assistant', text: piece }]
      })
    const failTurn = (message: string) => {
      setMessages((m) => m.slice(0, turnStart)) // the server didn't keep this turn either
      setInput(text) // give the message back so it isn't lost
      setError(message)
    }

    try {
      await streamChat(conversationId, text, (event) => {
        if (event.type === 'text') appendToReply(event.text)
        if (event.type === 'note') {
          setMessages((m) => [...m, { role: 'notice', text: event.text }])
          loadNotes()
        }
        if (event.type === 'error') failTurn(event.message)
      })
    } catch {
      failTurn('連線中斷了，請再試一次。')
    } finally {
      setBusy(false)
      loadLimits()
      loadNotes() // notes saved before an error are still in the notebook
    }
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    // Enter sends, Shift+Enter adds a new line. isComposing: don't send while
    // an IME (e.g. 注音) is still choosing characters.
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault()
      void send()
    }
  }

  async function newConversation() {
    if (busy) return
    await resetConversation(conversationId).catch(() => {})
    setError('')
    setConversationId(newConversationId())
  }

  async function onForgetMe() {
    if (busy || !confirm('刪除所有筆記和對話？刪除後無法復原。')) return
    try {
      await forgetMe()
      setError('')
      setConversationId(newConversationId())
    } catch (e) {
      setError((e as Error).message)
    }
  }

  const last = messages[messages.length - 1]
  const thinking = busy && last?.role !== 'assistant'

  return (
    <div className={`app ${showNotes ? 'show-notes' : ''}`}>
      <header>
        <h1>履歷夥伴</h1>
        <nav className="tabs">
          <button className={view === 'chat' ? 'active' : ''} onClick={() => { setView('chat'); setShowNotes(false); setError('') }}>
            對話
          </button>
          <button className={view === 'resume' ? 'active' : ''} onClick={() => { setView('resume'); setShowNotes(false); setError('') }}>
            履歷
          </button>
        </nav>
        <div className="header-actions">
          <button className="ghost notes-toggle" onClick={() => setShowNotes(!showNotes)}>
            {showNotes ? (view === 'chat' ? '回到對話' : '回到履歷') : `筆記本${notes ? `（${countNotes(notes)}）` : ''}`}
          </button>
          {view === 'chat' && (
            <button className="ghost" onClick={newConversation} disabled={busy}>
              新對話
            </button>
          )}
        </div>
      </header>

      <UsageBar
        limits={limits}
        onKeyChanged={() => {
          setError('')
          loadLimits()
        }}
      />

      <div className="layout">
        {view === 'resume' ? (
          <div className="chat">
            <ResumeView notes={notes} onError={setError} onAiUsed={loadLimits} />
            {error && <p className="error resume-error">{error}</p>}
          </div>
        ) : (
          <div className="chat">
            <main>
              {messages.map((m, i) => (
                <div key={i} className={m.role === 'notice' ? 'notice' : `bubble ${m.role}`}>
                  {m.role === 'notice' ? `📝 ${m.text}` : m.text}
                </div>
              ))}
              {thinking && (
                <div className="bubble assistant">
                  <span className="dots">思考中</span>
                </div>
              )}
              <div ref={bottomRef} />
            </main>

            <footer>
              {error && <p className="error">{error}</p>}
              <form onSubmit={send}>
                <textarea
                  value={input}
                  onChange={(e) => setInput(e.target.value)}
                  onKeyDown={onKeyDown}
                  placeholder="輸入你的回答（Enter 送出，Shift+Enter 換行）"
                  rows={2}
                  maxLength={4000}
                  disabled={busy}
                />
                <button type="submit" disabled={busy || !input.trim()}>
                  送出
                </button>
              </form>
              <p className="note">
                對話會送到 Claude API 產生回覆。不需要註冊；筆記只跟著這個瀏覽器，隨時可以刪除
                {limits && limits.notes_ttl_seconds > 0 && `，${duration(limits.notes_ttl_seconds)}沒有使用也會自動刪除`}
                。{' '}
                <a href="https://github.com/fangmai001/resume-buddy" target="_blank" rel="noreferrer">
                  原始碼
                </a>
              </p>
            </footer>
          </div>
        )}

        <NotesPanel data={notes} onChanged={loadNotes} onError={setError} onForgetMe={onForgetMe} />
      </div>
    </div>
  )
}

const duration = (seconds: number) =>
  seconds >= 3600 ? `${Math.round(seconds / 3600)} 小時` : `${Math.ceil(seconds / 60)} 分鐘`

const countNotes = (data: NotesData) => data.experiences.reduce((n, e) => n + e.notes.length, 0)
