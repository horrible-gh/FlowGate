import { describe, expect, it } from 'vitest'
import { h } from 'vue'
import InspectorSlotRow from '@/features/designer/inspector/parts/InspectorSlotRow.vue'
import { mountApp } from '@testkit/mount/mountApp'

const mountRow = async (props: Record<string, unknown>, slots?: Record<string, unknown>, locale?: 'ko' | 'en' | 'ja') =>
  (await mountApp(InspectorSlotRow, { props, slots, locale })).wrapper

const valueChildren = (w: Awaited<ReturnType<typeof mountRow>>) =>
  [...w.get('.inspector-slot-value').element.children].map((el) => el.getAttribute('data-test'))

describe('InspectorSlotRow', () => {
  it('shows a document line with the name, the state badge, the summary and the buttons slot', async () => {
    const w = await mountRow(
      { name: '레포트', id: '0008.0007-TR', state: { label: '검수 대기', tone: 'warning' }, summary: '검수 2회', focus: true },
      { default: () => h('button', { 'data-test': 'open' }, 'open') },
    )
    const line = w.get('[data-test="inspector-slot"]')
    expect(line.attributes('data-kind')).toBe('document')
    expect(line.attributes('data-empty')).toBe('false')
    expect(line.attributes('data-doc')).toBe('0008.0007-TR')
    expect(line.classes()).toContain('is-focus')
    const name = w.get('[data-test="inspector-slot-name"]')
    expect(name.text()).toBe('레포트')
    expect(name.attributes('title')).toBe('레포트')
    expect(name.element.tagName).toBe('SPAN')
    const badge = w.get('[data-test="inspector-slot-state"]')
    expect(badge.attributes('data-tone')).toBe('warning')
    expect(badge.attributes('data-kind')).toBe('badge')
    expect(badge.attributes('title')).toBe('검수 대기')
    expect(badge.text()).toBe('검수 대기')
    expect(badge.classes()).not.toContain('is-quiet')
    expect(w.find('[data-test="inspector-status-chip"]').exists()).toBe(false)
    expect(w.get('[data-test="inspector-slot-summary"]').text()).toBe('검수 2회')
    expect(w.get('[data-test="inspector-slot-buttons"] [data-test="open"]').exists()).toBe(true)
    expect(w.find('[data-test="inspector-slot-progress"]').exists()).toBe(false)
    // No icon box before the name.
    expect(w.text()).not.toMatch(/📝|▤|🧪/)
  })

  it('makes the name a button that emits open when the line is openable', async () => {
    const w = await mountRow({ name: '지시서', id: 'doc-t', openable: true, state: { label: '수정됨', tone: 'info' } })
    const name = w.get('[data-test="inspector-slot-name"]')
    expect(name.element.tagName).toBe('BUTTON')
    expect(name.classes()).toContain('is-link')
    await name.trigger('click')
    expect(w.emitted('open')).toHaveLength(1)
  })

  it('adds the sub text and the title of the state to the badge tooltip while the badge shows the label', async () => {
    const w = await mountRow({ name: '확인 결과', state: { label: '보류', tone: 'hold', sub: '2/4', title: '확인 완료' } })
    const badge = w.get('[data-test="inspector-slot-state"]')
    expect(badge.attributes('title')).toBe('보류 · 2/4 · 확인 완료')
    expect(badge.text()).toBe('보류')
  })

  it('draws a settled state as a dim badge and draws nothing for a neutral state or no state', async () => {
    const done = await mountRow({ name: '지시서', id: 'doc-t', state: { label: '승인됨', tone: 'success' } })
    const badge = done.get('[data-test="inspector-slot-state"]')
    expect(badge.text()).toBe('승인됨')
    expect(badge.classes()).toContain('is-quiet')
    const writing = await mountRow({ name: '지시서', id: 'doc-t', state: { label: '작성 중', tone: 'neutral' } })
    expect(writing.find('[data-test="inspector-slot-state"]').exists()).toBe(false)
    expect(writing.text()).toBe('지시서')
    const unknown = await mountRow({ name: '레포트', id: 'doc-tr' })
    expect(unknown.find('[data-test="inspector-slot-state"]').exists()).toBe(false)
  })

  it('says why a line has no document, with the caller words or else the common sentence', async () => {
    const w = await mountRow({ name: '레포트', empty: true, emptyText: '실행 후' })
    const line = w.get('[data-test="inspector-slot"]')
    expect(line.attributes('data-empty')).toBe('true')
    expect(line.classes()).toContain('is-empty')
    const why = w.get('[data-test="inspector-slot-state"]')
    expect(why.attributes('data-tone')).toBe('none')
    expect(why.attributes('data-kind')).toBe('empty')
    expect(why.attributes('title')).toBe('실행 후')
    expect(why.text()).toBe('실행 후')
    const plain = await mountRow({ name: '지시서', empty: true })
    expect(plain.get('[data-test="inspector-slot-state"]').text()).toBe('문서 없음')
    expect(plain.text()).not.toContain('아직 없음')
  })

  it('clamps the progress bar of a result line to 0..100 and marks a failed line as danger', async () => {
    const w = await mountRow({ kind: 'result', name: '레포트', state: { label: '진행 중', tone: 'running' }, summary: 'automated 12/49', progress: 124 })
    expect(w.get('[data-test="inspector-slot"]').attributes('data-kind')).toBe('result')
    expect(w.get('[data-test="inspector-slot-state"]').attributes('data-tone')).toBe('running')
    const bar = w.get('[data-test="inspector-slot-progress"]')
    expect(bar.attributes('aria-valuenow')).toBe('100')
    expect((bar.element.firstElementChild as HTMLElement).style.width).toBe('100%')
    const failed = await mountRow({ name: '레포트', empty: true, emptyText: '실패 · 제한 시간 초과', danger: true })
    expect(failed.get('[data-test="inspector-slot"]').classes()).toContain('is-danger')
  })

  it('shows an unreadable body as a small warning mark beside the state, named by aria-label and tooltip', async () => {
    const w = await mountRow(
      { name: '요구사항', id: 'doc-r', bodyState: 'file_not_found', openable: true, state: { label: '승인됨', tone: 'success' } },
      { default: () => [h('button', { 'data-test': 'history' }, 'history'), h('button', { 'data-test': 'open' }, 'open')] },
    )
    const mark = w.get('[data-test="inspector-slot-unreadable"]')
    expect(mark.text()).toBe('⚠')
    expect(mark.attributes('role')).toBe('img')
    expect(mark.attributes('aria-label')).toBe('본문 읽기 불가')
    expect(mark.attributes('title')).toBe('파일 없음')
    expect(mark.classes()).toContain('inspector-slot-unreadable')
    const buttons = w.get('[data-test="inspector-slot-buttons"]').element
    expect([...buttons.children].map((el) => el.getAttribute('data-test'))).toEqual(['history', 'open'])
    const value = w.get('.inspector-slot-value')
    expect(mark.element.parentElement).toBe(value.element)
    expect(valueChildren(w)).toEqual(['inspector-slot-state', 'inspector-slot-unreadable'])
    expect(value.get('[data-test="inspector-slot-state"]').text()).toBe('승인됨')
    expect(w.text()).not.toContain('본문 읽기 불가')
    // A warning line keeps its badge, mark and buttons whole on a narrow list: what follows the badge gives way first.
    expect(w.get('[data-test="inspector-slot"]').classes()).toContain('is-state-first')

    const summed = await mountRow({ name: '시나리오', id: 'doc-ts', bodyState: 'read_error', state: { label: '검수 대기', tone: 'warning' }, summary: '12/49', progress: 40 })
    expect(summed.get('[data-test="inspector-slot"]').classes()).toContain('is-state-first')
    expect(valueChildren(summed)).toEqual(['inspector-slot-state', 'inspector-slot-unreadable', 'inspector-slot-summary', 'inspector-slot-progress'])

    const slotted = await mountRow(
      { name: '시나리오', id: 'doc-ts', bodyState: 'file_not_found', state: { label: '검수 대기', tone: 'warning' } },
      { summary: () => h('span', { 'data-test': 'own-summary' }, 'Git 정상') },
    )
    expect(slotted.get('[data-test="inspector-slot"]').classes()).toContain('is-state-first')
    expect(valueChildren(slotted)).toEqual(['inspector-slot-state', 'inspector-slot-unreadable', 'own-summary'])
    expect(slotted.find('[data-test="inspector-slot-buttons"] [data-test="inspector-slot-unreadable"]').exists()).toBe(false)

    // Without a state badge (a neutral state) the mark comes first, right after the name.
    const plain = await mountRow({ name: '지시서', id: 'doc-t', bodyState: 'path_unresolved', state: { label: '작성 중', tone: 'neutral' } })
    expect(valueChildren(plain)).toEqual(['inspector-slot-unreadable'])
    expect(plain.get('[data-test="inspector-slot-unreadable"]').attributes('title')).toBe('경로 해석 실패')

    const readable = await mountRow({ name: '요구사항', id: 'doc-r', state: { label: '승인됨', tone: 'success' } })
    expect(readable.get('[data-test="inspector-slot"]').classes()).not.toContain('is-state-first')
    const en = await mountRow({ name: 'Requirement', id: 'doc-r', bodyState: 'read_error' }, undefined, 'en')
    expect(en.get('[data-test="inspector-slot-unreadable"]').attributes('aria-label')).toBe('Body unreadable')
    const readableBody = await mountRow({ name: '요구사항', id: 'doc-r', bodyState: 'readable' }, undefined, 'en')
    expect(readableBody.find('[data-test="inspector-slot-unreadable"]').exists()).toBe(false)
  })
})
