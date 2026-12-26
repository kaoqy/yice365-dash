/* 核心工具：状态、API、格式化、弹层、通用 HTML 片段。 */
(function () {
  'use strict';

  const state = {
    accounts: [],
    student: null,
    homeworks: null,
    homeFilter: 'all',
    homeworkSelected: [],
    selectedAccountId: null,
    landingError: '',
    areas: null,
    admin: null,
    adminTab: 'select',
    adminOverview: null,
    adminAccounts: null,
    adminRecordings: null,
    adminRecFilter: '',
    adminPresets: null,
    adminPresetHomeworks: [],
    adminPresetStats: null,
    adminPresetFilter: '',
    adminPresetQuery: '',
    adminPresetStatus: 'all',
    adminAccountQuery: '',
    adminRecordingQuery: '',
    workController: null,
  };

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  function esc(value) {
    return String(value === null || value === undefined ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function icon(name, extraClass) {
    return `<svg class="icon${extraClass ? ' ' + extraClass : ''}" aria-hidden="true"><use href="#i-${name}"></use></svg>`;
  }

  function pad2(n) { return String(n).padStart(2, '0'); }

  function fmtDateTime(value, mode) {
    if (value === null || value === undefined || value === '') return '—';
    const d = new Date(value);
    if (Number.isNaN(d.getTime())) return '—';
    const Y = d.getFullYear();
    const M = pad2(d.getMonth() + 1);
    const D = pad2(d.getDate());
    const h = pad2(d.getHours());
    const m = pad2(d.getMinutes());
    if (mode === 'short') return `${M}-${D} ${h}:${m}`;
    if (mode === 'date') return `${Y}-${M}-${D}`;
    if (mode === 'time') return `${h}:${m}`;
    if (mode === 'clock') return `${h}:${m}:${pad2(d.getSeconds())}`;
    return `${Y}-${M}-${D} ${h}:${m}`;
  }

  function fmtDuration(ms) {
    const total = Math.max(0, Math.floor(Number(ms || 0) / 1000));
    const m = Math.floor(total / 60);
    const s = total % 60;
    return `${m}:${pad2(s)}`;
  }

  function fmtBytes(bytes) {
    const n = Number(bytes || 0);
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
    if (n < 1024 * 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`;
    return `${(n / 1024 / 1024 / 1024).toFixed(2)} GB`;
  }

  function timeLeft(ms) {
    const n = Number(ms || 0);
    if (n <= 0) return '已截止';
    const mins = Math.floor(n / 60000);
    const days = Math.floor(mins / 1440);
    const hours = Math.floor((mins % 1440) / 60);
    if (days >= 1) return `${days} 天 ${hours} 小时`;
    if (hours >= 1) return `${hours} 小时 ${mins % 60} 分`;
    return `${Math.max(1, mins)} 分钟`;
  }

  const GRADE_NAMES = {
    1: '一年级', 2: '二年级', 3: '三年级', 4: '四年级', 5: '五年级', 6: '六年级',
    7: '七年级', 8: '八年级', 9: '九年级', 10: '高一', 11: '高二', 12: '高三',
  };

  function gradeKlass(grade, klass) {
    const g = grade === null || grade === undefined || grade === '' ? '' : (GRADE_NAMES[Number(grade)] || `${grade}年级`);
    const k = klass === null || klass === undefined || klass === '' ? '' : `${klass}班`;
    return [g, k].filter(Boolean).join(' ');
  }

  function studentSubtitle(acc) {
    if (!acc) return '';
    const parts = [];
    if (acc.school_name) parts.push(acc.school_name);
    const gk = gradeKlass(acc.grade, acc.klass);
    if (gk) parts.push(gk);
    return parts.join(' · ');
  }

  function initialOf(name) {
    const text = String(name || '').trim();
    return text ? Array.from(text)[0] : '艺';
  }

  function choiceLabel(index) {
    const i = Number(index);
    if (!Number.isFinite(i) || i < 0) return '?';
    return i < 26 ? String.fromCharCode(65 + i) : String(i + 1);
  }

  function clone(value) { return JSON.parse(JSON.stringify(value)); }

  function debounce(fn, wait) {
    let timer = null;
    return function debounced(...args) {
      clearTimeout(timer);
      timer = setTimeout(() => fn.apply(this, args), wait);
    };
  }

  function typeClass(type) {
    const known = ['single', 'multi', 'judge', 'gapfilling', 'pair', 'dnd', 'singing', 'rhythm'];
    return known.includes(type) ? `type-${type}` : 'type-other';
  }

  function subjectIcon(subject) { return subject === 'ar' ? 'art' : 'music'; }

  async function api(path, options) {
    const opts = Object.assign({ method: 'GET', credentials: 'same-origin' }, options || {});
    const headers = Object.assign({}, opts.headers || {});
    let body = opts.body;
    if (body !== undefined && body !== null) {
      if (typeof Blob !== 'undefined' && body instanceof Blob) {
        headers['Content-Type'] = body.type || 'application/octet-stream';
      } else if (typeof body === 'string' || body instanceof ArrayBuffer) {
        // 原样发送
      } else {
        headers['Content-Type'] = 'application/json';
        body = JSON.stringify(body);
      }
    } else {
      body = undefined;
    }
    opts.headers = headers;
    if (body !== undefined) opts.body = body;
    if (opts.method === 'GET') opts.cache = 'no-store';
    let res;
    try {
      res = await fetch(path, opts);
    } catch (networkErr) {
      const err = new Error('网络连接失败，请检查服务是否在运行');
      err.status = 0;
      err.isNetwork = true;
      err.cause = networkErr;
      throw err;
    }
    const ctype = res.headers.get('Content-Type') || '';
    let data = null;
    if (ctype.includes('application/json')) {
      try { data = await res.json(); } catch (_) { data = null; }
    } else {
      try { data = await res.text(); } catch (_) { data = null; }
    }
    if (!res.ok) {
      const message = (data && (data.error || data.message)) || `请求失败（${res.status}）`;
      const err = new Error(message);
      err.status = res.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  // ---------- 全局弹层 ----------
  const toastsEl = document.getElementById('toasts');
  const modalDialog = document.getElementById('modal-dialog');
  const lightboxDialog = document.getElementById('lightbox-dialog');
  const recorderDialog = document.getElementById('recorder-dialog');
  const accountDialog = document.getElementById('account-dialog');
  const resultDialog = document.getElementById('result-dialog');

  function syncBodyScroll() {
    const anyOpen = [modalDialog, lightboxDialog, recorderDialog, accountDialog, resultDialog].some((d) => d && d.open)
      || !!document.getElementById('blocking-overlay');
    document.body.classList.toggle('no-scroll', anyOpen);
  }

  function toast(message, type, duration) {
    if (!toastsEl) return;
    const kind = type || 'info';
    const el = document.createElement('div');
    el.className = `toast${kind === 'success' ? ' is-success' : kind === 'error' ? ' is-error' : ''}`;
    el.setAttribute('role', kind === 'error' ? 'alert' : 'status');
    const iconName = kind === 'success' ? 'check' : kind === 'error' ? 'alert' : 'info';
    el.innerHTML = `${icon(iconName)}<span>${esc(message)}</span>`;
    toastsEl.appendChild(el);
    const ms = duration || (kind === 'error' ? 5200 : 3400);
    setTimeout(() => {
      el.style.opacity = '0';
      el.style.transform = 'translateY(6px)';
      setTimeout(() => el.remove(), 220);
    }, ms);
  }

  function showDialog(options) {
    const opts = Object.assign({
      title: '', bodyHtml: '', confirmText: '确认', cancelText: '取消',
      danger: false, showCancel: true, wide: false,
    }, options || {});
    return new Promise((resolve) => {
      let settled = false;
      const finish = (value) => {
        if (settled) return;
        settled = true;
        modalDialog.oncancel = null;
        modalDialog.onclick = null;
        if (modalDialog.open) modalDialog.close();
        syncBodyScroll();
        resolve(value);
      };
      modalDialog.innerHTML = `
        <div class="modal-card${opts.wide ? ' wide' : ''}" role="document">
          <div class="modal-head">
            <div>
              <p class="eyebrow">${opts.danger ? '请确认' : '提示'}</p>
              <h2 class="modal-title" id="modal-title">${esc(opts.title)}</h2>
            </div>
            <button type="button" class="icon-btn" data-modal-cancel aria-label="关闭">${icon('x')}</button>
          </div>
          <div class="modal-body">${opts.bodyHtml || ''}</div>
          <div class="modal-actions">
            ${opts.showCancel ? `<button type="button" class="btn btn-secondary" data-modal-cancel>${esc(opts.cancelText)}</button>` : ''}
            <button type="button" class="btn ${opts.danger ? 'btn-danger' : 'btn-primary'}" data-modal-confirm>${esc(opts.confirmText)}</button>
          </div>
        </div>`;
      modalDialog.querySelectorAll('[data-modal-cancel]').forEach((btn) => btn.addEventListener('click', () => finish(false)));
      const confirmBtn = modalDialog.querySelector('[data-modal-confirm]');
      if (confirmBtn) confirmBtn.addEventListener('click', () => finish(true));
      modalDialog.oncancel = (e) => { e.preventDefault(); finish(false); };
      modalDialog.onclick = (e) => { if (e.target === modalDialog) finish(false); };
      if (modalDialog.open) modalDialog.close();
      modalDialog.showModal();
      syncBodyScroll();
      if (confirmBtn) confirmBtn.focus();
    });
  }

  function alertDialog(title, message) {
    return showDialog({
      title,
      bodyHtml: `<p>${esc(message)}</p>`,
      confirmText: '知道了',
      showCancel: false,
    });
  }

  function confirmDialog(options) {
    return showDialog(Object.assign({ showCancel: true }, options || {}));
  }

  function openLightbox(src, alt) {
    if (!lightboxDialog) return;
    lightboxDialog.innerHTML = `
      <button type="button" class="icon-btn lightbox-close" aria-label="关闭预览">${icon('x')}</button>
      <img src="${esc(src)}" alt="${esc(alt || '图片预览')}">`;
    lightboxDialog.onclick = (e) => {
      if (e.target === lightboxDialog || (e.target.closest && e.target.closest('.lightbox-close'))) {
        lightboxDialog.close();
      }
    };
    lightboxDialog.oncancel = (e) => { e.preventDefault(); lightboxDialog.close(); };
    lightboxDialog.onclose = () => syncBodyScroll();
    if (!lightboxDialog.open) lightboxDialog.showModal();
    syncBodyScroll();
  }

  function showBlocking(title, sub) {
    hideBlocking();
    const el = document.createElement('div');
    el.id = 'blocking-overlay';
    el.className = 'blocking-overlay';
    el.setAttribute('role', 'alertdialog');
    el.setAttribute('aria-busy', 'true');
    el.innerHTML = `<div class="overlay-card"><div class="spinner" aria-hidden="true"></div><h3>${esc(title)}</h3><p id="blocking-sub">${esc(sub || '')}</p></div>`;
    document.body.appendChild(el);
    syncBodyScroll();
  }

  function updateBlocking(sub) {
    const el = document.getElementById('blocking-sub');
    if (el) el.textContent = sub || '';
  }

  function hideBlocking() {
    const el = document.getElementById('blocking-overlay');
    if (el) el.remove();
    syncBodyScroll();
  }

  // ---------- 通用 HTML 片段 ----------
  function audioPlayerHtml(src, label) {
    if (!src) return '';
    return `
      <div class="audio-player" data-audio-player data-audio-src="${esc(src)}"${label ? ` aria-label="${esc(label)}"` : ''}>
        <button type="button" class="ap-play" aria-label="播放音频">${icon('play')}</button>
        <div class="ap-main">
          <input type="range" class="ap-seek" min="0" max="1000" step="1" value="0" aria-label="播放进度" disabled>
          <div class="ap-meta"><span class="ap-time">0:00</span><span class="ap-state">点击播放</span></div>
        </div>
      </div>`;
  }

  function imageButtonHtml(src, alt, extraAttrs) {
    if (!src) return '';
    return `<figure class="q-figure"><button type="button" data-action="zoom-image" data-src="${esc(src)}" aria-label="放大查看${esc(alt || '图片')}"${extraAttrs || ''}><img src="${esc(src)}" alt="${esc(alt || '题目图片')}" loading="lazy"></button></figure>`;
  }

  function renderStem(q) {
    let html = '';
    if (q.text) html += `<p class="q-text">${esc(q.text)}</p>`;
    const media = [];
    if (q.composes) {
      (q.composes.staff || []).forEach((src, i) => media.push(imageButtonHtml(src, `题目五线谱 ${i + 1}`)));
      (q.composes.notation || []).forEach((src, i) => media.push(imageButtonHtml(src, `题目简谱 ${i + 1}`)));
    }
    (q.images || []).forEach((src, i) => media.push(imageButtonHtml(src, `题目图片 ${i + 1}`)));
    (q.audios || []).forEach((src) => media.push(audioPlayerHtml(src, '题目音频')));
    (q.videos || []).forEach((src) => media.push(`<video class="q-video" controls preload="metadata" src="${esc(src)}"></video>`));
    if (media.length) html += `<div class="q-media">${media.join('')}</div>`;
    return html;
  }

  // ---------- 标准答案转换（与后端 auto_fill_answer 保持一致） ----------
  function isRestToken(token) {
    if (token === null || token === undefined) return true;
    const t = String(token).trim();
    if (!t) return true;
    const low = t.toLowerCase();
    if (['0', '休止', '休止符', '-', '—', 'rest', 'r'].includes(low)) return true;
    return t.startsWith('休止');
  }

  function toInt(value) {
    if (typeof value === 'boolean') return value ? 1 : 0;
    if (typeof value === 'number' && Number.isInteger(value)) return value;
    if (typeof value === 'string' && value.trim() !== '' && Number.isInteger(Number(value))) return Number(value);
    return null;
  }

  function convertAutoFill(q, raw, useNodule) {
    const kind = q.answer_kind;
    if (kind === 'single' || kind === 'judge') {
      if (Array.isArray(raw) && raw.length) {
        const v = toInt(raw[0]);
        if (v !== null) return [v];
      }
      return null;
    }
    if (kind === 'multi') {
      if (Array.isArray(raw)) {
        const vals = Array.from(new Set(raw.map(toInt).filter((v) => v !== null))).sort((a, b) => a - b);
        if (vals.length) return vals;
      }
      return null;
    }
    if (kind === 'pair') {
      if (raw && typeof raw === 'object' && !Array.isArray(raw)) {
        const out = {};
        Object.keys(raw).forEach((k) => {
          const ki = toInt(k);
          const vi = toInt(raw[k]);
          if (ki !== null && vi !== null) out[String(ki)] = vi;
        });
        return Object.keys(out).length ? out : null;
      }
      return null;
    }
    if (kind === 'dnd') {
      if (raw && typeof raw === 'object' && !Array.isArray(raw)) {
        const out = {};
        Object.keys(raw).forEach((k) => {
          const ki = toInt(k);
          if (ki === null) return;
          const arr = Array.isArray(raw[k]) ? raw[k] : [raw[k]];
          const ints = arr.map(toInt).filter((v) => v !== null);
          if (ints.length) out[String(ki)] = ints;
        });
        return Object.keys(out).length ? out : null;
      }
      return null;
    }
    if (kind === 'gapfilling') {
      if (raw && typeof raw === 'object' && !Array.isArray(raw)) {
        const out = {};
        Object.keys(raw).forEach((k) => {
          const text = raw[k] === null || raw[k] === undefined ? '' : String(raw[k]).trim();
          if (text) out[String(k)] = text;
        });
        return Object.keys(out).length ? out : null;
      }
      if (Array.isArray(raw)) {
        if (raw.length && raw[0] && typeof raw[0] === 'object' && !Array.isArray(raw[0])) {
          return convertAutoFill(q, raw[0], useNodule);
        }
        const positions = (q.gap && q.gap.positions && q.gap.positions.length) ? q.gap.positions : raw.map((_, i) => i);
        if (raw.length === positions.length) {
          const out = {};
          positions.forEach((p, i) => {
            const text = raw[i] === null || raw[i] === undefined ? '' : String(raw[i]).trim();
            if (text) out[String(p)] = text;
          });
          return Object.keys(out).length ? out : null;
        }
      }
      return null;
    }
    if (kind === 'rhythm') {
      if (!useNodule) {
        if (!Array.isArray(raw) || !raw.length || !raw.every(Array.isArray)) return null;
        let any = false;
        const out = raw.map((bar) => bar.map((v) => {
          const bit = Number(v) === 1 ? 1 : 0;
          if (bit) any = true;
          return bit;
        }));
        return any ? out : null;
      }
      const nodule = (q.rhythm && Array.isArray(q.rhythm.nodule)) ? q.rhythm.nodule : [];
      if (!nodule.length) return null;
      return nodule.map((bar) => (Array.isArray(bar) ? bar : [bar]).map((tok) => (isRestToken(tok) ? 0 : 1)));
    }
    return null;
  }

  function autoFillAnswer(q) {
    // 后台题库预设优先；未设置预设或预设无效时回退到题目自带标准答案
    if (q.preset_answer !== null && q.preset_answer !== undefined) {
      const presetVal = convertAutoFill(q, q.preset_answer, false);
      if (presetVal !== null) return presetVal;
    }
    return convertAutoFill(q, q.standard_answer, true);
  }

  function answerPreview(q, ans) {
    if (!q) return '已作答';
    const kind = q.answer_kind;
    if (ans === null || ans === undefined || (typeof ans === 'object' && Object.keys(ans).length === 0) || (Array.isArray(ans) && ans.length === 0)) {
      return '未作答';
    }
    if (kind === 'singing') {
      const has = (typeof ans === 'object' && !Array.isArray(ans) && ans.url) || (Array.isArray(ans) && ans.some((x) => x && x.url));
      if (!has) return '未作答';
      const obj = Array.isArray(ans) ? ans[0] : ans;
      const parts = [];
      if (obj.pitchScore !== undefined) parts.push(`音准 ${obj.pitchScore}`);
      if (obj.rhythmScore !== undefined) parts.push(`节奏 ${obj.rhythmScore}`);
      return parts.length ? `已提交录音 · ${parts.join(' · ')}` : '已提交录音';
    }
    if (kind === 'single') return Array.isArray(ans) && ans.length ? `选择 ${choiceLabel(ans[0])}` : '未作答';
    if (kind === 'judge') {
      if (!Array.isArray(ans) || !ans.length) return '未作答';
      return Number(ans[0]) === 1 ? '判断：正确' : '判断：错误';
    }
    if (kind === 'multi') {
      if (!Array.isArray(ans) || !ans.length) return '未作答';
      return `选择 ${ans.slice().sort((a, b) => a - b).map((x) => choiceLabel(x)).join('、')}`;
    }
    if (kind === 'gapfilling') {
      const n = Object.keys(ans).filter((k) => String(ans[k] || '').trim()).length;
      return n ? `已填写 ${n} 空` : '未作答';
    }
    if (kind === 'pair') {
      const n = Object.keys(ans).length;
      return n ? `已连 ${n} 组` : '未作答';
    }
    if (kind === 'dnd') {
      const n = Object.keys(ans).length;
      return n ? `已归类 ${n} 项` : '未作答';
    }
    if (kind === 'rhythm') {
      let n = 0;
      if (Array.isArray(ans)) ans.forEach((bar) => { if (Array.isArray(bar)) bar.forEach((v) => { if (Number(v) === 1) n += 1; }); });
      return n ? `已标记 ${n} 个节奏点` : '未作答';
    }
    return '已作答';
  }

  function brandHtml(href, subtitle) {
    return `<a class="brand" href="${href || '#/'}">
      <span class="brand-mark" aria-hidden="true">${icon('note')}</span>
      <span class="brand-text"><strong>艺测作业台</strong><small>${esc(subtitle || 'YICE WORKBENCH')}</small></span>
    </a>`;
  }

  function errorPanelHtml(title, message, retryAction) {
    return `<div class="empty-state">
      <div class="empty-icon">${icon('alert')}</div>
      <h3>${esc(title)}</h3>
      <p>${esc(message)}</p>
      ${retryAction ? `<button type="button" class="btn btn-secondary" data-global="${retryAction}">${icon('refresh')} 重新加载</button>` : ''}
    </div>`;
  }

  window.Yice = {
    state, $, $$, esc, icon, fmtDateTime, fmtDuration, fmtBytes, timeLeft, gradeKlass, studentSubtitle,
    initialOf, choiceLabel, clone, debounce, typeClass, subjectIcon, api, toast, showDialog, alertDialog,
    confirmDialog, openLightbox, showBlocking, updateBlocking, hideBlocking, syncBodyScroll,
    audioPlayerHtml, imageButtonHtml, renderStem, isRestToken, toInt, autoFillAnswer, answerPreview,
    brandHtml, errorPanelHtml,
    dialogs: { modalDialog, lightboxDialog, recorderDialog, accountDialog, resultDialog },
  };
})();
