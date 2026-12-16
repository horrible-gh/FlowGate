import { DOMWrapper, type VueWrapper } from '@vue/test-utils'
import { beforeEach, afterEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import en from '@/app/i18n/en'
import ja from '@/app/i18n/ja'
import ko from '@/app/i18n/ko'
import { REQUESTED_REREAD_MS } from '@/features/designer/center/run/flowRunControl'
import { apiFake } from '@testkit/network/apiFake'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { canvasEnvironment, doubleClick, mountDesignerShell } from '@testkit/seed/features/designer/shell/designerShellScreen'
import {
  CARD_A, CARD_B, CARD_FLOW, cardServer, completedRun, exhaustedRun, runningRun, serveCardIntervention, stepDoneRun,
} from '@testkit/seed/features/designer/shell/cardInterventionReplies'

type Locale = 'ko' | 'en' | 'ja'
const MESSAGES = { ko, en, ja } as const
const LOCALES: readonly Locale[] = ['ko', 'en', 'ja']
const sentence = (locale: Locale): string => MESSAGES[locale].designer.center.card_intervention_reasons.review_count_exhausted
const UUID_V4 = expect.stringMatching(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/)
const RUNS_URL = `/api/v1/flows/${CARD_FLOW}/runs`
const RUN_ENTRIES = ['run.next', 'run.all', 'run.stop', 'run.rerun', 'run.validate']
const REVIEW_WORDS = /재검수|재시도|re-?review|retry|再レビュー|再試行/i

let wrapper: VueWrapper | null = null
const shell = (): VueWrapper => wrapper!

beforeEach(() => {
  serveCardIntervention()
})
afterEach(() => {
  wrapper = null
  i18n.global.locale.value = 'ko'
})

async function mountShell(): Promise<VueWrapper> {
  canvasEnvironment()
  wrapper = await mountDesignerShell('p')
  return wrapper
}

const nodeEl = (id: string) => shell().get(`[data-test="designer-canvas-node"][data-node-id="${id}"]`)
const chip = (id: string) => nodeEl(id).get('[data-test="designer-canvas-node-card-state"]')
const pill = () => shell().get('[data-test="designer-inspector-pill"]')

async function openGraph() {
  await settle(6)
  const hasGraph = shell().findAll('[data-explorer-row]')
    .some((row) => row.find('[data-test="project-explorer-label"]').text() === 'Graph')
  if (!hasGraph) await doubleClick(shell(), 'UI 개선')
  await doubleClick(shell(), 'Graph')
}

async function selectCard(id: string) {
  await nodeEl(id).trigger('click')
  await settle(6)
}

async function clearSelection() {
  await shell().get('.vue-flow__pane').trigger('click')
  await settle(6)
  expect(shell().get('[data-test="designer-inspector"]').attributes('data-selected')).toBe('false')
}

/**
 * The reviewed card as drawn, in every language: with `shown` its chip title (Canvas) and, when the card is
 * selected, the Inspector pill title (tooltip) carry the sentence and never the raw code; without it neither does.
 */
async function expectSentence(shown: boolean, { inspector = true }: { inspector?: boolean } = {}) {
  for (const locale of LOCALES) {
    i18n.global.locale.value = locale
    await settle(6)
    const label = MESSAGES[locale].designer.center.card_states.needs_intervention
    const cardTitle = chip(CARD_A).attributes('title') ?? ''
    const pillTitle = inspector ? pill().attributes('title') ?? '' : null
    if (shown) {
      expect(chip(CARD_A).attributes('data-state'), locale).toBe('needs_intervention')
      expect(cardTitle, locale).toBe(`${label} (${sentence(locale)})`)
      expect(cardTitle).not.toContain('review_count_exhausted')
      if (pillTitle !== null) {
        expect(pillTitle.endsWith(`${label} (${sentence(locale)})`), locale).toBe(true)
        expect(pillTitle).not.toContain('review_count_exhausted')
      }
    } else {
      expect(chip(CARD_A).attributes('data-state'), locale).not.toBe('needs_intervention')
      expect(cardTitle, locale).not.toContain(sentence(locale))
      expect(cardTitle).not.toContain('review_count_exhausted')
      if (pillTitle !== null) {
        expect(pillTitle, locale).not.toContain(sentence(locale))
        expect(pillTitle).not.toContain('review_count_exhausted')
      }
    }
  }
  i18n.global.locale.value = 'ko'
  await settle(6)
}

const menuTitle = (key: string) => shell().get(`[data-test="designer-menu"][data-menu="${key}"]`)
const openPop = () => shell().find('[data-test="designer-menu-pop"]')

async function openMenu(key: string) {
  if (openPop().exists() && openPop().attributes('data-menu') === key) return openPop()
  await menuTitle(key).trigger('click')
  return shell().get(`[data-test="designer-menu-pop"][data-menu="${key}"]`)
}

async function closeMenu() {
  document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }))
  await settle(6)
}

