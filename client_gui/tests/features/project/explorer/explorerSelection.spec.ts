import { beforeEach, describe, expect, it } from 'vitest'
import {
  clickRow, doubleClickRow, expandGroup, labels, line, mountExplorer, mouse, row, serveTree,
} from '@testkit/seed/features/project/explorer/explorerTree'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

beforeEach(() => {
  serveTree()
})

describe('ProjectExplorer — selection vs activation', () => {
  it('single click selects a Flow; double click keeps the selection and adds activate', async () => {
    const w = await mountExplorer()
    await expandGroup(w, 'UI 개선')
    const canvas = { projectId: 'p', groupId: 'module:p:ui', flowId: 'p.ui.0002', flowName: 'Canvas' }
    const designer = { projectId: 'p', groupId: 'module:p:ui', flowId: 'p.ui.0001', flowName: 'Designer v0.2' }

    // A single click selects at once — no waiting for a double-click window.
    await mouse(w, 'Canvas', 'click', 1)
    expect(w.emitted('select-flow')).toEqual([[canvas]])
    expect(w.emitted('activate-flow')).toBeUndefined()
    expect(row(w, 'Canvas').attributes('aria-selected')).toBe('true')
    expect(row(w, 'Canvas').find('.explorer-row').classes()).not.toContain('is-active')

    // A real double click (click 1, click 2, dblclick): the first click selects, the second
    // click adds nothing, dblclick adds activate. Select comes before activate.
    await doubleClickRow(w, 'Designer v0.2')
    expect(w.emitted('select-flow')).toEqual([[canvas], [designer]])
    expect(w.emitted('activate-flow')).toEqual([[designer]])
    expect(row(w, 'Designer v0.2').attributes('aria-selected')).toBe('true')
    expect(row(w, 'Canvas').attributes('aria-selected')).toBe('false')
    // Still not "active" until the Designer says so.
    expect(row(w, 'Designer v0.2').attributes('aria-current')).toBeUndefined()

    await w.setProps({ activeFlowId: 'p.ui.0001' })
    expect(row(w, 'Designer v0.2').attributes('aria-current')).toBe('true')
    // The active Flow is shown by row styling only — no "열림" badge/text.
    expect(row(w, 'Designer v0.2').find('.explorer-row').classes()).toContain('is-active')
    expect(row(w, 'Designer v0.2').find('.ui-badge').exists()).toBe(false)
    expect(row(w, 'Designer v0.2').get('[data-test="project-explorer-label"]').text()).toBe('Designer v0.2')
    expect(row(w, 'Designer v0.2').get('[data-test="project-explorer-flow-number"]').text()).toBe('F1')

    // Selecting another Flow moves selection but leaves the active Flow alone.
    await clickRow(w, 'Canvas')
    expect(row(w, 'Canvas').attributes('aria-selected')).toBe('true')
    expect(row(w, 'Designer v0.2').attributes('aria-selected')).toBe('false')
    expect(row(w, 'Designer v0.2').attributes('aria-current')).toBe('true')
  })

  it('marks the selected line and the open lines apart, and both on one line when the open Flow is selected', async () => {
    const w = await mountExplorer({ projectId: 'p', projectIds: ['p'], activeFlowId: 'p.ui.0001' })
    await expandGroup(w, 'UI 개선')
    const states = (classes: string[]) => classes.filter((name) => name === 'is-selected' || name === 'is-active').sort()
    const project = () => states(w.get('[data-test="project-explorer-project"] .explorer-row').classes())

    await clickRow(w, 'Canvas')
    expect(states(line(w, 'Canvas').classes())).toEqual(['is-selected'])
    expect(states(line(w, 'Designer v0.2').classes())).toEqual(['is-active'])
    expect(project()).toEqual(['is-active'])

    await clickRow(w, 'Designer v0.2')
    expect(states(line(w, 'Designer v0.2').classes())).toEqual(['is-active', 'is-selected'])
    expect(states(line(w, 'Canvas').classes())).toEqual([])
    expect(project()).toEqual(['is-active'])
  })

  it('reports Group selection with the Group id', async () => {
    const w = await mountExplorer()
    await mouse(w, 'core', 'click', 1)
    expect(w.emitted('select-group')).toEqual([[{ projectId: 'p', groupId: 'module:p:core' }]])
    expect(row(w, 'core').attributes('aria-selected')).toBe('true')
    // A single click selects and opens the Group.
    expect(row(w, 'core').attributes('aria-expanded')).toBe('true')

    // A double click on a Group selects it (first click only) and toggles it exactly once.
    await doubleClickRow(w, 'UI 개선')
    expect(row(w, 'UI 개선').attributes('aria-expanded')).toBe('true')
    expect(row(w, 'UI 개선').attributes('aria-selected')).toBe('true')
    expect(w.emitted('select-group')).toEqual([
      [{ projectId: 'p', groupId: 'module:p:core' }],
      [{ projectId: 'p', groupId: 'module:p:ui' }],
    ])
    // Neither a Group click nor a Group double click opens a Flow.
    expect(w.emitted('activate-flow')).toBeUndefined()
  })

  it('one click opens/closes a Project or Group; a real double click toggles once', async () => {
    const w = await mountExplorer()
    const expanded = (label: string) => row(w, label).attributes('aria-expanded')

    // Group: click 1 opens, the second click and dblclick of the same double click add nothing.
    await mouse(w, 'UI 개선', 'click', 1)
    expect(expanded('UI 개선')).toBe('true')
    await mouse(w, 'UI 개선', 'click', 2)
    expect(expanded('UI 개선')).toBe('true')
    await mouse(w, 'UI 개선', 'dblclick', 2)
    await settle(3)
    expect(expanded('UI 개선')).toBe('true')
    expect(labels(w, 'flow')).toEqual(['Designer v0.2', 'Canvas'])
    // Another single click closes it; a full double click opens it again (once).
    await clickRow(w, 'UI 개선')
    expect(expanded('UI 개선')).toBe('false')
    await doubleClickRow(w, 'UI 개선')
    expect(expanded('UI 개선')).toBe('true')

    // Project root (open by default): one click closes it, one click opens it again.
    await clickRow(w, 'Alpha')
    expect(expanded('Alpha')).toBe('false')
    expect(labels(w, 'group')).toEqual([])
    expect(row(w, 'Alpha').attributes('aria-selected')).toBe('true')
    await doubleClickRow(w, 'Alpha')
    expect(expanded('Alpha')).toBe('true')
    expect(labels(w, 'group')).toEqual(['UI 개선', 'core', 'Empty group'])
    expect(row(w, 'Alpha').attributes('aria-selected')).toBe('true')

    // A Flow click inside the Group never toggles its Group or Project.
    await clickRow(w, 'Canvas')
    await doubleClickRow(w, 'Designer v0.2')
    expect(expanded('UI 개선')).toBe('true')
    expect(expanded('Alpha')).toBe('true')
    expect(w.emitted('activate-flow')).toEqual([[{ projectId: 'p', groupId: 'module:p:ui', flowId: 'p.ui.0001', flowName: 'Designer v0.2' }]])
  })

  it('the caret toggles once without a row click; a right click neither selects nor toggles', async () => {
    const w = await mountExplorer()
    const caret = () => row(w, 'core').find('[data-test="project-explorer-caret"]')
    await caret().trigger('click')
    expect(row(w, 'core').attributes('aria-expanded')).toBe('true')
    // The caret stops its click: the row's own click (select + toggle) does not run as well.
    expect(row(w, 'core').attributes('aria-selected')).toBe('false')
    expect(w.emitted('select-group')).toBeUndefined()
    await caret().trigger('click')
    expect(row(w, 'core').attributes('aria-expanded')).toBe('false')

    line(w, 'UI 개선').element.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, button: 2 }))
    await settle(3)
    expect(row(w, 'UI 개선').attributes('aria-expanded')).toBe('false')
    expect(row(w, 'UI 개선').attributes('aria-selected')).toBe('false')
    expect(w.emitted('select-group')).toBeUndefined()
  })

  it('a Flow single click selects without opening; a real double click opens it once', async () => {
    const w = await mountExplorer()
    await expandGroup(w, 'UI 개선')
    const canvas = { projectId: 'p', groupId: 'module:p:ui', flowId: 'p.ui.0002', flowName: 'Canvas' }
    await mouse(w, 'Canvas', 'click', 1)
    await settle(3)
    expect(w.emitted('select-flow')).toEqual([[canvas]])
    expect(w.emitted('activate-flow')).toBeUndefined()
    await mouse(w, 'Canvas', 'click', 2)
    expect(w.emitted('activate-flow')).toBeUndefined()
    await mouse(w, 'Canvas', 'dblclick', 2)
    await settle(3)
    expect(w.emitted('select-flow')).toEqual([[canvas]])
    expect(w.emitted('activate-flow')).toEqual([[canvas]])
  })

  it('a slow double click (gap longer than 500ms) gives the same select + activate', async () => {
    const clock = fakeClock()
    const w = await mountExplorer()
    await expandGroup(w, 'UI 개선')
    const canvas = { projectId: 'p', groupId: 'module:p:ui', flowId: 'p.ui.0002', flowName: 'Canvas' }

    await mouse(w, 'Canvas', 'click', 1)
    await clock.advance(800)
    await mouse(w, 'Canvas', 'click', 2)
    await mouse(w, 'Canvas', 'dblclick', 2)
    await settle(3)
    expect(w.emitted('select-flow')).toEqual([[canvas]])
    expect(w.emitted('activate-flow')).toEqual([[canvas]])
    expect(row(w, 'Canvas').attributes('aria-selected')).toBe('true')
  })

  it('supports keyboard expand/collapse, row navigation and Enter activation', async () => {
    const w = await mountExplorer()
    const group = row(w, 'UI 개선')
    ;(group.element as HTMLElement).focus()
    await group.trigger('keydown', { key: 'ArrowRight' })
    expect(row(w, 'UI 개선').attributes('aria-expanded')).toBe('true')

    await row(w, 'UI 개선').trigger('keydown', { key: 'ArrowDown' })
    expect(document.activeElement).toBe(row(w, 'Designer v0.2').element)

    await row(w, 'Designer v0.2').trigger('keydown', { key: ' ' })
    expect(w.emitted('select-flow')?.[0]?.[0]).toMatchObject({ flowId: 'p.ui.0001' })
    await row(w, 'Designer v0.2').trigger('keydown', { key: 'Enter' })
    expect(w.emitted('activate-flow')?.[0]?.[0]).toMatchObject({ flowId: 'p.ui.0001' })

    // Left on a Flow moves focus to its Group; Left again collapses it.
    await row(w, 'Designer v0.2').trigger('keydown', { key: 'ArrowLeft' })
    expect(document.activeElement).toBe(row(w, 'UI 개선').element)
    await row(w, 'UI 개선').trigger('keydown', { key: 'ArrowLeft' })
    expect(row(w, 'UI 개선').attributes('aria-expanded')).toBe('false')
  })
})
