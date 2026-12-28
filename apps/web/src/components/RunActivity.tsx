import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { Brain, BookOpen, Check, ChevronRight, CircleAlert, FileText, Plug, Square, Wrench } from 'lucide-react';
import { TOOL_LABELS, reportText } from '../display';
import type { Citation, ProgressStep, Turn } from '../types';
import './run-activity.css';

const icons = { thinking: Brain, mcp: Plug, skills: BookOpen, skill: FileText, tool: Wrench };

function duration(ms: number) {
  if (ms < 1000) return `${Math.round(ms)} 毫秒`;
  return `${Number((ms / 1000).toFixed(1))} 秒`;
}

function progressLabel(step: ProgressStep) {
  if (step.kind === 'thinking') return step.status === 'end' ? '已整理本轮判断' : '正在整理判断';
  if (step.kind === 'skills') return step.status === 'end' ? '已找到可用的技能' : '正在查找可用的技能';
  if (step.kind === 'skill') return step.status === 'start' ? '正在查阅技能说明' : '已查阅技能说明';
  if (step.kind === 'mcp') {
    if (step.activity_id === 'mcp-connect' || step.step_id.endsWith(':mcp-connect')) {
      return step.status === 'end' ? '已连接工具服务' : '连接工具服务';
    }
    return step.status === 'end' ? '已获取可用工具' : '正在获取可用工具';
  }
  return TOOL_LABELS[step.tool ?? ''] ?? step.name;
}

function ActivityRow({ step, running, stopped, citation, onEvidence }: {
  step: ProgressStep; running: boolean; stopped: boolean; citation?: Citation; onEvidence: (ref: string) => void;
}) {
  const Icon = icons[step.kind ?? 'tool'];
  const failed = step.status === 'error' || Boolean(step.code);
  const active = step.status === 'start' && running && !failed;
  const finished = step.status === 'end' && !failed;
  const status = failed ? '需要复查' : finished ? '已完成' : active ? '进行中'
    : stopped ? '已停止' : '未完成';
  const failure = step.summary ?? '这一步暂时未完成，可稍后重试。';
  const statusIcon = failed ? <CircleAlert size={12} /> : finished ? <Check size={12} className="run-check" /> : active
    ? <span className="run-pulse" /> : stopped ? <Square size={10} /> : null;
  const heading = <>
    <span className="run-step-name">{progressLabel(step)}</span>
    <span className="run-step-meta" data-failed={failed}>
      <span className="run-status-icon" aria-hidden="true">{statusIcon}</span><span className="sr-only">{status}</span>
      {step.duration_ms != null && <time>{duration(step.duration_ms)}</time>}
      {!running && !failed && !finished && <span aria-hidden="true">{status}</span>}
    </span>
  </>;
  const canShowEvidence = Boolean(citation?.fields?.length);
  return <li className="run-row">
    <Icon className="run-icon" size={14} aria-hidden="true" />
    {step.kind === 'thinking' && step.notes?.length ? <div className="run-row-detail">
      <div className="run-row-label">{heading}</div>
      <ul className="run-notes">{step.notes.map((note, index) =>
        <li key={index}>{reportText(note, [])}</li>)}</ul>
    </div> : canShowEvidence ? <details className="run-row-detail">
      <summary>{heading}<ChevronRight className="run-row-chevron" size={12} aria-hidden="true" /></summary>
      <div className="run-detail-body">
        {failed && <p>{failure}</p>}
        <dl className="run-values">{citation!.fields!.slice(0, 5).map(field =>
          <div key={field.path}><dt>{field.label}</dt><dd>{field.value} {field.unit}</dd></div>)}</dl>
        {citation && <button type="button" className="run-evidence" onClick={() => onEvidence(citation.ref)}>
          查看溯源<ChevronRight size={12} />
        </button>}
      </div>
    </details> : failed ? <details className="run-row-detail">
      <summary>{heading}<ChevronRight className="run-row-chevron" size={12} aria-hidden="true" /></summary>
      <div className="run-detail-body"><p>{failure}</p></div>
    </details> : <div className="run-row-label">{heading}</div>}
  </li>;
}

function StageSlot({ text }: { text: string }) {
  const [current, setCurrent] = useState(text);
  const [previous, setPrevious] = useState<string | null>(null);
  if (current !== text) {
    setPrevious(current);
    setCurrent(text);
  }
  useEffect(() => {
    if (!previous) return;
    const timer = window.setTimeout(() => setPrevious(null), 450);
    return () => window.clearTimeout(timer);
  }, [previous]);
  return <span className="run-stage-slot" title={text}>
    {previous && <span key={previous} className="run-stage-leave" aria-hidden="true">{previous}</span>}
    <span key={current} className={previous ? 'run-stage-enter' : 'run-stage-static'}>{current}</span>
  </span>;
}

