// display strings of the context menu: owned by this folder and
// used through a local vue-i18n scope that follows the app locale, so the shared catalogs stay as
// they are. Labels follow the mockup; card labels come with the supplied palette definitions.
// a disabled item not connected says why in its tooltip and accessible
// description only — 연결 예정 (planned) or 미구현 (unimplemented).

export const contextMenuMessages = {
  ko: {
    baseBranch: '베이스 브랜치', archive: '아카이브', restore: '복원', groupArchive: '그룹 아카이브', groupRestore: '그룹 복원', groupDelete: '그룹 삭제',
    menu: '메뉴', newGroup: '새 그룹', newFlow: '새 플로우', refresh: '새로 고침', closeProject: '프로젝트 닫기',
    rename: '이름 변경', delete: '삭제', open: '열기', newFolder: '새 폴더',
    newFile: '새 파일', download: '다운로드', upload: '업로드', git: 'Git', changes: '수정 확인',
    revert: '되돌리기', history: '이력', close: '닫기', closeOthers: '다른 탭 닫기', closeAll: '전체 닫기',
    addCard: '카드 추가', paste: '붙여넣기', selectAll: '전체 선택', arrangeLayout: '정렬 · 배치',
    detail: '상세 보기', copy: '복사', copyId: 'ID 복사', editSettings: '공통설정 편집', arrange: '정렬', disconnect: '연결 끊기', continueLine: '본래 라인 잇기',
    takeOut: '메인으로 꺼내기', remove: '제거',
    holdSet: 'Hold 설정', holdRelease: 'Hold 해제', discard: '폐기…', linksFirst: '앞뒤 선을 먼저 정리하세요',
    reasons: { unlinked: 'Git 미연동', unavailable: 'Git 상태를 읽을 수 없음', 'no-worktree': '워크트리 없음', denied: 'Git 읽기 권한 없음', planned: '연결 예정', unimplemented: '미구현' },
  },
  en: {
    baseBranch: 'Base branch', archive: 'Archive', restore: 'Restore', groupArchive: 'Archive group', groupRestore: 'Restore group', groupDelete: 'Delete group',
    menu: 'Menu', newGroup: 'New group', newFlow: 'New flow', refresh: 'Refresh', closeProject: 'Close project',
    rename: 'Rename', delete: 'Delete', open: 'Open', newFolder: 'New folder',
    newFile: 'New file', download: 'Download', upload: 'Upload', git: 'Git', changes: 'View changes',
    revert: 'Revert', history: 'History', close: 'Close', closeOthers: 'Close other tabs', closeAll: 'Close all tabs',
    addCard: 'Add card', paste: 'Paste', selectAll: 'Select all', arrangeLayout: 'Arrange · Layout',
    detail: 'View details', copy: 'Copy', copyId: 'Copy ID', editSettings: 'Edit shared settings', arrange: 'Arrange', disconnect: 'Disconnect', continueLine: 'Continue the original line',
    takeOut: 'Move out to main', remove: 'Remove',
    holdSet: 'Set Hold', holdRelease: 'Release Hold', discard: 'Discard…', linksFirst: 'Tidy the arrows around it first',
    reasons: { unlinked: 'Git not connected', unavailable: 'Git status unavailable', 'no-worktree': 'Worktree missing', denied: 'Git read permission denied', planned: 'Coming soon', unimplemented: 'Not implemented' },
  },
  ja: {
    baseBranch: 'ベースブランチ', archive: 'アーカイブ', restore: '復元', groupArchive: 'グループをアーカイブ', groupRestore: 'グループを復元', groupDelete: 'グループを削除',
    menu: 'メニュー', newGroup: '新規グループ', newFlow: '新規フロー', refresh: '再読み込み', closeProject: 'プロジェクトを閉じる',
    rename: '名前を変更', delete: '削除', open: '開く', newFolder: '新規フォルダー',
    newFile: '新規ファイル', download: 'ダウンロード', upload: 'アップロード', git: 'Git', changes: '変更を確認',
    revert: '元に戻す', history: '履歴', close: '閉じる', closeOthers: '他のタブを閉じる', closeAll: 'すべて閉じる',
    addCard: 'カードを追加', paste: '貼り付け', selectAll: 'すべて選択', arrangeLayout: '整列 · 配置',
    detail: '詳細を表示', copy: 'コピー', copyId: 'IDをコピー', editSettings: '共通設定を編集', arrange: '整列', disconnect: '接続を解除', continueLine: '元のラインを続ける',
    takeOut: 'メインへ取り出す', remove: '取り除く',
    holdSet: 'Hold を設定', holdRelease: 'Hold を解除', discard: '破棄…', linksFirst: '先に前後の線を整理してください',
    reasons: { unlinked: 'Git未接続', unavailable: 'Git状態を取得できません', 'no-worktree': 'ワークツリーなし', denied: 'Git読み取り権限なし', planned: '接続予定', unimplemented: '未実装' },
  },
}

