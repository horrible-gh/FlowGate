import type { VueWrapper } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import GlobalSearch from '@/features/designer/top/GlobalSearch.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'

// A press somewhere outside the search closes its panel.
async function clickOutside() {
  document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }))
  await settle(2)
}

const get = (wrapper: VueWrapper, test: string) => wrapper.get(`[data-test="${test}"]`)

describe('GlobalSearch', () => {
  it('shows the scopes and examples on focus and keeps the chosen scope after the panel closes', async () => {
    const { wrapper } = await mountApp(GlobalSearch)
    expect(wrapper.find('[data-test="designer-search-assist"]').exists()).toBe(false)

    await get(wrapper, 'designer-search-input').trigger('focus')
    const assist = get(wrapper, 'designer-search-assist')
    expect(assist.findAll('[data-test="designer-search-scope"]').map((button) => button.text())).toEqual(['전체', '플로우', 'Node', '파일', '문서'])
    expect(assist.get('[aria-checked="true"]').text()).toBe('전체')
    expect(assist.findAll('[data-test="designer-search-example"]').map((button) => button.text())).toEqual([
      'Designer', '문서 ID · 0675', '파일 · workflow.py', '플로우 · 인증 오류 조사',
    ])

    await assist.get('[data-scope="node"]').trigger('click')
    expect(get(wrapper, 'designer-search-scope-chip').text()).toContain('Node')
    expect(get(wrapper, 'designer-search-input').attributes('placeholder')).toBe('Node 이름 또는 ID로 검색...')

    await clickOutside()
    expect(wrapper.find('[data-test="designer-search-assist"]').exists()).toBe(false)
    expect(get(wrapper, 'designer-search-scope-chip').text()).toContain('Node')
    expect(get(wrapper, 'designer-search-input').attributes('placeholder')).toBe('Node 이름 또는 ID로 검색...')

    // The chip opens the panel again with the kept scope selected.
    await get(wrapper, 'designer-search-scope-chip').trigger('click')
    expect(get(wrapper, 'designer-search-assist').get('[aria-checked="true"]').attributes('data-scope')).toBe('node')
  })

  it('puts an example into the input and closes the panel on Escape', async () => {
    const { wrapper } = await mountApp(GlobalSearch)
    await get(wrapper, 'designer-search-input').trigger('focus')
    await get(wrapper, 'designer-search-assist').get('[data-example="file_name"]').trigger('click')
    expect((get(wrapper, 'designer-search-input').element as HTMLInputElement).value).toBe('workflow.py')

    await get(wrapper, 'designer-search-input').trigger('keydown', { key: 'Escape' })
    expect(wrapper.find('[data-test="designer-search-assist"]').exists()).toBe(false)
  })
})
