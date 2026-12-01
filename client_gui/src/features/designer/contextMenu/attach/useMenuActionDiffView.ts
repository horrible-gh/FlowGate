import { computed, type Ref, type ShallowRef } from 'vue'
import { diffRows, lineDiff, type DiffLine, type MenuActionDiff } from './menuActions'

export function useMenuActionDiffView(diff: ShallowRef<MenuActionDiff | null>, rowLimit: Ref<number>, t: (key: string) => string) {
  const diffUnavailable = computed(() => {
    const d = diff.value
    if (!d) return null
    if (d.old.binary || d.new.binary) return t('diff.binary')
    if (d.old.truncated || d.new.truncated) return t('diff.tooLarge')
    return null
  })
  const lines = computed(() => (diff.value && !diffUnavailable.value ? lineDiff(diff.value.old.content, diff.value.new.content) : []))
  const rows = computed(() => diffRows(lines.value))
  const shownRows = computed(() => rows.value.slice(0, rowLimit.value))
  const counts = computed(() => ({
    add: lines.value.filter((line) => line.kind === 'add').length,
    del: lines.value.filter((line) => line.kind === 'del').length,
  }))
  /** CRLF is named only when the changed lines end both ways (else every changed line of a CRLF file would say so). */
  const crlfShown = computed(() => {
    const ends = new Set(lines.value.filter((line) => line.kind !== 'context').map((line) => line.end))
    return ends.has('crlf') && (ends.has('lf') || ends.has('none'))
  })
  function endMark(line: DiffLine): string {
    if (line.kind === 'context') return ''
    if (line.end === 'none') return t('diff.noEol')
    return line.end === 'crlf' && crlfShown.value ? t('diff.crlf') : ''
  }

  return { diffUnavailable, lines, rows, shownRows, counts, crlfShown, endMark }
}
