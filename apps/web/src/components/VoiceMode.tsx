import { forwardRef, useCallback, useEffect, useImperativeHandle, useRef, useState } from 'react';
import type { Citation, ProgressStep } from '../types';
import {
  cleanForSpeech,
  createSpeechRecognition,
  describeVoiceAction,
  isEchoOfSpeech,
  pickChineseVoice,
  splitSentences,
  supportsSpeechSynthesis,
  type SpeechRecognitionLike,
  type VoicePhase,
} from '../voice';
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
/** 连续安静（无新识别文本与无人声事件）超过该毫秒数即自动发送 */
const SILENCE_FINAL_MS = 1400;
const SILENCE_INTERIM_MS = 2100;

/**
 * 内嵌在底部输入框正上方的语音控制器（ChatGPT 式布局）：
 * 说话内容直接进入上方聊天流的用户气泡，AI 回复流式进入 AI 气泡；此处仅保留线性音频条。
 */
const VoiceMode = forwardRef<VoiceModeHandle, VoiceModeProps>(function VoiceMode({ muted, onMutedChange, onLiveSpeech, onDiscardTurn, onSendVoice }, ref) {
  const [enginePhase, setEnginePhase] = useState<VoicePhase>('listening');
  const [thinkingNote, setThinkingNote] = useState('');
  const [notice, setNotice] = useState('');

  const phaseRef = useRef<VoicePhase>('listening');
  const mutedRef = useRef(muted);
  const leavingRef = useRef(false);
  const mountedRef = useRef(true);

  const setEngineState = useCallback((next: VoicePhase) => {
    phaseRef.current = next;
    if (mountedRef.current) setEnginePhase(next);
  }, []);

  const onLiveSpeechRef = useRef(onLiveSpeech);
  onLiveSpeechRef.current = onLiveSpeech;

  const barRefs = useRef<(HTMLSpanElement | null)[]>([]);
  const levelRef = useRef(0);
  const rmsLevelRef = useRef(0);
  const pulseRef = useRef(0);

  const analyserRef = useRef<AnalyserNode | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const meterFreqBuf = useRef<Float32Array<ArrayBuffer> | null>(null);

  const recRef = useRef<SpeechRecognitionLike | null>(null);
  const recRunningRef = useRef(false);
  const recStartingRef = useRef(false);
  const recRestartTimer = useRef<number | undefined>(undefined);
  const recRestartDelay = useRef(240);

  const utterRef = useRef({ finalText: '', interim: '' });
  const autoSubmitTimerRef = useRef<number | undefined>(undefined);
  const ttsTimersRef = useRef<Set<number>>(new Set());
  const ttsSessionRef = useRef(0);
  const speakingTextRef = useRef('');
  const submitRef = useRef<(text: string) => void>(() => {});
  const submitGenRef = useRef(0);
  const activeTurnRef = useRef<{ turnId: string; question: string } | null>(null);
  const syncRecRef = useRef<() => void>(() => {});

  const displayPhase: VoicePhase = muted && (enginePhase === 'listening' || enginePhase === 'idle') ? 'muted' : enginePhase;

  function clearTimers() {
    window.clearTimeout(autoSubmitTimerRef.current);
    window.clearTimeout(recRestartTimer.current);
    for (const id of ttsTimersRef.current) window.clearTimeout(id);
    ttsTimersRef.current.clear();
  }

  function later(fn: () => void, ms: number) {
    const id = window.setTimeout(() => {
      ttsTimersRef.current.delete(id);
      fn();
    }, ms);
    ttsTimersRef.current.add(id);
    return id;
  }

  function stopTts() {
    ttsSessionRef.current++;
    for (const id of ttsTimersRef.current) window.clearTimeout(id);
    ttsTimersRef.current.clear();
    speakingTextRef.current = '';
    if (supportsSpeechSynthesis()) window.speechSynthesis.cancel();
  }

  function currentUtteranceText(): string {
    return (utterRef.current.finalText + utterRef.current.interim).trim();
  }

  // 底部 5 根线性音频条 + 实时音量采集（供 VAD 判断静音停顿）
  useEffect(() => {
    let raf = 0;
    const smoothHeights = [4, 4, 4, 4, 4];
    const tick = (now: number) => {
      if (!mountedRef.current) return;
      const current = displayPhase;
      let targets: number[];
      if (current === 'muted' || current === 'idle') {
        targets = [4, 4, 4, 4, 4];
      } else if (current === 'listening') {
        let rms = 0;
        const analyser = analyserRef.current;
        if (analyser && !mutedRef.current) {
          if (!meterFreqBuf.current || meterFreqBuf.current.length !== analyser.fftSize) {
            meterFreqBuf.current = new Float32Array(new ArrayBuffer(analyser.fftSize * 4));
          }
          const buf = meterFreqBuf.current;
          analyser.getFloatTimeDomainData(buf);
          let sum = 0;
          for (let i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
          rms = Math.sqrt(sum / buf.length);
        }
        rmsLevelRef.current = rms;
        levelRef.current = levelRef.current * 0.76 + Math.min(1, rms * 7) * 0.24;
        targets = BAR_FACTORS.map(f => 6 + Math.min(1, levelRef.current) * 30 * f);
      } else if (current === 'thinking') {
        const t = now * 0.0042;
        targets = Array.from({ length: BAR_COUNT }, (_, i) => 11 + Math.sin(t + i * 0.85) * 4);
      } else {
        pulseRef.current *= 0.9;
        const beat = 0.5 + 0.5 * Math.sin(now * 0.026);
        const envelope = Math.min(1, pulseRef.current * 0.85 + beat * 0.45);
        targets = BAR_FACTORS.map(f => 7 + envelope * 27 * f);
      }
      for (let i = 0; i < BAR_COUNT; i++) {
        smoothHeights[i] += (targets[i] - smoothHeights[i]) * 0.38;
        const el = barRefs.current[i];
        if (el) el.style.height = `${Math.max(4, Math.min(36, smoothHeights[i])).toFixed(2)}px`;
      }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [displayPhase]);

  // 基于语音识别停顿信号的自动提交：任何新说话/新识别结果都会重设倒计时，停口后自动发送，不受环境底噪影响
  function scheduleAutoSubmit(delay = SILENCE_INTERIM_MS) {
    window.clearTimeout(autoSubmitTimerRef.current);
    autoSubmitTimerRef.current = window.setTimeout(() => {
      const text = currentUtteranceText();
      if (text && phaseRef.current === 'listening' && !mutedRef.current && !leavingRef.current) {
        submitRef.current(text);
      }
    }, delay);
  }

  // 麦克风音量采集
  const startMicMeter = useCallback(async () => {
    if (streamRef.current || !navigator.mediaDevices?.getUserMedia) return;
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      if (!mountedRef.current) { stream.getTracks().forEach(t => t.stop()); return; }
      streamRef.current = stream;
      const Ctx = window.AudioContext || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
      if (Ctx) {
        const ctx = new Ctx();
        audioCtxRef.current = ctx;
        const analyser = ctx.createAnalyser();
        analyser.fftSize = 256;
        ctx.createMediaStreamSource(stream).connect(analyser);
        analyserRef.current = analyser;
        void ctx.resume().catch(() => {});
      }
    } catch {
      if (mountedRef.current) setNotice('麦克风权限未开启');
    }
  }, []);

  // ---- 语音识别调度 ----
  const syncRecognition = useCallback(() => {
    const rec = recRef.current;
    if (!rec) return;
    const current = phaseRef.current;
    const wantRun = !mutedRef.current && !leavingRef.current && (current === 'listening' || current === 'speaking' || current === 'thinking');
    if (wantRun) {
      if (recRunningRef.current || recStartingRef.current) return;
      recStartingRef.current = true;
      try {
        rec.start();
        window.setTimeout(() => { recStartingRef.current = false; }, 600);
      } catch {
        recStartingRef.current = false;
      }
    } else if (recRunningRef.current || recStartingRef.current) {
      recRunningRef.current = false;
      recStartingRef.current = false;
      try { rec.abort(); } catch { /* 已停止 */ }
    }
  }, []);
  syncRecRef.current = syncRecognition;

  // 受控静音状态同步：静音前若已攒到话，立即作为提问提交，绝不丢弃
  useEffect(() => {
    mutedRef.current = muted;
    if (muted) {
      window.clearTimeout(autoSubmitTimerRef.current);
      const pending = currentUtteranceText();
      if (pending && phaseRef.current === 'listening' && !leavingRef.current) {
        submitRef.current(pending);
      }
      if (audioCtxRef.current?.state === 'running') void audioCtxRef.current.suspend().catch(() => {});
      levelRef.current = 0;
    } else {
      setNotice('');
      window.clearTimeout(autoSubmitTimerRef.current);
      if (audioCtxRef.current?.state === 'suspended') void audioCtxRef.current.resume().catch(() => {});
      else if (!streamRef.current) void startMicMeter();
    }
    syncRecognition();
  }, [muted, startMicMeter, syncRecognition]);

  // 识别器生命周期（挂载一次）
  useEffect(() => {
    const rec = createSpeechRecognition();
    recRef.current = rec;
    if (!rec) {
      setNotice('当前浏览器不支持语音识别');
      setEngineState('idle');
      void startMicMeter();
      return;
    }
    rec.lang = 'zh-CN';
    rec.continuous = true;
    rec.interimResults = true;
    rec.maxAlternatives = 1;

    rec.onspeechstart = () => { window.clearTimeout(autoSubmitTimerRef.current); };
    rec.onspeechend = () => { if (currentUtteranceText()) scheduleAutoSubmit(SILENCE_FINAL_MS); };
    rec.onstart = () => { recRunningRef.current = true; recStartingRef.current = false; };
    rec.onend = () => {
      recRunningRef.current = false;
      recStartingRef.current = false;
      if (leavingRef.current || !mountedRef.current) return;
      const wantRestart = !mutedRef.current && (phaseRef.current === 'listening' || phaseRef.current === 'speaking');
      if (wantRestart) {
        window.clearTimeout(recRestartTimer.current);
        recRestartTimer.current = window.setTimeout(() => syncRecognition(), recRestartDelay.current);
      }
    };
    rec.onerror = (event) => {
      if (event.error === 'not-allowed' || event.error === 'service-not-allowed') {
        onMutedChange(true);
        setNotice('麦克风权限被拒绝，请在浏览器中允许麦克风');
      } else if (event.error === 'network') {
        // 浏览器自带的识别依赖厂商的在线服务，连不上时要说明，否则看起来像没在听
        recRestartDelay.current = 3000;
        setNotice('连不上浏览器的语音识别服务，请检查网络或换用 Edge');
      }
      recRunningRef.current = false;
      recStartingRef.current = false;
    };
    rec.onresult = (event) => {
      if (leavingRef.current) return;
      recRestartDelay.current = 240;
      let finals = '';
      let interim = '';
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const r = event.results[i];
        const txt = r[0]?.transcript ?? '';
        if (r.isFinal) finals += txt;
        else interim += txt;
      }

      if (phaseRef.current === 'speaking') {
        // 说话打断 AI 播报：排除 TTS 自身回声
        const utterCandidate = (finals + interim).trim();
        if (utterCandidate && !isEchoOfSpeech(utterCandidate, speakingTextRef.current)) {
          resumeListening(utterCandidate);
        }
        return;
      }
      if (phaseRef.current === 'thinking') {
        // 模型还在检索/生成时用户重新开口：取消当前生成，将前半句与新口述合并为一条完整问题重新问
        // 忽略刚提交问题的尾包重复识别，避免误触发取消重发
        const utterCandidate = (finals + interim).trim();
        const justSent = activeTurnRef.current?.question ?? '';
        if (utterCandidate && Array.from(utterCandidate).length >= 2
          && !isEchoOfSpeech(utterCandidate, justSent)
          && !isEchoOfSpeech(utterCandidate, speakingTextRef.current)) {
          bargeInThinking(utterCandidate);
        }
        return;
      }
      if (phaseRef.current !== 'listening' || mutedRef.current) return;

      if (finals) utterRef.current.finalText = (utterRef.current.finalText + finals).slice(-220);
      utterRef.current.interim = interim;
      const full = currentUtteranceText();
      if (full) {
        setNotice('');
        // 直接实时写入聊天区的用户气泡
        onLiveSpeechRef.current(full);
        // isFinal 表示识别器已判定该短语收尾；若用户继续说话，下一次 onresult/onspeechstart 会取消并重排
        scheduleAutoSubmit(finals && !interim ? SILENCE_FINAL_MS : SILENCE_INTERIM_MS);
      }
    };

    void startMicMeter();
    syncRecognition();

    return () => {
      mountedRef.current = false;
      leavingRef.current = true;
      clearTimers();
      if (rec) { rec.onend = null; rec.onresult = null; rec.onerror = null; rec.onstart = null; try { rec.abort(); } catch { /* ignore */ } }
      streamRef.current?.getTracks().forEach(t => t.stop());
      streamRef.current = null;
      if (audioCtxRef.current) void audioCtxRef.current.close().catch(() => {});
      if (supportsSpeechSynthesis()) window.speechSynthesis.cancel();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    syncRecognition();
  }, [enginePhase, syncRecognition]);

  function resumeListening(withUtterance = '') {
    if (leavingRef.current || !mountedRef.current) return;
    stopTts();
    utterRef.current = withUtterance ? { finalText: withUtterance, interim: '' } : { finalText: '', interim: '' };
    onLiveSpeechRef.current(withUtterance);
    setThinkingNote('');
    setEngineState('listening');
    syncRecognition();
    if (withUtterance) scheduleAutoSubmit(SILENCE_INTERIM_MS);
  }

  function bargeInThinking(candidate: string) {
    if (leavingRef.current || !mountedRef.current) return;
    // 递增代次使上一次 await onSendVoice 返回后直接失效，不触发旧 TTS 或状态覆盖
    submitGenRef.current++;
    stopTts();
    let prevQuestion = '';
    if (activeTurnRef.current) {
      prevQuestion = activeTurnRef.current.question.trim();
      onDiscardTurn(activeTurnRef.current.turnId);
      activeTurnRef.current = null;
    }
    const merged = (prevQuestion + candidate).replace(/\s+/g, ' ').trim();
    utterRef.current = { finalText: merged, interim: '' };
    onLiveSpeechRef.current(merged);
    setThinkingNote('');
    setNotice('');
    setEngineState('listening');
    syncRecognition();
    scheduleAutoSubmit(SILENCE_INTERIM_MS);
  }

  function speakAnswer(fullText: string) {
    const clean = cleanForSpeech(fullText);
    const sentences = splitSentences(clean);
    onLiveSpeechRef.current('');
    if (!sentences.length) { resumeListening(); return; }
    const sessionId = ++ttsSessionRef.current;
    if (supportsSpeechSynthesis()) window.speechSynthesis.cancel();

    const speakAt = (index: number) => {
      if (sessionId !== ttsSessionRef.current || leavingRef.current || !mountedRef.current) return;
      if (index >= sentences.length) {
        speakingTextRef.current = '';
        setEngineState('listening');
        syncRecognition();
        return;
      }
      setEngineState('speaking');
      speakingTextRef.current = sentences.slice(index).join('');
      pulseRef.current = 1;

      const advance = (() => {
        let called = false;
        return () => {
          if (called) return;
          called = true;
          speakAt(index + 1);
        };
      })();

      if (supportsSpeechSynthesis()) {
        let spoke = false;
        try {
          const utter = new SpeechSynthesisUtterance(sentences[index]);
          utter.lang = 'zh-CN';
          utter.rate = 1.05;
          const voice = pickChineseVoice();
          if (voice) utter.voice = voice;
          utter.onboundary = () => { pulseRef.current = 1; };
          utter.onend = advance;
          utter.onerror = advance;
          window.speechSynthesis.speak(utter);
          spoke = true;
        } catch {
          spoke = false;
        }
        later(advance, spoke ? Math.max(5200, Array.from(sentences[index]).length * 420) : Math.max(2200, Array.from(sentences[index]).length * 220));
      } else {
        later(advance, Math.max(2200, Array.from(sentences[index]).length * 220));
      }
    };
    speakAt(0);
  }

  const handleSubmit = useCallback(async (rawQuestion: string) => {
    const question = rawQuestion.trim();
    if (!question || phaseRef.current !== 'listening' || leavingRef.current) return;
    window.clearTimeout(autoSubmitTimerRef.current);
    const gen = ++submitGenRef.current;
    activeTurnRef.current = null;
    utterRef.current = { finalText: '', interim: '' };
    // 清空临时气泡，正式 Turn 气泡在 onSendVoice 内同步写入 sessions，两者在同一帧交接
    onLiveSpeechRef.current('');
    setThinkingNote('');
    setNotice('');
    setEngineState('thinking');
    syncRecognition();

    try {
      let timeoutId: number | undefined;
      const timeoutPromise = new Promise<'timeout'>(resolve => {
        timeoutId = window.setTimeout(() => resolve('timeout'), 45000);
      });
      const result = await Promise.race([
        onSendVoice(
          question,
          (_streamText, steps) => {
            if (gen !== submitGenRef.current || !mountedRef.current || leavingRef.current || phaseRef.current !== 'thinking') return;
            setThinkingNote(describeVoiceAction(steps));
          },
          (turnId) => { if (gen === submitGenRef.current) activeTurnRef.current = { turnId, question }; },
        ),
        timeoutPromise,
      ]);
      if (timeoutId !== undefined) window.clearTimeout(timeoutId);
      if (gen !== submitGenRef.current) return;
      if (result === 'timeout') {
        if (leavingRef.current || !mountedRef.current) return;
        setNotice('助手服务连接超时，请确认问答后端已启动');
        setEngineState('listening');
        syncRecognition();
        return;
      }
      if (!result || !mountedRef.current || leavingRef.current) return;
      if (result.error && !result.text.trim()) {
        setNotice(result.error);
        setEngineState('listening');
        syncRecognition();
        return;
      }
      speakAnswer(result.text);
    } catch (error) {
      if (gen !== submitGenRef.current || leavingRef.current || !mountedRef.current) return;
      setNotice(error instanceof Error ? error.message : '语音请求失败');
      setEngineState('listening');
      syncRecognition();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [onSendVoice, syncRecognition]);
  submitRef.current = (text: string) => { void handleSubmit(text); };

  useImperativeHandle(ref, () => ({
    flushPending() {
      const pending = currentUtteranceText();
      if (pending && phaseRef.current === 'listening' && !leavingRef.current) {
        submitRef.current(pending);
      } else {
        submitGenRef.current++;
        stopTts();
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
