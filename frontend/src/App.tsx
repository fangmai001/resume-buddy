import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { getGreeting, resetSession, streamChat } from './api'

type Message = { role: 'user' | 'assistant'; text: string }

// Each browser tab gets its own conversation. The id lives in sessionStorage,
// so a reload keeps it and closing the tab starts fresh.
function loadSessionId(): string {
  let id = sessionStorage.getItem('session_id')
  if (!id) {
    id = crypto.randomUUID()
    sessionStorage.setItem('session_id', id)
  }
  return id
}

export default function App() {
  const [sessionId, setSessionId] = useState(loadSessionId)
  const [messages, setMessages] = useState<Message[]>([])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const bottomRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    getGreeting()
      .then((text) => setMessages([{ role: 'assistant', text }]))
      .catch(() => setError('連不上伺服器，請確認後端有在執行。'))
  }, [sessionId])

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
    // Show the user's message plus an empty reply that fills in as text streams in.
    setMessages((m) => [...m, { role: 'user', text }, { role: 'assistant', text: '' }])

    const appendToReply = (piece: string) =>
      setMessages((m) => {
        const last = m[m.length - 1]
        return [...m.slice(0, -1), { ...last, text: last.text + piece }]
      })
    const dropFailedTurn = () => setMessages((m) => m.slice(0, -2))

    try {
      await streamChat(sessionId, text, (event) => {
        if (event.type === 'text') appendToReply(event.text)
        if (event.type === 'error') {
          dropFailedTurn()
          setInput(text) // give the message back so it isn't lost
          setError(event.message)
        }
      })
    } catch {
      dropFailedTurn()
      setInput(text)
      setError('連線中斷了，請再試一次。')
    } finally {
      setBusy(false)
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

  async function startOver() {
    if (busy) return
    await resetSession(sessionId)
    const id = crypto.randomUUID()
    sessionStorage.setItem('session_id', id)
    setError('')
    setSessionId(id)
  }

  const waitingForFirstPiece = busy && messages[messages.length - 1]?.text === ''

  return (
    <div className="app">
      <header>
        <h1>履歷夥伴</h1>
        <button className="ghost" onClick={startOver} disabled={busy}>
          重新開始
        </button>
      </header>

      <main>
        {messages.map((m, i) => (
          <div key={i} className={`bubble ${m.role}`}>
            {m.text || (waitingForFirstPiece && i === messages.length - 1 ? <span className="dots">思考中</span> : null)}
          </div>
        ))}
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
        <p className="note">對話會送到 Claude API 產生回覆；不需要註冊，關閉分頁後對話就不再保留。</p>
      </footer>
    </div>
  )
}
