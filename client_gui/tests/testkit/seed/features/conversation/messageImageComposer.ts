// Mounts the conversation composer over fake message image routes, with the image files and paste events its specs use.
import type { VueWrapper } from '@vue/test-utils'
import { vi } from 'vitest'
import { DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'
import ConversationComposer from '@/features/conversation/ConversationComposer.vue'
import { imageDeps, type ImageSize } from '@/features/conversation/imageResize'
import { downloadCapture } from '@testkit/browser/downloadCapture'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type ReplyInput } from '@testkit/network/apiFake'
import { serveComposerReplies } from '@testkit/seed/features/conversation/composerReplies'

export const COMPOSER_FLOW = 'p.m.0001'
export const COMPOSER_CHAT = 'p.m.0001.0002-CH'

/** The id of the n-th uploaded image. */
export const imageIdOf = (n: number): string => `img_${String(n).padStart(32, '0')}`

/** The server's answer for the n-th uploaded image. */
export const rawImage = (n: number) => ({
  image_id: imageIdOf(n), media_type: 'image/png', size: 3, width: 10, height: 10, url: `/api/v1/flows/${COMPOSER_FLOW}/message-images/x/content`,
})

export const imageFile = (name = 'shot.png', type = 'image/png') => new File([new Uint8Array([1, 2, 3])], name, { type })

const realImageWork = { measure: imageDeps.measure, resize: imageDeps.resize }

/** Gives the browser image steps back to the product; call it after each test that served images. */
export function restoreImageWork(): void {
  imageDeps.measure = realImageWork.measure
  imageDeps.resize = realImageWork.resize
}

export interface MessageImageServing {
  /** Replies for the first uploads; later uploads get the next numbered image. */
  uploads?: ReplyInput[]
  /** Replies for the first content reads; later reads get a small PNG. */
  contents?: ReplyInput[]
  /** What the browser decodes every picked image as (an error: it cannot read it). */
  size?: ImageSize | Error
  /** What the browser makes of an image it shrinks. */
  shrunk?: Blob
}

/** Answers the upload, delete and content routes, gives blob addresses a memory implementation and fakes the image decoding. */
export function serveMessageImages(options: MessageImageServing = {}) {
  downloadCapture()
  let counter = 0
  const nextImage = () => apiFake.ok({ ok: true, image: rawImage((counter += 1)) })
  const upload = apiFake.on(`POST /api/v1/flows/${COMPOSER_FLOW}/message-images`, ...(options.uploads ?? []), nextImage)
  const remove = apiFake.on(`DELETE /api/v1/flows/${COMPOSER_FLOW}/message-images/:image`, apiFake.ok({ ok: true }))
  const content = apiFake.on(
    `GET /api/v1/flows/${COMPOSER_FLOW}/message-images/:image/content`,
    ...(options.contents ?? [apiFake.ok(new Blob(['x'], { type: 'image/png' }))]),
  )
  // jsdom cannot decode or draw an image, so the two browser steps of preparing one are answered here.
  const decoded = options.size ?? { width: 100, height: 80 }
  const resized: ImageSize[] = []
  imageDeps.measure = async () => {
    if (decoded instanceof Error) throw decoded
    return decoded
  }
  imageDeps.resize = async (_file, target) => {
    resized.push(target)
    return options.shrunk ?? new Blob([])
  }
  return { upload, remove, content, resized }
}

/** Mounts the composer on a chat, with its heavy children left out. */
export async function mountComposer(props: Record<string, unknown> = {}) {
  serveComposerReplies()
  const { wrapper } = await mountApp(ConversationComposer, {
    props: {
      chatId: COMPOSER_CHAT,
      projectId: 'p',
      groupId: COMPOSER_FLOW,
      disabled: false,
      settings: DEFAULT_CHAT_SETTINGS,
      savingSettings: false,
      pendingSourceMode: null,
      providers: [],
      selectedProviderId: '',
      providersStatus: 'ready',
      hasProviders: false,
      sending: false,
      running: false,
      runStarting: false,
      cancelling: false,
      copyingMention: false,
      manualCopyText: null,
      onSend: vi.fn(async () => true),
      ...props,
    },
    stubs: { ComposerModelPicker: true, ComposerSourceModes: true, ComposerSettings: true, ComposerToolsMenu: true },
  })
  return wrapper
}

/** Pastes `files` (and `text`) into the input; the returned event tells whether the composer took it. */
export function pasteInto(wrapper: VueWrapper, files: File[], text = ''): Event {
  const event = new Event('paste', { bubbles: true, cancelable: true })
  Object.defineProperty(event, 'clipboardData', { value: { files, items: [], getData: (type: string) => (type === 'text/plain' ? text : '') } })
  wrapper.get('[data-test="conv-input"]').element.dispatchEvent(event)
  return event
}
