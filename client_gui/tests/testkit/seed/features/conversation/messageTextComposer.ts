// Answers the message text file routes for the composer and message specs, keeping what was uploaded.
import { apiFake, type ReplyInput } from '@testkit/network/apiFake'
import { COMPOSER_FLOW } from '@testkit/seed/features/conversation/messageImageComposer'

export const textIdOf = (n: number): string => `txt_${String(n).padStart(32, '0')}`

/** The server's answer for the n-th uploaded text. */
export const rawText = (n: number) => ({
  text_id: textIdOf(n), size: 1, chars: 1, lines: 1, head: 'server head',
  url: `/flowgate/api/v1/flows/${COMPOSER_FLOW}/message-texts/${textIdOf(n)}/content`,
})

/** Replies for the first uploads and content reads; later uploads get the next numbered text. */
export function serveMessageTexts(options: { uploads?: ReplyInput[]; contents?: ReplyInput[] } = {}) {
  let counter = 0
  const nextText = () => apiFake.ok({ ok: true, text: rawText((counter += 1)) })
  const upload = apiFake.on(`POST /api/v1/flows/${COMPOSER_FLOW}/message-texts`, ...(options.uploads ?? []), nextText)
  const remove = apiFake.on(`DELETE /api/v1/flows/${COMPOSER_FLOW}/message-texts/:text`, apiFake.ok({ ok: true }))
  const content = apiFake.on(`GET /api/v1/flows/${COMPOSER_FLOW}/message-texts/:text/content`,
    ...(options.contents ?? [apiFake.ok(new Blob(['stored text']))]))
  return { upload, remove, content }
}

/** The text of the n-th upload, as the server would store it. */
export function uploadedText(upload: { requests: { body: unknown }[] }, index = 0): Promise<string> {
  const { file } = upload.requests[index].body as { file: File }
  return new Promise((resolve) => {
    const reader = new FileReader()
    reader.onload = () => resolve(reader.result as string)
    reader.readAsText(file)
  })
}