const enabledIn = (pop: DOMWrapper<Element>, commands: readonly string[]) =>
  commands.filter((command) => pop.get(`[data-command="${command}"]`).attributes('disabled') === undefined)
const toolbarRunCommands = () => shell().findAll('[data-test="designer-tool-run"]').map((button) => button.attributes('data-command'))
const topRunCommands = () => shell().get('[data-test="designer-top"]').findAll('[data-command]')
  .map((el) => el.attributes('data-command') ?? '')
  .filter((command) => command.startsWith('run.'))
const runPosts = () => apiFake.requests.filter((request) => request.method === 'POST').map((request) => [request.path, request.body])
const reviewControls = (root: DOMWrapper<Element>) =>
  root.findAll('button, [role="button"]')
    .filter((el) => REVIEW_WORDS.test(`${el.text()} ${el.attributes('aria-label') ?? ''} ${el.attributes('title') ?? ''}`))

async function command(via: 'menu' | 'toolbar', cmd: 'run.next' | 'run.all') {
  if (via === 'menu') {
    const pop = await openMenu('run')
    await pop.get(`[data-command="${cmd}"]`).trigger('click')
  } else {
    await shell().get(`[data-test="designer-tool-run"][data-command="${cmd}"]`).trigger('click')
  }
  await settle(6)
}

