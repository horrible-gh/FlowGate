// The Markdown viewer renders a stored document body without its frontmatter and next-document header, offers the
// body copy, shows an unwritten file as an empty document, retries a failed read, and reads again when the server
// says its document changed.
import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import MdViewer from '@/features/documentWindow/MdViewer.vue'
import { apiFake } from '@testkit/network/apiFake'
import { notFound, serverError } from '@testkit/network/httpErrors'
import { clipboardFake, type ClipboardFake } from '@testkit/browser/clipboardFake'
import { windowOpenCapture } from '@testkit/browser/windowOpenCapture'
import { mountApp } from '@testkit/mount/mountApp'
import { exposed } from '@testkit/mount/exposed'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const DOC = 'flowgate.v02.0053.0007-TR'
const CONTENT = 'GET /api/v1/documents/content'
const BODY = [
  '---',
  'title: 작업레포트',
  '---',
  '',
  'next_type: TR',
  'next_type_detail: 작업레포트',
  'project: flowgate',
  'module: v02',
  'group: 0053',
  'title: 작업레포트',
  'target_id: R0001',
  '',
  '# 작업레포트',
  '',
  '| 항목 | 결과 |',
  '|---|---|',
  '| 테스트 | 통과 |',
  '',
  '- 하나',
  '- 둘',
  '',
  '```ts',
  'const a = 1',
  '```',
  '',
].join('\n')

interface ViewerExposed {
  status: { state: string; recoverable: boolean; recovering: boolean }
}

let clipboard: ClipboardFake
let clock: FakeClock

beforeEach(() => {
  clipboard = clipboardFake()
  clock = fakeClock()
})

async function mountViewer(docId: string | null = DOC): Promise<VueWrapper> {
  const { wrapper } = await mountApp(MdViewer, { props: { docId } })
  await settle(3)
  return wrapper as unknown as VueWrapper
}

const el = (wrapper: VueWrapper, id: string) => wrapper.find(`[data-test="${id}"]`)

describe('the viewer renders a readable body', () => {
  it('reads the document and renders GFM: heading, table, list and code, frontmatter and next header stripped', async () => {
    const read = apiFake.on(CONTENT, apiFake.ok({ content: BODY }))
    const w = await mountViewer()
    await waitUntil(() => expect(el(w, 'md-viewer-content').exists()).toBe(true))
    expect(read.requests).toHaveLength(1)
    expect(read.requests[0]!.query.doc_id).toBe(DOC)
    const content = el(w, 'md-viewer-content')
    expect(content.find('h1').text()).toBe('작업레포트')
    expect(content.findAll('td').map((cell) => cell.text())).toEqual(['테스트', '통과'])
    expect(content.findAll('li').map((item) => item.text())).toEqual(['하나', '둘'])
    expect(content.find('pre code').text()).toBe('const a = 1')
    expect(content.find('.code-copy-btn').attributes('aria-label')).toBe('코드 복사')
    expect(content.text()).not.toContain('next_type')
    expect(content.text()).not.toContain('title:')
    expect(el(w, 'md-viewer-copy').attributes('title')).toBe('Markdown 복사')
    // The body copy is the one copy: there is no "with header" button.
    expect(el(w, 'md-viewer-copy-header').exists()).toBe(false)
    expect(w.findAll('.md-viewer__toolbar button')).toHaveLength(1)
  })

  it.each([
    ['# 본문', 'body'],
    ['---\ntitle: 빈 문서\n---\n', 'empty'],
  ] as const)('reports a readable body %j as %s for the window footer', async (content, state) => {
    apiFake.on(CONTENT, apiFake.ok({ content }))
    const w = await mountViewer()
    await waitUntil(() => expect(exposed<ViewerExposed>(w).status).toEqual({ state, recoverable: false, recovering: false }))
  })
})

describe('the viewer shows an unwritten file and a failed read', () => {
  it('a document whose file is not written yet is an empty document: no text, no toolbar, no regenerate', async () => {
    apiFake.on(CONTENT, notFound('file not written'))
    const w = await mountViewer()
    await waitUntil(() => expect(el(w, 'md-viewer-content').exists()).toBe(true))
    expect(el(w, 'md-viewer-content').text()).toBe('')
    expect(el(w, 'md-viewer-copy').exists()).toBe(false)
    expect(w.text()).toBe('')
  })

  it('a failed read shows a short reason and a retry that reads again', async () => {
    apiFake.on(CONTENT, serverError(), apiFake.ok({ content: '# 다시 읽음' }))
    const w = await mountViewer()
    await waitUntil(() => expect(el(w, 'md-viewer-error').text()).toContain('불러오지 못했습니다'))
    expect(exposed<ViewerExposed>(w).status.state).toBe('error')
    await el(w, 'md-viewer-retry').trigger('click')
    await waitUntil(() => expect(el(w, 'md-viewer-content').find('h1').text()).toBe('다시 읽음'))
    expect(el(w, 'md-viewer-error').exists()).toBe(false)
  })
})

