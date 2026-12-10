import { describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { byTest } from '@testkit/seed/features/designer/shell/designerShellScreen'
import {
  TOP_FLOW_ID,
  clickOutside,
  menuRun,
  openMenu,
  openPop,
  openTopBand,
  prepareTopBand,
  runButtonCommands,
  runWrites,
  stopButton,
  toolbarRun,
} from '@testkit/seed/features/designer/top/topBandScreen'
import { settle } from '@testkit/time/settle'

const START = `POST full ${TOP_FLOW_ID}`
type Item = { attributes: (name: string) => string | undefined; text: () => string }
const checked = (pop: { findAll: (selector: string) => Item[] }, selector: string) =>
  pop.findAll(selector).filter((item) => item.attributes('aria-checked') === 'true').map((item) => item.text().replace(/^[✓●]/, ''))

describe('Window menu', () => {
  it('separates the panel check items from the tab moves, with one active tab per panel', async () => {
    prepareTopBand()
    const wrapper = await openTopBand()
    const pop = await openMenu(wrapper, 'window')
    const panels = pop.findAll('[data-test="designer-menu-panel"]')
    expect(panels.map((item) => item.attributes('role'))).toEqual(Array(4).fill('menuitemcheckbox'))
    expect(checked(pop, '[data-test="designer-menu-panel"]')).toEqual(['좌측 패널', '우측 도구 패널', 'Inspector', '미니맵'])
    expect(panels.every((item) => item.text().startsWith('✓'))).toBe(true)

    // The File tool is not among them here; the product bug below is about that row.
    const tabs = pop.findAll('[data-test="designer-menu-tab"]').filter((item) => item.attributes('data-tab') !== 'file')
    expect(tabs.map((item) => item.text().replace(/^●/, ''))).toEqual(['프로젝트 탐색기', '팔레트', '대화', 'Git'])
    expect(tabs.map((item) => item.attributes('role'))).toEqual(Array(4).fill('menuitemradio'))
    expect(checked(pop, '[data-test="designer-menu-tab"]')).toEqual(['프로젝트 탐색기', '대화'])
    expect(tabs.filter((item) => item.text().startsWith('●'))).toHaveLength(2)
  })

  it.fails('product bug: the Window menu has a File row for the File tool between the project and palette rows', async () => {
    prepareTopBand()
    const wrapper = await openTopBand()
    const pop = await openMenu(wrapper, 'window')
    expect(pop.findAll('[data-test="designer-menu-tab"]').map((item) => item.attributes('data-tab'))).toEqual(['project', 'file', 'palette', 'conversation', 'git'])
  })

  it('hides and shows the left and right panels through the shell layout', async () => {
    prepareTopBand()
    const wrapper = await openTopBand()
    await (await openMenu(wrapper, 'window')).get('[data-panel="left"]').trigger('click')
    expect(byTest(wrapper, 'designer-left-dock').attributes('data-collapsed')).toBe('true')
    expect(byTest(wrapper, 'designer-body').attributes('data-left-width')).toBe('40')
    expect((await openMenu(wrapper, 'window')).get('[data-panel="left"]').attributes('aria-checked')).toBe('false')

    await openPop(wrapper).get('[data-panel="left"]').trigger('click')
    expect(byTest(wrapper, 'designer-left-dock').attributes('data-collapsed')).toBe('false')

    await (await openMenu(wrapper, 'window')).get('[data-panel="right"]').trigger('click')
    expect(byTest(wrapper, 'designer-right-dock').attributes('data-collapsed')).toBe('true')
    expect(byTest(wrapper, 'designer-body').attributes('data-right-width')).toBe('40')
  })

  it('opens a hidden panel and switches to the tab a tab move names', async () => {
    prepareTopBand()
    const wrapper = await openTopBand()
    await (await openMenu(wrapper, 'window')).get('[data-panel="left"]').trigger('click')
    await (await openMenu(wrapper, 'window')).get('[data-tab="project"]').trigger('click')
    await settle(6)
    expect(byTest(wrapper, 'designer-left-dock').attributes('data-collapsed')).toBe('false')
    expect(byTest(wrapper, 'designer-left-dock').attributes('data-mode')).toBe('project')

    await (await openMenu(wrapper, 'window')).get('[data-panel="right"]').trigger('click')
    await (await openMenu(wrapper, 'window')).get('[data-tab="git"]').trigger('click')
    await settle(6)
    expect(byTest(wrapper, 'designer-right-dock').attributes('data-collapsed')).toBe('false')
    expect(byTest(wrapper, 'designer-right-dock').attributes('data-tool')).toBe('git')

    const pop = await openMenu(wrapper, 'window')
    expect(pop.findAll('[data-test="designer-menu-tab"][aria-checked="true"]').map((item) => item.attributes('data-tab'))).toEqual(['project', 'git'])
  })
})

describe('Run commands of the top band', () => {
  it('starts the server run from Run all on the toolbar and lets pause and stop reach the same run', async () => {
    const runs = prepareTopBand()
    const wrapper = await openTopBand()
    await toolbarRun(wrapper, 'run.all')
    expect(runWrites(runs)).toEqual([START])
    expect(runButtonCommands(wrapper)).toEqual(['run.pause', 'run.stop'])
    expect(stopButton(wrapper).attributes('disabled')).toBeUndefined()
    expect(runs.runs.get(TOP_FLOW_ID)?.status).toBe('running')
    expect(wrapper.find('[data-test="designer-run-status"]').exists()).toBe(false)
    const pop = await openMenu(wrapper, 'run')
    expect(pop.get('[data-command="run.stop"]').attributes('disabled')).toBeUndefined()
    expect(pop.get('[data-command="run.next"]').attributes('disabled')).toBeDefined()
    expect(pop.get('[data-command="run.all"]').attributes('disabled')).toBeDefined()
    await clickOutside()
    await stopButton(wrapper).trigger('click')
    await settle(6)
    expect(runWrites(runs)).toEqual([START, 'POST stop run_1'])
    expect(runs.runs.get(TOP_FLOW_ID)?.status).toBe('stopping')
    // A stop the server accepted is progress: the pause button stays but is off, and the stop button reads as stopping.
    expect(runButtonCommands(wrapper)).toEqual(['run.pause', 'run.stop'])
    expect(stopButton(wrapper).text()).toBe('중지 중')
    expect(stopButton(wrapper).attributes('disabled')).toBeDefined()
  })

  it('starts the same server run from Run all in the Run menu', async () => {
    const runs = prepareTopBand()
    const wrapper = await openTopBand()
    await menuRun(wrapper, 'run.all')
    expect(runWrites(runs)).toEqual([START])
    expect(runButtonCommands(wrapper)).toEqual(['run.pause', 'run.stop'])
    await stopButton(wrapper).trigger('click')
    await settle(6)
    expect(runWrites(runs)).toEqual([START, 'POST stop run_1'])
    expect(runs.runs.get(TOP_FLOW_ID)?.status).toBe('stopping')
    expect(stopButton(wrapper).text()).toBe('중지 중')
  })

  it('sends one step command from Next step and never stops by itself', async () => {
    const runs = prepareTopBand()
    const wrapper = await openTopBand()
    await toolbarRun(wrapper, 'run.next')
    expect(runWrites(runs)).toEqual([`POST step ${TOP_FLOW_ID}`])
    expect(runs.runs.get(TOP_FLOW_ID)?.mode).toBe('step')
    expect(stopButton(wrapper).attributes('disabled')).toBeUndefined()
    // The step run is going, so the next-step command is off in the Run menu too: a second command is not sent.
    await menuRun(wrapper, 'run.next')
    expect(runWrites(runs)).toEqual([`POST step ${TOP_FLOW_ID}`])
  })

  it('starts and stops the server run from the Run menu', async () => {
    const runs = prepareTopBand()
    const wrapper = await openTopBand()
    expect((await openMenu(wrapper, 'run')).get('[data-command="run.stop"]').attributes('disabled')).toBeDefined()
    await openPop(wrapper).get('[data-command="run.all"]').trigger('click')
    await settle(6)
    expect(stopButton(wrapper).text()).toBe('중지')
    await (await openMenu(wrapper, 'run')).get('[data-command="run.stop"]').trigger('click')
    await settle(6)
    expect(runWrites(runs)).toEqual([START, 'POST stop run_1'])
    expect(runButtonCommands(wrapper)).toEqual(['run.pause', 'run.stop'])
    expect(stopButton(wrapper).text()).toBe('중지 중')
    expect(stopButton(wrapper).attributes('disabled')).toBeDefined()
  })

  it('makes every run command wait while a start is pending and offers stop after its answer', async () => {
    const runs = prepareTopBand()
    const wrapper = await openTopBand()
    const answer = apiFake.hold()
    const start = apiFake.on('POST /api/v1/flows/:flow/runs', () => {
      runs.calls.push(START)
      return answer.reply
    })
    await toolbarRun(wrapper, 'run.all')
    // The start is not answered yet: the toolbar's run buttons stay but wait, like every Run menu command.
    const toolbarButtons = wrapper.findAll('[data-test="designer-tool-run"]')
    expect(toolbarButtons.map((button) => button.attributes('data-command'))).toEqual(['run.next', 'run.all'])
    for (const button of toolbarButtons) {
      expect(button.attributes('disabled')).toBeDefined()
      await button.trigger('click')
    }
    const pop = await openMenu(wrapper, 'run')
    for (const command of ['run.next', 'run.all', 'run.stop']) {
      expect(pop.get(`[data-command="${command}"]`).attributes('disabled')).toBeDefined()
      await pop.get(`[data-command="${command}"]`).trigger('click')
    }
    expect(start.requests).toHaveLength(1)
    const run = { run_id: 'run_1', flow_id: TOP_FLOW_ID, revision_no: 1, status: 'running', mode: 'full', open_node_keys: [], last_event_seq: 1 }
    runs.runs.set(TOP_FLOW_ID, run)
    answer.release(apiFake.ok({ ok: true, run: { ...run, node_runs: [] } }))
    await settle(6)
    expect(runWrites(runs)).toEqual([START])
    await clickOutside()
    expect(stopButton(wrapper).text()).toBe('중지')
    expect(stopButton(wrapper).attributes('disabled')).toBeUndefined()
    await stopButton(wrapper).trigger('click')
    await settle(6)
    expect(runWrites(runs)).toEqual([START, 'POST stop run_1'])
    expect(stopButton(wrapper).text()).toBe('중지 중')
  })

  it('tells a refused run in one short toast in plain words and leaves the toolbar as it was', async () => {
    const runs = prepareTopBand()
    const wrapper = await openTopBand()
    runs.refuse('run_policy_undecided')
    await toolbarRun(wrapper, 'run.all')
    expect(runWrites(runs)).toEqual([START])
    expect(runButtonCommands(wrapper)).toEqual(['run.next', 'run.all'])
    expect(wrapper.find('[data-test="designer-run-status"]').exists()).toBe(false)
    const toasts = [...document.body.querySelectorAll('.ui-toast-host')].map((host) => host.textContent?.trim() ?? '')
    expect(toasts.join(' ')).toContain('실행 규칙이 아직 정해지지 않아 실행할 수 없습니다.')
    expect(toasts.join(' ')).not.toMatch(/run_policy_undecided|undecided/)
  })
})
