// The panel's two command windows: one list and one detail. Another line or command replaces the content.
import { computed, shallowRef, watch, type Ref } from 'vue'
import {
  commandGroupView,
  commandRows,
  commandTotal,
  hasUnseenEnd,
  isFailedCommand,
  mergeCommands,
  mergeStoredCommands,
  type CommandGroup,
  type CommandRow,
} from './commandGroup'
import type { TimelineItem } from './timeline'
import type { CommandRequestActivity } from './types'

/** What a press in the list opens: the command, its number there and whether its error comes first. */
export interface CommandDetailRequest extends CommandRow {
  errorFirst: boolean
}

/** A group a window shows, with the chat's copies of its commands and the ones read for the run. */
interface ShownGroup {
  group: CommandGroup
  commands: CommandRequestActivity[]
  /** How many commands the last read left out; more than that are worth another read. */
  missing: number
  /** The read in flight. */
  read: number | null
  loadFailed: boolean
}

const missingOf = (shown: ShownGroup): number => commandTotal(shown.group, shown.commands) - shown.commands.length

export function useCommandWindows(chat: {
  id: () => string | null
  epoch: () => number
  timeline: Readonly<Ref<TimelineItem[]>>
  loadCommands?: (chatId: string, runId: string) => Promise<CommandRequestActivity[]>
}) {
  const list = shallowRef<{ groupId: string; requestVersion: number } | null>(null)
  const detail = shallowRef<(CommandDetailRequest & { groupId: string; requestVersion: number }) | null>(null)
  const shownGroups = shallowRef<ReadonlyMap<string, ShownGroup>>(new Map())
  let requests = 0
  let reads = 0

  function put(shown: ShownGroup): void {
    shownGroups.value = new Map(shownGroups.value).set(shown.group.id, shown)
  }
  function follow(group: CommandGroup): ShownGroup {
    const before = shownGroups.value.get(group.id) ?? { commands: [], missing: 0, read: null, loadFailed: false }
    const shown = { ...before, group, commands: mergeCommands(before.commands, group.commands) }
    put(shown)
    return shown
  }
  function dropClosed(): void {
    const open = [list.value?.groupId, detail.value?.groupId]
    shownGroups.value = new Map([...shownGroups.value].filter(([id]) => open.includes(id)))
  }

  /** Reads the run when the windows miss a command or the end of one; the activity read does not list those. */
  async function readRun(groupId: string): Promise<void> {
    const chatId = chat.id()
    const before = shownGroups.value.get(groupId)
    if (!chatId || !before?.group.runId || !chat.loadCommands || before.read !== null) return
    if (missingOf(before) <= 0 && !hasUnseenEnd(before.group, before.commands)) {
      if (before.loadFailed) put({ ...before, loadFailed: false })
      return
    }
    const read = ++reads
    put({ ...before, read, missing: missingOf(before), loadFailed: false })
    let stored: CommandRequestActivity[] | null = null
    try {
      stored = await chat.loadCommands(chatId, before.group.runId)
    } catch {
      // The list offers a retry.
    }
    const now = shownGroups.value.get(groupId)
    if (now?.read !== read) return
    if (!stored) {
      put({ ...now, read: null, loadFailed: true })
      return
    }
    const after = { ...now, read: null, commands: mergeCommands(mergeStoredCommands(now.commands, stored), now.group.commands) }
    put({ ...after, missing: missingOf(after) })
    // A command can have ended while the read was on its way.
    if (now.group !== before.group && hasUnseenEnd(after.group, after.commands)) void readRun(groupId)
  }

  // The shown groups follow the chat. One the chat no longer holds has no open command there, so its commands have ended.
  const groups = computed(() => chat.timeline.value.flatMap((item) => (item.kind === 'commands' ? [item.activity] : [])))
  watch(groups, (now) => {
    for (const [id, before] of shownGroups.value) {
      const shown = follow(now.find((group) => group.id === id) ?? { ...before.group, commands: [] })
      if (missingOf(shown) > shown.missing || hasUnseenEnd(shown.group, shown.commands)) void readRun(id)
    }
  })

  const commandList = computed(() => {
    const shown = list.value && shownGroups.value.get(list.value.groupId)
    if (!list.value || !shown) return null
    const { group, commands, loadFailed } = shown
    const total = commandTotal(group, commands)
    // The server's count is newer while a command is missing or its end is still being read.
    const counted = commands.length >= total && !hasUnseenEnd(group, commands)
    return {
      groupId: group.id,
      rows: commandRows(commands, total),
      total,
      failed: counted ? commands.filter(isFailedCommand).length : commandGroupView(group, null).failed,
      loadFailed,
      requestVersion: list.value.requestVersion,
    }
  })
  const commandDetail = computed(() => {
    const request = detail.value
    const shown = request && shownGroups.value.get(request.groupId)
    if (!request || !shown) return request
    const row = commandRows(shown.commands, commandTotal(shown.group, shown.commands)).find(({ command }) => command.id === request.command.id)
    return { ...request, ...row }
  })

  function closeList(): void {
    list.value = null
    dropClosed()
  }
  function closeDetail(): void {
    detail.value = null
    dropClosed()
  }
  watch(chat.epoch, () => { closeList(); closeDetail() }, { flush: 'sync' })

  function openList(group: CommandGroup): void {
    if (!chat.id()) return
    follow(group)
    list.value = { groupId: group.id, requestVersion: ++requests }
    dropClosed()
    void readRun(group.id)
  }
  function retryList(): void {
    if (list.value) void readRun(list.value.groupId)
  }
  function openDetail(request: CommandDetailRequest): void {
    if (!list.value) return
    detail.value = { ...request, groupId: list.value.groupId, requestVersion: ++requests }
    dropClosed()
  }
  return { commandList, commandDetail, openList, retryList, closeList, openDetail, closeDetail }
}
