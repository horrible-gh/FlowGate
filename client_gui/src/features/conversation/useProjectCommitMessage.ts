import { computed, effectScope, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useCurrentUser } from '@/core/auth/currentUser'
import { fetchProjectCommitMessage, saveProjectCommitMessage } from './api'
import type { CommitMessageMode, ProjectCommitMessage } from './types'

/** The longest style, counted in characters as the server counts it. */
export const COMMIT_STYLE_MAX = 1000

/** An answer of an ended epoch; the caller just stops. */
const STALE = Symbol('stale')

// Both outlive the row. A project's saves go one after another, and a row opened again reads after them.
const saves = new Map<string, Promise<unknown>>()
// Text the server did not get before its row went away (over the limit, or refused), by person and project.
const unsent = new Map<string, string>()
// How many saves were asked for so far. A read during which it moved may have the values from before a save.
let asked = 0

// The signed-in person's session, as a number: it moves on when the person signs out or another one signs in.
let session = 0
let sessionWatched = false

function sessionNow(): number {
  if (!sessionWatched) {
    sessionWatched = true
    const { user } = useCurrentUser()
    effectScope(true).run(() => watch(() => user.value?.username, () => {
      session += 1
    }, { flush: 'sync' }))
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

// One thing the person entered. Two entries of the same value are still two, so they are compared as objects (a
// shallowRef keeps them as they are): the answer to an earlier save says nothing about what was entered after it.
interface Entry<T> {
  readonly entered: T
}

/**
 * The commit message style of one project: GET /projects/{id}/settings, and a PATCH with the one changed field. The
 * project is the one the row was opened for, so nothing typed here can reach another project. A choice is saved at
 * once and the text when its box is left, or when the row goes away with text still in the box. A failed save shows
 * the saved value again and sets `saveFailed` until the next change.
 */
export function useProjectCommitMessage(projectId: string, canEdit: () => boolean) {
  const { user } = useCurrentUser()
  const keyNow = () => JSON.stringify([user.value?.username ?? '', projectId])

  const saved = ref<ProjectCommitMessage | null>(null)
  const loadFailed = ref(false)
  const saveFailed = ref(false)
  /** The choice on its way to the server, and the typed text it does not have yet (null = none). */
  const picked = shallowRef<Entry<CommitMessageMode> | null>(null)
  const typed = shallowRef<Entry<string> | null>(null)
  /** The text of the last save, until that save is answered. */
  let sending: Entry<string> | null = null
  /** The text that was still in the box when the row went away. */
  let left: Entry<string> | null = null
  let reads = 0
  // Every request belongs to the epoch it was sent in: the row going away or another person signing in ends it.
  let epoch = 0

  const mode = computed(() => picked.value?.entered ?? saved.value?.commit_message_mode ?? 'default')
  const style = computed(() => (canEdit() ? typed.value?.entered : null) ?? saved.value?.commit_message_style ?? '')
  const tooLong = computed(() => [...style.value].length > COMMIT_STYLE_MAX)

  function endEpoch(): void {
    epoch += 1
    saved.value = null
    loadFailed.value = false
    saveFailed.value = false
    picked.value = null
    typed.value = null
    sending = null
  }

  async function live<T>(at: number, request: Promise<T>): Promise<T> {
    try {
      const answer = await request
      if (at !== epoch) throw STALE
      return answer
    } catch (err) {
      throw at === epoch ? err : STALE
    }
  }

  onBeforeUnmount(() => {
    const text = typed.value
    left = text
    if (text !== null && text !== sending && canEdit()) {
      if (tooLong.value) unsent.set(keyNow(), text.entered)
      else void send({ commit_message_style: text.entered }, text).catch(() => undefined)
    }
    endEpoch()
  })

  watch(() => user.value?.username, (name) => {
    endEpoch()
    if (name) void load()
  }, { flush: 'sync' })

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
   * leaves, so a save whose session ended while it waited is not sent. The last text of a row that went away is kept
   * for its person when it did not get through; `text` is the entry a save of the text is for.
   */
  function send(patch: Partial<ProjectCommitMessage>, text: Entry<string> | null): Promise<ProjectCommitMessage> {
    const key = keyNow()
    const mine = sessionNow()
    return inOrder(projectId, () => (mine === sessionNow()
      ? saveProjectCommitMessage(projectId, patch)
      : Promise.reject(STALE))).catch((err: unknown) => {
      if (left !== null && left === text) unsent.set(key, left.entered)
      throw err
    })
  }

  /**
   * Reads the values while no save of the project is out. The row can be changed meanwhile, so the answer, or the
   * failure, counts only when no save was asked for since the read left; otherwise the values are read again after that
   * save. Of two reads the later one counts.
   */
  async function load(): Promise<void> {
    const at = epoch
    const read = ++reads
    let since = asked
    const overtaken = () => read !== reads || since !== asked
    loadFailed.value = false
    try {
      for (let before = saves.get(projectId); before; before = saves.get(projectId)) {
        await live(at, before.catch(() => undefined))
        // One of them may be the last text of the row shown before this one, refused only now.
        restore()
      }
      since = asked
      const next = await live(at, fetchProjectCommitMessage(projectId))
      if (overtaken()) return
      saved.value = next
      if (typed.value?.entered === next.commit_message_style) typed.value = null
    } catch (err) {
      if (err === STALE || overtaken()) return
      saved.value = null
      loadFailed.value = true
    } finally {
      if (at === epoch && read === reads && since !== asked) void load()
    }
  }

  async function save(patch: Partial<ProjectCommitMessage>, text: Entry<string> | null, settled: () => void): Promise<void> {
    const at = epoch
    saveFailed.value = false
    try {
      saved.value = await live(at, send(patch, text))
      settled()
    } catch (err) {
      if (at !== epoch) return
      settled()
      if (err !== STALE) saveFailed.value = true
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
    saveFailed.value = false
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

  return { saved, loadFailed, saveFailed, mode, style, tooLong, load, pick, type, leaveBox }
}
