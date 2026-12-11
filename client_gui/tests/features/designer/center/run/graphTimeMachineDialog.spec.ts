// The rewind dialog holds a title, the card, one line and its buttons; the result a title, one line and a confirm
// button. The card reads as its canvas head ("실행 #2", never the gn_ key), the dialog is drawn like ConfirmDialog
// (badge, large title, wide buttons), and a conflict lists at most 3 files plus one "and N more" line.
import { describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import GraphTimeMachineDialog from '@/features/designer/center/run/GraphTimeMachineDialog.vue'
import type { FlowTimeMachineDialog } from '@/features/designer/center/designerCenterSession'

const titles = new Map([['gn_7f3a9c', '실행'], ['gn_b1', '설계']])
const numbers = new Map([['gn_7f3a9c', '#2']])
const base: FlowTimeMachineDialog = { seq: 1, flowId: 'p.ui.0001', nodeId: 'gn_7f3a9c', phase: 'confirm', basis: 'b', notice: null, outcome: null }

async function show(dialog: FlowTimeMachineDialog, cards: { titles?: Map<string, string>; numbers?: Map<string, string> } = {}) {
  const props = { dialog, titles: cards.titles ?? titles, numbers: cards.numbers ?? numbers }
  const { wrapper } = await mountApp(GraphTimeMachineDialog, { props })
  return wrapper
}

const q = (test: string) => document.body.querySelector(`[data-test="${test}"]`)
const title = () => q('graph-time-machine-title')!.textContent!.trim()
const body = () => q('graph-time-machine')!
const lines = () => [...body().querySelectorAll(':scope > p')].map((p) => p.textContent!.trim())
const buttons = () => [...document.body.querySelectorAll('.graph-tm-actions button')].map((b) => b.textContent!.trim())
const badge = () => q('graph-time-machine-badge')!

function conflictWith(files: string[]): FlowTimeMachineDialog {
  return {
    ...base,
    phase: 'done',
    outcome: {
      kind: 'done',
      result: {
        operationId: 'op', operationStatus: 'conflict', nodeKey: 'gn_7f3a9c', impactNodeKeys: [], resetNodeKeys: [], reopenedDocumentIds: [],
        revertedCommitCount: 0, invalidatedAttemptCount: 0, revokedTokenCount: 0, idleReason: null,
        conflictFiles: files, conflictMergeId: 7, conflictNodeKey: 'gn_7f3a9c',
        revertSteps: [{ nodeKey: 'gn_b1', revertCommit: 'abcdef1234', outcome: 'reverted' }], waitingNodeKeys: [],
      },
    } as FlowTimeMachineDialog['outcome'],
  }
}
const files = (n: number) => Array.from({ length: n }, (_, i) => `src/file${i + 1}.ts`)

describe('graph time machine dialog simplified', () => {
  it('confirmation: title, the card, one line, cancel and rewind only', async () => {
    await show(base)
    expect(title()).toBe('여기부터 되돌리기')
    expect(lines()).toEqual(['실행 #2', '이 카드부터 이후 카드를 되돌립니다. 실행 기록은 유지됩니다.'])
    expect(body().querySelector('ul')).toBeNull()
    expect(buttons()).toEqual(['취소', '되돌리기'])
  })

  it('keeps a real notice (basis changed) and nothing more', async () => {
    await show({ ...base, notice: 'changed' })
    expect(q('graph-time-machine-notice')!.getAttribute('data-notice')).toBe('changed')
    expect(lines()).toHaveLength(3)
  })

  it('done: rewind complete, one line, confirm only; no impact list, counts or note', async () => {
    await show({
      ...base,
      phase: 'done',
      outcome: {
        kind: 'done',
        result: { nodeKey: 'gn_7f3a9c', impactNodeKeys: ['gn_7f3a9c', 'card-2'], resetNodeKeys: ['card-2'], revertedCommitCount: 2, invalidatedAttemptCount: 1, reopenedDocumentIds: ['x.0001-T'] },
      } as FlowTimeMachineDialog['outcome'],
    })
    expect(title()).toBe('되돌리기 완료')
    expect(lines()).toEqual(['선택한 카드부터 되돌렸습니다.'])
    expect(body().querySelector('ul')).toBeNull()
    expect(body().textContent).not.toMatch(/card-2|영향|병합|attempt|x\.0001-T/)
    expect(buttons()).toEqual(['확인'])
  })

  it('blocked: rewind failure with the first reason of the server only', async () => {
    await show({
      ...base,
      phase: 'blocked',
      outcome: {
        kind: 'blocked',
        code: 'graph_time_machine_blocked',
        message: '',
        impactNodeKeys: ['card-2'],
        reasons: [{ code: 'a', message: '이미 실행 중입니다.' }, { code: 'b', message: '두 번째 사유' }],
      } as FlowTimeMachineDialog['outcome'],
    })
    expect(title()).toBe('되돌리기 실패')
    expect(lines()).toEqual(['이미 실행 중입니다.'])
    expect(buttons()).toEqual(['확인'])
  })

  it('failed: rewind failure with the short reason and confirm', async () => {
    await show({ ...base, phase: 'failed', outcome: { kind: 'failed', code: null, status: null, message: '' } })
    expect(title()).toBe('되돌리기 실패')
    expect(q('graph-time-machine-failure')!.textContent).toBe('되돌리지 못했습니다.')
    expect(buttons()).toEqual(['확인'])
  })
})

describe('graph time machine dialog card name, look and conflict files', () => {
  it('names the card as its canvas head: "name #number", the name alone without a number, never the gn_ key', async () => {
    const first = await show(base)
    expect(q('graph-time-machine-start')!.textContent!.trim()).toBe('실행 #2')
    first.unmount()
    const second = await show(base, { numbers: new Map() })
    expect(q('graph-time-machine-start')!.textContent!.trim()).toBe('실행')
    second.unmount()
    await show(base, { titles: new Map(), numbers: new Map() })
    expect(q('graph-time-machine-start')!.textContent!.trim()).toBe('노드')
    expect(document.body.querySelector('.ui-modal-surface')!.textContent).not.toMatch(/gn_/)
  })

  it('confirm: red alert badge, large title, wide buttons on the pop surface', async () => {
    await show(base)
    expect(badge().getAttribute('data-icon')).toBe('alert')
    expect(badge().getAttribute('data-tone')).toBe('danger')
    expect(badge().querySelector('svg')).not.toBeNull()
    expect(document.body.querySelector('.ui-modal-surface')!.classList.contains('graph-tm-surface')).toBe(true)
    expect(document.body.querySelector('.ui-modal-surface')!.classList.contains('ui-modal-surface--sm')).toBe(true)
  })

  it('done: green check badge and confirm', async () => {
    await show({ ...base, phase: 'done', outcome: { kind: 'done', result: { nodeKey: 'gn_7f3a9c' } } as FlowTimeMachineDialog['outcome'] })
    expect(badge().getAttribute('data-icon')).toBe('check-circle')
    expect(badge().getAttribute('data-tone')).toBe('success')
    expect(buttons()).toEqual(['확인'])
  })

  it('conflict with 2 files: the count in the line, both files, no more line; close beside open-conflict', async () => {
    const wrapper = await show(conflictWith(files(2)))
    expect(q('graph-time-machine-conflict')!.textContent!.trim()).toBe('"반영 후"와 다른 파일 2개는 덮어쓰지 않고 충돌 창으로 넘겼습니다.')
    const shown = [...q('graph-time-machine-conflict-files')!.querySelectorAll('li')].map((li) => li.textContent!.trim())
    expect(shown).toEqual(['src/file1.ts', 'src/file2.ts'])
    expect(q('graph-time-machine-conflict-more')).toBeNull()
    expect(buttons()).toEqual(['닫기', '충돌 창 보기'])
    expect(document.body.querySelector('.graph-tm-actions [data-test="graph-time-machine-open-conflict"]')).not.toBeNull()
    expect(q('graph-time-machine-progress')).not.toBeNull()
    ;(q('graph-time-machine-open-conflict') as HTMLButtonElement).click()
    expect(wrapper.emitted('open-conflict')).toEqual([[7]])
  })

  it('conflict with 3 files shows all three', async () => {
    await show(conflictWith(files(3)))
    expect(q('graph-time-machine-conflict-files')!.querySelectorAll('li')).toHaveLength(3)
    expect(q('graph-time-machine-conflict-more')).toBeNull()
  })

  it('conflict with 50 files: the first 3 and the more line', async () => {
    await show(conflictWith(files(50)))
    expect(q('graph-time-machine-conflict')!.textContent).toContain('다른 파일 50개는')
    const items = [...q('graph-time-machine-conflict-files')!.querySelectorAll('li')].map((li) => li.textContent!.trim())
    expect(items).toEqual(['src/file1.ts', 'src/file2.ts', 'src/file3.ts', '외 47개 · 전체 목록은 충돌 창에 있습니다'])
    expect(document.body.textContent).not.toContain('src/file4.ts')
  })
})
