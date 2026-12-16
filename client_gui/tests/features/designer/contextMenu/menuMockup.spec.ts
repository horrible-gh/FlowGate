/**
 * The 11 menu kinds drawn as the mockup's menu definitions (transcribed here: icon + words per item, "|" a separator,
 * "!" danger, "›" a submenu with its children), and the state of each item (run / awaiting integration / unimplemented).
 */
import { afterEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { connectedNow, modelFor, targets } from '@testkit/seed/features/designer/contextMenu/menuFixtures'
import { menu, openMenu } from '@testkit/seed/features/designer/contextMenu/menuView'
import { settle } from '@testkit/time/settle'

let wrapper: VueWrapper | null = null
afterEach(() => {
  wrapper?.unmount(); wrapper = null
})
async function setup(model: ReturnType<typeof modelFor>) {
  const opened = await openMenu(model)
  wrapper = opened.wrapper
  return opened
}

describe('the 11 kinds against the mockup menu definitions', () => {
  const G = ['≋ 수정 확인', '↶ 되돌리기!', '◷ 이력']
  const C = ['기본 설계', '프로토콜', '로직', 'DB설계', '조사', '작업', '테스트', '확인', '실행'].map((label) => '＋ ' + label)
  const MOCKUP: Array<[string, (string | [string, string[]])[]]> = [
    ['project', ['＋ 새 그룹']],
    ['group', ['＋ 새 플로우', '|', '✎ 이름 변경']],
    ['flow', ['✎ 이름 변경', '|', '× 삭제!']],
    ['folder', ['↗ 열기', '|', '＋ 새 폴더', '＋ 새 파일', '|', '✎ 이름 변경', '↓ 다운로드', '↑ 업로드', ['⑂ Git ›', G], '|', '× 삭제!']],
    ['file', ['↗ 열기', '|', '✎ 이름 변경', '↓ 다운로드', ['⑂ Git ›', G], '|', '× 삭제!']],
    ['tab', ['× 닫기', '⊟ 다른 탭 닫기', '☒ 전체 닫기']],
    ['canvas', [['＋ 카드 추가 ›', C], '|', '▣ 붙여넣기', '▢ 전체 선택', '|', '≡ 정렬 · 배치']],
    ['node', ['ⓘ 상세 보기', '|', '▣ 복사', '|', '× 삭제!']],
    ['multi', ['⚙ 공통설정 편집', '|', '▣ 복사', '≡ 정렬', '|', '× 삭제!']],
    ['edge', ['⌁ 연결 해제!']],
    ['palette', ['＋ 카드 추가']],
  ]
  const PLANNED = new Set(['group.rename', 'flow.rename', 'flow.delete', 'folder.newFolder', 'folder.newFile', 'folder.download',
    'folder.upload', 'folder.delete', 'file.download', 'file.git.changes', 'file.delete'])
  const RUN = new Set<string>(connectedNow)
  const draw = (level: number) => Array.from(document.querySelectorAll<HTMLElement>(`[data-designer-context-menu] [data-level="${level}"] > *`))
    .filter((el) => !el.hasAttribute('hidden'))
    .map((el) => el.getAttribute('role') === 'separator' ? '|'
      : Array.from(el.children).map((cell) => cell.textContent!.trim()).join(' ') + (el.classList.contains('danger') ? '!' : ''))
  it.each(MOCKUP.map(([kind, expected], i) => [kind, expected, i] as const))('%s: icons, words, separators, danger and arrow as the mockup', async (_kind, expected, i) => {
    await setup(modelFor(targets[i]))
    const top = expected.map((entry) => (Array.isArray(entry) ? entry[0] : entry))
    expect(draw(0)).toEqual(top)
    for (const entry of expected) {
      if (!Array.isArray(entry)) continue
      const parent = Array.from(menu().querySelectorAll<HTMLElement>('[role="menuitem"]')).find((el) => el.textContent!.includes(entry[0].split(' ')[1]))!
      parent.dispatchEvent(new MouseEvent('mouseenter'))
      await settle()
      expect(draw(1)).toEqual(entry[1])
    }
  })
  it.each(MOCKUP.map(([kind], i) => [kind, i] as const))('%s: the state of each item is run, planned or unimplemented (disabled, with its tooltip)', async (_kind, i) => {
    await setup(modelFor(targets[i], connectedNow))
    const shown = (level: number) => Array.from(document.querySelectorAll<HTMLElement>(`[data-designer-context-menu] [data-level="${level}"] [role="menuitem"]`))
    const check = (entry: HTMLElement) => {
      const name = entry.dataset.key!
      const command = name.split(':')[0]
      if (entry.getAttribute('aria-haspopup')) return
      if (RUN.has(command)) expect([name, entry.getAttribute('aria-disabled'), entry.title]).toEqual([name, 'false', ''])
      else expect([name, entry.getAttribute('aria-disabled'), entry.title]).toEqual([name, 'true', PLANNED.has(command) ? '연결 예정' : '미구현'])
    }
    shown(0).forEach(check)
    for (const parent of shown(0).filter((entry) => entry.getAttribute('aria-haspopup'))) {
      parent.dispatchEvent(new MouseEvent('mouseenter'))
      await settle()
      shown(1).forEach(check)
    }
  })
})
