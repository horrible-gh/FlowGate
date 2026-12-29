import { computed, effectScope, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { AUTH_SESSION_ENDED_EVENT } from '@shared/authSessionSignal'
import { useCurrentUser } from '@/core/auth/currentUser'
import { getProjectCommitMessage, updateProjectCommitMessage } from '../api'
import type { CommitMessageMode, ProjectCommitMessage } from '../types'
import { hasToken, STALE, useLiveRequests } from './useLiveRequests'
import { readErrorOf, type ReadError } from './useProjectList'

/** The longest style, counted in characters as the server counts it. */
export const COMMIT_STYLE_MAX = 1000

// Both outlive the card. A project's saves go one after another, and a card opened again reads after them.
const saves = new Map<string, Promise<unknown>>()
// Text the server did not get before its card went away (over the limit, or refused), by person and project.
const unsent = new Map<string, string>()
// How many saves were asked for so far. A read during which it moved may have the values from before a save.
let asked = 0

// The signed-in session, as a number: it moves on when the session ends or another person is signed in. A renewed
// token is the same session.
let session = 0
let sessionWatched = false

function sessionNow(): number {
  if (!sessionWatched) {
    sessionWatched = true
    const next = () => {
      session += 1
    }
    const { user } = useCurrentUser()
    effectScope(true).run(() => watch(() => user.value?.username, next, { flush: 'sync' }))
    window.addEventListener(AUTH_SESSION_ENDED_EVENT, next)
  }
  return session
}

function inOrder<T>(projectId: string, task: () => Promise<T>): Promise<T> {
  asked += 1
  const before = saves.get(projectId)
  const run = before ? before.catch(() => undefined).then(task) : task()
  saves.set(projectId, run)
  const done = () => {
    if (saves.get(projectId) === run) saves.delete(projectId)
  }
  run.then(done, done)
  return run
}

function toCommitMessage(body: unknown): ProjectCommitMessage | null {
  const b = body as { commit_message_mode?: unknown; commit_message_style?: unknown } | null
  if (!b || typeof b.commit_message_style !== 'string') return null
  if (b.commit_message_mode !== 'default' && b.commit_message_mode !== 'custom') return null
  return { commit_message_mode: b.commit_message_mode, commit_message_style: b.commit_message_style }
}

// One thing the person entered. Two entries of the same value are still two, so they are compared as objects (a
// shallowRef keeps them as they are): the answer to an earlier save says nothing about what was entered after it.
interface Entry<T> {
  readonly entered: T
}

/**
 * The commit message style of one project: GET /projects/{id}/settings, and a PATCH with the one changed field. The
 * project is the one the card was opened for, so nothing typed here can reach another project. A choice is saved at
 * once and the text when its box is left, or when the card goes away with text still in the box. A failed save shows
 * the saved value again and calls `onFailed`.
 */
export function useProjectCommitMessage(projectId: string, canEdit: () => boolean, onFailed: (message: string) => void) {
  const { t } = useI18n()
  const { user } = useCurrentUser()
  const keyNow = () => JSON.stringify([user.value?.username ?? '', projectId])

  const saved = ref<ProjectCommitMessage | null>(null)
  const loading = ref(false)
  const error = ref<ReadError | null>(null)
  /** The choice on its way to the server, and the typed text it does not have yet (null = none). */
  const picked = shallowRef<Entry<CommitMessageMode> | null>(null)
  const typed = shallowRef<Entry<string> | null>(null)
  /** The text of the last save, until that save is answered. */
  let sending: Entry<string> | null = null
  /** The text that was still in the box when the card went away. */
  let left: Entry<string> | null = null
  let reads = 0

  const mode = computed(() => picked.value?.entered ?? saved.value?.commit_message_mode ?? 'default')
  const style = computed(() => (canEdit() ? typed.value?.entered : null) ?? saved.value?.commit_message_style ?? '')
  const tooLong = computed(() => [...style.value].length > COMMIT_STYLE_MAX)

  // Registered before useLiveRequests, whose own hook ends the epoch and drops the typed text.
  onBeforeUnmount(() => {
    const text = typed.value
    left = text
    if (text === null || text === sending || !canEdit()) return
    if (tooLong.value) unsent.set(keyNow(), text.entered)
    else if (requests.begin() !== null) void send({ commit_message_style: text.entered }, text).catch(() => undefined)
  })

  const requests = useLiveRequests(() => {
    saved.value = null
    loading.value = false
    error.value = null
    picked.value = null
    typed.value = null
    sending = null
  })

  /** Puts a kept text back in the box, unless something newer is typed there. */
  function restore(): void {
    const key = keyNow()
    const kept = unsent.get(key)
    if (kept !== undefined) typed.value ??= { entered: kept }
    unsent.delete(key)
  }
  restore()

  /**
   * One save, after the earlier ones of the project. The API client signs a request with the token of the moment it
   * leaves, so a save whose session ended while it waited is not sent. The last text of a card that went away is kept
   * for its person when it did not get through; `text` is the entry a save of the text is for.
   */
  function send(patch: Partial<ProjectCommitMessage>, text: Entry<string> | null): Promise<unknown> {
    const key = keyNow()
    const mine = sessionNow()
    return inOrder(projectId, () => (mine === sessionNow() && hasToken()
      ? updateProjectCommitMessage(projectId, patch)
      : Promise.reject(STALE))).catch((err: unknown) => {
      if (left !== null && left === text) unsent.set(key, left.entered)
      throw err
    })
  }

  function accept(body: unknown): ProjectCommitMessage {
    const next = toCommitMessage(body)
    if (!next) throw new Error(t('gui.settings.projects.errors.bad_response'))
    saved.value = next
    return next
  }

  /**
   * Reads the values while no save of the project is out. The card can be changed meanwhile, so the answer, or the
   * failure, counts only when no save was asked for since the read left; otherwise the values are read again after that
   * save. Of two reads the later one counts.
   */
  async function load(): Promise<void> {
    const at = requests.begin()
    if (at === null) return
    const read = ++reads
    let since = asked
    const overtaken = () => read !== reads || since !== asked
    loading.value = true
    error.value = null
    try {
      for (let before = saves.get(projectId); before; before = saves.get(projectId)) {
        await requests.live(at, before.catch(() => undefined))
        // One of them may be the last text of the card shown before this one, refused only now.
        restore()
      }
      since = asked
      const body = await requests.live(at, getProjectCommitMessage(projectId))
      if (overtaken()) return
      const next = accept(body)
      if (typed.value?.entered === next.commit_message_style) typed.value = null
    } catch (err) {
      if (err === STALE || overtaken()) return
      saved.value = null
      error.value = readErrorOf(err)
    } finally {
      if (at === requests.current() && read === reads) {
        if (since === asked) loading.value = false
        else void load()
      }
    }
  }

  async function save(patch: Partial<ProjectCommitMessage>, text: Entry<string> | null, settled: () => void): Promise<void> {
    const at = requests.begin()
    if (at === null) return
    try {
      accept(await requests.live(at, send(patch, text)))
      settled()
    } catch (err) {
      if (at !== requests.current()) return
      settled()
      if (err !== STALE) onFailed(readErrorOf(err).message)
    }
  }

  function pick(next: CommitMessageMode): void {
    if (!canEdit() || next === mode.value) return
    const choice = { entered: next }
    picked.value = choice
    void save({ commit_message_mode: next }, null, () => {
      if (picked.value === choice) picked.value = null
    })
  }

  function type(text: string): void {
    typed.value = { entered: text }
  }

  function leaveBox(): void {
    const text = typed.value
    if (text === null || text === sending || tooLong.value || !canEdit()) return
    if (sending === null && text.entered === saved.value?.commit_message_style) {
      typed.value = null
      return
    }
    sending = text
    void save({ commit_message_style: text.entered }, text, () => {
      if (sending === text) sending = null
      if (typed.value === text) typed.value = null
    })
  }

  return { saved, loading, error, mode, style, tooLong, load, pick, type, leaveBox }
}
