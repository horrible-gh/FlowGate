// the long texts pasted into the composer, per draft owner (a chat, or a new-chat draft), like its images
// (composerImages.ts): pasted → uploaded at once as a temp text file of the Flow → sent as `texts: [text_id…]`.
//
// Shown to the user as chips above the input. `making`: uploading, or a restored one being confirmed. `ready`: goes
// out with the message. `failed`: no file yet, with a retry. `big`: the server refused it as over its size limit. Anything
// but `ready` holds the send. The pasted text stays in memory for as long as its chip is there, and in this browser's
// IndexedDB until the server has the file, so a reload loses neither a failed nor a too large one.
import { computed, ref } from 'vue'
import { ConversationRequestError, deleteMessageText, fetchMessageText, messageTextUrl, uploadMessageText } from './api'
import { draftKey, dropDraftTexts, loadDraftTexts, saveDraftTexts, type DraftOwner } from './drafts'
import { dropDraftText, keepDraftText, readDraftText } from './draftTextStore'
import { measureText, textBytes } from './messageTexts'
import type { TurnText } from './types'

export type ComposerTextStatus = 'making' | 'ready' | 'failed' | 'big'

export interface ComposerText extends TurnText {
  localId: string
  status: ComposerTextStatus
  /** Empty until the server keeps the file. */
  textId: string
}

let counter = 0
// Also the text's key in IndexedDB, which every tab of the browser shares.
const newLocalId = () => `txt-${Date.now().toString(36)}-${(counter += 1)}-${Math.random().toString(36).slice(2, 10)}`

