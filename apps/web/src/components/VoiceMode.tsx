import { forwardRef, useCallback, useEffect, useImperativeHandle, useRef, useState } from 'react';
import { isTauri } from '@tauri-apps/api/core';
import type { Citation, ProgressStep } from '../types';
import { SpeechListener, SpeechPlayer } from '../speech';
import { describeVoiceAction, isEchoOfSpeech, readySentences, type VoicePhase } from '../voice';
import '../voice.css';

export interface VoiceModeHandle {
  /** 立即结束当前正在听的一段话并发送（用于点 X / Esc 退出语音时保留已说的话）。 */
  flushPending: () => void;
}

interface VoiceModeProps {
  muted: boolean;
  onMutedChange: (muted: boolean) => void;
  /** 实时口述文本（写入聊天区临时用户气泡；清空时由正式 Turn 气泡无缝接替）。 */
  onLiveSpeech: (text: string) => void;
  onDiscardTurn: (turnId: string) => void;
  onSendVoice: (
    question: string,
    onUpdate: (streamText: string, steps: ProgressStep[]) => void,
    onTurnCreated?: (turnId: string) => void,
  ) => Promise<{ turnId: string; text: string; citations: Citation[]; error?: string } | undefined>;
}

const BAR_FACTORS = [0.72, 0.96, 1.08, 0.92, 0.68];
const BAR_COUNT = 5;
/** 识别服务判定一句说完后，再等这么久没有新的话就发送 */
const AFTER_FINAL_MS = 350;
/** 识别服务一直没有判定说完时的后备：文字这么久没变化就发送 */
const AFTER_PARTIAL_MS = 2100;
const REPLY_TIMEOUT_MS = 45000;
const ECHO_TAIL_MS = 1500;

/**
 * 内嵌在底部输入框正上方的语音控制器（ChatGPT 式布局）：
 * 说话内容直接进入上方聊天流的用户气泡，AI 回复流式进入 AI 气泡；此处仅保留线性音频条。
 * 识别和朗读都由本地语音服务完成，录音不会发给第三方。
 */
