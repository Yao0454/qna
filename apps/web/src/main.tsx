import { useEffect, useMemo, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { create } from 'zustand';
import type { Citation, ProgressStep, Theme, Turn } from './types';
import { ArrowDown, ArrowUp, AudioLines, BookOpen, CircleHelp, Layers, Menu, Mic, MicOff, PanelLeftOpen, Settings, Square, SquarePen, UserRound, X } from 'lucide-react';
import ThemeIcon from './components/ThemeIcon';
import VoiceMode, { type VoiceModeHandle } from './components/VoiceMode';
import { SlidingPanel } from './components/SlidingPanel';
import Sidebar from './Sidebar';
import SettingsDialog from './Settings';
import type { SettingsTab } from './Settings';
import { useIsMobile } from './mobile/useIsMobile';
import { AccountSheet } from './mobile/MobileSheets';
import { AddImage, ImagePreview } from './components/ImageAttachment';
import { QrCodeButton } from './components/QrCodeModal';
import { checkImage, deleteImages, imageDataUrl, readImage, saveImage } from './images';
import { loadHistory, saveHistory } from './history';
import { ConversationTurn, EvidencePanel } from './WorkbenchPanels';
import InkJumpMark from './components/InkJumpMark';
import { assistantRequest, stopRun, streamAssistant, summarizeTitle, type AssistantRequest } from './local-chat';
import { defaultTitle, hasDefaultTitle, titleAttempt, titleMessages } from './titles';
import { pickGreeting } from './greetings';
import './style.css';
import './motion.css';
import './mobile/mobile.css';

function newLocalId() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('');
}

const desktop = () => matchMedia('(min-width: 901px)').matches;
const starters = [
  [CircleHelp, '了解能力', '你能帮我做什么？'],
  [BookOpen, '查看资料', '知识库里有哪些资料？'],
] as const;

interface PanelSelection {
  id: string;
  ref: string | null;
}

interface WorkspaceState {
  historyOpen: boolean;
  searchOnOpen: boolean;
  settingsOpen: boolean;
  theme: Theme;
  selection: PanelSelection | null;
  setHistoryOpen: (historyOpen: boolean) => void;
  setSearchOnOpen: (searchOnOpen: boolean) => void;
  setSettingsOpen: (settingsOpen: boolean) => void;
  setTheme: (theme: Theme) => void;
  setSelection: (selection: PanelSelection | null) => void;
}

function loadUserName(): string {
  try { return localStorage.getItem('qna-user-name') ?? ''; } catch { return ''; }
}

function loadTheme(): Theme {
  try {
    const value = localStorage.getItem('qna-theme');
    if (value === 'dark' || value === 'light') return value;
  } catch { /* The current window can still use the system theme. */ }
  return 'system';
}

const useWorkspace = create<WorkspaceState>(set => ({
  historyOpen: desktop(),
  searchOnOpen: false,
  settingsOpen: false,
  theme: loadTheme(),
  selection: null,
  setHistoryOpen: historyOpen => set({ historyOpen }),
  setSearchOnOpen: searchOnOpen => set({ searchOnOpen }),
  setSettingsOpen: settingsOpen => set({ settingsOpen }),
  setTheme: theme => set({ theme }),
  setSelection: selection => set({ selection }),
}));

