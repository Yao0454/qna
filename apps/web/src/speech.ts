/** 本地语音服务的浏览器端：录音送去流式识别，合成的声音边收边播。 */

import { takePassage } from './voice';

const RETRY_MS = 2000;
const VOICE_RATE = 24000;
// 合成一段要 0.4 秒左右才出声，忙时更久，剩这么多秒时开始合成下一段
const GATHER_MARGIN = 1.5;

function rms(samples: ArrayLike<number>, scale: number): number {
  let sum = 0;
  for (let i = 0; i < samples.length; i++) sum += (samples[i] / scale) ** 2;
  return samples.length ? Math.sqrt(sum / samples.length) : 0;
}

export interface ListenerEvents {
  /** final 表示这句话说完了；否则是还会变化的中间结果。 */
  onText: (text: string, final: boolean) => void;
  /** 空字符串表示恢复正常。 */
  onNotice: (message: string) => void;
  onDenied: () => void;
}

export class SpeechListener {
  level = 0;
  private stream?: MediaStream;
  private context?: AudioContext;
  private socket?: WebSocket;
  private retry?: number;
  private paused = false;
  private closed = false;

  constructor(private readonly events: ListenerEvents) {}

  async start(): Promise<void> {
    if (!navigator.mediaDevices?.getUserMedia) {
      this.events.onNotice('麦克风只能在 HTTPS 页面里使用');
      return;
    }
    this.connect();
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        // 浏览器的降噪会吃掉轻声字，识别反而变差；回声消除要留着，免得听到自己朗读
        audio: { echoCancellation: true, noiseSuppression: false, autoGainControl: true },
      });
      if (this.closed) { stream.getTracks().forEach(t => t.stop()); return; }
      this.stream = stream;
      const context = new AudioContext();
      this.context = context;
      await context.audioWorklet.addModule('/pcm-worklet.js');
      if (this.closed) return;
      const node = new AudioWorkletNode(context, 'pcm-worklet');
      node.port.onmessage = ({ data }: MessageEvent<ArrayBuffer>) => {
        if (this.paused) return;
        this.level = rms(new Int16Array(data), 32768);
        if (this.socket?.readyState === WebSocket.OPEN) this.socket.send(data);
      };
      // 接到输出端节点才会持续运行；它自己不发声
      context.createMediaStreamSource(stream).connect(node).connect(context.destination);
      await context.resume();
    } catch (error) {
      if (this.closed) return;
      const denied = error instanceof DOMException && error.name === 'NotAllowedError';
      this.events.onNotice(denied ? '麦克风权限被拒绝，请在浏览器中允许麦克风' : '无法使用麦克风，请检查设备');
      this.events.onDenied();
    }
  }

  private connect(): void {
    const scheme = location.protocol === 'https:' ? 'wss' : 'ws';
    const socket = new WebSocket(`${scheme}://${location.host}/api/speech/listen`);
    this.socket = socket;
    socket.onopen = () => this.events.onNotice('');
    socket.onmessage = ({ data }) => {
      if (this.paused || this.closed) return;
      const { type, text } = JSON.parse(data) as { type: string; text: string };
      if (text) this.events.onText(text, type === 'final');
    };
    socket.onclose = ({ reason }) => {
      if (this.closed) return;
      this.events.onNotice(reason || '语音服务连接中断，正在重试');
      this.retry = window.setTimeout(() => this.connect(), RETRY_MS);
    };
  }

  /** 丢弃识别到一半的内容，从头开始听。 */
  reset(): void {
    if (this.socket?.readyState === WebSocket.OPEN) this.socket.send('reset');
  }

  setPaused(paused: boolean): void {
    this.paused = paused;
    this.stream?.getAudioTracks().forEach(track => { track.enabled = !paused; });
    if (paused) { this.level = 0; this.reset(); }
  }

  close(): void {
    this.closed = true;
    window.clearTimeout(this.retry);
    this.socket?.close();
    this.stream?.getTracks().forEach(t => t.stop());
    void this.context?.close().catch(() => {});
  }
}

export interface PlayerEvents {
  /** 全部播完，且调用过 finish。 */
  onDone: () => void;
  onError: (message: string) => void;
}

/** 按顺序合成并连续播放。第一句马上念；念的时候后面的句子先攒着，快念完时接成一段一起合成。 */
export class SpeechPlayer {
  private context?: AudioContext;
  private analyser?: AnalyserNode;
  private samples?: Float32Array<ArrayBuffer>;
  private queue: string[] = [];
  private request?: AbortController;
  private sources = new Set<AudioBufferSourceNode>();
  private endsAt = 0;
  private finished = false;
  private doneTimer?: number;

