import { beforeEach, describe, expect, it } from 'vitest'
import { ProjectExplorer } from '@/features/designer'
import { useProjectStore } from '@/features/project'
import { apiFake } from '@testkit/network/apiFake'
import { phaseRunReplies, type PhaseRun, type PhaseRunReplies } from '@testkit/seed/features/designer/center/run/phaseRunReplies'
import {
  activateCanvas,
  byTest,
  doubleClick,
  explorerRow,
  isShown,
  mountDesignerShell,
  shellProject,
} from '@testkit/seed/features/designer/shell/designerShellScreen'
import { workReads } from '@testkit/seed/features/designer/shell/shellEntry'
import { prepareShell, selectRightTab } from '@testkit/seed/features/designer/shell/shellScreenSetup'
import {
  clickExplorerRow,
  commandStates,
  expectUnselectedState,
  isDisabled,
} from '@testkit/seed/features/designer/shell/unselectedShellChecks'
import { openMenu } from '@testkit/seed/features/designer/top/topBandScreen'
import { settle } from '@testkit/time/settle'

const RUNNING_CANVAS: PhaseRun = { run_id: 'run_1', flow_id: 'p.ui.0002', revision_no: 1, status: 'running', mode: 'all', open_node_keys: [], last_event_seq: 1 }
const STOP_BUTTON = '[data-test="designer-tool-run"][data-command="run.stop"]'

let serverRuns: PhaseRunReplies

beforeEach(() => {
  prepareShell()
  serverRuns = phaseRunReplies()
})

