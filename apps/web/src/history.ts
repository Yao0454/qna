import { isChatMode, type Session, type Turn } from './types';

const HISTORY_KEY = 'qna.history.v1';

interface History {
  sessions: Session[];
  active: string | null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function isTurn(turn: unknown): turn is Turn {
  return isRecord(turn) && typeof turn.id === 'string' && typeof turn.question === 'string'
    && typeof turn.text === 'string';
}

export function loadHistory(): History {
  const empty: History = { sessions: [], active: null };
  try {
    const stored: unknown = JSON.parse(localStorage.getItem(HISTORY_KEY) ?? 'null');
    if (!isRecord(stored) || !Array.isArray(stored.sessions)) return empty;
    const sessions: Session[] = [];
    for (const entry of stored.sessions as unknown[]) {
      if (!isRecord(entry) || typeof entry.id !== 'string' || typeof entry.title !== 'string'
        || !Array.isArray(entry.turns)) continue;
      const turns = (entry.turns as unknown[]).filter(isTurn).map(turn =>
        turn.pending && !(typeof turn.runId === 'string' && /^[a-f0-9]{32}$/.test(turn.runId))
          ? { ...turn, pending: false, stopped: true } : turn);
      if (turns.length) sessions.push({ id: entry.id, title: entry.title, ...(isChatMode(entry.selectedMode) ? { selectedMode: entry.selectedMode } : {}), turns });
    }
    const active = typeof stored.active === 'string' && sessions.some(s => s.id === stored.active)
      ? stored.active : null;
    return { sessions, active };
  } catch {
    return empty;
  }
}

export function saveHistory(sessions: Session[], active: string | null) {
  localStorage.setItem(HISTORY_KEY, JSON.stringify({ sessions, active }));
}
