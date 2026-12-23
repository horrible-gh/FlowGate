// Words of the Flow terminal. Korean and English are the contract; Japanese follows the other
// Designer windows so a Japanese screen never falls back to English half-way.
type ExitWord = 'closed' | 'reboot' | 'shell_exit' | 'error'

const ko = {
  title: '터미널', tabMark: '터미널 열림',
  limitTitle: (max: number) => `터미널은 ${max}개까지 열 수 있습니다`,
  running: '실행 중', used: (ago: string) => `${ago} 사용`,
  end: '끝내기', endedRow: '끝남', openTerminal: '터미널 열기',
  notAdmin: '관리자만 터미널을 쓸 수 있습니다', failed: '터미널을 열지 못했습니다. 다시 시도해 주세요.',
  noCwd: '이 플로우의 작업 폴더가 서버에 없습니다 — 워크트리나 프로젝트 체크아웃을 먼저 준비해 주세요',
  connecting: '연결 중…', cwd: '실행 위치', minimize: '최소화', restore: '복원', close: '창 닫기',
  cardRunning: '카드 실행 중 — 같은 폴더를 고치면 충돌할 수 있음',
  reopen: '새로 열기',
  exit: { closed: '세션이 끝났습니다', reboot: '서버가 재부팅되어 셸이 끝났습니다', shell_exit: '셸이 끝났습니다', error: '오류로 끝났습니다' } as Record<ExitWord, string>,
  exitCode: (code: number) => `종료 코드 ${code}`,
  confirmTitle: '실행 중인 명령이 있습니다',
  confirmClose: '닫기', cancel: '취소', dismiss: '알림 닫기',
  // Modeless ↔ Designer (filling the Designer area under the Flow tabs).
  toDesigner: '디자이너로', toModeless: '모달리스로', endShell: '닫기 (셸 끝내기)',
}
type Words = typeof ko

const en: Words = {
  title: 'Terminal', tabMark: 'Terminal open',
  limitTitle: max => `Up to ${max} terminals can be open`,
  running: 'Running', used: ago => `Used ${ago}`,
  end: 'End', endedRow: 'Ended', openTerminal: 'Open terminal',
  notAdmin: 'Only administrators can use the terminal', failed: 'Could not open the terminal. Please try again.',
  noCwd: "This Flow has no working folder on the server — prepare its worktree or the project checkout first",
  connecting: 'Connecting…', cwd: 'Working folder', minimize: 'Minimize', restore: 'Restore', close: 'Close window',
  cardRunning: 'A card is running — editing the same folder may conflict',
  reopen: 'Open again',
  exit: { closed: 'The session has ended', reboot: 'The shell ended because the server rebooted', shell_exit: 'The shell exited', error: 'Ended with an error' },
  exitCode: code => `exit code ${code}`,
  confirmTitle: 'A command is running',
  confirmClose: 'Close', cancel: 'Cancel', dismiss: 'Dismiss',
  toDesigner: 'To Designer', toModeless: 'To modeless', endShell: 'Close (end the shell)',
}

const ja: Words = {
  title: 'ターミナル', tabMark: 'ターミナル表示中',
  limitTitle: max => `ターミナルは${max}つまで開けます`,
  running: '実行中', used: ago => `${ago}に使用`,
  end: '終了する', endedRow: '終了', openTerminal: 'ターミナルを開く',
  notAdmin: 'ターミナルは管理者のみ使用できます', failed: 'ターミナルを開けませんでした。もう一度お試しください。',
  noCwd: 'このフローの作業フォルダがサーバーにありません — 先にワークツリーかプロジェクトのチェックアウトを用意してください',
  connecting: '接続中…', cwd: '実行フォルダ', minimize: '最小化', restore: '元に戻す', close: 'ウィンドウを閉じる',
  cardRunning: 'カード実行中 — 同じフォルダを編集すると競合する可能性があります',
  reopen: '新しく開く',
  exit: { closed: 'セッションが終了しました', reboot: 'サーバーが再起動したためシェルが終了しました', shell_exit: 'シェルが終了しました', error: 'エラーで終了しました' },
  exitCode: code => `終了コード ${code}`,
  confirmTitle: '実行中のコマンドがあります',
  confirmClose: '閉じる', cancel: 'キャンセル', dismiss: '通知を閉じる',
  toDesigner: 'デザイナーへ', toModeless: 'モードレスへ', endShell: '閉じる (シェル終了)',
}

export const words: Record<'ko' | 'en' | 'ja', Words> = { ko, en, ja }
export function wordsFor(locale: string): Words {
  return words[locale as keyof typeof words] ?? words.en
}
export type { ExitWord, Words }