/** 单个数位：换数时旧数字上滑淡出，新数字从下方滑入。 */
function RollingDigit({ char, appear }: { char: string; appear: boolean }) {
  const [digit, setDigit] = useState<{ current: string; previous: string | null }>(
    { current: char, previous: appear ? '' : null });
  if (digit.current !== char) setDigit({ current: char, previous: digit.current });
  return <span className="run-digit">
    {digit.previous && <span key={'from-' + digit.previous} className="run-digit-leave">{digit.previous}</span>}
    <span key={digit.current} className={digit.previous === null ? undefined : 'run-digit-enter'}>{digit.current}</span>
  </span>;
}

function RollingSeconds({ seconds }: { seconds: string }) {
  // 首次显示保持静止，之后进位新增的数位（9 → 10）也要滚入
  const mounted = useRef(false);
  useEffect(() => { mounted.current = true; }, []);
  const digits = seconds.split('');
  return <time className="run-meta run-timer">
    <span className="sr-only">{seconds} 秒</span>
    <span aria-hidden="true">
      {/* 按从右数的位置作 key，进位时个位仍是同一个元素 */}
      {digits.map((char, i) => <RollingDigit key={digits.length - i} char={char} appear={mounted.current} />)} 秒
    </span>
  </time>;
}

export default function RunActivity({ turn, running, onEvidence }: {
  turn: Turn; running: boolean; onEvidence: (ref: string) => void;
}) {
  const id = useId();
  const [open, setOpen] = useState(false);
  useEffect(() => { if (!running) setOpen(false); }, [running]);
  const records = useMemo<ProgressStep[]>(() => turn.progress ?? [], [turn.progress]);
  const current = records.findLast(row => row.status === 'start' && !row.code);
  const thinkingSteps = records.filter(row => row.kind === 'thinking');
  const thinkingMs = thinkingSteps.reduce((sum, row) => sum + (row.duration_ms ?? 0), 0);
  const count = records.length;
  const [elapsedSeconds, setElapsedSeconds] = useState('0.0');
  // 从提问一直走到答完，不随步骤重新计时
  useEffect(() => {
    if (!running) return;
    const startedAt = performance.now();
    const interval = window.setInterval(
      // 每半秒跳一次；按半秒取整，避免定时器抖动造成 0.4、0.9 这类读数
      () => setElapsedSeconds((Math.round((performance.now() - startedAt) / 500) / 2).toFixed(1)), 500);
    return () => {
      window.clearInterval(interval);
      setElapsedSeconds('0.0');
    };
  }, [running]);
  if (!running && !count && turn.duration_ms === undefined) return null;
  const liveNote = turn.progressTextId?.startsWith('thinking-') ? turn.progressText : undefined;
  // 还没有思考摘要时，显示正在做的步骤；连接服务只有几毫秒，不单独显示
  const searched = records.some(row => row.tool || row.kind === 'thinking');
  const step = !running || turn.text ? ''
    : current?.tool || current?.kind === 'thinking' ? progressLabel(current)
      : searched ? '正在整理资料' : '正在理解问题';
  const summary = reportText(liveNote ?? step, turn.citations ?? [])
    .replace(/\[\d+\]\(#[^)]+\)/g, '').replace(/^[#>*\s]+/u, '').replace(/\*\*/g, '').trim();
  const header = <>
    {running && <span className="thinking-dots" aria-hidden="true"><i /><i /><i /></span>}
    {summary && <StageSlot text={summary} />}
    {!running && thinkingMs > 0 && <span className="run-meta">分析 {duration(thinkingMs)}</span>}
    {running && <RollingSeconds seconds={elapsedSeconds} />}
    {!running && count > 0 && <span className="run-meta">{count} 个步骤</span>}
    {!running && turn.duration_ms !== undefined && <time className="run-meta">{duration(turn.duration_ms)}</time>}
    {count > 0 && <ChevronRight className="run-chevron" size={13} aria-hidden="true" />}
  </>;
  return <div className="run-activity" data-running={running}>
    {count ? <button className="run-toggle" type="button" aria-label={open ? '收起查证记录' : '展开查证记录'} aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}>
      {header}
    </button> : <div className="run-heading">{header}</div>}
    {count > 0 && <div className="run-collapse" data-open={open} inert={!open}><ol id={id} className="run-log" aria-label="分析过程与查证记录">
      {records.map(step => <ActivityRow key={step.step_id} step={step} running={running} stopped={!!turn.stopped}
        citation={turn.citations?.find(c => c.ref === step.source?.ref_id)} onEvidence={onEvidence} />)}
    </ol></div>}
  </div>;
}
