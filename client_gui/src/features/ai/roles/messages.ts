import settingsMessages from '@/features/designer/inspector/features/settings/messages'
const messages = {
  ko: { title: 'AI 역할 기본값', setup: 'AI 설정', instruction: '지시 AI', execution: '실행 AI', review: '검수 AI', not_used: '사용하지 않음', unset: '미설정', legacy: '이전 설정', changed: '설정 변경됨', card_review: '카드 검수 역할 값', unavailable: '카드 AI 역할 설정을 사용할 수 없습니다', owner_chip: '{owner}의 개인 AI', owner_hint: '{owner}의 개인 AI입니다. 이 카드는 소유자의 Agent에서, 소유자의 프로젝트 권한으로 실행됩니다. 다른 AI(시스템 AI·내 AI)로 바꿀 수 있습니다. 이 AI로 되돌리는 것은 소유자만 할 수 있습니다.' },
  en: { title: 'AI role defaults', setup: 'AI setup', instruction: 'Instruction AI', execution: 'Execution AI', review: 'Review AI', not_used: 'Do not use', unset: 'Not configured', legacy: 'Legacy setting', changed: 'Settings changed', card_review: 'Card review role value', unavailable: 'Card AI role settings are unavailable', owner_chip: "{owner}'s personal AI", owner_hint: "This is {owner}'s personal AI. This card runs on the owner's Agent, with the owner's project access. You can change it to another AI (a system AI or your own); only the owner can set it back to this AI." },
  ja: { title: 'AI役割の既定値', setup: 'AI設定', instruction: '指示AI', execution: '実行AI', review: 'レビューAI', not_used: '使用しない', unset: '未設定', legacy: '従来の設定', changed: '設定変更あり', card_review: 'カードのレビュー役割の値', unavailable: 'カードのAI役割設定を利用できません', owner_chip: '{owner}の個人AI', owner_hint: '{owner}の個人AIです。このカードは所有者のAgentで、所有者のプロジェクト権限で実行されます。別のAI(システムAI・自分のAI)に変更できます。このAIに戻せるのは所有者だけです。' },
}
export default messages
export function installAiRoleMessages(composer: { mergeLocaleMessage(locale: string, message: Record<string, unknown>): void }) {
  for (const locale of ['ko', 'en', 'ja'] as const) composer.mergeLocaleMessage(locale, { gui: { aiRoles: messages[locale], inspector: { settings: settingsMessages[locale] } } })
}
