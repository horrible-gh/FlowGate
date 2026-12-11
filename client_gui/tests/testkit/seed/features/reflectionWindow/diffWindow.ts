// Opens the File comparison window on a served file read and builds the texts it compares.
import { defineComponent, h } from 'vue'
import type { VueWrapper } from '@vue/test-utils'
import ReflectionDiffWindow from '@/features/reflectionWindow/ReflectionDiffWindow.vue'
import type { ReflectionDiffWin } from '@/features/reflectionWindow/reflectionWindows'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'

export const FILE_ROUTE = 'GET /api/v1/flows/:flow/nodes/:node/reflections/files/:file'

/** 400 lines; `changed` (1-based) lines get a new text, so each one apart from the others is its own change. */
export function texts(changed: readonly number[], total = 400): [string, string] {
  const before = Array.from({ length: total }, (_, index) => `line ${index + 1}`)
  const after = before.map((line, index) => (changed.includes(index + 1) ? `${line} changed` : line))
  return [before.join('\n'), after.join('\n')]
}

export const THIRTEEN = [179, 190, 201, 212, 223, 234, 245, 256, 267, 278, 289, 300, 380]

/** One side of the file as the server sends it. */
export const side = (text: string | null, exists = true) => ({ exists, size: text?.length ?? null, text, truncated: false })

// The window shell is replaced by a plain box that draws the header and the body.
const ShellStub = defineComponent({
  render() {
    return h('div', [this.$slots.header?.(), this.$slots.default?.()])
  },
})

const WINDOW: ReflectionDiffWin = {
  key: 'w',
  card: { flowId: 'f', nodeKey: 'n', title: 'c' },
  minimized: false,
  x: 0,
  y: 0,
  raise: 0,
  file: { fileId: 1, path: 'WorkspaceDetailView.vue', changeType: 'M', commitShort: 'abc1234' },
}

/** Serve a modified file with the given texts (`null` = the side does not exist), open the window on it and wait for the read. */
export async function openDiff(before: string | null, after: string | null, extra: Record<string, unknown> = {}): Promise<VueWrapper> {
  apiFake.on(FILE_ROUTE, apiFake.ok({
    file: {
      file_id: 1,
      path: 'WorkspaceDetailView.vue',
      change_type: 'M',
      is_binary: false,
      commit_sha: null,
      commit_kind: 'work',
      before: side(before, before !== null),
      after: side(after, after !== null),
      ...extra,
    },
  }))
  const { wrapper } = await mountApp(ReflectionDiffWindow, { props: { win: WINDOW }, stubs: { ModelessShell: ShellStub } })
  await settle(2)
  return wrapper
}

export const positionOf = (wrapper: VueWrapper) => wrapper.get('[data-test="reflection-diff-position"]').text()

export const currentNumbers = (wrapper: VueWrapper, key: 'before' | 'after' = 'before') =>
  wrapper.get(`[data-side="${key}"]`).findAll('.is-current .reflection-diff-no').map((element) => element.text())
