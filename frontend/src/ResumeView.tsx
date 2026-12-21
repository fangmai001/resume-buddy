import { useCallback, useEffect, useState } from 'react'
import {
  chooseVersion,
  getDrafts,
  getResume,
  VERSIONS,
  writeDrafts,
  type DraftExperience,
  type Note,
  type NotesData,
  type Point,
  type Version,
} from './api'

type Props = {
  notes: NotesData | null // reloaded whenever notes change; the drafts follow it
  onError: (message: string) => void
  onAiUsed: () => void // an AI call finished: the daily allowance may have changed
}

// The resume page: for each experience, ask the AI to write resume sentences from
// its notes, pick one version of each point, then put the resume together.
export default function ResumeView({ notes, onError, onAiUsed }: Props) {
  const [experiences, setExperiences] = useState<DraftExperience[] | null>(null)
  const [writing, setWriting] = useState<Set<number>>(new Set()) // experience ids being written
  const [markdown, setMarkdown] = useState('')

  const load = useCallback(
    () =>
      getDrafts()
        .then((d) => setExperiences(d.experiences))
        .catch((e: Error) => onError(e.message)),
    [onError],
  )

  useEffect(() => {
    void load()
  }, [notes, load])

  async function write(id: number) {
    setWriting((w) => new Set(w).add(id))
    onError('')
    setMarkdown('') // an assembled resume would now be out of date
    try {
      await writeDrafts(id)
      await load()
    } catch (e) {
      onError((e as Error).message)
    } finally {
      onAiUsed()
      setWriting((w) => {
        const next = new Set(w)
        next.delete(id)
        return next
      })
    }
  }

  async function choose(point: Point, chosen: Version | null) {
    setMarkdown('')
    // Show the choice right away; the server only needs to remember it.
    setExperiences((exps) =>
      exps?.map((e) => ({ ...e, points: e.points.map((p) => (p.id === point.id ? { ...p, chosen } : p)) })) ??
      null,
    )
    await chooseVersion(point.id, chosen).catch((e: Error) => {
      onError(e.message)
      void load()
    })
  }

  async function assemble() {
    try {
      setMarkdown(await getResume())
    } catch (e) {
      onError((e as Error).message)
    }
  }

  if (!experiences) return <main className="resume" />

  const anyPoints = experiences.some((e) => e.points.length > 0)

  return (
    <main className="resume">
      <p className="intro">
        每段經驗按「產生履歷句」，AI 會把筆記寫成幾個重點，每個重點有三種寫法。挑一種放進履歷，
        最後按「組成履歷」。每一句都標著它根據哪幾則筆記，筆記沒寫到的事不會出現。
      </p>

      {experiences.length === 0 && <p className="empty">還沒有筆記。先到「對話」聊一段經驗吧。</p>}

      {experiences.map((exp) => (
        <ExperienceDrafts
          key={exp.id}
          exp={exp}
          writing={writing.has(exp.id)}
          onWrite={() => void write(exp.id)}
          onChoose={(p, v) => void choose(p, v)}
        />
      ))}

      {anyPoints && (
        <section className="assemble">
          <button onClick={() => void assemble()} disabled={writing.size > 0}>
            組成履歷
          </button>
          {markdown && <ResumeOutput markdown={markdown} />}
        </section>
      )}
    </main>
  )
}

type CardProps = {
  exp: DraftExperience
  writing: boolean
  onWrite: () => void
  onChoose: (point: Point, chosen: Version | null) => void
}

