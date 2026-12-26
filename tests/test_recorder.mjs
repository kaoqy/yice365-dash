// Node 端验证录音编码纯函数（不依赖麦克风 / Web Audio）。
// 运行：node tests/test_recorder.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const code = fs.readFileSync(path.join(here, '..', 'public', 'js', 'recorder.js'), 'utf8');
const sandbox = { window: {}, console, Blob, Float32Array, ArrayBuffer, DataView, Math, performance: { now: () => 0 } };
vm.createContext(sandbox);
vm.runInContext(code, sandbox);
const R = sandbox.window.YiceRecorder;
assert.ok(R && typeof R.encodeWav === 'function');

// 1. 16k 单声道 16-bit WAV 头与数据
const rate = 16000;
const samples = new Float32Array(rate);
for (let i = 0; i < rate; i++) samples[i] = Math.sin((2 * Math.PI * 440 * i) / rate) * 0.5;
const wav = R.encodeWav(samples, rate);
const view = new DataView(wav);
const text = (off, len) => String.fromCharCode(...new Uint8Array(wav, off, len));
assert.equal(text(0, 4), 'RIFF');
assert.equal(text(8, 4), 'WAVE');
assert.equal(text(12, 4), 'fmt ');
assert.equal(view.getUint16(20, true), 1, 'PCM');
assert.equal(view.getUint16(22, true), 1, 'mono');
assert.equal(view.getUint32(24, true), 16000);
assert.equal(view.getUint16(34, true), 16);
assert.equal(text(36, 4), 'data');
assert.equal(view.getUint32(40, true), rate * 2);
assert.equal(wav.byteLength, 44 + rate * 2);
// 峰值约 0.5 -> 16383
let peak = 0;
for (let i = 0; i < rate; i++) peak = Math.max(peak, Math.abs(view.getInt16(44 + i * 2, true)));
assert.ok(peak > 16000 && peak <= 16400, `peak=${peak}`);

// 2. 重采样：48k -> 16k，长度 1/3
const input = new Float32Array(4800).fill(0.25);
const out = await R.resampleTo16k(input, 48000);
assert.equal(out.length, 1600);
assert.ok(Math.abs(out[0] - 0.25) < 1e-6);

// 3. 同采样率直接返回
const same = await R.resampleTo16k(input, 16000);
assert.equal(same.length, 4800);

// 4. 44.1k -> 16k 长度约为 1/3
const out2 = await R.resampleTo16k(new Float32Array(4410).fill(0.1), 44100);
assert.equal(out2.length, 1600);

console.log('recorder pure-function tests passed');
