/* 答题页控制器：题目渲染、客观题作答、演唱录音与提交。 */
(function () {
  'use strict';

  const Y = window.Yice;
  const {
    esc, icon, fmtDateTime, fmtDuration, fmtBytes, choiceLabel, clone, audioPlayerHtml,
    imageButtonHtml, renderStem, autoFillAnswer, isRestToken, answerPreview,
  } = Y;

  class WorkController {
    constructor(detail, hwId) {
      this.detail = detail;
      this.hwId = hwId;
      this.hw = detail.homework || {};
      this.questions = detail.questions || [];
      this.answers = detail.answers || {};
      this.selected = Object.assign({}, detail.selected_recordings || {});
      this.library = detail.recording_library || [];
      this.libraryScope = 'all';
      this.remoteByQ = detail.remote_singing_by_q || {};
      Object.keys(this.selected).forEach((qid) => {
        const v = this.selected[qid];
        if (typeof v === 'string' && /^\d+$/.test(v)) this.selected[qid] = Number(v);
      });
      const firstUnanswered = this.questions.findIndex((q) => !this.isAnswered(q));
      this.currentIndex = firstUnanswered >= 0 ? firstUnanswered : 0;
      this.pairTemp = { left: null, right: null };
      this.dndTemp = null;
      this.scoreTab = {};
      this.draftTimer = null;
      this.draftDirty = false;
      this.savingDraft = false;
      this.draftSavedAt = detail.draft_updated_at || null;
      this.submitting = false;
      this.root = null;
      this.destroyed = false;
      // 录音弹窗状态
      this.recorder = null;
      this.recState = 'idle';
      this.recTimer = null;
      this.recStart = 0;
      this.recPending = null;
      this.recPendingDuration = 0;
      this.recError = '';
      this.recProcessingText = '';
      this._uploading = false;
      this.uploadingFile = false;
    }

    // ================= 状态判断 =================
    get q() { return this.questions[this.currentIndex]; }

    isAnswered(q) {
      if (!q) return false;
      const kind = q.answer_kind;
      const ans = this.answers[q.id];
      if (kind === 'singing') {
        const sel = this.selected[q.id];
        return sel !== null && sel !== undefined && sel !== '';
      }
      if (kind === 'single' || kind === 'judge' || kind === 'multi') {
        return Array.isArray(ans) && ans.length > 0;
      }
      if (kind === 'gapfilling') {
        return !!(ans && typeof ans === 'object' && !Array.isArray(ans) && Object.values(ans).some((v) => String(v === null || v === undefined ? '' : v).trim()));
      }
      if (kind === 'pair' || kind === 'dnd') {
        return !!(ans && typeof ans === 'object' && !Array.isArray(ans) && Object.keys(ans).length > 0);
      }
      if (kind === 'rhythm') {
        return Array.isArray(ans) && ans.some((bar) => Array.isArray(bar) && bar.some((v) => Number(v) === 1));
      }
      return false;
    }

    // ================= 外壳与事件 =================
    shellHtml() {
      const acc = this.detail.account || {};
      const user = this.detail.user || {};
      const name = user.name || acc.student_name || acc.display_name || '学生';
      const login = acc.login_name || user.sn || '';
      const chips = this.questions.map((q, i) => {
        const singing = q.answer_kind === 'singing';
        return `<button type="button" class="q-chip${singing ? ' is-singing' : ''}" data-action="goto" data-index="${i}" aria-label="第 ${i + 1} 题 ${esc(q.type_name)}">${String(i + 1).padStart(2, '0')}</button>`;
      }).join('');
      return `
      <div class="work-page">
        <header class="work-header">
          <div class="work-header-inner">
            <a class="back-link" href="#/home">${icon('arrow-left')}<span>作业列表</span></a>
            <div class="work-header-title">
              <strong>${esc(this.hw.title || '作业')}</strong>
              <small><span class="tag tag-accent">${esc(this.hw.subject_name || '作业')}</span><span>${esc(this.hw.status_label || '可作答')}</span><span>·</span><span>截止 ${esc(fmtDateTime(this.hw.deadline))}</span></small>
            </div>
            <div class="account-chip" title="${esc(name)} · ${esc(login)}">
              <span class="avatar" aria-hidden="true">${esc(Y.initialOf(name))}</span>
              <span class="chip-text"><strong>${esc(name)}</strong><small>${esc(login)}</small></span>
              <button type="button" class="chip-switch" data-global="switch-account" aria-label="切换账号">切换</button>
            </div>
          </div>
        </header>
        <div class="work-shell">
          <aside class="q-rail" aria-label="题目导航">
            <div class="rail-head">
              <p class="eyebrow">题目</p>
              <strong id="rail-progress"></strong>
            </div>
            <div class="rail-grid" id="rail-grid">${chips}</div>
            <div class="rail-legend">
              <span><i class="is-answered"></i>已作答</span>
              <span><i></i>未作答</span>
              <span><i class="is-singing"></i>演唱题</span>
            </div>
            <p class="rail-note">答案与录音选择会自动保存为草稿。草稿只保存在这台服务器上，刷新页面不会丢失。</p>
            <div class="rail-saving" id="rail-saving"></div>
          </aside>
          <main class="q-stage" id="q-stage">
            <div class="q-topline" id="q-topline"></div>
            <div id="question-body"></div>
            <div class="q-nav-row">
              <button type="button" class="btn btn-ghost" data-action="prev">${icon('arrow-left')} 上一题</button>
              <button type="button" class="btn btn-secondary" data-action="next">下一题 ${icon('arrow-right')}</button>
            </div>
          </main>
        </div>
        <footer class="work-footer">
          <div class="work-footer-inner">
            <div class="footer-progress">
              <div class="progress-track"><span id="progress-fill"></span></div>
              <span class="progress-text" id="progress-text"></span>
            </div>
            <div class="footer-actions">
              <button type="button" class="btn btn-secondary" data-action="autofill-all">${icon('check')} 一键填入本作业客观题</button>
              <button type="button" class="btn btn-primary" data-action="submit">${icon('upload')} 提交作业</button>
            </div>
          </div>
        </footer>
      </div>`;
    }

    mount(root) {
      this.root = root;
      root.innerHTML = this.shellHtml();
      this.bind();
      this.renderQuestion();
      this.setSavingText(this.draftSavedAt ? `草稿已保存 ${fmtDateTime(this.draftSavedAt, 'time')}` : '');
    }

    bind() {
      this._onClick = (e) => {
        if (this.destroyed) return;
        if (e.target.closest && e.target.closest('.audio-player .ap-play, .audio-player .ap-seek')) return;
        const el = e.target.closest && e.target.closest('[data-action]');
        if (!el || !this.root.contains(el)) return;
        const action = el.dataset.action;
        if (action === 'goto') this.goTo(Number(el.dataset.index));
        else if (action === 'prev') this.goTo(this.currentIndex - 1);
        else if (action === 'next') this.goTo(this.currentIndex + 1);
        else if (action === 'choose-option') this.chooseOption(Number(el.dataset.index));
        else if (action === 'pair-left') this.pairClick('left', Number(el.dataset.index));
        else if (action === 'pair-right') this.pairClick('right', Number(el.dataset.index));
        else if (action === 'pair-clear') this.clearPairs();
        else if (action === 'dnd-pick') this.pickDnd(Number(el.dataset.index));
        else if (action === 'dnd-row') this.placeDnd(Number(el.dataset.index));
        else if (action === 'dnd-remove') this.removeDnd(Number(el.dataset.left), Number(el.dataset.right));
        else if (action === 'score-tab') this.switchScoreTab(el.dataset.tab);
        else if (action === 'zoom-image' || action === 'zoom-score') {
          Y.openLightbox(el.dataset.src, el.dataset.alt || (el.querySelector('img') && el.querySelector('img').alt) || '题目图片');
        } else if (action === 'select-take') this.selectTake(Number(el.dataset.id));
        else if (action === 'select-remote') this.selectRemote(el.dataset.url);
        else if (action === 'open-recorder') this.openRecorder();
        else if (action === 'library-scope') { this.libraryScope = el.dataset.scope === 'match' ? 'match' : 'all'; this.renderQuestion(); }
        else if (action === 'pick-upload') {
          const input = this.root.querySelector('[data-upload-input]');
          if (input) input.click();
        }
        else if (action === 'rhythm-toggle') this.toggleRhythm(Number(el.dataset.bar), Number(el.dataset.beat));
        else if (action === 'autofill-one') this.autoFill(false);
        else if (action === 'autofill-all') this.autoFill(true);
        else if (action === 'submit') this.submit();
      };
      this._onInput = (e) => {
        if (this.destroyed) return;
        if (e.target && e.target.matches && e.target.matches('.gap-input')) {
          this.handleGapInput(e.target);
        }
      };
      this._onChange = (e) => {
        if (this.destroyed) return;
        if (e.target && e.target.matches && e.target.matches('[data-upload-input]')) {
          const file = e.target.files && e.target.files[0];
          e.target.value = '';
          if (file) this.uploadRecordingFile(file);
        }
      };
      this._onKeydown = (e) => {
        if (this.destroyed) return;
        if ((e.key === 'Enter' || e.key === ' ') && e.target.matches && e.target.matches('[data-action][role]')) {
          e.preventDefault();
          e.target.click();
        }
      };
      this.root.addEventListener('click', this._onClick);
      this.root.addEventListener('input', this._onInput);
      this.root.addEventListener('change', this._onChange);
      this.root.addEventListener('keydown', this._onKeydown);
    }

    unbind() {
      if (!this.root) return;
      if (this._onClick) this.root.removeEventListener('click', this._onClick);
      if (this._onInput) this.root.removeEventListener('input', this._onInput);
      if (this._onChange) this.root.removeEventListener('change', this._onChange);
      if (this._onKeydown) this.root.removeEventListener('keydown', this._onKeydown);
      this._onClick = this._onInput = this._onChange = this._onKeydown = null;
    }

    // ================= 导航与进度 =================
    goTo(index) {
      if (!this.questions.length) return;
      const next = Math.max(0, Math.min(this.questions.length - 1, index));
      if (next === this.currentIndex) return;
      this.currentIndex = next;
      this.pairTemp = { left: null, right: null };
      this.dndTemp = null;
      this.renderQuestion();
      if (this.draftDirty) this.saveDraft();
      const stage = this.root && this.root.querySelector('#q-stage');
      if (stage) {
        const top = stage.getBoundingClientRect().top + window.scrollY - 82;
        if (window.scrollY > top) window.scrollTo({ top: Math.max(0, top), behavior: 'smooth' });
      }
    }

    updateNav() {
      if (!this.root) return;
      const answered = this.questions.filter((q) => this.isAnswered(q)).length;
      const total = this.questions.length;
      const progress = this.root.querySelector('#rail-progress');
      if (progress) progress.textContent = `已作答 ${answered} / ${total}`;
      this.root.querySelectorAll('.q-chip').forEach((chip) => {
        const i = Number(chip.dataset.index);
        const q = this.questions[i];
        const isCurrent = i === this.currentIndex;
        chip.classList.toggle('is-answered', this.isAnswered(q));
        chip.classList.toggle('is-current', isCurrent);
        chip.classList.toggle('is-singing', q.answer_kind === 'singing');
        if (isCurrent) chip.setAttribute('aria-current', 'true'); else chip.removeAttribute('aria-current');
      });
      const fill = this.root.querySelector('#progress-fill');
      if (fill) fill.style.width = `${total ? Math.round((answered / total) * 100) : 0}%`;
      const text = this.root.querySelector('#progress-text');
      if (text) text.textContent = `${answered} / ${total} 已作答`;
      const prev = this.root.querySelector('[data-action="prev"]');
      const next = this.root.querySelector('[data-action="next"]');
      if (prev) prev.disabled = this.currentIndex <= 0;
      if (next) next.disabled = this.currentIndex >= total - 1;
    }

    updateTopline() {
      if (!this.root) return;
      const q = this.q;
      const el = this.root.querySelector('#q-topline');
      if (!el || !q) return;
      const answered = this.isAnswered(q);
      const scoreText = (q.score !== null && q.score !== undefined) ? `${esc(q.score)} 分` : '';
      el.innerHTML = `
        <span class="q-count">第 ${this.currentIndex + 1} / ${this.questions.length} 题</span>
        <span class="tag">${esc(q.type_name)}</span>
        ${q.supported ? '' : '<span class="tag tag-gold">暂不支持</span>'}
        <span class="q-answer-state${answered ? ' is-answered' : ''}">${answered ? '已作答' : '未作答'}</span>
        <span class="q-score">${scoreText}</span>`;
    }

    updateFooter() {
      this.updateNav();
      this.updateTopline();
    }

    setSavingText(text) {
      if (!this.root) return;
      const el = this.root.querySelector('#rail-saving');
      if (el) el.textContent = text || '';
    }

    afterAnswerChange() {
      this.updateFooter();
      this.scheduleDraft();
    }

    // ================= 草稿 =================
    scheduleDraft() {
      this.draftDirty = true;
      this.setSavingText('草稿待保存…');
      clearTimeout(this.draftTimer);
      this.draftTimer = setTimeout(() => { this.saveDraft(); }, 650);
    }

    async saveDraft(force) {
      if (this.savingDraft) {
        if (force) this.draftDirty = true;
        return;
      }
      clearTimeout(this.draftTimer);
      this.draftTimer = null;
      if (!force && !this.draftDirty) return;
      this.savingDraft = true;
      this.draftDirty = false;
      this.setSavingText('草稿保存中…');
      try {
        const res = await Y.api(`/api/student/homeworks/${encodeURIComponent(this.hwId)}/draft`, {
          method: 'PUT',
          body: { answers: this.answers, selected_recordings: this.selected },
        });
        this.draftSavedAt = res.updated_at;
        this.detail.draft_updated_at = res.updated_at;
        if (!this.destroyed) this.setSavingText(`草稿已保存 ${fmtDateTime(res.updated_at, 'time')}`);
      } catch (err) {
        this.draftDirty = true;
        if (!this.destroyed) this.setSavingText('草稿保存失败，稍后重试');
      } finally {
        this.savingDraft = false;
        if (this.draftDirty && !this.destroyed) {
          this.draftTimer = setTimeout(() => { this.saveDraft(); }, 900);
        }
      }
    }

    // ================= 题目渲染 =================
    renderQuestion() {
      if (!this.root) return;
      const body = this.root.querySelector('#question-body');
      if (!body) return;
      if (!this.q) {
        body.innerHTML = '<div class="unsupported-box"><strong>没有题目</strong><p>这份作业暂时没有可显示的题目。</p></div>';
        this.updateFooter();
        return;
      }
      window.YiceAudio.stopAll();
      this.updateTopline();
      body.innerHTML = this.questionHtml(this.q);
      window.YiceAudio.init(body);
      this.updateNav();
    }

    questionHtml(q) {
      let html = renderStem(q);
      const kind = q.answer_kind;
      if (kind === 'single' || kind === 'multi' || kind === 'judge') html += this.optionsHtml(q);
      else if (kind === 'gapfilling') html += this.gapHtml(q);
      else if (kind === 'pair') html += this.pairHtml(q);
      else if (kind === 'dnd') html += this.dndHtml(q);
      else if (kind === 'singing') html += this.singingHtml(q);
      else if (kind === 'rhythm') html += this.rhythmHtml(q);
      else html += this.unsupportedHtml(q);
      return html;
    }

    unsupportedHtml(q) {
      return `<div class="unsupported-box"><strong>${esc(q.type_name)}</strong><p>${esc(q.support_note || '当前版本暂不支持该题型在线作答，可跳过此题，其余题目仍可正常提交。')}</p></div>`;
    }

    autoFillLink(q) {
      if (autoFillAnswer(q) === null) return '';
      const hasPreset = q.preset_answer !== null && q.preset_answer !== undefined;
      return `<div class="q-inline-actions"><button type="button" class="text-btn" data-action="autofill-one">${icon('check')} ${hasPreset ? '填入预设答案' : '填入本题标准答案'}</button></div>`;
    }

    optionContentHtml(opt, pos) {
      const parts = [];
      if (opt.text) parts.push(`<span>${esc(opt.text)}</span>`);
      if (opt.type === 'audio' && opt.url) parts.push(audioPlayerHtml(opt.url, `选项 ${choiceLabel(pos)} 音频`));
      if (opt.type === 'image' && opt.url) {
        parts.push(`<button type="button" class="option-image-btn" data-action="zoom-image" data-src="${esc(opt.url)}" data-alt="选项 ${choiceLabel(pos)} 图片" aria-label="放大查看选项 ${choiceLabel(pos)} 图片"><img src="${esc(opt.url)}" alt="选项 ${choiceLabel(pos)} 图片" loading="lazy"></button>`);
      }
      if (opt.type === 'video' && opt.url) parts.push(`<video controls preload="metadata" src="${esc(opt.url)}"></video>`);
      if (opt.composes) {
        (opt.composes.staff || []).forEach((src, i) => parts.push(imageButtonHtml(src, `选项 ${choiceLabel(pos)} 五线谱 ${i + 1}`)));
        (opt.composes.notation || []).forEach((src, i) => parts.push(imageButtonHtml(src, `选项 ${choiceLabel(pos)} 简谱 ${i + 1}`)));
      }
      return parts.join('') || `<span class="muted">选项 ${choiceLabel(pos)}</span>`;
    }

    optionsHtml(q) {
      const kind = q.answer_kind;
      let options = q.options || [];
      if (kind === 'judge') {
        options = [{ index: 0, type: 'text', text: '错误' }, { index: 1, type: 'text', text: '正确' }];
      }
      if (!options.length) return this.unsupportedHtml(q);
      const multi = kind === 'multi';
      const ans = Array.isArray(this.answers[q.id]) ? this.answers[q.id].map(Number) : [];
      const rows = options.map((opt, pos) => {
        const selected = multi ? ans.includes(Number(opt.index)) : (ans.length > 0 && Number(ans[0]) === Number(opt.index));
        return `<div class="option-row${selected ? ' is-selected' : ''}" role="${multi ? 'checkbox' : 'radio'}" aria-checked="${selected}" tabindex="0" data-action="choose-option" data-index="${opt.index}">
          <span class="option-key">${choiceLabel(pos)}</span>
          <div class="option-content">${this.optionContentHtml(opt, pos)}</div>
          <span class="option-mark" aria-hidden="true">${icon('check')}</span>
        </div>`;
      }).join('');
      const hint = multi ? '可多选，再次点击可取消；选择后自动保存。' : (kind === 'judge' ? '请选择“错误”或“正确”，选择后自动保存。' : '点击选项即可作答，选择后自动保存。');
      return `<div class="options-list${multi ? ' is-multi' : ''}" role="${multi ? 'group' : 'radiogroup'}" aria-label="选项">${rows}</div>
        <p class="q-hint">${icon('info')}<span>${hint}</span></p>${this.autoFillLink(q)}`;
    }

    chooseOption(index) {
      const q = this.q;
      if (!q) return;
      const kind = q.answer_kind;
      const i = Number(index);
      if (kind === 'multi') {
        let arr = Array.isArray(this.answers[q.id]) ? this.answers[q.id].map(Number) : [];
        if (arr.includes(i)) arr = arr.filter((x) => x !== i);
        else arr.push(i);
        arr.sort((a, b) => a - b);
        if (arr.length) this.answers[q.id] = arr; else delete this.answers[q.id];
      } else {
        this.answers[q.id] = [i];
      }
      this.updateOptionUI();
      this.afterAnswerChange();
    }

    updateOptionUI() {
      const q = this.q;
      if (!q) return;
      const multi = q.answer_kind === 'multi';
      const ans = Array.isArray(this.answers[q.id]) ? this.answers[q.id].map(Number) : [];
      const body = this.root.querySelector('#question-body');
      if (!body) return;
      body.querySelectorAll('.option-row').forEach((row) => {
        const idx = Number(row.dataset.index);
        const selected = multi ? ans.includes(idx) : (ans.length > 0 && Number(ans[0]) === idx);
        row.classList.toggle('is-selected', selected);
        row.setAttribute('aria-checked', String(selected));
      });
    }

    gapHtml(q) {
      const gap = q.gap || {};
      const ans = (this.answers[q.id] && typeof this.answers[q.id] === 'object' && !Array.isArray(this.answers[q.id])) ? this.answers[q.id] : {};
      let positions = Array.isArray(gap.positions) && gap.positions.length ? gap.positions.slice() : [];
      if (!positions.length) positions = Object.keys(ans).map((k) => (Number.isFinite(Number(k)) ? Number(k) : k));
      if (!positions.length) return this.unsupportedHtml(q);
      const rows = positions.map((p, i) => {
        const id = `gap-${q.id}-${i}`;
        const value = ans[String(p)] !== undefined ? ans[String(p)] : (ans[p] !== undefined ? ans[p] : '');
        return `<div class="gap-row">
          <label class="gap-label" for="${esc(id)}">第 ${i + 1} 空</label>
          <input class="gap-input" id="${esc(id)}" type="text" autocomplete="off" data-gap-key="${esc(p)}" value="${esc(value)}" placeholder="填写答案">
        </div>`;
      }).join('');
      return `<div class="gap-list">${rows}</div>
        <p class="q-hint">${icon('info')}<span>按空格顺序填写答案，输入内容会自动保存为草稿。</span></p>${this.autoFillLink(q)}`;
    }

    handleGapInput(input) {
      const q = this.q;
      if (!q) return;
      const key = input.dataset.gapKey;
      const cur = (this.answers[q.id] && typeof this.answers[q.id] === 'object' && !Array.isArray(this.answers[q.id])) ? Object.assign({}, this.answers[q.id]) : {};
      const value = input.value;
      if (value.trim()) cur[key] = value; else delete cur[key];
      if (Object.keys(cur).length) this.answers[q.id] = cur; else delete this.answers[q.id];
      this.afterAnswerChange();
    }

    // ---------- 连线题 ----------
    pairContentHtml(opt, pos, side) {
      const parts = [];
      if (opt.text) parts.push(`<span>${esc(opt.text)}</span>`);
      if (opt.type === 'audio' && opt.url) parts.push(audioPlayerHtml(opt.url, `${side === 'left' ? '左侧' : '右侧'}第 ${pos + 1} 项音频`));
      if (opt.type === 'image' && opt.url) {
        parts.push(`<button type="button" class="option-image-btn" data-action="zoom-image" data-src="${esc(opt.url)}" data-alt="${side === 'left' ? '左侧' : '右侧'}第 ${pos + 1} 项图片" aria-label="放大查看图片"><img src="${esc(opt.url)}" alt="${side === 'left' ? '左侧' : '右侧'}第 ${pos + 1} 项图片" loading="lazy"></button>`);
      }
      if (opt.type === 'video' && opt.url) parts.push(`<video controls preload="metadata" src="${esc(opt.url)}"></video>`);
      if (opt.composes) {
        (opt.composes.staff || []).forEach((src) => parts.push(imageButtonHtml(src, '谱面图片')));
        (opt.composes.notation || []).forEach((src) => parts.push(imageButtonHtml(src, '谱面图片')));
      }
      return parts.join('') || `<span class="muted">第 ${pos + 1} 项</span>`;
    }

    leftLabel(q, index) {
      const pos = (q.options || []).findIndex((o) => Number(o.index) === Number(index));
      return choiceLabel(pos >= 0 ? pos : index);
    }

    rightLabel(q, index) {
      const pos = (q.right || []).findIndex((o) => Number(o.index) === Number(index));
      return String((pos >= 0 ? pos : Number(index)) + 1);
    }

    pairHtml(q) {
      const left = q.options || [];
      const right = q.right || [];
      if (!left.length || !right.length) return this.unsupportedHtml(q);
      const ans = (this.answers[q.id] && typeof this.answers[q.id] === 'object' && !Array.isArray(this.answers[q.id])) ? this.answers[q.id] : {};
      const leftHtml = left.map((opt, pos) => {
        const key = String(opt.index);
        const matched = Object.prototype.hasOwnProperty.call(ans, key);
        const active = this.pairTemp.left !== null && Number(this.pairTemp.left) === Number(opt.index);
        const badge = matched ? `→ ${this.rightLabel(q, ans[key])}` : '未连';
        return `<div class="pair-item${matched ? ' is-matched' : ''}${active ? ' is-active' : ''}" role="button" tabindex="0" data-action="pair-left" data-side="left" data-index="${opt.index}" aria-pressed="${active || matched}">
          <span class="pair-key">${choiceLabel(pos)}</span>
          <div class="pair-content">${this.pairContentHtml(opt, pos, 'left')}</div>
          <span class="pair-badge">${esc(badge)}</span>
        </div>`;
      }).join('');
      const rightHtml = right.map((opt, pos) => {
        const matchedLeft = Object.keys(ans).find((k) => Number(ans[k]) === Number(opt.index));
        const active = this.pairTemp.right !== null && Number(this.pairTemp.right) === Number(opt.index);
        const badge = matchedLeft !== undefined ? `← ${this.leftLabel(q, matchedLeft)}` : '未连';
        return `<div class="pair-item${matchedLeft !== undefined ? ' is-matched' : ''}${active ? ' is-active' : ''}" role="button" tabindex="0" data-action="pair-right" data-side="right" data-index="${opt.index}" aria-pressed="${active || matchedLeft !== undefined}">
          <span class="pair-key">${pos + 1}</span>
          <div class="pair-content">${this.pairContentHtml(opt, pos, 'right')}</div>
          <span class="pair-badge">${esc(badge)}</span>
        </div>`;
      }).join('');
      const chips = Object.keys(ans).map((k) => `<span class="pair-chip">${this.leftLabel(q, k)} → ${this.rightLabel(q, ans[k])}</span>`).join('');
      const count = Object.keys(ans).length;
      return `<div class="pair-board">
          <div class="pair-col"><p class="col-label">左侧 · 聆听 / 观察</p>${leftHtml}</div>
          <div class="pair-col"><p class="col-label">右侧 · 匹配项</p>${rightHtml}</div>
        </div>
        <div class="pair-summary">
          <span class="pair-count">已连 ${count} / ${Math.min(left.length, right.length)} 组</span>
          <span class="pair-chips">${chips}</span>
          <button type="button" class="text-btn" data-action="pair-clear">清除连线</button>
        </div>
        <p class="q-hint">${icon('info')}<span>先点左侧一项，再点右侧对应项即可连线；再次点击已连项可取消。</span></p>${this.autoFillLink(q)}`;
    }

    pairClick(side, index) {
      const q = this.q;
      if (!q) return;
      const ans = Object.assign({}, (this.answers[q.id] && typeof this.answers[q.id] === 'object' && !Array.isArray(this.answers[q.id])) ? this.answers[q.id] : {});
      const idx = Number(index);
      if (side === 'left') {
        if (Object.prototype.hasOwnProperty.call(ans, String(idx))) {
          delete ans[String(idx)];
          this.pairTemp.left = null;
        } else {
          this.pairTemp.left = (this.pairTemp.left !== null && Number(this.pairTemp.left) === idx) ? null : idx;
        }
      } else {
        const matchedLeft = Object.keys(ans).find((k) => Number(ans[k]) === idx);
        if (matchedLeft !== undefined) {
          delete ans[matchedLeft];
          this.pairTemp.right = null;
        } else {
          this.pairTemp.right = (this.pairTemp.right !== null && Number(this.pairTemp.right) === idx) ? null : idx;
        }
      }
      if (this.pairTemp.left !== null && this.pairTemp.right !== null) {
        ans[String(this.pairTemp.left)] = Number(this.pairTemp.right);
        this.pairTemp = { left: null, right: null };
      }
      if (Object.keys(ans).length) this.answers[q.id] = ans; else delete this.answers[q.id];
      this.renderPairUI();
      this.afterAnswerChange();
    }

    clearPairs() {
      const q = this.q;
      if (!q) return;
      delete this.answers[q.id];
      this.pairTemp = { left: null, right: null };
      this.renderPairUI();
      this.afterAnswerChange();
    }

    renderPairUI() {
      const q = this.q;
      const body = this.root && this.root.querySelector('#question-body');
      if (!q || !body) return;
      const ans = (this.answers[q.id] && typeof this.answers[q.id] === 'object' && !Array.isArray(this.answers[q.id])) ? this.answers[q.id] : {};
      body.querySelectorAll('.pair-item').forEach((el) => {
        const side = el.dataset.side;
        const idx = Number(el.dataset.index);
        const badge = el.querySelector('.pair-badge');
        if (side === 'left') {
          const matched = Object.prototype.hasOwnProperty.call(ans, String(idx));
          const active = this.pairTemp.left !== null && Number(this.pairTemp.left) === idx;
          el.classList.toggle('is-matched', matched);
          el.classList.toggle('is-active', active);
          el.setAttribute('aria-pressed', String(active || matched));
          if (badge) badge.textContent = matched ? `→ ${this.rightLabel(q, ans[String(idx)])}` : '未连';
        } else {
          const matchedLeft = Object.keys(ans).find((k) => Number(ans[k]) === idx);
          const active = this.pairTemp.right !== null && Number(this.pairTemp.right) === idx;
          el.classList.toggle('is-matched', matchedLeft !== undefined);
          el.classList.toggle('is-active', active);
          el.setAttribute('aria-pressed', String(active || matchedLeft !== undefined));
          if (badge) badge.textContent = matchedLeft !== undefined ? `← ${this.leftLabel(q, matchedLeft)}` : '未连';
        }
      });
      const chipsEl = body.querySelector('.pair-chips');
      const countEl = body.querySelector('.pair-count');
      if (chipsEl) {
        chipsEl.innerHTML = Object.keys(ans).map((k) => `<span class="pair-chip">${this.leftLabel(q, k)} → ${this.rightLabel(q, ans[k])}</span>`).join('');
      }
      if (countEl) countEl.textContent = `已连 ${Object.keys(ans).length} / ${Math.min((q.options || []).length, (q.right || []).length)} 组`;
    }

    // ---------- 拖拽 / 归类题 ----------
    rightText(q, index) {
      const opt = (q.right || []).find((o) => Number(o.index) === Number(index));
      if (!opt) return `项目 ${Number(index) + 1}`;
      return opt.text || (opt.type === 'image' ? '图片' : opt.type === 'audio' ? '音频' : `项目 ${Number(index) + 1}`);
    }

    dndBoardInner(q) {
      const left = q.options || [];
      const right = q.right || [];
      const ans = (this.answers[q.id] && typeof this.answers[q.id] === 'object' && !Array.isArray(this.answers[q.id])) ? this.answers[q.id] : {};
      const used = new Set();
      Object.values(ans).forEach((arr) => (Array.isArray(arr) ? arr : []).forEach((x) => used.add(Number(x))));
      const rows = left.map((opt, pos) => {
        const assigned = Array.isArray(ans[String(opt.index)]) ? ans[String(opt.index)] : [];
        const tokens = assigned.map((rIdx) => `<span class="dnd-token">${esc(this.rightText(q, rIdx))}<button type="button" data-action="dnd-remove" data-left="${opt.index}" data-right="${rIdx}" aria-label="移除 ${esc(this.rightText(q, rIdx))}">×</button></span>`).join('');
        return `<div class="dnd-row" role="button" tabindex="0" data-action="dnd-row" data-index="${opt.index}">
          <div class="dnd-left"><span class="pair-key">${choiceLabel(pos)}</span><span>${esc(opt.text || `第 ${pos + 1} 项`)}</span></div>
          <div class="dnd-slot">${tokens || '<span class="dnd-slot-hint">先选下方项目，再点这里放入</span>'}</div>
        </div>`;
      }).join('');
      const bank = right.map((opt, pos) => {
        const isUsed = used.has(Number(opt.index));
        const active = this.dndTemp !== null && Number(this.dndTemp) === Number(opt.index);
        return `<button type="button" class="dnd-bank-item${isUsed ? ' is-used' : ''}${active ? ' is-active' : ''}" data-action="dnd-pick" data-index="${opt.index}" ${isUsed ? 'disabled' : ''}>${esc(opt.text || `项目 ${pos + 1}`)}</button>`;
      }).join('');
      return `${rows}<div class="dnd-bank"><span class="dnd-bank-label">待归类项目</span>${bank}</div>`;
    }

    dndHtml(q) {
      if (!(q.options || []).length || !(q.right || []).length) return this.unsupportedHtml(q);
      return `<div class="dnd-board">${this.dndBoardInner(q)}</div>
        <p class="q-hint">${icon('info')}<span>先点下方待选项目，再点上方对应方框放入；点击已放入的项目可移除。</span></p>${this.autoFillLink(q)}`;
    }

    renderDndBoard() {
      const q = this.q;
      const body = this.root && this.root.querySelector('#question-body');
      if (!q || !body) return;
      const board = body.querySelector('.dnd-board');
      if (board) {
        board.innerHTML = this.dndBoardInner(q);
        window.YiceAudio.init(board);
      }
    }

    pickDnd(index) {
      const idx = Number(index);
      this.dndTemp = (this.dndTemp !== null && Number(this.dndTemp) === idx) ? null : idx;
      this.renderDndBoard();
    }

    placeDnd(leftIndex) {
      if (this.dndTemp === null) {
        Y.toast('请先在下方选择一个待归类项目', 'info', 2200);
        return;
      }
      const q = this.q;
      if (!q) return;
      const ans = Object.assign({}, (this.answers[q.id] && typeof this.answers[q.id] === 'object' && !Array.isArray(this.answers[q.id])) ? this.answers[q.id] : {});
      const key = String(leftIndex);
      const arr = Array.isArray(ans[key]) ? ans[key].slice() : [];
      if (!arr.map(Number).includes(Number(this.dndTemp))) arr.push(Number(this.dndTemp));
      ans[key] = arr;
      this.answers[q.id] = ans;
      this.dndTemp = null;
      this.renderDndBoard();
      this.afterAnswerChange();
    }

    removeDnd(leftIndex, rightIndex) {
      const q = this.q;
      if (!q) return;
      const ans = Object.assign({}, (this.answers[q.id] && typeof this.answers[q.id] === 'object' && !Array.isArray(this.answers[q.id])) ? this.answers[q.id] : {});
      const key = String(leftIndex);
      const arr = (Array.isArray(ans[key]) ? ans[key] : []).filter((x) => Number(x) !== Number(rightIndex));
      if (arr.length) ans[key] = arr; else delete ans[key];
      if (Object.keys(ans).length) this.answers[q.id] = ans; else delete this.answers[q.id];
      this.renderDndBoard();
      this.afterAnswerChange();
    }

    // ---------- 演唱题 ----------
    singingTabs(q) {
      const s = q.singing || {};
      const tabs = [];
      if (s.lsm && s.lsm.length) tabs.push({ key: 'lsm', label: '五线谱', src: s.lsm[0] });
      if (s.msm && s.msm.length) tabs.push({ key: 'msm', label: '简谱', src: s.msm[0] });
      return tabs;
    }

    rhythmTabs(q) {
      const r = q.rhythm || {};
      const tabs = [];
      if (r.staff && r.staff.length) tabs.push({ key: 'staff', label: '五线谱', src: r.staff[0] });
      if (r.notation && r.notation.length) tabs.push({ key: 'notation', label: '简谱', src: r.notation[0] });
      return tabs;
    }

    scorePanelHtml(q, tabs, tabKey, altBase) {
      if (!tabs.length) return `<div class="score-panel"><div class="score-empty">本题没有提供乐谱图片</div></div>`;
      const active = tabs.find((t) => t.key === tabKey) || tabs[0];
      return `<div class="score-panel">
        <div class="score-tabs">${tabs.map((t) => `<button type="button" class="score-tab${t.key === active.key ? ' is-active' : ''}" data-action="score-tab" data-tab="${t.key}" aria-pressed="${t.key === active.key}">${t.label}</button>`).join('')}</div>
        <button type="button" class="score-image-btn" data-action="zoom-score" data-src="${esc(active.src)}" data-alt="${esc(altBase + ' ' + active.label)}">
          <img src="${esc(active.src)}" alt="${esc(altBase + ' ' + active.label)}" loading="lazy">
        </button>
      </div>`;
    }

    singingHtml(q) {
      const s = q.singing || {};
      const tabs = this.singingTabs(q);
      const defaultTab = tabs.length ? tabs[0].key : '';
      const tabKey = this.scoreTab[q.id] || defaultTab;
      const name = s.lyricName ? `《${esc(s.lyricName)}》` : '演唱题';
      const altBase = s.lyricName ? `《${s.lyricName}》` : '演唱题';
      const scorePanel = this.scorePanelHtml(q, tabs, tabKey, altBase);
      const metaParts = [];
      if (s.bpm) metaParts.push(`♩= ${esc(s.bpm)}`);
      if (s.beatType) metaParts.push(`${esc(s.beats || 4)}/${esc(s.beatType)}`);
      const audioCards = [];
      if (s.solo) audioCards.push(`<div class="audio-card"><span class="audio-label">范唱</span>${audioPlayerHtml(s.solo, '范唱')}</div>`);
      if (s.accompany) audioCards.push(`<div class="audio-card"><span class="audio-label">伴奏</span>${audioPlayerHtml(s.accompany, '伴奏')}</div>`);
      if (s.indicate) audioCards.push(`<div class="audio-card"><span class="audio-label">提示音</span>${audioPlayerHtml(s.indicate, '提示音')}</div>`);
      const side = `<div class="singing-side">
        <div class="sing-title-row">
          <h3 class="sing-title">${name}</h3>
          <span class="sing-meta">${metaParts.join(' · ')}</span>
        </div>
        ${s.lyricText ? `<p class="lyrics">${esc(s.lyricText)}</p>` : ''}
        ${audioCards.length ? `<div class="sing-audio-grid">${audioCards.join('')}</div>` : ''}
      </div>`;
      return `<div class="singing-layout">${scorePanel}${side}</div>${this.recordingWorkspaceHtml(q)}`;
    }

    currentSongName() {
      const q = this.q;
      return (q && q.singing && q.singing.lyricName) ? String(q.singing.lyricName) : '';
    }

    recordingMatchesQuestion(t, q) {
      if (!t || !q) return false;
      if (String(t.origin_q_id || '') === String(q.id)) return true;
      const song = (q.singing && q.singing.lyricName) ? String(q.singing.lyricName) : '';
      return !!(song && t.song_name && t.song_name === song);
    }

    recordingWorkspaceHtml(q) {
      const qid = q.id;
      const library = this.library || [];
      const matching = library.filter((t) => this.recordingMatchesQuestion(t, q));
      const scope = (this.libraryScope === 'match' && matching.length) ? 'match' : 'all';
      const displayTakes = scope === 'match' ? matching : library;
      const remote = this.remoteByQ[qid];
      const sel = this.selected[qid];
      const selectedTake = library.find((t) => Number(t.id) === Number(sel));
      const isRemoteSelected = !!(typeof sel === 'string' && remote && sel === 'remote:' + remote.url);
      const remoteMatchedLocally = !!(remote && library.some((t) => t.remote_url && t.remote_url === remote.url));
      const originLine = (t) => {
        const parts = [];
        if (t.origin_account_label) parts.push(t.origin_account_label);
        if (t.origin_hw_title) parts.push(t.origin_hw_title);
        if (t.song_name) parts.push(`《${t.song_name}》`);
        return parts.join(' · ');
      };
      let selectedCard;
      if (selectedTake) {
        const isMatch = this.recordingMatchesQuestion(selectedTake, q);
        selectedCard = `<div class="selected-take">
          <div class="take-head">
            <div class="take-name">${icon('check')} 当前选用 · 共享第 ${selectedTake.take_no || '—'} 段 ${isMatch ? '<span class="tag tag-green">本题同曲</span>' : ''}${selectedTake.uploaded ? '<span class="tag tag-green">已上传云端</span>' : '<span class="tag">仅本地</span>'}${selectedTake.label && selectedTake.label !== '新录音' ? `<span class="tag">${esc(selectedTake.label)}</span>` : ''}</div>
            <span class="take-meta">${esc(fmtDateTime(selectedTake.created_at, 'short'))} · ${fmtDuration(selectedTake.duration_ms)} · ${fmtBytes(selectedTake.size_bytes)}</span>
          </div>
          ${audioPlayerHtml(selectedTake.play_url, '当前选用的录音')}
          <p class="take-hint">来自 ${esc(originLine(selectedTake) || '共享录音库')}。提交时按当前题目复用已上传副本或自动上传一次，原文件不会被覆盖。</p>
          ${selectedTake.note ? `<p class="take-note">${icon('info')} 备注：${esc(selectedTake.note)}</p>` : ''}
        </div>`;
      } else if (isRemoteSelected) {
        selectedCard = `<div class="selected-take">
          <div class="take-head">
            <div class="take-name">${icon('check')} 当前选用 · 云端旧录音</div>
            <span class="take-meta">上次提交 · ${esc(fmtDateTime(remote.submitted_at, 'short'))}</span>
          </div>
          ${audioPlayerHtml(remote.play_url, '云端旧录音')}
          <p class="take-hint">提交时将直接复用上次提交的云端录音地址，不重新上传。</p>
        </div>`;
      } else {
        selectedCard = `<div class="selected-take is-empty">
          <div class="take-name">${icon('mic')} 还没有选用录音</div>
          <p class="take-hint">点击“录制新的一段”现场演唱，或点击“上传录音”选择本地音频文件；保存后会自动设为当前选用。也可以从下方共享录音库中选择任意一段。</p>
        </div>`;
      }
      const rows = displayTakes.map((t) => {
        const isSelected = Number(sel) === Number(t.id);
        const isMatch = this.recordingMatchesQuestion(t, q);
        const isLatest = !!(library.length && Number(library[0].id) === Number(t.id));
        const takeNo = t.take_no || t.id;
        return `<div class="take-row${isSelected ? ' is-selected' : ''}">
          <button type="button" class="take-radio" data-action="select-take" data-id="${t.id}" aria-pressed="${isSelected}">
            <span class="radio-dot" aria-hidden="true"></span>
            <span class="take-info">
              <strong>第 ${takeNo} 段 ${isMatch ? '<span class="tag tag-green">本题同曲</span>' : ''}${isLatest ? '<span class="tag tag-accent">最新</span>' : ''}${t.uploaded ? ' <span class="tag tag-green">已上传</span>' : ''}${t.label && t.label !== '新录音' ? ` <span class="tag">${esc(t.label)}</span>` : ''}</strong>
              <small>保存于 ${esc(fmtDateTime(t.created_at, 'short'))} · ${fmtDuration(t.duration_ms)} · ${fmtBytes(t.size_bytes)}</small>
              <small class="take-origin">来自 ${esc(originLine(t) || '共享录音库')}</small>
              ${t.note ? `<small class="take-note">${icon('info')} 备注：${esc(t.note)}</small>` : ''}
            </span>
          </button>
          ${audioPlayerHtml(t.play_url, `第 ${takeNo} 段录音`)}
        </div>`;
      }).join('');
      let remoteRow = '';
      if (remote && !remoteMatchedLocally) {
        const selectedRemote = !!(typeof sel === 'string' && sel === 'remote:' + remote.url);
        remoteRow = `<div class="take-row${selectedRemote ? ' is-selected' : ''}">
          <button type="button" class="take-radio" data-action="select-remote" data-url="${esc(remote.url)}" aria-pressed="${selectedRemote}">
            <span class="radio-dot" aria-hidden="true"></span>
            <span class="take-info">
              <strong>云端旧录音 <span class="tag tag-gold">上次提交</span></strong>
              <small>提交于 ${esc(fmtDateTime(remote.submitted_at, 'short'))} · 可直接复用</small>
            </span>
          </button>
          ${audioPlayerHtml(remote.play_url, '云端旧录音')}
        </div>`;
      }
      const filterTabs = library.length ? `<div class="take-filter" role="tablist" aria-label="筛选共享录音">
          <button type="button" class="take-filter-btn${scope === 'all' ? ' is-active' : ''}" role="tab" aria-selected="${scope === 'all'}" data-action="library-scope" data-scope="all">全部共享 <span>${library.length}</span></button>
          <button type="button" class="take-filter-btn${scope === 'match' ? ' is-active' : ''}" role="tab" aria-selected="${scope === 'match'}" data-action="library-scope" data-scope="match" ${matching.length ? '' : 'disabled'}>本题同曲 <span>${matching.length}</span></button>
        </div>` : '';
      const title = selectedTake ? '已选用共享录音库中的一段录音' : (isRemoteSelected ? '已选用云端旧录音' : '还没有选用录音');
      return `<div class="recording-workspace">
        <div class="rec-head">
          <div><p class="eyebrow">共享录音库</p><h3>${title}</h3></div>
          <div class="rec-head-actions">
            <button type="button" class="btn btn-secondary" data-action="pick-upload">${icon('upload')} 上传录音</button>
            <button type="button" class="btn btn-primary" data-action="open-recorder">${icon('mic')} ${library.length ? '录制新的一段' : '开始录制'}</button>
            <input type="file" data-upload-input accept="audio/*,.wav,.mp3,.m4a,.aac,.ogg,.flac,.webm" hidden>
          </div>
        </div>
        ${selectedCard}
        ${(library.length || remoteRow) ? `<div class="take-list">
          <div class="take-list-head">
            <p class="take-list-title">共享录音库（${library.length} 段本地录音，所有账号与作业共用，独立保存不覆盖）</p>
            ${filterTabs}
          </div>
          ${rows}${remoteRow}
        </div>` : '<div class="take-empty" style="margin-top:12px">共享录音库还是空的。现场录制或上传本地音频后会保存到服务器本地共享库，所有账号与作业都可选用；重复录制或上传不会覆盖已有录音。</div>'}
      </div>`;
    }

    async uploadRecordingFile(file) {
      if (this.uploadingFile) {
        Y.toast('正在上传录音，请稍候', 'info', 2200);
        return;
      }
      if (!file) return;
      const q = this.q;
      if (!q) return;
      const recApi = window.YiceRecorder;
      if (!recApi || typeof recApi.encodeWav !== 'function' || typeof recApi.resampleTo16k !== 'function') {
        await Y.alertDialog('无法上传录音', '录音组件未加载，请刷新页面后重试。');
        return;
      }
      if (file.size > 40 * 1024 * 1024) {
        await Y.alertDialog('文件过大', '单个录音文件不能超过 40MB，请选择较短的片段。');
        return;
      }
      this.uploadingFile = true;
      Y.showBlocking('正在处理上传的录音', `正在解码「${file.name}」并转换为 16kHz 单声道 WAV…`);
      let ctx = null;
      try {
        const buffer = await file.arrayBuffer();
        const AC = window.AudioContext || window.webkitAudioContext;
        if (!AC) throw new Error('当前浏览器不支持音频解码，请改用“开始录制”现场录制。');
        ctx = new AC();
        const audioBuf = await new Promise((resolve, reject) => {
          let settled = false;
          const ok = (b) => { if (!settled) { settled = true; resolve(b); } };
          const bad = (e) => { if (!settled) { settled = true; reject(e || new Error('音频解码失败')); } };
          try {
            const maybe = ctx.decodeAudioData(buffer, ok, bad);
            if (maybe && typeof maybe.then === 'function') maybe.then(ok, bad);
          } catch (e) { bad(e); }
        });
        const channels = audioBuf.numberOfChannels || 1;
        const length = audioBuf.length || 0;
        if (!length) throw new Error('音频文件为空或无法读取');
        let mono;
        if (channels > 1) {
          mono = new Float32Array(length);
          for (let c = 0; c < channels; c++) {
            const data = audioBuf.getChannelData(c);
            for (let i = 0; i < length; i++) mono[i] += data[i] / channels;
          }
        } else {
          mono = new Float32Array(audioBuf.getChannelData(0));
        }
        const resampled = await recApi.resampleTo16k(mono, audioBuf.sampleRate || 44100);
        const durationMs = Math.round((resampled.length / 16000) * 1000);
        if (durationMs < 500) throw new Error('录音太短（不足 1 秒），请选择更完整的音频文件');
        const wav = recApi.encodeWav(resampled, 16000);
        const blob = new Blob([wav], { type: 'audio/wav' });
        if (blob.size < 10000) throw new Error('录音文件过小（不足 1 秒），请重新选择');
        try { await ctx.close(); } catch (_) {}
        ctx = null;
        if (this.destroyed) { Y.hideBlocking(); this.uploadingFile = false; return; }
        Y.updateBlocking('正在保存到服务器本地，并设为当前选用…');
        const url = `/api/student/recordings?hw_id=${encodeURIComponent(this.hwId)}&q_id=${encodeURIComponent(q.id)}&duration_ms=${durationMs}&filename=${encodeURIComponent(file.name)}&label=${encodeURIComponent(file.name)}&song_name=${encodeURIComponent(this.currentSongName())}&hw_title=${encodeURIComponent(this.hw.title || '')}`;
        const res = await Y.api(url, { method: 'POST', body: blob });
        if (this.destroyed) { Y.hideBlocking(); this.uploadingFile = false; return; }
        const rec = res.recording;
        const qid = q.id;
        this.library.unshift(rec);
        this.selected[qid] = rec.id;
        this.scheduleDraft();
        Y.hideBlocking();
        this.uploadingFile = false;
        if (this.destroyed) return;
        const takeNo = rec.take_no || this.library.length;
        this.renderQuestion();
        Y.toast(`已上传「${file.name}」，保存为共享第 ${takeNo} 段，所有作业可选用，旧录音未被覆盖`, 'success', 4400);
      } catch (err) {
        Y.hideBlocking();
        this.uploadingFile = false;
        if (this.handleAdminExpired(err)) { try { await Y.alertDialog('管理员登录已过期', '请重新登录管理员后继续，已保存的答案和录音不会丢失。'); } catch (_) {} return; }
        let msg = (err && err.message) ? err.message : '请稍后重试';
        if (err && (err.name === 'EncodingError' || /decode|unable to decode|无法解码/i.test(msg))) {
          msg = '无法解码这个音频文件。请尝试 WAV、MP3 或 M4A 格式，或使用“开始录制”现场录制。';
        }
        try { await Y.alertDialog('上传录音失败', msg); } catch (_) {}
      } finally {
        if (ctx) { try { await ctx.close(); } catch (_) {} }
        this.uploadingFile = false;
      }
    }

    selectTake(id) {
      const q = this.q;
      if (!q) return;
      const take = (this.library || []).find((t) => Number(t.id) === Number(id));
      this.selected[q.id] = Number(id);
      this.renderQuestion();
      this.scheduleDraft();
      Y.toast(take ? `已选用共享第 ${take.take_no || ''} 段录音，提交时自动复用或上传到当前题目` : '已选用这段录音', 'success', 2600);
    }

    selectRemote(url) {
      const q = this.q;
      if (!q) return;
      this.selected[q.id] = 'remote:' + url;
      this.renderQuestion();
      this.scheduleDraft();
      Y.toast('已选用云端旧录音，提交时将直接复用', 'success', 2400);
    }

    // ---------- 节奏题 ----------
    getRhythmAnswer(q) {
      const nodule = (q.rhythm && Array.isArray(q.rhythm.nodule)) ? q.rhythm.nodule : [];
      const stored = this.answers[q.id];
      if (Array.isArray(stored) && stored.length === nodule.length && stored.every((bar, i) => Array.isArray(bar) && bar.length === (Array.isArray(nodule[i]) ? nodule[i].length : 1))) {
        return stored.map((bar) => bar.map((v) => (Number(v) === 1 ? 1 : 0)));
      }
      return nodule.map((bar) => (Array.isArray(bar) ? bar : [bar]).map(() => 0));
    }

    rhythmBarsHtml(q) {
      const nodule = (q.rhythm && Array.isArray(q.rhythm.nodule)) ? q.rhythm.nodule : [];
      const ans = this.getRhythmAnswer(q);
      if (!nodule.length) return '<div class="unsupported-box"><strong>节奏谱为空</strong><p>这道题没有返回可用的节奏信息。</p></div>';
      return `<div class="rhythm-bars">${nodule.map((bar, bi) => {
        const beats = Array.isArray(bar) ? bar : [bar];
        const btns = beats.map((tok, ti) => {
          const rest = isRestToken(tok);
          const on = !rest && ans[bi] && Number(ans[bi][ti]) === 1;
          return `<button type="button" class="beat-btn${on ? ' is-on' : ''}${rest ? ' is-rest' : ''}" data-action="rhythm-toggle" data-bar="${bi}" data-beat="${ti}" ${rest ? 'disabled' : ''} aria-pressed="${on}" aria-label="第 ${bi + 1} 小节第 ${ti + 1} 个音符${rest ? '（休止）' : '，切换敲击'}"><span>${ti + 1}</span><small>${esc(String(tok))}</small></button>`;
        }).join('');
        return `<div class="rhythm-bar"><span class="bar-label">第 ${bi + 1} 小节</span>${btns}</div>`;
      }).join('')}</div>`;
    }

    rhythmHtml(q) {
      const r = q.rhythm || {};
      const tabs = this.rhythmTabs(q);
      const tabKey = this.scoreTab[q.id] || (tabs.length ? tabs[0].key : '');
      const scorePanel = this.scorePanelHtml(q, tabs, tabKey, '节奏谱');
      const audioCards = [];
      if (r.indicate) audioCards.push(`<div class="audio-card"><span class="audio-label">提示音</span>${audioPlayerHtml(r.indicate, '节奏提示音')}</div>`);
      if (r.solo) audioCards.push(`<div class="audio-card"><span class="audio-label">范唱</span>${audioPlayerHtml(r.solo, '节奏范唱')}</div>`);
      if (r.accompany) audioCards.push(`<div class="audio-card"><span class="audio-label">伴奏</span>${audioPlayerHtml(r.accompany, '节奏伴奏')}</div>`);
      return `<div class="rhythm-layout">
          ${scorePanel}
          <div class="rhythm-side">
            <p class="q-hint" style="margin-top:0">${icon('info')}<span>按节奏谱标记敲击点；实际作答时请跟着伴奏敲击。下方可直接点击音符切换是否敲击。</span></p>
            ${audioCards.length ? `<div class="sing-audio-grid">${audioCards.join('')}</div>` : ''}
          </div>
        </div>
        ${this.rhythmBarsHtml(q)}
        <p class="q-hint">${icon('info')}<span>“一键填入”会把所有发声音符标为已敲击，休止符保持空。</span></p>${this.autoFillLink(q)}`;
    }

    toggleRhythm(barIndex, beatIndex) {
      const q = this.q;
      if (!q) return;
      const nodule = (q.rhythm && Array.isArray(q.rhythm.nodule)) ? q.rhythm.nodule : [];
      const bar = nodule[barIndex];
      if (!bar) return;
      const beats = Array.isArray(bar) ? bar : [bar];
      if (isRestToken(beats[beatIndex])) return;
      const ans = this.getRhythmAnswer(q);
      ans[barIndex][beatIndex] = ans[barIndex][beatIndex] ? 0 : 1;
      const anyOne = ans.some((b) => b.some((v) => v === 1));
      if (anyOne) this.answers[q.id] = ans; else delete this.answers[q.id];
      const btn = this.root && this.root.querySelector(`.beat-btn[data-bar="${barIndex}"][data-beat="${beatIndex}"]`);
      if (btn) {
        btn.classList.toggle('is-on', ans[barIndex][beatIndex] === 1);
        btn.setAttribute('aria-pressed', String(ans[barIndex][beatIndex] === 1));
      }
      this.afterAnswerChange();
    }

    switchScoreTab(tab) {
      const q = this.q;
      if (!q || !this.root) return;
      this.scoreTab[q.id] = tab;
      let src = '';
      let label = '';
      if (q.answer_kind === 'singing') {
        const s = q.singing || {};
        src = tab === 'lsm' ? ((s.lsm || [])[0] || '') : ((s.msm || [])[0] || '');
        label = `${s.lyricName || '演唱'} ${tab === 'lsm' ? '五线谱' : '简谱'}`;
      } else if (q.answer_kind === 'rhythm') {
        const r = q.rhythm || {};
        src = tab === 'staff' ? ((r.staff || [])[0] || '') : ((r.notation || [])[0] || '');
        label = `节奏谱 ${tab === 'staff' ? '五线谱' : '简谱'}`;
      }
      const body = this.root.querySelector('#question-body');
      if (!body) return;
      body.querySelectorAll('.score-tab').forEach((btn) => {
        const on = btn.dataset.tab === tab;
        btn.classList.toggle('is-active', on);
        btn.setAttribute('aria-pressed', String(on));
      });
      const btn = body.querySelector('.score-image-btn');
      if (btn && src) {
        btn.dataset.src = src;
        btn.dataset.alt = label;
        const img = btn.querySelector('img');
        if (img) { img.src = src; img.alt = label; }
      }
    }

    // ---------- 一键填入 ----------
    async autoFill(all) {
      const targets = all ? this.questions : [this.q];
      const fillable = targets.map((q) => ({ q, val: autoFillAnswer(q) })).filter((x) => x.val !== null);
      if (!fillable.length) {
        Y.toast('当前题目没有可自动填入的预设或标准答案', 'info');
        return;
      }
      if (all) {
        const existing = fillable.filter((x) => this.isAnswered(x.q)).length;
        if (existing > 0) {
          const hwName = this.hw && this.hw.title ? `「${esc(this.hw.title)}」` : '当前作业';
          const ok = await Y.confirmDialog({
            title: '覆盖本作业已作答的客观题？',
            bodyHtml: `<p>将只在当前作业${hwName}中，用预设/标准答案覆盖已作答的 <strong>${existing}</strong> 道客观题 / 节奏题。</p><p class="muted">其他作业的答案与草稿不会受影响；演唱录音选择也不会受影响。</p>`,
            confirmText: '覆盖并填入',
            cancelText: '取消',
          });
          if (!ok || this.destroyed) return;
        }
      }
      fillable.forEach(({ q, val }) => { this.answers[q.id] = clone(val); });
      this.renderQuestion();
      this.scheduleDraft();
      const objCount = fillable.filter((x) => ['single', 'multi', 'judge', 'gapfilling', 'pair', 'dnd'].includes(x.q.answer_kind)).length;
      const rhythmCount = fillable.filter((x) => x.q.answer_kind === 'rhythm').length;
      const parts = [];
      if (objCount) parts.push(`${objCount} 道客观题`);
      if (rhythmCount) parts.push(`${rhythmCount} 道节奏题参考作答`);
      Y.toast(`已为当前作业填入 ${parts.join('、')}${all ? '，只作用于本作业，可逐题检查' : ''}`, 'success', 4200);
    }

    // ================= 录音弹窗 =================
    openRecorder() {
      if (!window.YiceRecorder) {
        Y.toast('录音组件未加载，请刷新页面重试', 'error');
        return;
      }
      const dialog = Y.dialogs.recorderDialog;
      const q = this.q;
      if (!q) return;
      const s = q.singing || {};
      const name = s.lyricName ? `《${s.lyricName}》` : '演唱题';
      this.recState = 'idle';
      this.recError = '';
      this.recProcessingText = '';
      this.recPending = null;
      this.recPendingDuration = 0;
      this.recStart = 0;
      this._uploading = false;
      if (this.recorder) { try { this.recorder.cancel(); } catch (_) {} }
      this.recorder = new window.YiceRecorder.WavRecorder();
      const bars = Array.from({ length: 28 }, (_, i) => `<span style="animation-delay:-${(i * 0.07).toFixed(2)}s"></span>`).join('');
      dialog.innerHTML = `<div class="recorder-card" role="document">
        <div class="modal-head">
          <div><p class="eyebrow">录制新的一段</p><h2 class="modal-title" id="recorder-title">${esc(name)}</h2></div>
          <button type="button" class="icon-btn" data-rec-close aria-label="关闭录音弹窗">${icon('x')}</button>
        </div>
        <p class="muted" style="margin:0;font-size:13px;line-height:1.75">录音会编码为 16kHz 单声道 WAV，并保存为独立的一段，不会覆盖已有录音。保存后自动设为当前选用，下次提交可复用，也可再录新的一段。</p>
        <div class="rec-stage" id="rec-stage" data-state="idle">
          <div class="rec-wave" aria-hidden="true">${bars}</div>
          <div class="rec-time" id="rec-time">00:00</div>
          <p class="rec-status" id="rec-status">准备好后点击“开始录音”</p>
        </div>
        <div class="rec-actions">
          <button type="button" class="btn btn-primary" id="rec-start">${icon('mic')} 开始录音</button>
          <button type="button" class="btn btn-danger" id="rec-stop" hidden>${icon('stop')} 停止并保存</button>
          <button type="button" class="btn btn-secondary" id="rec-retry" hidden>${icon('refresh')} 重试保存</button>
          <button type="button" class="btn btn-secondary" id="rec-rerecord" hidden>${icon('mic')} 重新录制</button>
          <button type="button" class="btn btn-ghost" id="rec-cancel">取消</button>
        </div>
        <div class="inline-error rec-error" id="rec-error" hidden></div>
        <p class="rec-tip">${icon('headphones')} 建议戴耳机、在安静环境完整演唱；可先关闭弹窗播放伴奏。单段最长 10 分钟，录音时请保持页面在前台。</p>
      </div>`;
      const qs = (sel) => dialog.querySelector(sel);
      qs('#rec-start').onclick = () => this.startRecorder();
      qs('#rec-stop').onclick = () => this.stopRecorder();
      qs('#rec-retry').onclick = () => this.uploadRecorderBlob();
      qs('#rec-rerecord').onclick = () => this.resetRecorderForRetry();
      qs('#rec-cancel').onclick = () => this.requestCloseRecorder();
      qs('[data-rec-close]').onclick = () => this.requestCloseRecorder();
      dialog.oncancel = (e) => { e.preventDefault(); this.requestCloseRecorder(); };
      dialog.onclick = (e) => { if (e.target === dialog) this.requestCloseRecorder(); };
      dialog.onclose = () => { this.cleanupRecorder(); Y.syncBodyScroll(); };
      if (dialog.open) dialog.close();
      dialog.showModal();
      Y.syncBodyScroll();
      this.updateRecorderUI();
    }

    updateRecorderUI() {
      const dialog = Y.dialogs.recorderDialog;
      if (!dialog) return;
      const qs = (sel) => dialog.querySelector(sel);
      const stage = qs('#rec-stage');
      if (!stage) return;
      const start = qs('#rec-start');
      const stop = qs('#rec-stop');
      const retry = qs('#rec-retry');
      const rerec = qs('#rec-rerecord');
      const cancel = qs('#rec-cancel');
      const status = qs('#rec-status');
      const errEl = qs('#rec-error');
      stage.dataset.state = this.recState;
      start.hidden = !(this.recState === 'idle' || this.recState === 'requesting' || this.recState === 'error');
      start.disabled = this.recState === 'requesting';
      start.innerHTML = `${icon('mic')} ${this.recState === 'requesting' ? '正在请求权限…' : this.recState === 'error' ? '重新尝试录音' : '开始录音'}`;
      stop.hidden = this.recState !== 'recording';
      retry.hidden = !(this.recState === 'error' && this.recPending);
      rerec.hidden = true;
      cancel.textContent = this.recState === 'recording' ? '放弃并关闭' : '取消';
      cancel.disabled = this.recState === 'processing';
      const statusMap = {
        idle: '准备好后点击“开始录音”',
        requesting: '正在请求麦克风权限…',
        recording: '正在录音… 请完整演唱',
        processing: this.recProcessingText || '正在处理录音…',
        error: '录音未完成，请重试',
      };
      if (status) status.textContent = statusMap[this.recState] || '';
      if (this.recError) {
        errEl.hidden = false;
        errEl.innerHTML = `${icon('alert')}<span>${esc(this.recError)}</span>`;
      } else {
        errEl.hidden = true;
        errEl.textContent = '';
      }
      if (this.recState === 'idle') {
        const t = qs('#rec-time');
        if (t) t.textContent = '00:00';
      }
    }

    recErrorMessage(err) {
      const name = err && err.name;
      if (name === 'NotAllowedError' || name === 'SecurityError') return '麦克风权限被拒绝，请在浏览器设置中允许本网站访问麦克风。';
      if (name === 'NotFoundError' || name === 'DevicesNotFoundError') return '没有检测到可用的麦克风设备。';
      if (name === 'NotReadableError') return '麦克风被其他程序占用，请关闭占用后重试。';
      if (name === 'NotSupportedError') return '当前页面无法使用麦克风录音。请通过 HTTPS 或 localhost 访问，并使用支持录音的浏览器。';
      return `录音启动失败：${err && err.message ? err.message : '未知错误'}`;
    }

    async startRecorder() {
      if (!(this.recState === 'idle' || this.recState === 'error')) return;
      if (!this.recorder) this.recorder = new window.YiceRecorder.WavRecorder();
      this.recError = '';
      this.recPending = null;
      this.recPendingDuration = 0;
      this.recState = 'requesting';
      this.updateRecorderUI();
      try {
        await this.recorder.start();
      } catch (err) {
        if (this.destroyed || (err && err.name === 'AbortError')) return;
        this.recState = 'error';
        this.recError = this.recErrorMessage(err);
        this.updateRecorderUI();
        return;
      }
      const dialog = Y.dialogs.recorderDialog;
      if (!dialog.open || this.destroyed) { this.cleanupRecorder(); return; }
      this.recState = 'recording';
      this.recStart = Date.now();
      const timeEl = dialog.querySelector('#rec-time');
      if (timeEl) timeEl.textContent = '00:00';
      this.updateRecorderUI();
      this.stopRecTimer();
      this.recTimer = setInterval(() => {
        if (!dialog.open) return;
        const sec = Math.floor((Date.now() - this.recStart) / 1000);
        const el = dialog.querySelector('#rec-time');
        if (el) el.textContent = fmtDuration(sec * 1000);
        if (sec >= 600) this.stopRecorder();
      }, 250);
    }

    stopRecTimer() {
      if (this.recTimer) {
        clearInterval(this.recTimer);
        this.recTimer = null;
      }
    }

    async stopRecorder() {
      if (this.recState !== 'recording') return;
      this.stopRecTimer();
      this.recState = 'processing';
      this.recProcessingText = '正在生成 16kHz WAV…';
      this.updateRecorderUI();
      try {
        const result = await this.recorder.stop();
        if (result.size < 10000 || result.durationMs < 500) {
          this.recState = 'error';
          this.recError = '录音太短（不足 1 秒），请重新录制并完整演唱。';
          this.updateRecorderUI();
          return;
        }
        this.recPending = result.blob;
        this.recPendingDuration = result.durationMs;
        await this.uploadRecorderBlob();
      } catch (err) {
        this.recState = 'error';
        this.recError = `录音处理失败：${err && err.message ? err.message : '请重试'}`;
        this.updateRecorderUI();
      }
    }

    async uploadRecorderBlob() {
      if (!this.recPending || this._uploading) return;
      const dialog = Y.dialogs.recorderDialog;
      const q = this.q;
      if (!q) return;
      this._uploading = true;
      this.recError = '';
      this.recState = 'processing';
      this.recProcessingText = '正在保存到服务器本地…';
      this.updateRecorderUI();
      try {
        const url = `/api/student/recordings?hw_id=${encodeURIComponent(this.hwId)}&q_id=${encodeURIComponent(q.id)}&duration_ms=${Math.round(this.recPendingDuration)}&label=${encodeURIComponent('新录音')}&song_name=${encodeURIComponent(this.currentSongName())}&hw_title=${encodeURIComponent(this.hw.title || '')}`;
        const res = await Y.api(url, { method: 'POST', body: this.recPending });
        const rec = res.recording;
        const qid = q.id;
        this.library.unshift(rec);
        this.selected[qid] = rec.id;
        this.scheduleDraft();
        this._uploading = false;
        this.recPending = null;
        this.recState = 'idle';
        const takeNo = rec.take_no || this.library.length;
        if (dialog.open) dialog.close();
        if (!this.destroyed) {
          this.renderQuestion();
          Y.toast(`新录音已保存为共享第 ${takeNo} 段，所有作业可选用，旧录音未被覆盖`, 'success');
        }
      } catch (err) {
        this._uploading = false;
        this.recState = 'error';
        this.recError = `保存失败：${err && err.message ? err.message : '请稍后重试'}`;
        this.updateRecorderUI();
      }
    }

    resetRecorderForRetry() {
      const dialog = Y.dialogs.recorderDialog;
      this.recError = '';
      this.recPending = null;
      this.recPendingDuration = 0;
      if (this.recorder) { try { this.recorder.cancel(); } catch (_) {} }
      this.recorder = new window.YiceRecorder.WavRecorder();
      this.recState = 'idle';
      const timeEl = dialog.querySelector('#rec-time');
      if (timeEl) timeEl.textContent = '00:00';
      this.updateRecorderUI();
    }

    async requestCloseRecorder() {
      if (this.recState === 'processing') {
        Y.toast('正在处理录音，请稍候', 'info', 2200);
        return;
      }
      if (this.recState === 'recording') {
        const ok = await Y.confirmDialog({
          title: '放弃这段录音？',
          bodyHtml: '<p>正在录制的音频不会保存，已经保存的旧录音不受影响。</p>',
          confirmText: '放弃并关闭',
          cancelText: '继续录音',
          danger: true,
        });
        if (!ok) return;
      }
      const dialog = Y.dialogs.recorderDialog;
      if (dialog.open) dialog.close();
    }

    cleanupRecorder() {
      this.stopRecTimer();
      if (this.recorder) {
        try { this.recorder.cancel(); } catch (_) {}
      }
      this.recorder = null;
      this.recPending = null;
      this.recState = 'idle';
      this._uploading = false;
    }

    // ================= 提交与结果 =================
    handleAdminExpired(err) {
      if (err && err.status === 401 && String(err.message || '').includes('管理员')) {
        Y.state.admin = null;
        Y.toast('管理员登录已过期，请重新登录', 'error');
        window.dispatchEvent(new HashChangeEvent('hashchange'));
        return true;
      }
      return false;
    }

    async submit() {
      if (this.submitting) return;
      const total = this.questions.length;
      const answered = this.questions.filter((q) => this.isAnswered(q)).length;
      if (answered === 0) {
        Y.toast('请先作答至少一道题', 'error');
        return;
      }
      const missing = this.questions.filter((q) => !this.isAnswered(q));
      const singingMissing = missing.filter((q) => q.answer_kind === 'singing').length;
      let bodyHtml;
      if (missing.length) {
        bodyHtml = `<p>还有 <strong>${missing.length}</strong> 道题未作答${singingMissing ? `（其中 ${singingMissing} 道演唱题未选择录音）` : ''}，仍要提交吗？</p><p class="muted">提交后仍可在截止前重新作答；已保存的多段录音不会丢失。</p>`;
      } else {
        bodyHtml = `<p>已完成全部 ${total} 道题，确认提交本次作业吗？</p><p class="muted">提交后仍可在截止前重新作答；已保存的多段录音不会丢失。</p>`;
      }
      const ok = await Y.confirmDialog({ title: '提交作业', bodyHtml, confirmText: '确认提交', cancelText: '再检查一下' });
      if (!ok || this.destroyed) return;
      this.submitting = true;
      Y.showBlocking('正在提交作业', '正在保存草稿并上传选用的录音…');
      try {
        await this.saveDraft(true).catch(() => {});
        Y.updateBlocking('正在上传选用的录音并提交到艺测…');
        const res = await Y.api(`/api/student/homeworks/${encodeURIComponent(this.hwId)}/submit`, {
          method: 'POST',
          body: { answers: this.answers, selected_recordings: this.selected, device_info: navigator.userAgent },
        });
        this.submitting = false;
        Y.hideBlocking();
        this.applyResult(res.result, res.warning);
        this.paintResultDialog(res.result, res.warning);
        this.syncAfterSubmit();
      } catch (err) {
        this.submitting = false;
        Y.hideBlocking();
        if (this.handleAdminExpired(err)) return;
        await Y.alertDialog('提交失败', `${err.message || '请稍后重试'}\n\n你的答案与录音仍保存在本地，可稍后重试。`);
      }
    }

    applyResult(result, warning) {
      if (!result) return;
      this.detail.result = result;
      if (result.has_submission) {
        this.hw.status = 'done';
        this.hw.status_label = '已完成 · 可重答';
        this.hw.is_completed = true;
        this.hw.submitted = true;
        if (result.total_score !== null && result.total_score !== undefined) this.hw.my_score = result.total_score;
        this.hw.score_pending = !!result.score_pending;
      }
      this.draftSavedAt = null;
      this.setSavingText('已提交');
      this.updateFooter();
    }

    async syncAfterSubmit() {
      try {
        const fresh = await Y.api(`/api/student/homeworks/${encodeURIComponent(this.hwId)}`);
        if (this.destroyed) return;
        this.library = fresh.recording_library || [];
        this.remoteByQ = fresh.remote_singing_by_q || {};
        if (fresh.selected_recordings) this.selected = Object.assign({}, fresh.selected_recordings);
        Object.keys(this.selected).forEach((qid) => {
          const v = this.selected[qid];
          if (typeof v === 'string' && /^\d+$/.test(v)) this.selected[qid] = Number(v);
        });
        this.detail.recording_library = this.library;
        this.detail.remote_singing_by_q = this.remoteByQ;
        this.detail.selected_recordings = this.selected;
        this.detail.result = fresh.result || this.detail.result;
        this.hw = Object.assign({}, this.hw, fresh.homework || {});
        this.detail.homework = this.hw;
        if (this.q && this.q.answer_kind === 'singing') this.renderQuestion();
        else this.updateFooter();
      } catch (_) { /* 静默失败，不打断结果弹窗 */ }
    }

    resultRowHtml(item) {
      const q = this.questions.find((x) => x.id === item.qid);
      const ansText = answerPreview(q, item.answer);
      const pending = !!item.pending;
      let scoreText;
      if (pending) scoreText = '算分中';
      else if (item.is_answered) scoreText = `${item.score !== null && item.score !== undefined ? item.score : 0} / ${item.full_score !== null && item.full_score !== undefined ? item.full_score : 0}`;
      else scoreText = '未作答';
      let cls = '';
      if (pending) cls = ' is-pending';
      else if (item.is_answered && item.is_correct === 0) cls = ' is-wrong';
      const text = q && q.text ? `${q.text.slice(0, 40)}${q.text.length > 40 ? '…' : ''}` : '';
      return `<div class="result-row${cls}">
        <span class="r-no">${String(item.order || 0).padStart(2, '0')}</span>
        <span class="r-main"><strong>${esc(item.type_name || '')}${text ? ` · ${esc(text)}` : ''}</strong><small>${esc(ansText)}</small></span>
        <span class="r-score">${esc(scoreText)}</span>
      </div>`;
    }

    paintResultDialog(result, warning) {
      const dialog = Y.dialogs.resultDialog;
      const r = result || { has_submission: false, items: [], total_score: null, full_score: null, score_pending: false };
      const total = (r.total_score !== null && r.total_score !== undefined) ? r.total_score : '--';
      const full = (r.full_score !== null && r.full_score !== undefined) ? r.full_score : '--';
      let sub = '本次得分已返回。';
      if (r.score_pending) sub = '作业已提交，演唱题正在算分，可稍后点击“刷新分数”查看。';
      if (warning) sub += ` ${warning}`;
      const rows = (r.items || []).map((item) => this.resultRowHtml(item)).join('');
      dialog.innerHTML = `<div class="modal-card result-card" role="document">
        <div class="modal-head">
          <div class="result-head">
            <p class="eyebrow">提交成功 · SUBMITTED</p>
            <h2 class="modal-title" id="result-title">作业已提交</h2>
            <div class="result-score"><strong>${esc(total)}</strong><span>/ ${esc(full)}</span></div>
            <p class="result-sub">${esc(sub)}</p>
          </div>
          <button type="button" class="icon-btn" data-result-close aria-label="关闭结果">${icon('x')}</button>
        </div>
        ${rows ? `<div class="result-list" aria-label="各题得分">${rows}</div>` : ''}
        <div class="modal-actions">
          <button type="button" class="btn btn-ghost" data-result-refresh>${icon('refresh')} 刷新分数</button>
          <button type="button" class="btn btn-secondary" data-result-stay>留在此页</button>
          <button type="button" class="btn btn-primary" data-result-back>返回作业列表 ${icon('arrow-right')}</button>
        </div>
      </div>`;
      const qs = (sel) => dialog.querySelector(sel);
      qs('[data-result-close]').onclick = () => dialog.close();
      qs('[data-result-stay]').onclick = () => dialog.close();
      qs('[data-result-back]').onclick = () => { dialog.close(); location.hash = '#/home'; };
      qs('[data-result-refresh]').onclick = async () => {
        const btn = qs('[data-result-refresh]');
        btn.disabled = true;
        btn.innerHTML = `${icon('refresh')} 刷新中…`;
        try {
          const res = await Y.api(`/api/student/homeworks/${encodeURIComponent(this.hwId)}/result`);
          this.applyResult(res.result, (res.warnings || []).join('；'));
          this.paintResultDialog(res.result, (res.warnings || []).join('；'));
          Y.toast('分数已刷新', 'success');
        } catch (err) {
          Y.toast(err.message || '刷新失败', 'error');
          btn.disabled = false;
          btn.innerHTML = `${icon('refresh')} 刷新分数`;
        }
      };
      dialog.oncancel = (e) => { e.preventDefault(); dialog.close(); };
      dialog.onclick = (e) => { if (e.target === dialog) dialog.close(); };
      dialog.onclose = () => Y.syncBodyScroll();
      if (!dialog.open) dialog.showModal();
      Y.syncBodyScroll();
    }

    destroy() {
      this.destroyed = true;
      this.unbind();
      clearTimeout(this.draftTimer);
      this.draftTimer = null;
      this.stopRecTimer();
      if (this.recorder) { try { this.recorder.cancel(); } catch (_) {} }
      this.recorder = null;
      const { recorderDialog, resultDialog } = Y.dialogs;
      if (recorderDialog.open) recorderDialog.close();
      if (resultDialog.open) resultDialog.close();
      window.YiceAudio.stopAll();
      Y.syncBodyScroll();
    }
  }

  Y.WorkController = WorkController;
})();
