import { vi } from 'vitest'

export interface DownloadRecord {
  filename: string
  href: string
  /** The Blob behind a `blob:` link, when the page made one. */
  blob: Blob | null
}

export interface DownloadCapture {
  /** Every anchor click that downloads a file, oldest first. Nothing is saved. */
  downloads: DownloadRecord[]
}

/** Record downloads started by clicking an anchor, and give `URL.createObjectURL` a memory-only implementation. */
export function downloadCapture(): DownloadCapture {
  const downloads: DownloadRecord[] = []
  const blobs = new Map<string, Blob>()
  let counter = 0

  class ObjectUrlCapable extends URL {
    static createObjectURL(blob: Blob): string {
      counter += 1
      const href = `blob:http://localhost/${counter}`
      blobs.set(href, blob)
      return href
    }
    static revokeObjectURL(): void {}
  }
  vi.stubGlobal('URL', ObjectUrlCapable)
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function click(this: HTMLAnchorElement) {
    downloads.push({ filename: this.download, href: this.href, blob: blobs.get(this.href) ?? null })
  })
  return { downloads }
}

/** Read the browser's Blob directly; Node's Response does not consume a jsdom Blob. */
export function readBlobText(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result ?? ''))
    reader.onerror = () => reject(reader.error)
    reader.readAsText(blob)
  })
}
