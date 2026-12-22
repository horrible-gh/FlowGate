import { beforeEach, describe, expect, it } from 'vitest'
import CommandCardWindows from '@/features/designer/inspector/features/commandCard/CommandCardWindows.vue'
import { resetCommandCards } from '@/features/designer/inspector/features/commandCard/useCommandCard'
import { closeAllCommandCardWindows, commandCardWindows, openCommandCardWindow } from '@/features/designer/inspector/features/commandCard/useCommandCardWindows'
import { clipboardFake } from '@testkit/browser/clipboardFake'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { settle } from '@testkit/time/settle'

const CARD = { flowId: 'flowgate.plan', nodeKey: 'gn_c', short: 'F1-2', title: 'Copy files' }
const LONG = `rsync -a ${Array.from({ length: 40 }, (_, at) => `--exclude=folder-${at}`).join(' ')} from/ to/`

const result = (index: number, over: Record<string, unknown> = {}) => ({
  index, command: `echo ${index}`, cwd: '.', timeout_seconds: 300, on_failure: 'stop', status: 'succeeded', exit_code: 0,
  started_at: '2026-01-02T03:04:05', finished_at: '2026-01-02T03:04:06', duration_ms: 1000, output_tail: `out ${index}\n`, output_truncated: false, ...over,
})
const run = (no: number, results: unknown[], over: Record<string, unknown> = {}) => ({
  command_run_id: `cmdrun_${no}`, run_no: no, status: 'succeeded', total: results.length, succeeded: results.length, stopped_at: null, current: null,
  trigger: 'manual', started_at: '2026-01-02T03:04:05', finished_at: '2026-01-02T03:04:06', results, ...over,
})
const NEWEST = run(2, [
  result(1, { command: LONG, cwd: 'out', timeout_seconds: 60, on_failure: 'continue', output_tail: 'end of a long output', output_truncated: true }),
  result(2, { status: 'failed', exit_code: 1, output_tail: 'line 1\nline 2\nline 3\nline 4\n' }),
  result(3, { status: 'skipped', exit_code: null, started_at: null, finished_at: null, duration_ms: null, output_tail: '' }),
], { status: 'failed', succeeded: 1, stopped_at: 2 })
const OLDER = run(1, [result(1)])

// The windows are teleported to the document body.
const all = (name: string) => [...document.querySelectorAll<HTMLElement>(`[data-test="${name}"]`)]
const one = (name: string) => {
  expect(all(name)).toHaveLength(1)
  return all(name)[0]!
}
const press = async (element: HTMLElement) => {
  element.click()
  await settle(3)
}
const titles = () => all('command-window-title').map((title) => title.firstElementChild!.textContent)

async function open(kind: 'commands' | 'runs') {
  await mountApp(CommandCardWindows, { props: { target: null } })
  openCommandCardWindow(CARD, kind)
  await settle(5)
}

beforeEach(() => {
  closeAllCommandCardWindows()
  resetCommandCards()
  installInspectorFeatureMessages()
  apiFake.on('GET /api/v1/flows/:flow/nodes/:node/commands', apiFake.ok({
    commands: [{ command: LONG, cwd: '.', timeout_seconds: 300, on_failure: 'stop' }], version: 1, editable: true, running: false, last_run: null,
  }))
  apiFake.on('GET /api/v1/flows/:flow/nodes/:node/command-runs', apiFake.ok({ runs: [NEWEST, OLDER] }))
})

describe('the run records window', () => {
  it('lists one line per command and shows only the last lines of a failed one', async () => {
    await open('runs')
    expect(all('command-window-result').map((row) => row.dataset.status)).toEqual(['succeeded', 'failed', 'skipped'])
    expect(one('command-window-tail').textContent).toBe('line 2\nline 3\nline 4')
    expect(all('command-window-result-open').map((button) => button.getAttribute('aria-label'))).toEqual(['커맨드 1 열기', '커맨드 2 열기', '커맨드 3 열기'])
    expect(all('command-window-detail')).toHaveLength(0)
  })

  it('opens the whole command with its facts and output from a line, and marks that line', async () => {
    await open('runs')
    await press(all('command-window-result')[0]!)
    expect(titles()).toEqual(['F1-2 · 실행 기록', 'F1-2 · 실행 #2 · 커맨드 1'])
    expect(one('command-result-command').textContent).toBe(LONG)
    expect(one('command-result-output').textContent).toBe('end of a long output')
    expect(one('command-result-cut').textContent).toBe('마지막 4,000자만 저장됨')
    expect([...one('command-result-facts').querySelectorAll('dd')].map((fact) => fact.textContent)).toEqual(['out', '0', '1초', '계속', '60초'])
    expect(all('command-window-result').map((row) => row.classList.contains('is-open'))).toEqual([true, false, false])
  })

  it('replaces what the command window shows instead of opening another, and restores a minimized one', async () => {
    await open('runs')
    await press(all('command-window-result-open')[0]!)
    commandCardWindows.find((win) => win.kind === 'result')!.minimized = true
    await press(all('command-window-result-open')[1]!)
    expect(titles()).toEqual(['F1-2 · 실행 기록', 'F1-2 · 실행 #2 · 커맨드 2'])
    expect(commandCardWindows.map((win) => win.minimized)).toEqual([false, false])
    expect(all('command-result-cut')).toHaveLength(0)
  })

  it('goes to the command before and after, and stops at both ends', async () => {
    await open('runs')
    await press(all('command-window-result')[1]!)
    await press(one('command-result-next'))
    expect(one('command-result-position').textContent).toBe('3 / 3')
    expect(one('command-result-next').hasAttribute('disabled')).toBe(true)
    expect(one('command-result-output').textContent).toBe('출력 없음')
    expect(one('command-result-copy-output').hasAttribute('disabled')).toBe(true)
    await press(one('command-result-previous'))
    await press(one('command-result-previous'))
    expect(one('command-result-position').textContent).toBe('1 / 3')
    expect(one('command-result-previous').hasAttribute('disabled')).toBe(true)
  })

  it('copies the command and the output apart, and says when a copy failed', async () => {
    const clipboard = clipboardFake()
    await open('runs')
    await press(all('command-window-result')[0]!)
    await press(one('command-result-copy-command'))
    expect(one('command-result-copy-command').textContent).toBe('복사됨')
    await press(one('command-result-copy-output'))
    expect(clipboard.writes).toEqual([LONG, 'end of a long output'])
    clipboard.rejectNext()
    await press(one('command-result-copy-output'))
    expect(one('command-result-copy-output').textContent).toBe('복사 실패')
  })
})

describe('the commands window', () => {
  it('shows a long command in a box of several lines with its length, and keeps it one line', async () => {
    await open('commands')
    const box = one('command-window-command') as HTMLTextAreaElement
    expect(box.tagName).toBe('TEXTAREA')
    expect(box.value).toBe(LONG)
    expect(one('command-window-count').textContent).toBe(`${LONG.length} / 2,000`)
    const enter = new KeyboardEvent('keydown', { key: 'Enter', cancelable: true, bubbles: true })
    box.dispatchEvent(enter)
    expect(enter.defaultPrevented).toBe(true)
    box.value = 'cp a\nb'
    box.dispatchEvent(new Event('input'))
    await settle(2)
    expect(box.value).toBe('cp a b')
    expect(one('command-window-count').textContent).toBe('6 / 2,000')
  })
})