function ExperienceDrafts({ exp, writing, onWrite, onChoose }: CardProps) {
  const notes = new Map(exp.notes.map((n) => [n.id, n]))
  const written = exp.points.length > 0

  return (
    <section className="draft-card">
      <div className="draft-head">
        <h3>{exp.title}</h3>
        <span className="count">{exp.notes.length} 則筆記</span>
        <button
          className={written ? 'ghost' : ''}
          onClick={() => {
            if (!written || confirm('重新產生會取代這段經驗目前的履歷句和選擇，確定嗎？')) onWrite()
          }}
          disabled={writing || exp.notes.length === 0}
        >
          {writing ? <span className="dots">寫作中，約需一分鐘</span> : written ? '重新產生' : '產生履歷句'}
        </button>
      </div>

      {exp.outdated && !writing && (
        <p className="warn">筆記在寫完這些句子之後改過了，建議按「重新產生」。</p>
      )}

      {exp.points.map((point, i) => (
        <div key={point.id} className={`point ${point.chosen ? '' : 'left-out'}`}>
          <h4>
            重點 {i + 1}：{point.topic}
          </h4>
          {VERSIONS.map((v) => (
            <label key={v.key} className={`version ${point.chosen === v.key ? 'chosen' : ''}`}>
              <input
                type="radio"
                name={`point-${point.id}`}
                checked={point.chosen === v.key}
                onChange={() => onChoose(point, v.key)}
              />
              <span className="version-name">{v.label}</span>
              <span className="sentence">
                <Sentence text={point[v.key]} />
              </span>
            </label>
          ))}
          <label className="version leave-out">
            <input
              type="radio"
              name={`point-${point.id}`}
              checked={point.chosen === null}
              onChange={() => onChoose(point, null)}
            />
            <span className="version-name">不放進履歷</span>
          </label>
          <Sources ids={point.note_ids} notes={notes} />
        </div>
      ))}
    </section>
  )
}

// Shows 【待確認：…】 gaps in a different color, so they stand out.
function Sentence({ text }: { text: string }) {
  const parts = text.split(/(【待確認[:：][^】]*】)/)
  return (
    <>
      {parts.map((part, i) =>
        part.startsWith('【待確認') ? (
          <mark key={i} className="gap">
            {part}
          </mark>
        ) : (
          part
        ),
      )}
    </>
  )
}

// The notes a point rests on, with the user's own words.
function Sources({ ids, notes }: { ids: number[]; notes: Map<number, Note> }) {
  const [open, setOpen] = useState(false)
  if (ids.length === 0) return <p className="warn">這個重點沒有引用任何筆記。</p>
  return (
    <div className="sources">
      <button className="link" onClick={() => setOpen(!open)}>
        依據：{ids.map((id) => `#${id}`).join(' ')} {open ? '▲' : '▼'}
      </button>
      {open && (
        <ul>
          {ids.map((id) => {
            const note = notes.get(id)
            return (
              <li key={id}>
                <span className="tag">#{id}</span>{' '}
                {note ? (
                  <>
                    {note.content}
                    {note.quote && <span className="quote">「{note.quote}」</span>}
                  </>
                ) : (
                  <span className="muted">這則筆記已刪除</span>
                )}
              </li>
            )
          })}
        </ul>
      )}
    </div>
  )
}

function ResumeOutput({ markdown }: { markdown: string }) {
  const [copied, setCopied] = useState(false)

  function download() {
    const url = URL.createObjectURL(new Blob([markdown], { type: 'text/markdown;charset=utf-8' }))
    const a = document.createElement('a')
    a.href = url
    a.download = `履歷_${new Date().toISOString().slice(0, 10)}.md`
    a.click()
    URL.revokeObjectURL(url)
  }

  return (
    <div className="output">
      <div className="output-actions">
        <button
          className="ghost"
          onClick={() =>
            void navigator.clipboard.writeText(markdown).then(() => {
              setCopied(true)
              setTimeout(() => setCopied(false), 1500)
            })
          }
        >
          {copied ? '已複製' : '複製'}
        </button>
        <button className="ghost" onClick={download}>
          下載 .md
        </button>
      </div>
      <p className="note">
        【待填】的地方請換成你自己的資料。分隔線下方的「投遞前檢查清單」是給你看的，送出前整段刪除。
      </p>
      <pre>{markdown}</pre>
    </div>
  )
}