describe('the body copy', () => {
  it('copies the body without the frontmatter; the button shows a check mark for a moment', async () => {
    apiFake.on(CONTENT, apiFake.ok({ content: '---\na: 1\n---\n# 본문\n' }))
    const w = await mountViewer()
    await waitUntil(() => expect(el(w, 'md-viewer-content').find('h1').text()).toBe('본문'))
    await el(w, 'md-viewer-copy').trigger('click')
    await waitUntil(() => expect(el(w, 'md-viewer-copy').text()).toBe('✓'))
    expect(clipboard.writes).toEqual(['# 본문\n'])
  })

  it('a failed copy marks the button instead of opening a fallback', async () => {
    apiFake.on(CONTENT, apiFake.ok({ content: '# 본문' }))
    const w = await mountViewer()
    await waitUntil(() => expect(el(w, 'md-viewer-copy').exists()).toBe(true))
    clipboard.rejectNext()
    await el(w, 'md-viewer-copy').trigger('click')
    await waitUntil(() => expect(el(w, 'md-viewer-copy').text()).toBe('✕'))
    expect(el(w, 'md-viewer-copy').attributes('title')).toBe('복사하지 못했습니다')
    expect(clipboard.writes).toEqual([])
  })
})

describe('links in the body open in a new window, not in FlowGate\'s tab', () => {
  const LINKS = [
    '[시안](https://mirageglass.stg/v/0n280p8z/)',
    '',
    'http://mirageglass.stg/v/trv8o7ut/',
    '',
    '[메일](mailto:qa@example.com)',
    '',
    '[아래로](#notes)',
    '',
    'raw <a href="https://example.com/raw">HTML link</a> and <a href="#notes">HTML anchor</a>',
    '',
  ].join('\n')

  it('a Markdown link and a bare address get target=_blank; a page anchor does not', async () => {
    apiFake.on(CONTENT, apiFake.ok({ content: LINKS }))
    const w = await mountViewer()
    await waitUntil(() => expect(el(w, 'md-viewer-content').findAll('a').length).toBeGreaterThan(0))
    const link = (href: string) => el(w, 'md-viewer-content').find(`a[href="${href}"]`)
    for (const href of ['https://mirageglass.stg/v/0n280p8z/', 'http://mirageglass.stg/v/trv8o7ut/', 'mailto:qa@example.com']) {
      expect(link(href).attributes('target')).toBe('_blank')
      expect(link(href).attributes('rel')).toBe('noopener noreferrer')
    }
    expect(link('https://mirageglass.stg/v/0n280p8z/').text()).toBe('시안')
    expect(el(w, 'md-viewer-content').findAll('a[href="#notes"]').every((a) => a.attributes('target') === undefined)).toBe(true)
  })

  it('a raw HTML web link opens through window.open in a new window; a page anchor is left alone', async () => {
    const opened = windowOpenCapture()
    apiFake.on(CONTENT, apiFake.ok({ content: LINKS }))
    const w = await mountViewer()
    await waitUntil(() => expect(el(w, 'md-viewer-content').find('a[href="https://example.com/raw"]').exists()).toBe(true))
    const raw = el(w, 'md-viewer-content').find('a[href="https://example.com/raw"]')
    expect(raw.attributes('target')).toBeUndefined()
    const click = new MouseEvent('click', { bubbles: true, cancelable: true })
    raw.element.dispatchEvent(click)
    expect(click.defaultPrevented).toBe(true)
    expect(opened.calls).toEqual([{ url: 'https://example.com/raw', target: '_blank', features: 'noopener,noreferrer' }])
    const anchorClick = new MouseEvent('click', { bubbles: true, cancelable: true })
    el(w, 'md-viewer-content').findAll('a[href="#notes"]').at(-1)!.element.dispatchEvent(anchorClick)
    expect(anchorClick.defaultPrevented).toBe(false)
    expect(opened.calls).toHaveLength(1)
  })
})

describe('the viewer follows its document', () => {
  it('reads again when the server says this document changed, not for another one', async () => {
    const read = apiFake.on(CONTENT, apiFake.ok({ content: '# 처음' }), apiFake.ok({ content: '# 바뀜' }))
    const w = await mountViewer()
    await waitUntil(() => expect(el(w, 'md-viewer-content').find('h1').text()).toBe('처음'))
    window.dispatchEvent(new CustomEvent('fg:document_content_changed', { detail: { doc_id: 'other-doc' } }))
    window.dispatchEvent(new CustomEvent('fg:document_content_changed', { detail: { doc_id: DOC, revision_no: 2 } }))
    await clock.advance(300)
    await settle(3)
    expect(read.requests).toHaveLength(2)
    expect(el(w, 'md-viewer-content').find('h1').text()).toBe('바뀜')
  })
})
