// Mounting the Designer shell for the entry specs: with the one-shot "open" signal of the Project dialog raised before the shell exists,
// a second entry on the same store, and the list of reads that are not the shell's own entry reads.
import { mount, type VueWrapper } from '@vue/test-utils'
import { getActivePinia } from 'pinia'
import { defineComponent, h } from 'vue'
import i18n from '@shared/i18n'
import { DesignerShell } from '@/features/designer'
import { useProjectStore } from '@/features/project'
import { mountApp } from '@testkit/mount/mountApp'
import type { RecordedRequest } from '@testkit/network/apiFake'
import { shellProject } from '@testkit/seed/features/designer/shell/designerShellScreen'
import { settle } from '@testkit/time/settle'

/**
 * Mount the real shell. `projectId` is the current project before the shell exists (`null`: none was opened);
 * `explicitOpen` raises the project dialog's one-shot open signal for that project first.
 */
export async function mountShellEntry(projectId: string | null = 'p', explicitOpen: string | null = null): Promise<VueWrapper> {
  const Host = defineComponent({
    setup() {
      const store = useProjectStore()
      if (projectId) store.setCurrentProject(shellProject(projectId, projectId === 'p' ? 'Alpha' : 'Beta'))
      if (explicitOpen) store.requestExplicitOpen(explicitOpen)
      return () => h(DesignerShell)
    },
  })
  const { wrapper } = await mountApp(Host)
  await settle(6)
  return wrapper
}

/** Leave the shell and enter it again on the same store, as a later sidebar or card entry would. */
export async function remountShell(previous: VueWrapper): Promise<VueWrapper> {
  previous.unmount()
  const pinia = getActivePinia()
  if (!pinia) throw new Error('no store to enter the shell on')
  const wrapper = mount(DesignerShell, { attachTo: document.body, global: { plugins: [i18n, pinia] } })
  await settle(6)
  return wrapper
}

// Reads the shell makes on entry before any Flow is open: the project tree and the header's badge reads (active runs, AI
// activity, open questions, saved settings), the activity read behind the tree's marks, and the permission reads that every
// project on show starts.
const ENTRY_READS: readonly RegExp[] = [
  /\/groups\/tree$/,
  /^\/api\/v1\/ai-invoke\/active-all$/,
  /^\/api\/v1\/ai-invoke\/flow-activity$/,
  /^\/api\/v1\/ai-invoke\/project-activity$/,
  /^\/api\/v1\/q$/,
  /^\/api\/v1\/notifications$/,
  /^\/api\/v1\/me\/ui-settings$/,
  /\/capabilities$/,
  /^\/api\/v1\/projects$/,
  /^\/api\/v1\/workspaces$/,
  /^\/auth\/me$/,
]

/** The paths of the reads in `requests` that are neither a tree read, a badge read nor a permission read (Git, Conversation, a Flow ...). */
export function workReads(requests: readonly RecordedRequest[]): string[] {
  return requests
    .filter((request) => request.method === 'GET')
    .map((request) => request.path)
    .filter((path) => !ENTRY_READS.some((pattern) => pattern.test(path)))
}
