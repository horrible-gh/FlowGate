// Hidden comments of an AI answer (`<!-- fg: done -->`). The safe Markdown render escapes HTML, so a comment the AI
// leaves in its answer would show as text. A comment that ends a line is taken out of the drawn text; the stored body
// stays as written. Text inside a code fence and a comment quoted as `code` are the answer's own words and stay.

const FENCE = /^[\s>]*(?:(?:[-*+]|\d+[.)])\s+)*(`{3,}|~{3,})(.*)$/
const COMMENT_AT_END = /[ \t]*<!--(?:(?!-->).)*-->[ \t]*$/
// A FlowGate marker still being written on the last line (an answer shown while it grows).
const PARTIAL_MARKER = /^[ \t]*<!--[ \t]*fg\b(?:(?!-->).)*$/

/** `line` without the comments at its end; null when it held nothing else, so the line itself goes too. */
function withoutComments(line: string): string | null {
  let out = line
  while (COMMENT_AT_END.test(out)) out = out.replace(COMMENT_AT_END, '')
  return out === line || out.trim() ? out : null
}

/** The body as the message draws it. The same string when it holds no comment. */
export function stripHiddenMarkers(body: string): string {
  if (!body.includes('<!--')) return body
  const lines = body.split(/\r?\n/)
  const out: string[] = []
  let fence = ''
  lines.forEach((line, index) => {
    const mark = FENCE.exec(line)
    if (fence) {
      if (mark && mark[1].startsWith(fence) && !mark[2].trim()) fence = ''
      out.push(line)
      return
    }
    if (mark) {
      fence = mark[1]
      out.push(line)
      return
    }
    if (index === lines.length - 1 && PARTIAL_MARKER.test(line)) return
    const kept = withoutComments(line)
    if (kept !== null) out.push(kept)
  })
  return out.join('\n').trimEnd()
}