export function createComposerTexts(visibleOwner: () => DraftOwner | null) {
  const lists = ref<Record<string, ComposerText[]>>({})
  const owners = new Map<string, DraftOwner>()
  /** The pasted text of each chip, exactly as it came. */
  const sources = new Map<string, string>()
  /** The chips whose text IndexedDB holds. */
  const kept = new Set<string>()
  /** The chip that could not be opened into the input (the message would be too long). */
  const refused = ref(false)
  let disposed = false

  const listOf = (key: string): ComposerText[] => lists.value[key] ?? []
  const shown = (key: string, localId: string) => listOf(key).some((text) => text.localId === localId)

  function persist(key: string): void {
    const owner = owners.get(key)
    if (!owner) return
    saveDraftTexts(owner, listOf(key).map(({ localId, status, ...text }) => ({
      ...text, ...(status === 'big' ? { big: true } : {}),
      // A text the server does not keep yet exists only here.
      ...(text.textId ? {} : { keptAs: localId, ...(kept.has(localId) ? {} : { text: sources.get(localId) }) }),
    })))
  }

  /** Puts a text the server does not have into IndexedDB; from then on the draft itself no longer carries it. */
  async function keepSource(key: string, localId: string, source: string): Promise<void> {
    if (!await keepDraftText(localId, source)) return
    // Uploaded or taken out meanwhile: `forget` was called before the text was in.
    if (listOf(key).find((text) => text.localId === localId)?.textId !== '') {
      void dropDraftText(localId)
      return
    }
    kept.add(localId)
    if (!disposed) persist(key)
  }

  function forget(localId: string): void {
    if (kept.delete(localId)) void dropDraftText(localId)
  }

  /** The text of a chip as this browser has it. */
  async function sourceOf(localId: string): Promise<string | undefined> {
    const source = sources.get(localId) ?? await readDraftText(localId)
    if (source !== undefined) sources.set(localId, source)
    return source
  }

  function show(key: string, list: ComposerText[]): void {
    lists.value = { ...lists.value, [key]: list }
  }

  function setList(key: string, list: ComposerText[]): void {
    show(key, list)
    persist(key)
  }

  function patch(key: string, localId: string, change: Partial<ComposerText>): void {
    if (shown(key, localId)) setList(key, listOf(key).map((text) => text.localId === localId ? { ...text, ...change } : text))
  }

  const visibleKey = () => {
    const owner = visibleOwner()
    return owner ? draftKey(owner) : null
  }
  /** The chips of the owner on screen, in paste order. */
  const texts = computed<ComposerText[]>(() => {
    const key = visibleKey()
    return key ? listOf(key) : []
  })
  const blocked = computed(() => texts.value.some((text) => text.status !== 'ready'))
  const ready = computed<TurnText[]>(() => texts.value.flatMap(({ localId: _id, status, ...text }) => status === 'ready' ? [text] : []))

  function add(source: string): void {
    const owner = visibleOwner()
    if (!owner || disposed) return
    const key = draftKey(owner)
    owners.set(key, owner)
    refused.value = false
    const entry: ComposerText = { localId: newLocalId(), status: 'making', textId: '', name: '', url: '', size: textBytes(source), ...measureText(source) }
    sources.set(entry.localId, source)
    setList(key, [...listOf(key), entry])
    void keepSource(key, entry.localId, source)
    void upload(key, owner.groupId, entry.localId)
  }

  async function upload(key: string, flowId: string, localId: string): Promise<void> {
    const source = await sourceOf(localId)
    if (disposed) return
    if (source === undefined) {
      patch(key, localId, { status: 'failed' })
      return
    }
    try {
      const { textId, url } = await uploadMessageText(flowId, source)
      if (disposed) return
      // Taken out while it was uploading: the temp file is not wanted.
      if (!shown(key, localId)) void deleteMessageText(flowId, textId).catch(() => undefined)
      else {
        patch(key, localId, { status: 'ready', textId, url })
        forget(localId)
      }
    } catch (error) {
      if (disposed) return
      patch(key, localId, { status: error instanceof ConversationRequestError && error.status === 413 ? 'big' : 'failed' })
    }
  }

  /** Reads the owner's texts from its draft when that owner is shown and this window holds none of its texts. */
  function restore(owner: DraftOwner | null): void {
    if (!owner || disposed) return
    const key = draftKey(owner)
    owners.set(key, owner)
    if (listOf(key).length) return
    const stored = loadDraftTexts(owner)
    if (!stored.length) return
    const entries = stored.map(({ big, keptAs, text: source, ...text }): ComposerText => {
      const localId = keptAs ?? newLocalId()
      if (source !== undefined) sources.set(localId, source)
      else if (keptAs) kept.add(localId)
      return { ...text, localId, status: big ? 'big' : 'making' }
    })
    setList(key, entries)
    for (const entry of entries) {
      const source = sources.get(entry.localId)
      if (!entry.textId && source !== undefined) void keepSource(key, entry.localId, source)
      if (entry.status === 'making') void (entry.textId ? check(key, owner.groupId, entry) : upload(key, owner.groupId, entry.localId))
    }
  }

  /** A restored file goes out only once the server showed that it still has it (it keeps unsent ones for 24 hours). */
  async function check(key: string, flowId: string, entry: ComposerText): Promise<void> {
    try {
      const source = await fetchMessageText(messageTextUrl(flowId, entry.textId))
      if (disposed || !shown(key, entry.localId)) return
      sources.set(entry.localId, source)
      patch(key, entry.localId, { status: 'ready' })
    } catch {
      if (!disposed) patch(key, entry.localId, { status: 'failed' })
    }
  }

  function retry(localId: string): void {
    const owner = visibleOwner()
    const current = texts.value.find((text) => text.localId === localId)
    if (!owner || current?.status !== 'failed') return
    const key = draftKey(owner)
    refused.value = false
    patch(key, localId, { status: 'making' })
    if (current.textId && !sources.has(localId)) void check(key, owner.groupId, current)
    else void upload(key, owner.groupId, localId)
  }

  /** `keep`: ids a message not stored yet still carries; those are not deleted on the server. */
  function remove(localId: string, keep: readonly string[] = []): void {
    const owner = visibleOwner()
    const current = texts.value.find((text) => text.localId === localId)
    if (!owner || !current) return
    const key = draftKey(owner)
    refused.value = false
    sources.delete(localId)
    setList(key, listOf(key).filter((text) => text.localId !== localId))
    forget(localId)
    // A failed delete only leaves the file to the 24 hour clean-up.
    if (current.textId && !keep.includes(current.textId)) void deleteMessageText(owner.groupId, current.textId).catch(() => undefined)
  }

  /** The pasted text of a chip, for the full view and for opening it into the input. */
  async function read(localId: string): Promise<string> {
    const url = texts.value.find((text) => text.localId === localId)?.url
    const source = url ? sources.get(localId) : await sourceOf(localId)
    if (source !== undefined) return source
    if (!url) throw new Error('no_text')
    return fetchMessageText(url)
  }

  /** A first message's draft becomes the chat it created: its chips move there and leave the new-chat draft. */
  function transfer(from: DraftOwner, to: DraftOwner): void {
    const fromKey = draftKey(from)
    const toKey = draftKey(to)
    owners.set(toKey, to)
    if (fromKey === toKey || !lists.value[fromKey] || lists.value[toKey]) return
    const moved = listOf(fromKey)
    setList(toKey, [...moved])
    show(fromKey, [])
    dropDraftTexts(from, moved.map((text) => text.textId || text.localId))
    // One still on its way (a voice message made the chat) is asked for again under the chat's key.
    for (const text of moved) if (text.status === 'making') void (text.textId ? check(toKey, to.groupId, text) : upload(toKey, to.groupId, text.localId))
  }

  /**
   * A stored message carries these files: they are linked to it and no other message may take them, so they leave the
   * composer (not deleted), whichever draft of this window they are in, or only the drafts given. Another window's chips
   * stay in the stored drafts. Whether any left the composer.
   */
  function sent(ids: readonly string[], from: Iterable<DraftOwner> = owners.values()): boolean {
    if (!ids.length) return false
    let left = false
    for (const owner of from) {
      const key = draftKey(owner)
      dropDraftTexts(owner, ids)
      if (!listOf(key).some((text) => ids.includes(text.textId))) continue
      left = true
      show(key, listOf(key).filter((text) => !ids.includes(text.textId)))
    }
    return left
  }

  return { texts, blocked, ready, refused, restore, add, retry, remove, read, transfer, sent, dispose: () => { disposed = true } }
}