const VoiceMode = forwardRef<VoiceModeHandle, VoiceModeProps>(function VoiceMode({ muted, onMutedChange, onLiveSpeech, onDiscardTurn, onSendVoice }, ref) {
  const [enginePhase, setEnginePhase] = useState<VoicePhase>('listening');
  const [thinkingNote, setThinkingNote] = useState('');
  const [notice, setNotice] = useState('');

  const phaseRef = useRef<VoicePhase>('listening');
  const mutedRef = useRef(muted);
  const leavingRef = useRef(false);
  const mountedRef = useRef(true);
  const barRefs = useRef<(HTMLSpanElement | null)[]>([]);
  const listenerRef = useRef<SpeechListener | null>(null);
  const playerRef = useRef<SpeechPlayer | null>(null);
  const utterRef = useRef({ finalText: '', interim: '' });
  const submitTimerRef = useRef<number | undefined>(undefined);
  const spokenRef = useRef<string[]>([]);
  /** 刚念完的内容。最后几个字的回声会晚一点才识别出来。 */
  const lastSpokenRef = useRef({ text: '', at: -ECHO_TAIL_MS });
  const submitRef = useRef<(text: string) => void>(() => {});
  const receiveRef = useRef<(text: string, final: boolean) => void>(() => {});
  /** 每次提问或打断都加一，旧回答据此作废。 */
  const genRef = useRef(0);
  const activeTurnRef = useRef<{ turnId: string; question: string } | null>(null);
  const onLiveSpeechRef = useRef(onLiveSpeech);
  onLiveSpeechRef.current = onLiveSpeech;

  const displayPhase: VoicePhase = muted && (enginePhase === 'listening' || enginePhase === 'idle') ? 'muted' : enginePhase;

  /** 等待回答期间阶段会变，每次都重新读。 */
  const phase = () => phaseRef.current;
  const setEngineState = useCallback((next: VoicePhase) => {
    phaseRef.current = next;
    if (mountedRef.current) setEnginePhase(next);
  }, []);

  function currentUtteranceText(): string {
    return (utterRef.current.finalText + utterRef.current.interim).trim();
  }

  function stopSpeaking() {
    spokenRef.current = [];
    playerRef.current?.stop();
  }

  function scheduleSubmit(delay: number) {
    window.clearTimeout(submitTimerRef.current);
    submitTimerRef.current = window.setTimeout(() => {
      const text = currentUtteranceText();
      if (text && phaseRef.current === 'listening' && !mutedRef.current && !leavingRef.current) submitRef.current(text);
    }, delay);
  }

  // 底部 5 根线性音频条
  useEffect(() => {
    let raf = 0;
    let level = 0;
    const heights = Array<number>(BAR_COUNT).fill(4);
    const tick = (now: number) => {
      let targets: number[];
      if (displayPhase === 'muted' || displayPhase === 'idle') {
        targets = BAR_FACTORS.map(() => 4);
      } else if (displayPhase === 'thinking') {
        targets = BAR_FACTORS.map((_, i) => 11 + Math.sin(now * 0.0042 + i * 0.85) * 4);
      } else {
        const raw = displayPhase === 'speaking' ? playerRef.current?.level() : listenerRef.current?.level;
        level = level * 0.76 + Math.min(1, (raw ?? 0) * 7) * 0.24;
        targets = BAR_FACTORS.map(f => 6 + level * 30 * f);
      }
      for (let i = 0; i < BAR_COUNT; i++) {
        heights[i] += (targets[i] - heights[i]) * 0.38;
        const el = barRefs.current[i];
        if (el) el.style.height = `${Math.max(4, Math.min(36, heights[i])).toFixed(2)}px`;
      }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [displayPhase]);

  // 录音、识别和播放的生命周期（挂载一次）
  useEffect(() => {
    mountedRef.current = true;
    leavingRef.current = false;
    if (isTauri()) {
      setNotice('桌面版暂不支持语音对话，请在浏览器里使用');
      setEngineState('idle');
      return;
    }
    const player = new SpeechPlayer({
      onDone: () => {
        lastSpokenRef.current = { text: spokenRef.current.join(''), at: performance.now() };
        spokenRef.current = [];
        listenerRef.current?.reset();
        setEngineState('listening');
      },
      onError: message => {
        // 这一轮不再朗读，文字回答照常显示
        genRef.current++;
        spokenRef.current = [];
        setNotice(message);
        setEngineState('listening');
      },
    });
    const listener = new SpeechListener({
      onText: (text, final) => receiveRef.current(text, final),
      onNotice: message => { if (mountedRef.current) setNotice(message); },
      onDenied: () => onMutedChange(true),
    });
    playerRef.current = player;
    listenerRef.current = listener;
    player.open();
    void listener.start();
    return () => {
      mountedRef.current = false;
      leavingRef.current = true;
      window.clearTimeout(submitTimerRef.current);
      listener.close();
      player.close();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 静音前若已攒到话，立即作为提问提交，绝不丢弃
  useEffect(() => {
    mutedRef.current = muted;
    if (muted) {
      const pending = currentUtteranceText();
      if (pending && phaseRef.current === 'listening' && !leavingRef.current) submitRef.current(pending);
    } else {
      setNotice('');
    }
    listenerRef.current?.setPaused(muted);
  }, [muted]);

  receiveRef.current = (text, final) => {
    if (leavingRef.current || mutedRef.current) return;
    if (phaseRef.current === 'speaking') {
      // 说话打断朗读，但要排除麦克风收到的小塔自己的声音
      if (isEchoOfSpeech(text, spokenRef.current.join(''))) return;
      resumeListening();
    } else if (phaseRef.current === 'thinking') {
      // 还在检索时用户接着说：取消这次提问，把前后两段合成一个完整的问题。
      // 刚提交的那句可能还有迟到的识别结果，不算新的话。
      if (isEchoOfSpeech(text, activeTurnRef.current?.question ?? '')) return;
      bargeInThinking();
    } else if (performance.now() - lastSpokenRef.current.at < ECHO_TAIL_MS
      && isEchoOfSpeech(text, lastSpokenRef.current.text)) return;
    if (final) utterRef.current = { finalText: utterRef.current.finalText + text, interim: '' };
    else utterRef.current.interim = text;
    setNotice('');
    onLiveSpeechRef.current(currentUtteranceText());
    scheduleSubmit(final ? AFTER_FINAL_MS : AFTER_PARTIAL_MS);
  };

  function resumeListening() {
    genRef.current++;
    stopSpeaking();
    utterRef.current = { finalText: '', interim: '' };
    onLiveSpeechRef.current('');
    setThinkingNote('');
    setEngineState('listening');
  }

  function bargeInThinking() {
    const previous = activeTurnRef.current;
    if (previous) onDiscardTurn(previous.turnId);
    activeTurnRef.current = null;
    resumeListening();
    // 前半句末尾的句号是识别时自动加的，接上后半句要换成逗号
    utterRef.current.finalText = previous ? previous.question.replace(/[。.？?，]?$/, '，') : '';
  }

  /** 回答每多出一个完整句子就马上朗读，不等全文生成完。 */
  function speakReady(streamText: string, done: boolean) {
    const sentences = readySentences(streamText, done);
    if (spokenRef.current.some((sentence, i) => sentence !== sentences[i])) {
      // 后端撤回了临时正文，已经在念的内容作废
      stopSpeaking();
      if (phaseRef.current === 'speaking') setEngineState('thinking');
    }
    const fresh = sentences.slice(spokenRef.current.length);
    if (!fresh.length) return;
    setThinkingNote('');
    setEngineState('speaking');
    for (const sentence of fresh) playerRef.current?.say(sentence);
    spokenRef.current = sentences;
  }

  const handleSubmit = useCallback(async (rawQuestion: string) => {
    const question = rawQuestion.trim();
    if (!question || phaseRef.current !== 'listening' || leavingRef.current) return;
    window.clearTimeout(submitTimerRef.current);
    const gen = ++genRef.current;
    const stale = () => gen !== genRef.current || !mountedRef.current || leavingRef.current;
    activeTurnRef.current = null;
    utterRef.current = { finalText: '', interim: '' };
    stopSpeaking();
    listenerRef.current?.reset();
    // 清空临时气泡，正式 Turn 气泡在 onSendVoice 内同步写入 sessions，两者在同一帧交接
    onLiveSpeechRef.current('');
    setThinkingNote('');
    setNotice('');
    setEngineState('thinking');

    const listenAgain = (message: string) => {
      genRef.current++;
      setNotice(message);
      setEngineState('listening');
    };
    const timeout = window.setTimeout(() => {
      if (!stale() && phase() === 'thinking') listenAgain('小塔回答得太慢，稍后可以看文字回答');
    }, REPLY_TIMEOUT_MS);
    try {
      const result = await onSendVoice(
        question,
        (streamText, steps) => {
          if (stale()) return;
          speakReady(streamText, false);
          if (phase() === 'thinking') setThinkingNote(describeVoiceAction(steps));
        },
        turnId => { if (gen === genRef.current) activeTurnRef.current = { turnId, question }; },
      );
      if (stale()) return;
      if (!result || (result.error && !result.text.trim())) { listenAgain(result?.error ?? ''); return; }
      speakReady(result.text, true);
      if (spokenRef.current.length) playerRef.current?.finish();
      // 朗读中途出错时已经回到聆听状态，不再改动
      else if (phase() === 'thinking') listenAgain('');
    } catch (error) {
      if (!stale()) listenAgain(error instanceof Error ? error.message : '语音请求失败');
    } finally {
      window.clearTimeout(timeout);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [onSendVoice]);
  submitRef.current = (text: string) => { void handleSubmit(text); };

  useImperativeHandle(ref, () => ({
    flushPending() {
      const pending = currentUtteranceText();
      if (pending && phaseRef.current === 'listening' && !leavingRef.current) {
        submitRef.current(pending);
      } else {
        genRef.current++;
        stopSpeaking();
        onLiveSpeechRef.current('');
      }
    },
  }), []);

  const statusText = notice || (displayPhase === 'thinking' ? thinkingNote : '');

  return <div className="voice-inline-dock voice-surface-in" data-phase={displayPhase} onClick={() => { if (phaseRef.current === 'speaking') resumeListening(); }}>
    <div className="voice-meter" data-phase={displayPhase} aria-hidden="true">
      {Array.from({ length: BAR_COUNT }, (_, i) => (
        <span key={i} ref={el => { barRefs.current[i] = el; }} className="voice-bar" />
      ))}
    </div>
    <div className="voice-inline-status" aria-live="polite">
      {statusText ? <span>{statusText}</span> : null}
    </div>
  </div>;
});

export default VoiceMode;
