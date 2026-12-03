/**
 * flowgate.v02test.0001 T#1 — the 되돌리기 dialog (center/run/GraphTimeMachineDialog.vue) holds a title, the card,
 * one line and its buttons; the result a title, one line and 확인. No bullets, counts, notes or ids repeated.
 * F133-2 — the card reads as its canvas head ("실행 #2", never the gn_ key), the dialog is drawn like ConfirmDialog
 * (badge, large title, wide buttons) and a conflict lists at most 3 files plus one "외 N개" line.
 */
import { mount } from '@vue/test-utils'
import { afterEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import GraphTimeMachineDialog from '@/features/designer/center/run/GraphTimeMachineDialog.vue'
import type { FlowTimeMachineDialog } from '@/features/designer/center/designerCenterSession'

registerAppMessages(i18n)

const titles = new Map([['gn_7f3a9c', '실행'], ['gn_b1', '설계']])
const numbers = new Map([['gn_7f3a9c', '#2']])
const base: FlowTimeMachineDialog = { seq: 1, flowId: 'p.ui.0001', nodeId: 'gn_7f3a9c', phase: 'confirm', basis: 'b', notice: null, outcome: null }
const mounts: Array<{ unmount(): void }> = []

function show(dialog: FlowTimeMachineDialog, cards: { titles?: Map<string, string>; numbers?: Map<string, string> } = {}) {
  i18n.global.locale.value = 'ko'
  const props = { dialog, titles: cards.titles ?? titles, numbers: cards.numbers ?? numbers }
  const wrapper = mount(GraphTimeMachineDialog, { props, attachTo: document.body, global: { plugins: [i18n] } })
  mounts.push(wrapper)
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

afterEach(() => {
  while (mounts.length) mounts.pop()!.unmount()
  document.body.innerHTML = ''
})

describe('되돌리기 dialog — simplified (flowgate.v02test.0001 T#1)', () => {
  it('confirmation: title, the card, one line, 취소 / 되돌리기 — nothing else', () => {
    show(base)
    expect(title()).toBe('여기부터 되돌리기')
    expect(lines()).toEqual(['실행 #2', '이 카드부터 이후 카드를 되돌립니다. 실행 기록은 유지됩니다.'])
    expect(body().querySelector('ul')).toBeNull()
    expect(buttons()).toEqual(['취소', '되돌리기'])
  })

  it('keeps a real notice (basis changed) and nothing more', () => {
    show({ ...base, notice: 'changed' })
    expect(q('graph-time-machine-notice')!.getAttribute('data-notice')).toBe('changed')
    expect(lines()).toHaveLength(3)
  })

  it('done: 되돌리기 완료, one line, 확인 — no impact list, counts or note', () => {
    show({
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

  it('blocked: 되돌리기 실패 with the first reason of the server only', () => {
    show({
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

  it('failed: 되돌리기 실패 with the short reason, 확인', () => {
    show({ ...base, phase: 'failed', outcome: { kind: 'failed', code: null, status: null, message: '' } })
    expect(title()).toBe('되돌리기 실패')
    expect(q('graph-time-machine-failure')!.textContent).toBe('되돌리지 못했습니다.')
    expect(buttons()).toEqual(['확인'])
  })
})

describe('되돌리기 dialog — card name, look, conflict files (F133-2)', () => {
  it('names the card as its canvas head: "이름 #번호", the name alone without a number, never the gn_ key', () => {
    show(base)
    expect(q('graph-time-machine-start')!.textContent!.trim()).toBe('실행 #2')
    mounts.pop()!.unmount()
    show(base, { numbers: new Map() })
    expect(q('graph-time-machine-start')!.textContent!.trim()).toBe('실행')
    mounts.pop()!.unmount()
    show(base, { titles: new Map(), numbers: new Map() })
    expect(q('graph-time-machine-start')!.textContent!.trim()).toBe('노드')
    expect(document.body.querySelector('.ui-modal-surface')!.textContent).not.toMatch(/gn_/)
  })

  it('confirm: red ⚠ badge, large title, wide 취소 / 되돌리기 on the pop surface', () => {
    show(base)
    expect(badge().getAttribute('data-icon')).toBe('alert')
    expect(badge().getAttribute('data-tone')).toBe('danger')
    expect(badge().querySelector('svg')).not.toBeNull()
    expect(document.body.querySelector('.ui-modal-surface')!.classList.contains('graph-tm-surface')).toBe(true)
    expect(document.body.querySelector('.ui-modal-surface')!.classList.contains('ui-modal-surface--sm')).toBe(true)
  })

  it('done: green ✓ badge and 확인', () => {
    show({ ...base, phase: 'done', outcome: { kind: 'done', result: { nodeKey: 'gn_7f3a9c' } } as FlowTimeMachineDialog['outcome'] })
    expect(badge().getAttribute('data-icon')).toBe('check-circle')
    expect(badge().getAttribute('data-tone')).toBe('success')
    expect(buttons()).toEqual(['확인'])
  })

  it('conflict with 2 files: the count in the line, both files, no "외" line; 닫기 beside the wide 충돌 창 보기', async () => {
    const wrapper = show(conflictWith(files(2)))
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

  it('conflict with 3 files shows all three', () => {
    show(conflictWith(files(3)))
    expect(q('graph-time-machine-conflict-files')!.querySelectorAll('li')).toHaveLength(3)
    expect(q('graph-time-machine-conflict-more')).toBeNull()
  })

  it('conflict with 50 files: the first 3 and "외 47개 · 전체 목록은 충돌 창에 있습니다"', () => {
    show(conflictWith(files(50)))
    expect(q('graph-time-machine-conflict')!.textContent).toContain('다른 파일 50개는')
    const items = [...q('graph-time-machine-conflict-files')!.querySelectorAll('li')].map((li) => li.textContent!.trim())
    expect(items).toEqual(['src/file1.ts', 'src/file2.ts', 'src/file3.ts', '외 47개 · 전체 목록은 충돌 창에 있습니다'])
    expect(document.body.textContent).not.toContain('src/file4.ts')
  })
})
