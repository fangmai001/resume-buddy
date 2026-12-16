import { useState } from 'react'
import {
  deleteExperience,
  deleteNote,
  editNote,
  renameExperience,
  type Experience,
  type Note,
  type NoteChange,
  type NotesData,
} from './api'

type Props = {
  data: NotesData | null
  onChanged: () => void // reload the notes after an edit
  onError: (message: string) => void
  onForgetMe: () => void
}

// The notebook: what the AI has written down, grouped by experience. The user can
// fix or delete anything. The quote (the user's own words) can't be edited, because
// it is the evidence a note is based on.
export default function NotesPanel({ data, onChanged, onError, onForgetMe }: Props) {
  const run = (action: Promise<unknown>) =>
    action.then(onChanged).catch((e: Error) => onError(e.message))

  if (!data) return <aside className="notes" />

  return (
    <aside className="notes">
      <h2>筆記本</h2>
      {data.experiences.length === 0 ? (
        <p className="empty">還沒有筆記。聊到具體的事實時，AI 會把它記在這裡。</p>
      ) : (
        data.experiences.map((exp) => (
          <ExperienceCard key={exp.id} exp={exp} data={data} run={run} />
        ))
      )}
      <button className="link danger" onClick={onForgetMe}>
        刪除我的所有資料
      </button>
    </aside>
  )
}

type Run = (action: Promise<unknown>) => Promise<unknown>

function ExperienceCard({ exp, data, run }: { exp: Experience; data: NotesData; run: Run }) {
  const [renaming, setRenaming] = useState(false)
  const [title, setTitle] = useState(exp.title)

  function remove() {
    if (confirm(`刪除「${exp.title}」和底下 ${exp.notes.length} 則筆記？`)) void run(deleteExperience(exp.id))
  }

  return (
    <section className="experience">
      {renaming ? (
        <form
          className="inline"
          onSubmit={(e) => {
            e.preventDefault()
            if (title.trim()) void run(renameExperience(exp.id, title.trim())).then(() => setRenaming(false))
          }}
        >
          <input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200} autoFocus />
          <button type="submit">存</button>
          <button type="button" className="ghost" onClick={() => setRenaming(false)}>
            取消
          </button>
        </form>
      ) : (
        <h3>
          {exp.title}
          <span className="actions">
            <button className="link" onClick={() => { setTitle(exp.title); setRenaming(true) }}>改名</button>
            <button className="link danger" onClick={remove}>刪除</button>
          </span>
        </h3>
      )}
      <ul>
        {exp.notes.map((note) => (
          <NoteItem key={note.id} note={note} data={data} run={run} />
        ))}
      </ul>
    </section>
  )
}

function NoteItem({ note, data, run }: { note: Note; data: NotesData; run: Run }) {
  const [draft, setDraft] = useState<NoteChange | null>(null) // non-null while editing

  if (draft) {
    return (
      <li className="note-item editing">
        <form
          onSubmit={(e) => {
            e.preventDefault()
            if (draft.content?.trim()) void run(editNote(note.id, draft)).then(() => setDraft(null))
          }}
        >
          <div className="row">
            <select value={draft.kind} onChange={(e) => setDraft({ ...draft, kind: e.target.value })}>
              {data.kinds.map((k) => <option key={k}>{k}</option>)}
            </select>
            <select value={draft.status} onChange={(e) => setDraft({ ...draft, status: e.target.value })}>
              {data.statuses.map((s) => <option key={s}>{s}</option>)}
            </select>
          </div>
          <textarea
            value={draft.content}
            onChange={(e) => setDraft({ ...draft, content: e.target.value })}
            rows={3}
            maxLength={2000}
            autoFocus
          />
          <div className="row">
            <button type="submit">存</button>
            <button type="button" className="ghost" onClick={() => setDraft(null)}>取消</button>
          </div>
        </form>
      </li>
    )
  }

  return (
    <li className="note-item">
      <div className="tags">
        <span className="tag">{note.kind}</span>
        {note.status === '待補' && <span className="tag todo">待補</span>}
        {note.edited && <span className="tag edited">手動修改</span>}
        <span className="actions">
          <button
            className="link"
            onClick={() => setDraft({ kind: note.kind, content: note.content, status: note.status })}
          >
            修改
          </button>
          <button
            className="link danger"
            onClick={() => { if (confirm('刪除這則筆記？')) void run(deleteNote(note.id)) }}
          >
            刪除
          </button>
        </span>
      </div>
      <p>{note.content}</p>
      {note.quote && <blockquote>「{note.quote}」</blockquote>}
    </li>
  )
}
