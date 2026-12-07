/**
 * F148 — a Project root's ⋯ menu as the Designer really shows it: through the menu host
 * (`createDesignerMenuHost().open`), not only `projectTreeMenu`.
 *
 * Cause fixed here: the host filters every opened menu again with its own connected list, and `project.refresh` /
 * `project.close` (F148-5) were missing from it, so the root's ⋯ menu showed only "new Group".
 */
import { afterEach, describe, expect, it } from 'vitest'
import { projectTreeMenu } from '@/features/designer/contextMenu/projectTreeMenu'
import { createDesignerMenuHost } from '@/features/designer/contextMenu/host'
import type { MenuCommand } from '@/features/designer/contextMenu/types'

afterEach(() => { document.body.innerHTML = '' })

const CONNECTED: readonly MenuCommand[] = ['project.newGroup', 'project.refresh', 'project.close']

function openRootMenu(currentProject: boolean) {
  const model = projectTreeMenu({
    target: { kind: 'project', projectId: 'p', more: true },
    available: { currentProject, newGroupElsewhere: true },
    connected: CONNECTED,
  })
  const host = createDesignerMenuHost()
  const generation = host.open(model, { x: 10, y: 20 })
  expect(generation).not.toBeNull()
  const commands = host.current.value!.model.items
    .filter((item) => item.kind === 'action')
    .map((item) => (item as { command: string }).command)
  return { host, generation: generation!, commands }
}

describe('F148: a Project root ⋯ menu keeps refresh and close through the menu host', () => {
  it('shows new Group, refresh and close on the active Project root, and each can be chosen', () => {
    const { commands } = openRootMenu(true)
    expect(commands).toEqual(['project.newGroup', 'project.refresh', 'project.close'])
    const refresh = openRootMenu(true)
    expect(refresh.host.select('project.refresh', refresh.generation)?.command).toBe('project.refresh')
    const close = openRootMenu(true)
    expect(close.host.select('project.close', close.generation)?.command).toBe('project.close')
  })

  it('shows the same three on the root of another open Project', () => {
    const { host, generation, commands } = openRootMenu(false)
    expect(commands).toEqual(['project.newGroup', 'project.refresh', 'project.close'])
    expect(host.select('project.close', generation)?.command).toBe('project.close')
  })
})