function App() {
  const isMobile = useIsMobile();
  const [accountOpen, setAccountOpen] = useState(false);
  const [voiceOpen, setVoiceOpen] = useState(false);
  const [voiceMuted, setVoiceMuted] = useState(false);
  const [voiceLiveSpeech, setVoiceLiveSpeech] = useState('');
  const voiceRef = useRef<VoiceModeHandle>(null);
  const [settingsTab, setSettingsTab] = useState<SettingsTab>('personalization');
  const [initial] = useState(loadHistory);
  const [sessions, setSessions] = useState(initial.sessions);
  const [active, setActive] = useState(initial.active);
  const session = sessions.find(s => s.id === active);
  const turns = session?.turns ?? [];
  const latest = turns.at(-1);
  const [input, setInput] = useState('');
  const [image, setImage] = useState<File | null>(null);
  const [imageError, setImageError] = useState('');
  const { historyOpen, setHistoryOpen, searchOnOpen, setSearchOnOpen, theme, setTheme,
    selection, setSelection, settingsOpen, setSettingsOpen } = useWorkspace();
  const [userName, setUserName] = useState(loadUserName);
  const [greetingSeed, setGreetingSeed] = useState(() => Math.floor(Math.random() * 10000));
  const greeting = useMemo(() => pickGreeting(userName, greetingSeed), [userName, greetingSeed]);
  function updateUserName(next: string) {
    const clean = next.replace(/[\r\n]+/g, ' ').slice(0, 24);
    setUserName(clean);
    try { localStorage.setItem('qna-user-name', clean); } catch { setStorageError(true); }
  }
  const [running, setRunning] = useState(false);
  const [storageError, setStorageError] = useState(false);
  const selectedTurn = selection && turns.find(t => t.id === selection.id);
  const lastEvidence = turns.findLast(t => t.citations?.length);
  const field = useRef<HTMLTextAreaElement>(null);
  const scroll = useRef<HTMLDivElement>(null);
  const pinned = useRef(true);
  const [showJumpBottom, setShowJumpBottom] = useState(false);
  const jumpTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const request = useRef<{ sid: string; tid: string; runId: string; controller: AbortController; startedAt: number; submitted: boolean } | null>(null);
  const returnFocus = useRef<HTMLElement>(null);
  const draft = useRef<Record<string, { input: string; image: File | null }>>({});

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem('qna-theme', theme); } catch { /* in-memory theme */ }
  }, [theme]);
  useEffect(() => {
    const persist = () => {
      try { saveHistory(sessions, active); setStorageError(false); }
      catch { setStorageError(true); }
    };
    const timer = setTimeout(persist, running ? 300 : 0);
    window.addEventListener('pagehide', persist);
    return () => { clearTimeout(timer); window.removeEventListener('pagehide', persist); };
  }, [sessions, active, running]);
  useEffect(() => {
    const media = matchMedia('(min-width: 901px)');
    const resize = () => setHistoryOpen(media.matches);
    media.addEventListener('change', resize);
    return () => { media.removeEventListener('change', resize); request.current?.controller.abort(); };
  }, []);
  useEffect(() => {
    if (!isMobile) setAccountOpen(false);
  }, [isMobile]);
  useEffect(() => {
    const keydown = (e: KeyboardEvent) => {
      if (e.key.toLowerCase() === 'k' && (e.ctrlKey || e.metaKey) && !historyOpen) {
        e.preventDefault(); setSearchOnOpen(true); setHistoryOpen(true);
      }
      if (e.key === 'Escape') {
        if (voiceOpen) { e.preventDefault(); closeVoice(); return; }
        if (!document.querySelector('dialog[open], [role="dialog"][data-state="open"]')) {
          if (selection) dismissEvidence();
          else if (!desktop()) setHistoryOpen(false);
        }
      }
    };
    window.addEventListener('keydown', keydown);
    return () => window.removeEventListener('keydown', keydown);
  }, [historyOpen, selection, voiceOpen]);
  useEffect(() => {
    const node = scroll.current;
    if (!node) return;
    if (pinned.current) {
      const frame = requestAnimationFrame(() => { node.scrollTop = node.scrollHeight; });
      return () => cancelAnimationFrame(frame);
    }
    const distance = node.scrollHeight - node.scrollTop - node.clientHeight;
    setShowJumpBottom(prev => {
      const next = !jumpTimer.current && distance > 120;
      return prev === next ? prev : next;
    });
  }, [session]);
  useEffect(() => {
    pinned.current = true;
    setShowJumpBottom(false);
  }, [active]);
  useEffect(() => () => clearTimeout(jumpTimer.current), []);
  function jumpToBottom() {
    const node = scroll.current;
    if (!node) return;
    pinned.current = true;
    setShowJumpBottom(false);
    clearTimeout(jumpTimer.current);
    jumpTimer.current = setTimeout(() => { jumpTimer.current = undefined; }, 700);
    node.scrollTo({ top: node.scrollHeight, behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth' });
  }
  useEffect(() => {
    if (!field.current) return;
    field.current.style.height = 'auto';
    field.current.style.height = Math.min(field.current.scrollHeight, 150) + 'px';
  }, [input, active]);

  // 回答结束后把标题从第一句提问换成概括。一次只处理一个，旧对话也会依次补上。
  const titleTried = useRef(new Set<string>());
  const titleBusy = useRef(false);
  useEffect(() => {
    if (running || titleBusy.current) return;
    const next = sessions.find(s => !titleTried.current.has(titleAttempt(s)) && titleMessages(s));
    const messages = next && titleMessages(next);
    if (!next || !messages) return;
    titleTried.current.add(titleAttempt(next));
    titleBusy.current = true;
    void summarizeTitle(messages).catch(() => null).then(title => {
      titleBusy.current = false;
      // 等待期间用户可能已经改名。没有结果时也更新一次列表，继续处理下一个。
      setSessions(list => list.map(s => title && s.id === next.id && hasDefaultTitle(s) ? { ...s, title } : s));
    });
  }, [sessions, running]);
  function patch(sid: string, tid: string, changes: Partial<Turn>) {
    setSessions(list => list.map(s => s.id !== sid ? s : { ...s,
      turns: s.turns.map(t => t.id === tid ? { ...t, ...changes } : t),
    }));
  }
  function detach() {
    request.current?.controller.abort();
    request.current = null;
    setRunning(false);
  }
  async function stop() {
    const current = request.current;
    if (!current) return;
    if (!current.submitted) { detach(); return; }
    try {
      await stopRun(current.runId);
    } catch {
      if (request.current === current) patch(current.sid, current.tid, { error: '停止请求未确认，请重试。' });
      return;
    }
    patch(current.sid, current.tid, { stopped: true, pending: false, error: undefined, duration_ms: performance.now() - current.startedAt });
    if (request.current === current) detach();
  }
  function navigate(id: string | null = null) {
    if (id === active && id !== null) { if (!desktop()) setHistoryOpen(false); return; }
    detach();
    if (active) draft.current[active] = { input, image };
    const saved = id === null ? null : draft.current[id];
    setActive(id); setSelection(null); setSearchOnOpen(false);
    setInput(saved?.input ?? ''); setImage(saved?.image ?? null); setImageError('');
    if (!desktop()) setHistoryOpen(false);
    pinned.current = true; field.current?.focus();
  }
  function inspect(turn: Turn, ref: string | null = null) {
    returnFocus.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    if (!desktop()) setHistoryOpen(false);
    setSelection({ id: turn.id, ref });
  }
  function dismissEvidence() {
    setSelection(null);
    requestAnimationFrame(() => {
      const target = returnFocus.current?.isConnected ? returnFocus.current : field.current;
      target?.focus({ preventScroll: true });
    });
  }
  function attach(file: File) {
    try { setImage(checkImage(file)); setImageError(''); }
    catch (error) { setImageError(error instanceof Error ? error.message : '读取图片失败。'); }
  }
  async function send(question = input.trim(), retry: Turn | null = null, voice = false,
    onUpdate?: (text: string, steps: ProgressStep[]) => void, onTurnCreated?: (turnId: string) => void,
  ): Promise<{ turnId: string; text: string; citations: Citation[]; error?: string } | undefined> {
    const file = retry || voice ? null : image;
    if (request.current || (!question && !file && !retry?.image)) return undefined;
    const sid = active ?? newLocalId();
    const tid = retry?.id ?? newLocalId();
    const runId = newLocalId();
    const controller = new AbortController();
    request.current = { sid, tid, runId, controller, startedAt: performance.now(), submitted: false };
    setRunning(true); setImageError('');
    const attachment = retry?.image ?? (file ? { id: tid, name: file.name } : undefined);
    let upload;
    if (attachment) {
      try {
        const dataUrl = await imageDataUrl(file ?? await readImage(attachment.id));
        if (controller.signal.aborted) return;
        if (file) await saveImage(attachment.id, file);
        if (controller.signal.aborted) {
          if (file) await deleteImages([attachment.id]);
          return;
        }
        upload = { name: attachment.name, data_url: dataUrl };
      } catch {
        if (request.current?.controller === controller) {
          request.current = null; setRunning(false);
          setImageError(file ? '图片保存失败，检查本机存储后可再次发送。' : '无法读取之前的图片，请重新添加。');
        }
        return undefined;
      }
    }
    const turn: Turn = { id: tid, runId, question, text: '', pending: true, image: attachment };
    setSessions(list => {
      const old = list.find(s => s.id === sid);
      const nextTurns = retry && old ? old.turns.map(t => t.id === tid ? turn : t) : [...(old?.turns ?? []), turn];
      return [{ id: sid, title: old && !hasDefaultTitle(old) ? old.title : defaultTitle(nextTurns[0]), turns: nextTurns }, ...list.filter(s => s.id !== sid)];
    });
    setActive(sid); setSelection(null); if (!retry && !voice) { setInput(''); setImage(null); }
    onTurnCreated?.(tid);
    pinned.current = true;
    const preceding = retry ? turns.slice(0, turns.findIndex(t => t.id === retry.id)) : turns;
    const body: AssistantRequest = { ...assistantRequest(preceding, question, sid, upload, voice), run_id: runId };
    const res = await consume(sid, tid, runId, body, false, controller, onUpdate);
    return { turnId: tid, text: res.text, citations: res.citations, error: res.error };
  }

  async function sendVoice(question: string, onUpdate: (text: string, steps: ProgressStep[]) => void, onTurnCreated?: (turnId: string) => void) {
    if (request.current) await stop();
    return send(question, null, true, onUpdate, onTurnCreated);
  }

  function discardVoiceTurn(tid: string) {
    const current = request.current;
    if (current?.tid === tid) {
      current.controller.abort();
      request.current = null;
      setRunning(false);
      void stopRun(current.runId).catch(() => {});
    }
    // 尚未产出正文的半截提问直接移除（由合并后的新气泡接替）；若已有部分正文则保留为已停止记录
    setSessions(list => list.map(s => ({
      ...s,
      turns: s.turns.filter(t => !(t.id === tid && !t.text.trim())).map(t => t.id === tid ? { ...t, pending: false, stopped: true } : t),
    })));
  }

  function openVoice() {
    // 保持左侧栏、顶栏与聊天历史位置不动，语音控制内嵌到输入框上方
    setAccountOpen(false);
    setSelection(null);
    setVoiceMuted(false);
    setVoiceLiveSpeech('');
    pinned.current = true;
    if (request.current) void stop();
    setVoiceOpen(true);
  }

  function closeVoice() {
    voiceRef.current?.flushPending();
    setVoiceOpen(false);
    setVoiceLiveSpeech('');
  }

  useEffect(() => {
    if (voiceLiveSpeech && scroll.current) scroll.current.scrollTop = scroll.current.scrollHeight;
  }, [voiceLiveSpeech]);

  useEffect(() => {
    if (active && latest?.pending && latest.runId && !request.current) {
      void consume(active, latest.id, latest.runId, { messages: [], thread_id: active, run_id: latest.runId }, true);
    }
  }, [active, latest?.id, latest?.pending, latest?.runId]);

  async function consume(sid: string, tid: string, runId: string, body: AssistantRequest, replay: boolean,
    controller = new AbortController(),
    onUpdate?: (text: string, steps: ProgressStep[]) => void,
  ): Promise<{ text: string; citations: Citation[]; error?: string }> {
    const startedAt = request.current?.controller === controller ? request.current.startedAt : performance.now();
    request.current = { sid, tid, runId, controller, startedAt, submitted: true };
    setRunning(true);
    const progress = new Map<string, ProgressStep>();
    const citations = new Map<string, Citation>();
    let text = '';
    let failure: string | undefined;
    try {
      const checkpointId = await streamAssistant(body, controller.signal, (type, data) => {
        if (request.current?.controller !== controller) return;
        if (type === 'reconnecting') patch(sid, tid, { error: '连接中断，正在恢复本轮请求…' });
        if (type === 'message_start') {
          // 服务从头重放同一轮事件，先清空展示缓存，避免文字、工具与引用重复。
          text = ''; progress.clear(); citations.clear();
          patch(sid, tid, { text: '', progress: [], citations: [], progressTextId: undefined, progressText: undefined, error: undefined, imageInput: data.image_input });
        }
        if (type === 'progress_text') {
          const match = /^(thinking-\d+)-(\d+)$/.exec(data.id);
          if (match) {
            const key = 'thinking:' + match[1];
            const step = progress.get(key);
            if (step) {
              const notes = [...(step.notes ?? [])];
              const slot = Number(match[2]) - 1;
              if (slot >= 0 && slot <= notes.length) notes[slot] = data.text;
              progress.set(key, { ...step, notes });
            }
            patch(sid, tid, { progressTextId: data.id, progressText: data.text, progress: [...progress.values()] });
          }
        }
        if (type === 'token') { text += data.text; patch(sid, tid, { text }); onUpdate?.(text, [...progress.values()]); }
        if (type === 'token_reset') { text = ''; patch(sid, tid, { text }); onUpdate?.(text, [...progress.values()]); }
        if (type === 'activity') {
          const key = data.kind + ':' + data.id;
          progress.set(key, { ...progress.get(key), ...data, step_id: key, activity_id: data.id });
          patch(sid, tid, { progress: [...progress.values()] });
        }
        if (type === 'step' || type === 'tool_call' || type === 'tool_result') {
          const key = type === 'step' ? data.step_id : data.call_id;
          const prior = progress.get(key) ?? { step_id: key, name: key, status: 'start' };
          progress.set(key, { ...prior, ...data });
          patch(sid, tid, { progress: [...progress.values()] });
          onUpdate?.(text, [...progress.values()]);
        }
        if (type === 'citation') {
          citations.set(data.ref_id, { ref: data.ref_id, ...data.target });
          patch(sid, tid, { citations: [...citations.values()] });
        }
      }, replay);
      if (request.current?.controller === controller) patch(sid, tid, { checkpointId });
    } catch (err) {
      if (!controller.signal.aborted) {
        failure = err instanceof Error ? err.message : '回复中断，请重试。';
        patch(sid, tid, { error: failure });
      }
    } finally {
      if (request.current?.controller === controller) {
        patch(sid, tid, { pending: false, duration_ms: performance.now() - request.current.startedAt });
        request.current = null; setRunning(false);
      }
      return { text, citations: [...citations.values()], error: failure };
    }
  }
  function openSettingsAt(tab: SettingsTab) {
    if (!desktop()) setHistoryOpen(false);
    setAccountOpen(false);
    setSettingsTab(tab);
    setSettingsOpen(true);
  }
  const newChat = () => { setGreetingSeed(s => s + 5); navigate(); };

  return <div className="workspace" data-mobile={isMobile || undefined}>
    <div className="history-layer" data-open={historyOpen} inert={!historyOpen}><button className="scrim history-scrim" aria-label="收起导航" onClick={() => setHistoryOpen(false)} /><div className="history-drawer"><Sidebar open={historyOpen} sessions={sessions} active={active} autoSearch={searchOnOpen} storageError={storageError}
      mobile={isMobile}
      theme={theme}
      onTheme={setTheme}
      onOpenKnowledge={() => openSettingsAt('knowledge')}
      onOpenSettings={() => openSettingsAt('personalization')} onSelect={navigate} onNew={newChat} onClose={() => { setHistoryOpen(false); setSearchOnOpen(false); }}
      onRename={(id,title) => setSessions(list => list.map(s => s.id === id ? { ...s, title } : s))}
      onDelete={id => {
        if (id === active) navigate();
        const images = sessions.find(s => s.id === id)?.turns.flatMap(t => t.image ? [t.image.id] : []) ?? [];
        void deleteImages(images).then(() => {
          delete draft.current[id]; setSessions(list => list.filter(s => s.id !== id));
        }).catch(() => setImageError('删除会话图片失败，请重试。'));
      }} /></div></div>
    <main className="conversation">
      {isMobile ? <header className="m-topbar">
        <button type="button" className="m-circle-btn" aria-label="打开会话列表" onClick={() => { setSearchOnOpen(false); setHistoryOpen(true); }}><Menu size={21} /></button>
        <strong className="m-title">小塔</strong>
        <div className="m-topbar-actions">
          <QrCodeButton mobile />
          <button type="button" className="m-circle-btn" aria-label="新建对话" onClick={newChat}><SquarePen size={19} /></button>
          <button type="button" className="m-avatar-btn" aria-label="打开个人与设置" onClick={() => { setHistoryOpen(false); setAccountOpen(true); }}>
            {userName.trim() ? userName.trim().charAt(0) : <UserRound size={18} />}
          </button>
        </div>
      </header> : <header className="topbar"><div><span className="history-trigger" data-hidden={historyOpen} inert={historyOpen}><button className="icon-button" aria-label="打开会话列表" onClick={() => { setSearchOnOpen(false); setHistoryOpen(true); }}><PanelLeftOpen size={18} /></button></span>{session ? <strong>{session.title}</strong> : <span>新对话</span>}</div>
        <div>{lastEvidence && <button className="header-action" aria-expanded={!!selection} onClick={() => selection ? dismissEvidence() : inspect(lastEvidence)}><Layers size={16} /><span>溯源</span></button>}
        <QrCodeButton />
        <button className="icon-button" aria-label="打开设置" title="设置" onClick={() => setSettingsOpen(true)}><Settings size={17}/></button>
        <button className="icon-button theme-toggle" aria-label="切换明暗主题" title="切换明暗主题" onClick={() => setTheme(theme === 'dark' || (theme === 'system' && matchMedia('(prefers-color-scheme: dark)').matches) ? 'light' : 'dark')}><ThemeIcon sun={theme === 'dark'} /></button></div>
      </header>}
      <div className={'chat-body ' + (session ? 'has-session' : 'is-empty')}>
      {session || (voiceOpen && voiceLiveSpeech) ? <div key={session ? session.id : 'voice-draft'} className="chat-scroll route-content" ref={scroll}
        onWheel={e => {
          if (e.deltaY < -1) pinned.current = false;
          else if (e.deltaY > 1) {
            const n = e.currentTarget;
            if (n.scrollHeight - n.scrollTop - n.clientHeight < 24) pinned.current = true;
          }
        }}
        onTouchMove={() => { pinned.current = false; }}
        onScroll={e => {
          const n = e.currentTarget;
          const distance = n.scrollHeight - n.scrollTop - n.clientHeight;
          const nextShow = !jumpTimer.current && distance > 120;
          setShowJumpBottom(prev => prev === nextShow ? prev : nextShow);
        }}>
        <section aria-label="对话" className="messages chat-width">{turns.map(t => <div key={t.id}><ConversationTurn turn={t} running={running && t === latest} onInspect={inspect}
          onRetry={!running && t === latest ? () => void send(t.question, t) : undefined}
          onEdit={!running && t === latest && !t.pending ? question => { void send(question, t); } : undefined}
          onVote={vote => { if (session) patch(session.id, t.id, { vote }); }} /></div>)}
          {voiceOpen && voiceLiveSpeech ? <div className="user-message voice-live-bubble" data-live-speech="true">{voiceLiveSpeech}</div> : null}
        </section>
      </div> : <div key="welcome" className="welcome chat-width route-content"><InkJumpMark replayKey={greetingSeed} /><h1>{greeting}</h1></div>}
      <div className="composer-dock"><div className="composer-area chat-width">
        {session && showJumpBottom && <button type="button" className="jump-to-bottom" aria-label="回到底部" title="回到底部" onClick={jumpToBottom}><ArrowDown size={16} /></button>}
        <div className="voice-dock-slot" data-open={voiceOpen || undefined} inert={!voiceOpen}>
          {voiceOpen && <VoiceMode ref={voiceRef} muted={voiceMuted} onMutedChange={setVoiceMuted} onLiveSpeech={setVoiceLiveSpeech} onDiscardTurn={discardVoiceTurn} onSendVoice={sendVoice} />}
        </div>
        {isMobile ? <form className="composer m-composer" onSubmit={e => { e.preventDefault(); send(); }}>
          {image && <ImagePreview blob={image} name={image.name} onRemove={() => { setImage(null); setImageError(''); }} />}
          <div className="m-composer-row">
            <AddImage onSelect={attach} disabled={running} variant="plus" />
            <textarea ref={field} rows={1} aria-label="发送消息" maxLength={4000} placeholder="问问小塔" value={input} onChange={e => setInput(e.target.value)} onPaste={e => {
              const pasted = Array.from(e.clipboardData.files).find(file => file.type.startsWith('image/'));
              if (pasted && !running) { e.preventDefault(); attach(pasted); }
            }} onKeyDown={e => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229) { e.preventDefault(); send(); }
            }} />
            {voiceOpen ? <>
              <button type="button" className="voice-round-btn voice-mic-btn" data-muted={voiceMuted} aria-label={voiceMuted ? '开麦' : '静音'} title={voiceMuted ? '开麦' : '静音'} onClick={() => setVoiceMuted(m => !m)}>{voiceMuted ? <MicOff size={17} /> : <Mic size={17} />}</button>
              <button type="button" className="voice-round-btn voice-close-btn" aria-label="结束语音对话" title="结束语音对话" onClick={closeVoice}><X size={18} /></button>
            </> : <>
              <button type="button" className="voice-entry-btn" aria-label="语音对话" title="语音对话" onClick={openVoice}><AudioLines size={18} /></button>
              {running ? <button className="send m-send" type="button" onClick={stop} aria-label="停止生成"><Square size={14} fill="currentColor" /></button>
                : <button className="send m-send" type="submit" disabled={!input.trim() && !image} aria-label="发送消息"><ArrowUp size={20} /></button>}
            </>}
          </div>
        </form> : <form className="composer" onSubmit={e => { e.preventDefault(); send(); }}>
        {image && <ImagePreview blob={image} name={image.name} onRemove={() => { setImage(null); setImageError(''); }} />}
        <textarea ref={field} rows={1} aria-label="发送消息" maxLength={4000} placeholder="输入问题…" value={input} onChange={e => setInput(e.target.value)} onPaste={e => {
          const pasted = Array.from(e.clipboardData.files).find(file => file.type.startsWith('image/'));
          if (pasted && !running) { e.preventDefault(); attach(pasted); }
        }} onKeyDown={e => {
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229) { e.preventDefault(); send(); }
        }} />
        <div className="composer-tools">
        <AddImage onSelect={attach} disabled={running} />
        {voiceOpen ? <>
          <button type="button" className="voice-round-btn voice-mic-btn" data-muted={voiceMuted} aria-label={voiceMuted ? '开麦' : '静音'} title={voiceMuted ? '开麦' : '静音'} onClick={() => setVoiceMuted(m => !m)}>{voiceMuted ? <MicOff size={17} /> : <Mic size={17} />}</button>
          <button type="button" className="voice-round-btn voice-close-btn" aria-label="结束语音对话" title="结束语音对话" onClick={closeVoice}><X size={18} /></button>
        </> : <>
          <button type="button" className="voice-entry-btn" aria-label="语音对话" title="语音对话" onClick={openVoice}><AudioLines size={18} /></button>
          {running ? <button className="send" type="button" onClick={stop} aria-label="停止生成"><Square size={15} fill="currentColor" /></button> : <button className="send" type="submit" disabled={!input.trim() && !image} aria-label="发送消息"><ArrowUp size={19} /></button>}
        </>}</div>
      </form>}
      {imageError && <p className="attachment-error" role="alert">{imageError}</p>}
      {!voiceOpen && !session && !image && (isMobile
        ? <nav className="m-starter-chips" aria-label="示例问题">{starters.map(([Icon, label, question]) => <button type="button" key={label} onClick={() => void send(question)}><Icon size={13} /><span>{label}</span></button>)}</nav>
        : <nav className="starters" aria-label="示例问题">{starters.map(([Icon, label, question]) => <button key={label} onClick={() => void send(question)}><span className="starter-tag"><Icon size={14} />{label}</span><span className="starter-question">{question}</span></button>)}</nav>)}
      {storageError && <p className="storage-warning" role="alert">无法在本机保存会话，关闭窗口后本次内容将丢失。</p>}
      <p className="model-note">内容由本地模型生成，请结合原文核对。</p>
      </div></div></div>
    </main>
    <SlidingPanel>{selectedTurn && selection ? <><button className="scrim evidence-scrim" aria-label="返回对话" onClick={dismissEvidence}/><EvidencePanel turn={selectedTurn} selected={selection.ref} onClose={dismissEvidence} /></> : null}</SlidingPanel>
    {isMobile && <>
      <AccountSheet open={accountOpen} userName={userName} onUserName={updateUserName} sessionCount={sessions.length}
        theme={theme} onTheme={setTheme} onClose={() => setAccountOpen(false)}
        onOpenSettings={() => openSettingsAt('personalization')}
        onOpenKnowledge={() => openSettingsAt('knowledge')} />
    </>}
    <SettingsDialog open={settingsOpen} theme={theme} onTheme={setTheme} onClose={() => setSettingsOpen(false)} userName={userName} onUserName={updateUserName} initialTab={settingsTab} />
  </div>;
}

const root = document.getElementById('root');
if (!root) throw new Error('缺少工作台挂载节点。');
const queryClient = new QueryClient();
createRoot(root).render(<QueryClientProvider client={queryClient}><App /></QueryClientProvider>);