describe('Designer Shell: the exhausted-review card as the user sees it', () => {
  it('Canvas chip and Inspector pill carry the sentence in ko, en and ja through select, clear, select again and a reload; nothing is started', async () => {
    await mountShell()
    await openGraph()
    expect(nodeEl(CARD_A).exists()).toBe(true)
    await expectSentence(true, { inspector: false }) // the card alone, nothing selected yet
    await selectCard(CARD_A)
    await expectSentence(true)
    await clearSelection()
    await expectSentence(true, { inspector: false }) // cleared: the Canvas card still tells it
    await selectCard(CARD_A) // the same card, selected again
    await expectSentence(true)
    await settle(6)
    expect(runPosts()).toEqual([])

    // A reload: a brand new Shell reads the Canvas and the run again, the same sentence, still no command.
    shell().unmount()
    document.body.innerHTML = ''
    wrapper = await mountDesignerShell('p')
    await openGraph()
    await expectSentence(true, { inspector: false })
    await selectCard(CARD_A)
    await expectSentence(true)
    await settle(6)
    expect(runPosts()).toEqual([])
  })

  it('the menu and the toolbar offer next step and full run, and no separate re-review control anywhere on screen', async () => {
    await mountShell()
    await openGraph()
    await selectCard(CARD_A)
    await expectSentence(true)
    // Run menu: only the run entries; with the intervention card both commands are enabled, stop and rerun are not.
    const pop = await openMenu('run')
    expect(pop.findAll('[data-command]').map((el) => el.attributes('data-command'))).toEqual(RUN_ENTRIES)
    expect(enabledIn(pop, ['run.next', 'run.all', 'run.stop', 'run.rerun'])).toEqual(['run.next', 'run.all'])
    await closeMenu()
    // Toolbar and the whole top band: the same two run commands, nothing else about running or re-reviewing.
    expect(toolbarRunCommands()).toEqual(['run.next', 'run.all'])
    expect(topRunCommands()).toEqual(['run.next', 'run.all'])
    // No re-review / retry button on the Canvas card, in the Inspector header row, or in the top band.
    expect(reviewControls(new DOMWrapper(nodeEl(CARD_A).element))).toEqual([])
    expect(reviewControls(new DOMWrapper(pill().element.parentElement!))).toEqual([])
    expect(reviewControls(shell().get('[data-test="designer-top"]'))).toEqual([])
    expect(nodeEl(CARD_A).findAll('button').map(button => button.attributes('data-test'))).toEqual(['designer-canvas-node-document'])
    await settle(6)
    expect(runPosts()).toEqual([])
  })

  it.each([
    ['menu', 'run.next', 'step'],
    ['menu', 'run.all', 'full'],
    ['toolbar', 'run.next', 'step'],
    ['toolbar', 'run.all', 'full'],
  ] as const)('%s %s: the Shell sends exactly one run command (%s), locks, and a repeat sends nothing', async (via, cmd, mode) => {
    await mountShell()
    await openGraph()
    await selectCard(CARD_A)
    await expectSentence(true)
    cardServer.onStart = runningRun
    await command(via, cmd)

    // One request: POST /flows/{id}/runs with the step / full mode, no stop, no resume, nothing else.
    await settle(6)
    expect(runPosts()).toEqual([[RUNS_URL, { revision_no: null, mode, command_request_id: UUID_V4 }]])
    // The run is locked: the toolbar shows pause / stop, the Run menu's next step / full run are disabled.
    expect(toolbarRunCommands()).toEqual(['run.pause', 'run.stop'])
    const pop = await openMenu('run')
    expect(enabledIn(pop, ['run.next', 'run.all'])).toEqual([])
    // The same card is being written and reviewed again: its chip and pill no longer show the exhausted sentence.
    await expectSentence(false)
    // A repeat of the command (the disabled menu entry) sends nothing.
    await pop.get(`[data-command="${cmd}"]`).trigger('click')
    await settle(6)
    await closeMenu()
    expect(runPosts()).toEqual([[RUNS_URL, { revision_no: null, mode, command_request_id: UUID_V4 }]])
  })

  it('full run, then the run moves on: done clears the sentence on the same card; the next command that ends exhausted shows it again', async () => {
    await mountShell()
    await openGraph()
    await selectCard(CARD_A)
    await expectSentence(true)

    // Full run: running, then the server's next run read says completed. The run control re-reads while an execution is requested.
    const clock = fakeClock(Date.now())
    cardServer.onStart = runningRun
    await command('menu', 'run.all')
    expect(chip(CARD_A).attributes('data-state')).toBe('writing_result')
    cardServer.run = completedRun()
    await clock.advance(REQUESTED_REREAD_MS)
    await settle(6)
    expect(chip(CARD_A).attributes('data-state')).toBe('approved')
    await expectSentence(false)
    expect(toolbarRunCommands()).toEqual(['run.next', 'run.all'])
    expect(enabledIn(await openMenu('run'), ['run.next', 'run.all'])).toEqual(['run.next', 'run.all'])
    await closeMenu()

    // Next step again: this time the review is exhausted again, so the sentence is back on the same card and the menu is open again.
    cardServer.onStart = runningRun
    await command('menu', 'run.next')
    expect(chip(CARD_A).attributes('data-state')).toBe('writing_result')
    cardServer.run = exhaustedRun()
    await clock.advance(REQUESTED_REREAD_MS)
    await settle(6)
    await expectSentence(true)
    expect(toolbarRunCommands()).toEqual(['run.next', 'run.all'])
    expect(enabledIn(await openMenu('run'), ['run.next', 'run.all'])).toEqual(['run.next', 'run.all'])
    await closeMenu()

    expect(runPosts()).toEqual([
      [RUNS_URL, { revision_no: null, mode: 'full', command_request_id: UUID_V4 }],
      [RUNS_URL, { revision_no: null, mode: 'step', command_request_id: UUID_V4 }],
    ])
  })

  it('next step ends the step: the reviewed card is done (no sentence), the card after it is pending, the menu is open again', async () => {
    await mountShell()
    await openGraph()
    await selectCard(CARD_A)
    await expectSentence(true)

    const clock = fakeClock(Date.now())
    cardServer.onStart = runningRun
    await command('menu', 'run.next')
    expect(runPosts()).toEqual([[RUNS_URL, { revision_no: null, mode: 'step', command_request_id: UUID_V4 }]])
    cardServer.run = stepDoneRun()
    await clock.advance(REQUESTED_REREAD_MS)
    await settle(6)

    expect(chip(CARD_A).attributes('data-state')).toBe('approved')
    await expectSentence(false)
    // The card after it waits for the next command (pending propagation of this run read).
    // Waiting cards have no Canvas header icon; selecting one exposes its pending run status.
    expect(nodeEl(CARD_B).find('[data-test="designer-canvas-node-card-state"]').exists()).toBe(false)
    await selectCard(CARD_B)
    expect(pill().attributes('data-run-status')).toBe('pending')
    expect(toolbarRunCommands()).toEqual(['run.next', 'run.all'])
    expect(enabledIn(await openMenu('run'), ['run.next', 'run.all'])).toEqual(['run.next', 'run.all'])
    await closeMenu()
    expect(runPosts()).toHaveLength(1)
  })
})
