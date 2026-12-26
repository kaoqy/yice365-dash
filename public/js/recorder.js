/* 浏览器端录音：采集 PCM，重采样到 16kHz 单声道，编码为 16-bit WAV。
   不依赖 MediaRecorder 编码格式，保证上传给艺测的是标准 WAV。 */
(function () {
  'use strict';

  const TARGET_RATE = 16000;

  function mergeChunks(chunks) {
    let total = 0;
    for (const c of chunks) total += c.length;
    const out = new Float32Array(total);
    let offset = 0;
    for (const c of chunks) {
      out.set(c, offset);
      offset += c.length;
    }
    return out;
  }

  function linearResample(input, inRate, outRate) {
    if (inRate === outRate) return input;
    const ratio = inRate / outRate;
    const outLen = Math.max(1, Math.round(input.length / ratio));
    const out = new Float32Array(outLen);
    for (let i = 0; i < outLen; i++) {
      const pos = i * ratio;
      const i0 = Math.floor(pos);
      const i1 = Math.min(input.length - 1, i0 + 1);
      const frac = pos - i0;
      out[i] = (input[i0] || 0) * (1 - frac) + (input[i1] || 0) * frac;
    }
    return out;
  }

  async function resampleTo16k(input, inRate) {
    if (inRate === TARGET_RATE) return input;
    const OutCtx = window.OfflineAudioContext || window.webkitOfflineAudioContext;
    if (OutCtx) {
      try {
        const outLen = Math.max(1, Math.round(input.length * TARGET_RATE / inRate));
        const ctx = new OutCtx(1, outLen, TARGET_RATE);
        const buf = ctx.createBuffer(1, input.length, inRate);
        if (typeof buf.copyToChannel === 'function') {
          buf.copyToChannel(input, 0);
        } else {
          buf.getChannelData(0).set(input);
        }
        const src = ctx.createBufferSource();
        src.buffer = buf;
        src.connect(ctx.destination);
        src.start(0);
        const rendered = await ctx.startRendering();
        return rendered.getChannelData(0);
      } catch (_) {
        // 回退到线性插值
      }
    }
    return linearResample(input, inRate, TARGET_RATE);
  }

  function encodeWav(samples, sampleRate) {
    const rate = sampleRate || TARGET_RATE;
    const buffer = new ArrayBuffer(44 + samples.length * 2);
    const view = new DataView(buffer);
    const writeStr = (off, str) => {
      for (let i = 0; i < str.length; i++) view.setUint8(off + i, str.charCodeAt(i));
    };
    writeStr(0, 'RIFF');
    view.setUint32(4, 36 + samples.length * 2, true);
    writeStr(8, 'WAVE');
    writeStr(12, 'fmt ');
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true); // PCM
    view.setUint16(22, 1, true); // mono
    view.setUint32(24, rate, true);
    view.setUint32(28, rate * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeStr(36, 'data');
    view.setUint32(40, samples.length * 2, true);
    let offset = 44;
    for (let i = 0; i < samples.length; i++) {
      let s = samples[i];
      if (s > 1) s = 1;
      else if (s < -1) s = -1;
      view.setInt16(offset, s < 0 ? s * 0x8000 : s * 0x7fff, true);
      offset += 2;
    }
    return buffer;
  }

  async function getStream() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      const err = new Error('当前浏览器不支持麦克风录音');
      err.name = 'NotSupportedError';
      throw err;
    }
    try {
      return await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: false,
          noiseSuppression: false,
          autoGainControl: false,
        },
        video: false,
      });
    } catch (err) {
      if (err && (err.name === 'OverconstrainedError' || err.name === 'TypeError' || err.name === 'NotSupportedError')) {
        return navigator.mediaDevices.getUserMedia({ audio: true, video: false });
      }
      throw err;
    }
  }

  class WavRecorder {
    constructor() {
      this.recording = false;
      this.cancelled = false;
      this.stream = null;
      this.ctx = null;
      this.source = null;
      this.processor = null;
      this.gain = null;
      this.chunks = [];
      this.sampleRate = 0;
      this.onLevel = null;
      this.startedAt = 0;
    }

    async start(onLevel) {
      if (this.recording) throw new Error('已经在录音中');
      this.onLevel = onLevel || null;
      this.cancelled = false;
      this.chunks = [];
      this._cleanup();
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) {
        const err = new Error('当前浏览器不支持 Web Audio 录音');
        err.name = 'NotSupportedError';
        throw err;
      }
      // 在用户点击的调用栈内同步创建并恢复 AudioContext，兼容 iOS Safari 的手势限制
      const ctx = new AC();
      this.ctx = ctx;
      if (ctx.state === 'suspended') {
        try { ctx.resume().catch(function () {}); } catch (_) {}
      }
      let stream;
      try {
        stream = await getStream();
      } catch (err) {
        this._cleanup();
        throw err;
      }
      if (this.cancelled) {
        try { stream.getTracks().forEach(function (t) { t.stop(); }); } catch (_) {}
        this._cleanup();
        try { throw new DOMException('录音已取消', 'AbortError'); }
        catch (err) { throw err; }
      }
      this.stream = stream;
      if (ctx.state === 'suspended') {
        try { await ctx.resume(); } catch (_) {}
      }
      if (this.cancelled) {
        try { stream.getTracks().forEach(function (t) { t.stop(); }); } catch (_) {}
        this._cleanup();
        try { throw new DOMException('录音已取消', 'AbortError'); }
        catch (err) { throw err; }
      }
      this.sampleRate = ctx.sampleRate;
      const source = ctx.createMediaStreamSource(stream);
      const processor = ctx.createScriptProcessor(4096, 1, 1);
      const gain = ctx.createGain();
      gain.gain.value = 0; // 避免把麦克风声音回放出来
      source.connect(processor);
      processor.connect(gain);
      gain.connect(ctx.destination);
      this.source = source;
      this.processor = processor;
      this.gain = gain;
      this.recording = true;
      this.startedAt = performance.now();
      processor.onaudioprocess = (ev) => {
        if (!this.recording || this.cancelled) return;
        const input = ev.inputBuffer.getChannelData(0);
        const copy = new Float32Array(input.length);
        copy.set(input);
        this.chunks.push(copy);
        if (this.onLevel) {
          let sum = 0;
          for (let i = 0; i < copy.length; i += 8) sum += copy[i] * copy[i];
          const rms = Math.sqrt(sum / (copy.length / 8 || 1));
          try { this.onLevel(Math.min(1, rms * 9)); } catch (_) {}
        }
      };
    }

    async stop() {
      if (!this.recording) throw new Error('当前没有在录音');
      this.recording = false;
      const chunks = this.chunks;
      const inRate = this.sampleRate || 48000;
      this._cleanup();
      const merged = mergeChunks(chunks);
      if (!merged.length) throw new Error('没有采集到音频数据');
      const resampled = await resampleTo16k(merged, inRate);
      const wav = encodeWav(resampled, TARGET_RATE);
      const blob = new Blob([wav], { type: 'audio/wav' });
      const durationMs = Math.round((resampled.length / TARGET_RATE) * 1000);
      return { blob, durationMs, sampleRate: TARGET_RATE, size: blob.size };
    }

    cancel() {
      this.cancelled = true;
      this.recording = false;
      this._cleanup();
      this.chunks = [];
    }

    _cleanup() {
      if (this.processor) {
        try { this.processor.onaudioprocess = null; } catch (_) {}
        try { this.processor.disconnect(); } catch (_) {}
      }
      if (this.source) {
        try { this.source.disconnect(); } catch (_) {}
      }
      if (this.gain) {
        try { this.gain.disconnect(); } catch (_) {}
      }
      if (this.stream) {
        try { this.stream.getTracks().forEach((t) => t.stop()); } catch (_) {}
      }
      if (this.ctx) {
        try { this.ctx.close(); } catch (_) {}
      }
      this.stream = null;
      this.ctx = null;
      this.source = null;
      this.processor = null;
      this.gain = null;
    }
  }

  window.YiceRecorder = {
    WavRecorder,
    encodeWav,
    resampleTo16k,
    TARGET_RATE,
  };
})();