// Only an open Flow is the work target. A plain click (click = select) on a Project, Group or Flow row leaves the Designer
// unselected; a Flow double click / Enter (select + open) continues into the Designer, and closing the last Flow comes back.
describe('Designer initial state: only an open Flow continues into the Designer', () => {
  it('one click on the Project, Group or Flow row selects it and keeps the initial state', async () => {
    const wrapper = await mountDesignerShell()
    await clickExplorerRow(wrapper, 'Alpha')
    expect(explorerRow(wrapper, 'Alpha').classes()).toContain('is-selected')
    expectUnselectedState(wrapper)

    // A single click on the Project or a Group row also folds or unfolds it: the Project is opened again, then the Group.
    await clickExplorerRow(wrapper, 'Alpha')
    await clickExplorerRow(wrapper, 'UI 개선')
    expect(explorerRow(wrapper, 'UI 개선').classes()).toContain('is-selected')
    expectUnselectedState(wrapper)

    await clickExplorerRow(wrapper, 'Canvas')
    expect(explorerRow(wrapper, 'Canvas').classes()).toContain('is-selected')
    expect(wrapper.getComponent(ProjectExplorer).props('activeFlowId')).toBeNull()
    expectUnselectedState(wrapper)
    expect(wrapper.find('[data-test="designer-palette"]').exists()).toBe(false)

    const file = await openMenu(wrapper, 'file')
    expect(commandStates(file).disabled).toEqual(['group.close', 'flow.close'])
    expect(commandStates(file).enabled).not.toContain('flow.close')
  })

  it('a Flow double click opens it and brings back the existing Designer content and controls', async () => {
    const wrapper = await mountDesignerShell()
    await activateCanvas(wrapper)

    expect(wrapper.findAll('[data-test="designer-flow-tab"]').map((tab) => tab.attributes('data-flow-id'))).toEqual(['p.ui.0002'])
    expect(byTest(wrapper, 'designer-workspace').find('[data-test="designer-center"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="designer-center-unselected"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="designer-canvas"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="designer-center-no-flow"]').exists()).toBe(false)
    // No Node selected: an empty Inspector area, no guidance text.
    expect(byTest(wrapper, 'designer-inspector-empty').text()).toBe('')
    expect(byTest(wrapper, 'designer-inspector').text()).toBe('')
    expect(wrapper.find('[data-test="designer-inspector-frame"]').exists()).toBe(false)
    expect(byTest(wrapper, 'designer-bottom-minimap').classes()).not.toContain('is-unavailable')
    // The right Dock shows the Conversation first; the Palette part is made when its tab is first shown.
    expect(byTest(wrapper, 'designer-right-dock').attributes('data-unselected')).toBe('false')
    expect(isShown(byTest(wrapper, 'designer-right-pane-conversation').element)).toBe(true)
    await selectRightTab(wrapper, '팔레트')
    expect(wrapper.find('[data-test="designer-palette"]').exists()).toBe(true)
    // The left Dock title row and its collapse button are available again.
    expect(byTest(wrapper, 'designer-left-dock').attributes('data-unselected')).toBe('false')
    expect(byTest(wrapper, 'designer-explorer-header').classes()).not.toContain('is-unavailable')
    expect(isDisabled(byTest(wrapper, 'designer-left-collapse'))).toBe(false)
    expect(isDisabled(byTest(wrapper, 'project-explorer-search'))).toBe(false)

    // The Toolbar is available; only Undo / Redo wait for an edit history, and Archive for a completed run.
    const toolbar = byTest(wrapper, 'designer-toolbar')
    expect(toolbar.attributes('aria-disabled')).toBeUndefined()
    expect(toolbar.findAll('[data-test="designer-tool"]').filter(isDisabled).map((tool) => tool.attributes('data-command'))).toEqual(['edit.undo', 'edit.redo'])
    expect(toolbar.findAll('[data-test="designer-tool-run"]').map((button) => [button.attributes('data-command'), isDisabled(button)])).toEqual([
      ['run.next', false],
      ['run.all', false],
    ])
    expect(toolbar.findAll('[data-test="designer-tool-density"] button').some(isDisabled)).toBe(false)
    expect(isDisabled(byTest(wrapper, 'flow-attachments-open'))).toBe(false)
    expect(isDisabled(byTest(wrapper, 'flow-files-open'))).toBe(false)
    expect(isDisabled(byTest(wrapper, 'designer-tool-archive'))).toBe(true)

    const file = await openMenu(wrapper, 'file')
    // The chosen row is the Flow, not a Group: only Group Close has nothing to act on.
    expect(commandStates(file).disabled).toEqual(['group.close'])
    // Stop has no run to stop, and Re-run is not offered on a Graph Flow.
    const run = await openMenu(wrapper, 'run')
    expect(commandStates(run).disabled).toEqual(['run.stop', 'run.rerun'])
  })

  it('closing the last open Flow returns to the initial state, even with a row still selected', async () => {
    serverRuns.runs.set('p.ui.0002', { ...RUNNING_CANVAS })
    const wrapper = await mountDesignerShell()
    await activateCanvas(wrapper)
    expect(wrapper.find(STOP_BUTTON).exists()).toBe(true)

    await wrapper.get('[data-test="designer-flow-tab"][data-flow-id="p.ui.0002"] [data-test="designer-flow-tab-close"]').trigger('click')
    await settle(6)

    expect(explorerRow(wrapper, 'Canvas').classes()).toContain('is-selected')
    expectUnselectedState(wrapper)
    // The run state does not outlive its target.
    expect(wrapper.find(STOP_BUTTON).exists()).toBe(false)
  })

  it('opening another Project preserves the running Flow until its Project closes', async () => {
    serverRuns.runs.set('p.ui.0002', { ...RUNNING_CANVAS })
    const wrapper = await mountDesignerShell()
    await activateCanvas(wrapper)
    expect(wrapper.find(STOP_BUTTON).exists()).toBe(true)

    useProjectStore().setCurrentProject(shellProject('q', 'Beta'))
    await settle(6)

    // F148: the open Flow remains the work target and its Project is still active.
    expect(useProjectStore().openProjectIds).toEqual(['p', 'q'])
    expect(useProjectStore().currentProjectId).toBe('p')
    expect(wrapper.getComponent(ProjectExplorer).props('activeFlowId')).toBe('p.ui.0002')
    expect(wrapper.find(STOP_BUTTON).exists()).toBe(true)

    useProjectStore().closeProject('p')
    await settle(6)
    expect(useProjectStore().currentProjectId).toBe('q')
    expectUnselectedState(wrapper)
    expect(wrapper.find(STOP_BUTTON).exists()).toBe(false)
  })

  it('a Project context change after the Git / Conversation parts were shown reads nothing for the new Project', async () => {
    const wrapper = await mountDesignerShell()
    await activateCanvas(wrapper)
    await selectRightTab(wrapper, '대화')
    await selectRightTab(wrapper, 'Git')
    expect(isShown(byTest(wrapper, 'designer-right-pane-git').element)).toBe(true)
    const gitStatus = (project: string) => `/api/v1/projects/${project}/git/status`
    const readsSince = (mark: number) => apiFake.requests.slice(mark)
    expect(readsSince(0).map((request) => request.path)).toContain(gitStatus('p'))

    const mark = apiFake.requests.length
    useProjectStore().setCurrentProject(shellProject('q', 'Beta'))
    await settle(6)

    // F148: retain the current Flow and its work parts until a Flow in the newly opened Project is activated.
    expect(wrapper.getComponent(ProjectExplorer).props('activeFlowId')).toBe('p.ui.0002')
    expect(useProjectStore().currentProjectId).toBe('p')
    expect(isShown(byTest(wrapper, 'designer-right-pane-git').element)).toBe(true)
    // The new Project does not get work-part reads before activating a Flow.
    expect(wrapper.find('[data-test="designer-right-pane-git"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="designer-right-pane-conversation"]').exists()).toBe(true)
    expect(workReads(readsSince(mark))).toEqual([])

    // A plain click in the new Project adds no work-part reads; opening its Flow hands the Git part the new context.
    await clickExplorerRow(wrapper, 'Beta')
    await clickExplorerRow(wrapper, 'Beta')
    // Folding/unfolding the tree resynchronizes the still-active Flow's archive only.
    expect(workReads(readsSince(mark))).toEqual(['/api/v1/flows/p.ui.0002/archive'])
    await doubleClick(wrapper, 'm')
    await doubleClick(wrapper, 'Beta Flow')
    expect(isShown(byTest(wrapper, 'designer-right-pane-git').element)).toBe(true)
    const paths = readsSince(mark).map((request) => request.path)
    expect(paths).toContain(gitStatus('q'))
    expect(paths).not.toContain(gitStatus('p'))
  })
})
