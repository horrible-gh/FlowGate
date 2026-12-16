import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { openDocument } from '@/features/designer/inspector/openDocument'
import { closeAllDocumentWindows, documentWindowList, documentWindowOf, setDocumentWindowMinimized } from '@/features/documentWindow'
import { windowOpenCapture, type WindowOpenCapture } from '@testkit/browser/windowOpenCapture'

// openDocument puts the document in this tab, in its own modeless window, never in a browser tab: to view it or straight to its editor.
// There is one window per document: a second request brings the open window back, and an edit request turns it to the editor
// without dropping an editor that is open.

const DOC = 'flowgate.v02.0053.0007-TR'
const OTHER = 'flowgate.v02.0053.0006-T'

const windows = () => documentWindowList().map((win) => [win.docId, win.mode])

let tabs: WindowOpenCapture

beforeEach(() => {
  closeAllDocumentWindows()
  tabs = windowOpenCapture()
})

afterEach(() => {
  expect(tabs.calls).toEqual([])
})

describe('openDocument', () => {
  it('opens a document window in view mode by default, with no browser tab and no URL', () => {
    openDocument(DOC)
    expect(windows()).toEqual([[DOC, 'view']])
  })

  it("opens the window straight in its editor for 'edit'", () => {
    openDocument(DOC, 'edit')
    expect(windows()).toEqual([[DOC, 'edit']])
  })

  it('keeps one window per document and cascades several so each stays visible', () => {
    openDocument(DOC)
    openDocument(OTHER)
    openDocument(DOC)
    expect(windows()).toEqual([[DOC, 'view'], [OTHER, 'view']])
    const [first, second] = documentWindowList()
    expect([second.x - first.x, second.y - first.y]).toEqual([28, 28])
  })

  it('restores a minimized window on a second request and asks it to come to the front', () => {
    openDocument(DOC)
    setDocumentWindowMinimized(DOC, true)
    const raise = documentWindowOf(DOC)!.raise
    openDocument(DOC)
    expect(documentWindowOf(DOC)!.minimized).toBe(false)
    expect(documentWindowOf(DOC)!.raise).toBe(raise + 1)
  })

  it('turns an open view to the editor on edit, and leaves an open editor in the editor on view', () => {
    openDocument(DOC)
    openDocument(DOC, 'edit')
    expect(windows()).toEqual([[DOC, 'edit']])
    openDocument(DOC)
    expect(windows()).toEqual([[DOC, 'edit']])
  })

  it('opens nothing for an empty doc_id', () => {
    openDocument('')
    expect(windows()).toEqual([])
  })
})
