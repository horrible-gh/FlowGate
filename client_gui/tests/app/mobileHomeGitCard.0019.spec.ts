import { mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { useMobileContext } from '@/app/mobile/mobileContext'
import MobileHome from '@/app/mobile/screens/MobileHome.vue'

const ctx = useMobileContext()

function mountHome() {
  return mount(MobileHome, { global: { plugins: [i18n, createPinia()] } })
}

beforeEach(() => {
  i18n.global.locale.value = 'ko'
  ctx.keepFlowOf(null)
  ctx.showHome()
})

describe('mobile Home Git card (F91-11)', () => {
  it('is a button like the other cards and opens the Git tab', async () => {
    const wrapper = mountHome()
    const card = wrapper.get('[data-card="git"]')
    expect(card.element.tagName).toBe('BUTTON')
    expect(card.classes()).toEqual(['mhome-card'])
    expect(card.attributes('disabled')).toBeUndefined()
    expect(card.attributes('aria-disabled')).toBeUndefined()
    await card.trigger('click')
    expect(ctx.state.tab).toBe('git')
  })

  it('shows the hint without an open Flow and the Flow name with one', async () => {
    const wrapper = mountHome()
    expect(wrapper.get('[data-card="git"] .mhome-card-desc').text()).toBe('브랜치 · 변경 · 충돌')
    const sub = wrapper.get('[data-card="git"] .mhome-card-sub')
    expect(sub.text()).toBe('플로우를 열면 볼 수 있습니다')
    expect(sub.classes()).not.toContain('is-flow')
    ctx.openFlow({ projectId: 'p1', moduleId: 'm1', flowId: 'g1', flowName: 'F91 모바일 인터페이스' })
    await wrapper.vm.$nextTick()
    expect(sub.text()).toBe('F91 모바일 인터페이스')
    expect(sub.classes()).toContain('is-flow')
  })

  it.each([
    ['ko', '브랜치 · 변경 · 충돌', '플로우를 열면 볼 수 있습니다', '준비 중'],
    ['en', 'Branch · Changes · Conflicts', 'Open a flow to see it', 'Coming soon'],
    ['ja', 'ブランチ · 変更 · 競合', 'フローを開くと表示されます', '準備中'],
  ])('uses the %s strings and no "coming soon"', (locale, desc, hint, soon) => {
    i18n.global.locale.value = locale as 'ko'
    const wrapper = mountHome()
    expect(wrapper.get('[data-card="git"] .mhome-card-desc').text()).toBe(desc)
    expect(wrapper.get('[data-card="git"] .mhome-card-sub').text()).toBe(hint)
    expect(wrapper.text()).not.toContain(soon)
    expect(wrapper.find('.is-unavailable').exists()).toBe(false)
  })
})
