"""Putting the resume together: the chosen sentences, laid out as Markdown.

This step calls no AI on purpose. It only picks and arranges sentences that were
already written (and that each cite their notes), so it cannot add a single new
claim. Everything it doesn't know (name, company, dates) is left as 【待填】.

The result has two parts, split by a rule:
- the resume itself,
- a checklist for the user (what is still missing, and where every sentence
  came from), which they delete before sending.
"""

import re

VERSION_NAMES = {"technical": "技術深度版", "impact": "業務影響版", "concise": "精簡版"}
KEY_RESULTS = 5  # at most this many lines in 關鍵成果
TO_CONFIRM = re.compile(r"【待確認[:：][^】]*】")


def build_resume(experiences: list[dict]) -> str:
    """experiences: NoteStore.resume_material(), oldest first."""
    used = []  # (experience, [(point, sentence)]) for experiences with chosen points
    for exp in experiences:
        chosen = [(p, p[p["chosen"]]) for p in exp["points"] if p["chosen"]]
        if chosen:
            used.append((exp, chosen))

    lines = ["# 履歷", "", "## 基本資料", "", "【待填：姓名、聯絡方式、求職目標】", ""]

    if used:
        # The first point of each experience is its strongest (the writer is told to
        # put it first); its one-line version makes a scannable summary at the top.
        # Newest experiences first, as in the work history below.
        lines += ["## 關鍵成果", ""]
        for exp, chosen in list(reversed(used))[:KEY_RESULTS]:
            lines.append(f"- {chosen[0][0]['concise']}")
        lines.append("")

        lines += ["## 工作經歷", ""]
        for exp, chosen in reversed(used):
            lines += [f"### {exp['title']}", "", "【待填：公司／職稱／任職期間】", ""]
            lines += [f"- {sentence}" for _, sentence in chosen]
            lines.append("")
    else:
        lines += ["## 工作經歷", "", "（還沒有選好的履歷句。）", ""]

    lines += ["## 學歷與技能", "", "【待填】", ""]
    lines += _checklist(experiences, used)
    return "\n".join(lines).rstrip() + "\n"


def _checklist(experiences: list[dict], used: list) -> list[str]:
    lines = [
        "---",
        "",
        "# ⚠️ 投遞前檢查清單（這一段不是履歷內容，送出前整段刪除）",
        "",
        "## 還沒處理完",
        "",
        "- 把所有【待填】換成你的資料：基本資料、每段經歷的公司／職稱／期間、學歷與技能。",
    ]
    for exp, chosen in used:
        for _, sentence in chosen:
            for gap in TO_CONFIRM.findall(sentence):
                lines.append(f"- 「{exp['title']}」有一句寫著 {gap}：查到之後回到對話補上，再重新產生。")
    for exp in experiences:
        if exp["outdated"]:
            lines.append(f"- 「{exp['title']}」的筆記在寫完履歷句之後改過，建議重新產生。")
        elif not exp["points"]:
            lines.append(f"- 「{exp['title']}」還沒有產生履歷句，所以沒有放進來。")
    lines.append("")

    if used:
        lines += ["## 每句的依據", "", "面試時可能被追問，先確認每一句你都答得出來。", ""]
        for exp, chosen in reversed(used):
            notes = {n["id"]: n for n in exp["notes"]}
            lines += [f"### {exp['title']}", ""]
            for point, sentence in chosen:
                lines.append(f"- {sentence}（{VERSION_NAMES[point['chosen']]}）")
                for note_id in point["note_ids"]:
                    note = notes.get(note_id)
                    if note is None:
                        lines.append(f"  - 筆記 #{note_id}：已刪除")
                        continue
                    quote = f"：「{note['quote']}」" if note["quote"] else ""
                    lines.append(f"  - 筆記 #{note_id}［{note['kind']}］{note['content']}{quote}")
                if not point["note_ids"]:
                    lines.append("  - ⚠️ 沒有引用任何筆記")
            lines.append("")
    return lines
