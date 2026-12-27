import { computed, inject, nextTick, onScopeDispose, ref, watch, type Ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { designerHidden, isPaneSwitch } from '@/core/overlay/panes'
import { isDefaultCardTitle } from '../cardDefaultTitle'
import { INSPECTOR_HOST } from './inspectorHost'
import { NODE_TITLE_MAX_CHARS, checkNodeTitle, type InspectorTarget, type NodeTitleSaveOutcome } from './inspectorTarget'

// The card title edit of the Inspector header (B1, see the head of InspectorHeader.vue).
export function useInspectorTitleEdit(getTarget: () => InspectorTarget, kindLabelKey: Readonly<Ref<string>>) {
  const { t, te } = useI18n()
  const host = inject(INSPECTOR_HOST, null)

  /** Default titles are hidden in every locale; their ✎ entry stays visible, including when locked. */
  const titleRepeatsKind = computed(() => getTarget().nodeType !== 'gate' && isDefaultCardTitle(getTarget().title, kindLabelKey.value))
  const titleEditable = computed(() => getTarget().canEditTitle === true && !!host?.saveTitle)
  const titleEditTooltip = computed(() => {
    if (titleEditable.value) return t('gui.designer.nodeTitle.edit')
    if (getTarget().titleLock === 'running') return t('gui.designer.nodeTitle.locked')
    if (getTarget().readOnly === 'conflict') return t('gui.designer.inspector.header.read_only_conflict')
    if (getTarget().readOnly === 'revision') return t('gui.designer.inspector.header.read_only_revision')
    return t('gui.designer.inspector.header.read_only')
  })

  const editing = ref(false)
  const draft = ref('')
  const saving = ref(false)
  const composing = ref(false)
  /** Why the title was refused (the input stays), or null. */
  const error = ref<string | null>(null)
  /** The lock note left once the edit closed because the card runs, or null. */
  const closedNote = ref<string | null>(null)
  const editorEl = ref<HTMLElement | null>(null)
  const inputEl = ref<HTMLInputElement | null>(null)
  /** The Flow and card the open edit was opened on: its save goes there, whatever is selected meanwhile. */
  let editFor: { readonly flowId: string; readonly nodeId: string } | null = null
  /** One per opening: an answer for an earlier opening is dropped. */
  let opening = 0
  let noteTimer: ReturnType<typeof setTimeout> | null = null

  const note = computed<{ tone: 'hint' | 'error' | 'notice'; text: string } | null>(() => {
    if (!editing.value) return closedNote.value ? { tone: 'notice', text: closedNote.value } : null
    if (error.value) return { tone: 'error', text: error.value }
    const { length } = checkNodeTitle(draft.value)
    const text = t('gui.designer.nodeTitle.length', { count: length, max: NODE_TITLE_MAX_CHARS })
    return { tone: length > NODE_TITLE_MAX_CHARS ? 'error' : 'hint', text }
  })

  function clearClosedNote() {
    if (noteTimer !== null) clearTimeout(noteTimer)
    noteTimer = null
    closedNote.value = null
  }

  function close(lockNote = false) {
    editing.value = false
    saving.value = false
    composing.value = false
    error.value = null
    editFor = null
    opening += 1
    document.removeEventListener('pointerdown', onOutsidePointer, true)
    if (!lockNote) return
    closedNote.value = t('gui.designer.nodeTitle.locked')
    noteTimer = setTimeout(clearClosedNote, 4000)
  }

  function openEdit() {
    if (!titleEditable.value || editing.value) return
    clearClosedNote()
    opening += 1
    editFor = { flowId: getTarget().flowId, nodeId: getTarget().nodeId }
    // The input starts from the title shown now; a newer title arriving meanwhile changes only what Esc keeps.
    draft.value = getTarget().title
    error.value = null
    editing.value = true
    document.addEventListener('pointerdown', onOutsidePointer, true)
    void nextTick(() => {
      inputEl.value?.focus()
      inputEl.value?.select()
    })
  }

  function cancel() {
    if (editing.value && !saving.value) close()
  }

  /** A press elsewhere cancels (only Enter saves); not while the save is answered, nor on the way to another tab and back. */
  function onOutsidePointer(event: Event) {
    const target = event.target as Node | null
    if (designerHidden() || isPaneSwitch(target) || !editing.value || saving.value || (target && editorEl.value?.contains(target))) return
    close()
  }

  /** A refusal in the screen's words: the code's own sentence, else the server's, else a general one. */
  function refusalText(code: string | null, message: string): string {
    const key = `gui.designer.nodeTitle.error.${code}`
    if (code && te(key)) return t(key)
    return message || t('gui.designer.nodeTitle.failed')
  }

  async function save() {
    const at = editFor
    if (!editing.value || saving.value || composing.value || !at || !host?.saveTitle) return
    const check = checkNodeTitle(draft.value)
    if (check.refusal) {
      error.value = t(`gui.designer.nodeTitle.error.${check.refusal}`)
      return
    }
    const asked = opening
    saving.value = true
    error.value = null
    let outcome: NodeTitleSaveOutcome
    try {
      outcome = await host.saveTitle(at.flowId, at.nodeId, draft.value)
    } catch {
      outcome = { ok: false, code: null, message: '' }
    }
    // Closed meanwhile (cancelled, another card selected, the card started running): the answer is not this edit's.
    if (asked !== opening || !editing.value) return
    saving.value = false
    if (outcome.ok) close()
    else if (outcome.code === 'node_title_locked') close(true)
    else {
      error.value = refusalText(outcome.code, outcome.message)
      void nextTick(() => inputEl.value?.focus())
    }
  }

  function onInputKeydown(event: KeyboardEvent) {
    // An IME composing (Korean, Japanese …): Enter / Esc only end the composition.
    if (event.isComposing || composing.value || event.keyCode === 229) return
    if (event.key === 'Enter') {
      event.preventDefault()
      event.stopPropagation()
      void save()
    } else if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      cancel()
    }
  }

  function onTitleKeydown(event: KeyboardEvent) {
    if (!titleEditable.value || (event.key !== 'Enter' && event.key !== 'F2')) return
    event.preventDefault()
    openEdit()
  }

  // Another card (or Flow) selected: an open edit closes and a lock note of the card before goes.
  watch(
    () => `${getTarget().flowId}\n${getTarget().nodeId}`,
    () => {
      if (editing.value) close()
      clearClosedNote()
    },
  )

  // The card starts running (or can no longer be edited) while its edit is open: the edit closes, nothing is saved.
  watch(titleEditable, (open) => {
    if (!open && editing.value) close(getTarget().titleLock === 'running')
  })

  onScopeDispose(() => {
    if (noteTimer !== null) clearTimeout(noteTimer)
    document.removeEventListener('pointerdown', onOutsidePointer, true)
  })

  return {
    titleRepeatsKind,
    titleEditable,
    titleEditTooltip,
    editing,
    draft,
    saving,
    composing,
    error,
    editorEl,
    inputEl,
    note,
    openEdit,
    onInputKeydown,
    onTitleKeydown,
  }
}
