import { describe, expect, it } from 'vitest'
import DocumentIoButtons from '@/features/documentWindow/DocumentIoButtons.vue'
import { mountApp } from '@testkit/mount/mountApp'

// The display part of the upload and download group: accessible names, the enabled hint, a disabled reason and the progress spinner.

const view = (enabled: boolean, busy = false, reason: string | null = null) => ({ enabled, busy, reason }) as never

describe('DocumentIoButtons', () => {
  it('names the buttons, hints what they do when enabled, and tells the presses', async () => {
    const { wrapper } = await mountApp(DocumentIoButtons, { props: { upload: view(true), download: view(true) } })
    const [up, down] = wrapper.findAll('button')
    expect([up.attributes('aria-label'), down.attributes('aria-label')]).toEqual(['업로드', '다운로드'])
    expect([up.attributes('title'), down.attributes('title')]).toEqual(['파일 내용으로 문서 전체를 교체', '서버에 저장된 문서를 파일로 받기'])
    expect(wrapper.find('[data-test="document-io-divider"]').attributes('role')).toBe('separator')
    await up.trigger('click')
    await down.trigger('click')
    expect(wrapper.emitted('upload')).toHaveLength(1)
    expect(wrapper.emitted('download')).toHaveLength(1)
  })

  it('keeps a disabled button with its reason, and lets a running one spin and take no press', async () => {
    const { wrapper } = await mountApp(DocumentIoButtons, { props: { upload: view(false, true, 'uploading'), download: view(false, false, 'no_file') } })
    const [up, down] = wrapper.findAll('button')
    expect(up.attributes('disabled')).toBeDefined()
    expect(up.attributes('aria-busy')).toBe('true')
    expect(up.find('.document-io-spinner').exists()).toBe(true)
    expect(up.attributes('title')).toBe('업로드 처리 중')
    expect(down.attributes('title')).toBe('파일 없음')
    expect(down.attributes('disabled')).toBeDefined()
    await up.trigger('click')
    expect(wrapper.emitted('upload')).toBeUndefined()
  })

  it('follows the locale', async () => {
    const { wrapper } = await mountApp(DocumentIoButtons, { props: { upload: view(false, false, 'forbidden'), download: view(true) }, locale: 'en' })
    const [up, down] = wrapper.findAll('button')
    expect(up.attributes('title')).toBe('No permission')
    expect(down.attributes('aria-label')).toBe('Download')
  })
})