  constructor(private readonly events: PlayerEvents) {}

  /** 要在用户点击后调用，否则浏览器不允许出声。 */
  open(): void {
    // 固定为合成的采样率，分段播放时接缝处才不会有杂音
    this.context = new AudioContext({ sampleRate: VOICE_RATE });
    this.analyser = this.context.createAnalyser();
    this.analyser.fftSize = 512;
    this.analyser.connect(this.context.destination);
    this.samples = new Float32Array(new ArrayBuffer(this.analyser.fftSize * 4));
    void this.context.resume().catch(() => {});
  }

  level(): number {
    if (!this.analyser || !this.samples) return 0;
    this.analyser.getFloatTimeDomainData(this.samples);
    return rms(this.samples, 1);
  }

  say(sentence: string): void {
    this.queue.push(sentence);
    if (!this.request) void this.run();
  }

  /** 不会再有新句子，播完后通知 onDone。 */
  finish(): void {
    this.finished = true;
    if (!this.request) this.waitForEnd();
  }

  stop(): void {
    this.request?.abort();
    this.request = undefined;
    this.queue = [];
    this.finished = false;
    window.clearTimeout(this.doneTimer);
    for (const source of this.sources) source.stop();
    this.sources.clear();
    this.endsAt = 0;
  }

  close(): void {
    this.stop();
    void this.context?.close().catch(() => {});
  }

  private async run(): Promise<void> {
    const request = new AbortController();
    this.request = request;
    try {
      for (;;) {
        await this.gather(request.signal);
        if (request.signal.aborted || !this.queue.length) break;
        await this.play(takePassage(this.queue), request.signal);
      }
    } catch (error) {
      if (request.signal.aborted) return;
      this.stop();
      this.events.onError(error instanceof Error ? error.message : '朗读失败');
      return;
    }
    if (request.signal.aborted) return;
    this.request = undefined;
    if (this.finished) this.waitForEnd();
  }

  /** 等更多句子。没有新句子了，或者正在播的声音只剩一点时，就不再等。 */
  private async gather(signal: AbortSignal): Promise<void> {
    while (!signal.aborted && !this.finished && this.context && this.endsAt - this.context.currentTime > GATHER_MARGIN) {
      await new Promise(resolve => window.setTimeout(resolve, 100));
    }
  }

  private async play(text: string, signal: AbortSignal): Promise<void> {
    const response = await fetch('/api/speech/speak', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text }),
      signal,
    }).catch(cause => { throw new Error('语音服务暂时连不上，请看文字回答', { cause }); });
    if (!response.ok || !response.body) {
      throw new Error('朗读暂时不可用，请看文字回答');
    }
    const reader = response.body.getReader();
    let rest = new Uint8Array(0);
    for (;;) {
      const { done, value } = await reader.read();
      if (signal.aborted) return;
      if (done) return;
      // 网络分段可能切在一个采样的中间，剩下的半个留给下一段
      const bytes = new Uint8Array(rest.length + value.length);
      bytes.set(rest); bytes.set(value, rest.length);
      const usable = bytes.length - bytes.length % 2;
      rest = bytes.slice(usable);
      if (usable) this.schedule(new Int16Array(bytes.buffer, 0, usable / 2));
    }
  }

  private schedule(pcm: Int16Array): void {
    const { context, analyser } = this;
    if (!context || !analyser) return;
    const buffer = context.createBuffer(1, pcm.length, VOICE_RATE);
    const channel = buffer.getChannelData(0);
    for (let i = 0; i < pcm.length; i++) channel[i] = pcm[i] / 32768;
    const source = context.createBufferSource();
    source.buffer = buffer;
    source.connect(analyser);
    source.onended = () => this.sources.delete(source);
    this.sources.add(source);
    // 刚开口或断流后多留一点缓冲，之后首尾相接
    const at = this.endsAt > context.currentTime ? this.endsAt : context.currentTime + 0.12;
    source.start(at);
    this.endsAt = at + buffer.duration;
  }

  private waitForEnd(): void {
    window.clearTimeout(this.doneTimer);
    const left = this.context ? Math.max(0, this.endsAt - this.context.currentTime) : 0;
    this.doneTimer = window.setTimeout(() => { this.finished = false; this.events.onDone(); }, left * 1000 + 50);
  }
}
