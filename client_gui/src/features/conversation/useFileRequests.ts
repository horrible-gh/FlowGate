// The file requests of the open chat and their two windows: one list and one detail for both kinds.
import { computed, onScopeDispose, shallowRef, watch, type InjectionKey } from 'vue'
import { createFileRequestGroup, type FileRequestGroup } from './fileRequestGroup'
import { fileRequestKind } from './fileRequests'
import type { TimelineItem } from './timeline'
import type { FileRequestActivity, FileRequestServices } from './types'

// Events reach only the screens of the server process that sent them: while a bulk call goes on the chat is read again.
const POLL_MS = 5000

export function useFileRequests(chat: {
  timeline: () => readonly TimelineItem[]
  epoch: () => number
  services: () => FileRequestServices
  refresh: () => unknown
  /** Reads again after a decision; a read that began before its answer is not used. */
  reread: () => unknown
}) {
  const groups = shallowRef<ReadonlyMap<string, FileRequestGroup>>(new Map())
  const list = shallowRef<{ group: FileRequestGroup; requestVersion: number } | null>(null)
  const detail = shallowRef<{ group: FileRequestGroup; requestId: string; requestVersion: number } | null>(null)
  let presses = 0

  function openDetail(groupId: string, requestId: string): void {
    const group = groups.value.get(groupId)
    if (!group) return
    const before = detail.value
    if (before && (before.group !== group || before.requestId !== requestId)) before.group.leave('detail')
    detail.value = { group, requestId, requestVersion: ++presses }
  }
  function openList(group: FileRequestGroup): void {
    if (list.value && list.value.group !== group) list.value.group.leave('list')
    list.value = { group, requestVersion: ++presses }
  }
  function closeList(): void {
    list.value?.group.leave('list')
    list.value = null
  }
  function closeDetail(): void {
    detail.value?.group.leave('detail')
    detail.value = null
  }

  function create(activity: FileRequestActivity): FileRequestGroup {
    const group: FileRequestGroup = createFileRequestGroup(activity, {
      service: () => chat.services()[fileRequestKind(activity)] ?? null,
      // A call that ends after the chat was left has nothing to read again.
      reread: () => (groups.value.get(activity.id) === group ? chat.reread() : undefined),
      openDetail: (requestId) => {
        if (groups.value.get(activity.id) === group) openDetail(activity.id, requestId)
      },
    })
    return group
  }

  const activities = computed(() =>
    chat.timeline().flatMap((item) => (item.kind === 'attachments' || item.kind === 'evidence_deletes' ? [item.activity] : [])))
  watch(activities, (now) => {
    const next = new Map<string, FileRequestGroup>()
    for (const shown of [list.value?.group, detail.value?.group]) if (shown) next.set(shown.id, shown)
    for (const activity of now) {
      const group = groups.value.get(activity.id)
      group?.follow(activity)
      next.set(activity.id, group ?? create(activity))
    }
    groups.value = next
  }, { immediate: true })

  watch(chat.epoch, () => {
    closeList()
    closeDetail()
    for (const group of groups.value.values()) group.closeQuestion()
    groups.value = new Map()
  }, { flush: 'sync' })

  let poll: ReturnType<typeof setInterval> | null = null
  function stopPoll(): void {
    if (poll !== null) clearInterval(poll)
    poll = null
  }
  watch(() => [...groups.value.values()].some((group) => group.running), (running) => {
    stopPoll()
    if (running) poll = setInterval(() => void chat.refresh(), POLL_MS)
  }, { immediate: true })
  onScopeDispose(() => {
    stopPoll()
    for (const group of groups.value.values()) group.closeQuestion()
  })

  const detailView = computed(() => {
    const shown = detail.value
    const request = shown?.group.requests.find(({ id }) => id === shown.requestId)
    return shown && request ? { ...shown, request } : null
  })

  return { groupOf: (activity: FileRequestActivity) => groups.value.get(activity.id), list, detail: detailView, openList, openDetail, closeList, closeDetail }
}

export type FileRequests = ReturnType<typeof useFileRequests>

/** The panel's file requests, for the timeline inside it. */
export const FILE_REQUESTS: InjectionKey<FileRequests> = Symbol('fg.conversation.fileRequests')
