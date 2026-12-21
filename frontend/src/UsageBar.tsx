import { useState, type FormEvent } from 'react'
import { getOwnKey, setOwnKey, type Limits } from './api'

type Props = { limits: Limits | null; onKeyChanged: () => void }

// The strip under the header of a public demo: how many free uses are left today, and
// a place to enter your own API key. Hidden when the server sets no limits (running it
// on your own computer) and no key was entered.
export default function UsageBar({ limits, onKeyChanged }: Props) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState('')
  const [error, setError] = useState('')
  const hasKey = getOwnKey() !== null

  if (!limits || (limits.remaining === null && !hasKey)) return null

  function save(e: FormEvent) {
    e.preventDefault()
    const key = draft.trim()
    if (!/^sk-ant-[A-Za-z0-9_-]{10,250}$/.test(key)) {
      setError('這不像是 Claude API key，開頭應該是 sk-ant-。')
      return
    }
    setOwnKey(key)
    close()
    onKeyChanged()
  }

  function remove() {
    setOwnKey(null)
    onKeyChanged()
  }

  function close() {
    setEditing(false)
    setDraft('')
    setError('')
  }

  return (
    <div className="usage">
      <div className="usage-line">
        {hasKey ? (
          <>
            <span>正在使用你自己的 API key，沒有次數限制。</span>
            <button className="link" onClick={remove}>
              移除 key
            </button>
          </>
        ) : (
          <>
            <span className={limits.remaining === 0 ? 'used-up' : ''}>
              今天還有 <strong>{limits.remaining}</strong> 次免費額度（聊一句用 1 次，寫一段履歷句用{' '}
              {limits.write_cost} 次）
            </span>
            {!editing && (
              <button className="link" onClick={() => setEditing(true)}>
                使用自己的 API key
              </button>
            )}
          </>
        )}
      </div>
      {editing && !hasKey && (
        <form onSubmit={save}>
          <input
            type="password"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder="sk-ant-..."
            aria-label="Claude API key"
            autoComplete="off"
            autoFocus
          />
          <button type="submit" disabled={!draft.trim()}>
            使用
          </button>
          <button type="button" className="ghost" onClick={close}>
            取消
          </button>
          <p className="note">
            key 只放在這個分頁，關掉就消失；伺服器只用它轉送請求，不會儲存。費用由你的 Claude API 帳戶支付。
          </p>
          {error && <p className="error">{error}</p>}
        </form>
      )}
    </div>
  )
}
