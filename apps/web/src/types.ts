export type Theme = 'system' | 'light' | 'dark';

export interface EvidenceField {
  path: string;
  label: string;
  value: string | number;
  unit: string;
}

export interface Citation {
  ref: string;
  title: string;
  tool: string;
  detail: string;
  fields?: EvidenceField[];
}

export interface AgentActivity {
  id: string;
  kind: 'mcp' | 'skills' | 'skill' | 'thinking';
  name: string;
  status: 'start' | 'end' | 'error';
  detail?: string;
  duration_ms?: number;
}

export interface ProgressStep {
  notes?: string[];
  step_id: string;
  activity_id?: string;
  kind?: AgentActivity['kind'];
  name: string;
  status: 'start' | 'end' | 'error';
  detail?: string;
  duration_ms?: number;
  tool?: string;
  args?: Record<string, unknown>;
  summary?: string;
  source?: { model_version?: string; ref_id?: string };
  code?: string;
}

export type ChatMode = 'default' | 'qa';
export interface RouteOffer {
  mode: Exclude<ChatMode, 'default'>;
  deadline: number;
}
export function isChatMode(value: unknown): value is ChatMode {
  return value === 'default' || value === 'qa';
}

export interface Turn {
  runId?: string;
  executedMode?: ChatMode;
  routeOffer?: RouteOffer;
  id: string;
  question: string;
  image?: { id: string; name: string };
  imageInput?: 'text_only' | 'vision';
  text: string;
  checkpointId?: string;
  pending?: boolean;
  stopped?: boolean;
  error?: string;
  progressTextId?: string;
  progressText?: string;
  progress?: ProgressStep[];
  duration_ms?: number;
  citations?: Citation[];
  vote?: 'up' | 'down' | null;
}

export interface Session {
  selectedMode?: ChatMode;
  id: string;
  title: string;
  turns: Turn[];
}
