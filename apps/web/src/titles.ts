import type { Session, Turn } from './types';

// 前几轮足够看出主题，更早概括能让标题尽快出现
const TITLE_TURNS = 3;

/** 概括之前先显示的标题：第一句提问。 */
export function defaultTitle(turn: Pick<Turn, 'question' | 'image'>) {
  return (turn.question || turn.image?.name || '图片').slice(0, 48);
}

/** 标题仍是第一句提问时才可以替换，用户改过的名字和已经概括的标题都不动。语音打断后可能暂时没有提问，这时也算未概括。 */
export function hasDefaultTitle(session: Session) {
  return !session.turns.length || session.title === defaultTitle(session.turns[0]);
}

/** 用来概括标题的问答。不需要或暂时不能概括时返回 null。 */
export function titleMessages(session: Session) {
  if (!hasDefaultTitle(session) || session.turns.some(turn => turn.pending)) return null;
  const answered = session.turns.filter(turn => turn.question.trim() && turn.text.trim()).slice(0, TITLE_TURNS);
  if (!answered.length) return null;
  return answered.flatMap(turn => [
    { role: 'user' as const, content: turn.question.trim().slice(0, 1000) },
    { role: 'assistant' as const, content: turn.text.trim().slice(0, 1000) },
  ]);
}

/** 同样的提问只尝试一次。前几轮里多了一轮或改了提问时再试，例如第一句只是打招呼。 */
export function titleAttempt(session: Session) {
  return JSON.stringify([session.id, ...session.turns.slice(0, TITLE_TURNS).map(turn => turn.question)]);
}
