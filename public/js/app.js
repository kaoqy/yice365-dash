/* 路由、选号首页、学生剩余作业列表与全局交互。 */
(function () {
  'use strict';

  const Y = window.Yice;
  const { state, esc, icon, fmtDateTime, timeLeft, gradeKlass, toast } = Y;
  const appEl = document.getElementById('app');
  let routeSeq = 0;

  function cleanupView() {
    if (state.workController) {
      try { state.workController.destroy(); } catch (_) {}
      state.workController = null;
    }
    [Y.dialogs.modalDialog, Y.dialogs.lightboxDialog, Y.dialogs.recorderDialog, Y.dialogs.accountDialog, Y.dialogs.resultDialog].forEach((d) => {
      if (d && d.open) d.close();
    });
    Y.hideBlocking();
    window.YiceAudio.stopAll();
    Y.syncBodyScroll();
  }

  function parseRoute() {
    const raw = (location.hash || '').replace(/^#/, '') || '/';
    const clean = raw.split('?')[0];
    const segs = clean.split('/').filter(Boolean).map((s) => {
      try { return decodeURIComponent(s); } catch (_) { return s; }
    });
    if (!segs.length) return { view: 'landing' };
    if (segs[0] === 'home') return { view: 'home' };
    if (segs[0] === 'work' && segs[1]) return { view: 'work', id: segs[1] };
    if (segs[0] === 'admin') return { view: 'admin', tab: segs[1] || 'overview' };
    return { view: 'landing' };
  }

  function showLoading(text) {
    appEl.innerHTML = `<div class="view-loading"><div class="spinner" aria-hidden="true"></div><p>${esc(text || '正在加载…')}</p></div>`;
  }

  async function ensureAdmin(seq) {
    let session;
    try {
      session = await Y.api('/api/admin/session');
    } catch (err) {
      if (seq !== routeSeq) return false;
      appEl.innerHTML = `<main class="home-main">${Y.errorPanelHtml('无法连接服务', err.message || '请稍后重试', 'retry-route')}</main>`;
      return false;
    }
    if (seq !== routeSeq) return false;
    if (!session || !session.authenticated) {
      state.admin = null;
      document.title = '管理员登录 · 艺测作业台';
      Y.Admin.paintLogin();
      return false;
    }
    state.admin = session.admin;
    return true;
  }

  function scrollToTopInstant() {
    const root = document.documentElement;
    const prev = root.style.scrollBehavior;
    root.style.scrollBehavior = 'auto';
    window.scrollTo(0, 0);
    root.style.scrollBehavior = prev;
  }

  async function route() {
    const seq = ++routeSeq;
    const r = parseRoute();
    cleanupView();
    scrollToTopInstant();
    if (r.view === 'admin') {
      document.title = '管理后台 · 艺测作业台';
      await Y.Admin.renderRoute(seq, r.tab, () => seq === routeSeq);
      return;
    }
    // 全站入口：先验证管理员身份，再进入选号、剩余作业与答题页面
    showLoading('正在验证管理员身份…');
    const ok = await ensureAdmin(seq);
    if (!ok) return;
    if (r.view === 'landing') {
      document.title = '艺测作业台';
      showLoading('正在准备账号列表…');
      await loadLanding(seq);
    } else if (r.view === 'home') {
      document.title = '剩余作业 · 艺测作业台';
      showLoading('正在读取剩余作业…');
      await loadHome(seq);
    } else if (r.view === 'work') {
      document.title = '答题 · 艺测作业台';
      showLoading('正在读取题目与录音…');
      await loadWork(seq, r.id);
    }
  }

  // ================= 选号首页 =================
  async function loadLanding(seq) {
    let accounts = [];
    let session = null;
    let error = '';
    try {
      const [accRes, sessRes] = await Promise.all([
        Y.api('/api/public/accounts'),
        Y.api('/api/student/session'),
      ]);
      accounts = (accRes && accRes.accounts) || [];
      session = (sessRes && sessRes.authenticated) ? { account: sessRes.account, user: sessRes.user } : null;
    } catch (err) {
      if (err && err.status === 401) {
        if (seq !== routeSeq) return;
        state.admin = null;
        document.title = '管理员登录 · 艺测作业台';
        Y.Admin.paintLogin();
        return;
      }
      error = err.message || '加载失败，请稍后重试';
    }
    if (seq !== routeSeq) return;
    state.accounts = accounts;
    state.student = session;
    state.landingError = error;
    if (session && accounts.some((a) => a.id === session.account.id)) {
      state.selectedAccountId = session.account.id;
    } else if (accounts.length === 1) {
      state.selectedAccountId = accounts[0].id;
    } else if (!accounts.some((a) => a.id === state.selectedAccountId)) {
      state.selectedAccountId = null;
    }
    paintLanding();
  }

  function heroArtHtml() {
    const heights = [10, 18, 12, 26, 16, 34, 22, 40, 18, 28, 12, 24, 36, 16, 30, 20, 42, 14, 26, 18, 32, 12, 22, 16, 28, 10, 20, 14];
    const bars = heights.map((h) => `<i style="height:${h}px"></i>`).join('');
    return `<div class="hero-art" aria-hidden="true">
      <div class="hero-art-top"><span>SIDE A / RECORDING ROOM</span><span class="hero-art-badge">本地留存 · 可复用</span></div>
      <div class="hero-art-center">
        <h2 class="hero-art-title"><span>YICE WORKBENCH</span>每一次重来，<br>都有迹可循。</h2>
        <div class="hero-disc">
          <svg viewBox="0 0 220 220" role="presentation">
            <circle cx="110" cy="110" r="102" fill="#c14f2a"/>
            <circle cx="110" cy="110" r="84" fill="none" stroke="#1b1a17" stroke-opacity=".32" stroke-width="1"/>
            <circle cx="110" cy="110" r="68" fill="none" stroke="#1b1a17" stroke-opacity=".26" stroke-width="1"/>
            <circle cx="110" cy="110" r="52" fill="none" stroke="#1b1a17" stroke-opacity=".2" stroke-width="1"/>
            <circle cx="110" cy="110" r="22" fill="#1b1a17"/>
            <circle cx="110" cy="110" r="7" fill="#f5efe2"/>
            <path d="M16 112 C 36 82, 52 140, 72 112 S 104 82, 122 112 S 154 142, 174 112 S 198 92, 210 106" fill="none" stroke="#f5efe2" stroke-width="2.4" stroke-linecap="round" opacity=".9"/>
            <circle cx="72" cy="112" r="3.5" fill="#f5efe2"/>
            <circle cx="122" cy="112" r="3.5" fill="#f5efe2"/>
            <circle cx="174" cy="112" r="3.5" fill="#f5efe2"/>
          </svg>
        </div>
      </div>
      <div class="hero-art-bottom">
        <div class="hero-wave">${bars}</div>
        <div class="hero-art-meta">图片缓存 / 音频缓存<br>多段录音独立保存 · 不覆盖旧文件</div>
      </div>
    </div>`;
  }

  function accountRowHtml(acc) {
    const selected = Number(acc.id) === Number(state.selectedAccountId);
    const subtitle = Y.studentSubtitle(acc) || '学校信息待补充';
    const last = acc.last_login_at ? `上次登录<br>${esc(fmtDateTime(acc.last_login_at, 'short'))}` : '尚未登录';
    return `<button type="button" class="account-row${selected ? ' is-selected' : ''}" role="radio" aria-checked="${selected}" data-account-id="${acc.id}" aria-label="选择账号 ${esc(acc.display_name)}（${esc(acc.login_name)}）">
      <span class="account-avatar" aria-hidden="true">${esc(Y.initialOf(acc.display_name))}</span>
      <span class="account-main">
        <strong>${esc(acc.display_name)} <small>${esc(acc.login_name)}</small></strong>
        <span class="sub">${esc(subtitle)}</span>
      </span>
      <span class="account-meta">${last}</span>
      <span class="account-radio" aria-hidden="true"></span>
    </button>`;
  }

  function paintLanding() {
    const accounts = state.accounts || [];
    const session = state.student;
    const selected = accounts.find((a) => Number(a.id) === Number(state.selectedAccountId)) || null;
    let panelHtml;
    if (!accounts.length) {
      if (state.landingError) {
        panelHtml = Y.errorPanelHtml('账号列表加载失败', state.landingError, 'retry-route');
      } else {
        panelHtml = `<div class="empty-state">
          <div class="empty-icon">${icon('user')}</div>
          <h3>还没有配置可登录的账号</h3>
          <p>请先进入管理员后台，添加一个艺测学生账号（学号、密码与学校）。保存前会先校验艺测登录。</p>
          <a class="btn btn-primary" href="#/admin/accounts">${icon('lock')} 去账号管理配置</a>
        </div>`;
      }
    } else {
      const resume = session ? `<div class="resume-banner">
        <div><strong>${esc(session.user.name || session.account.display_name)} 已登录</strong><small>${esc(session.account.login_name)} · ${esc(session.account.school_name || '')}</small></div>
        <a class="btn btn-dark btn-sm" href="#/home">继续进入作业 ${icon('arrow-right')}</a>
      </div>` : '';
      const rows = accounts.map(accountRowHtml).join('');
      const summary = selected
        ? `已选择：<strong>${esc(selected.display_name)}</strong> · ${esc(selected.login_name)}${selected.school_name ? ` · ${esc(selected.school_name)}` : ''}`
        : '请选择一个账号';
      panelHtml = `
        ${resume}
        ${state.landingError ? `<div class="inline-error" id="landing-error" role="alert">${icon('alert')}<span>${esc(state.landingError)}。请到管理员后台检查学号、密码和学校配置。</span></div>` : '<div class="inline-error" id="landing-error" role="alert" hidden></div>'}
        <div class="account-list" role="radiogroup" aria-label="选择要登录的账号">${rows}</div>
        <div class="account-actions">
          <div class="selected-summary" id="selected-account-summary">${summary}</div>
          <button type="button" class="btn btn-primary" id="landing-login-btn" ${selected ? '' : 'disabled'}>${icon('lock')} 登录并查看剩余作业</button>
        </div>`;
    }
    appEl.innerHTML = `
      ${Y.Admin.topbarHtml('select')}
      <main class="landing">
        <section class="hero">
          <div class="hero-copy">
            <p class="eyebrow">音乐 · 美术 · 作业练习与录音</p>
            <h1>把每一次作业，<br><em>唱到满意为止。</em></h1>
            <p class="lede">选择一个已配置的账号登录，只查看截止前仍可作答或重新作答的作业。题目图片与音频自动缓存到本地，演唱录音进入共享录音库——不同作业、不同账号都能复用，也可以再录或再传新的一段。</p>
            <div class="hero-facts">
              <div class="hero-fact"><b>只列可重答</b><span>开放时间内 · 含已完成可重做</span></div>
              <div class="hero-fact"><b>媒体本地缓存</b><span>图片 / 音频 / 乐谱一次下载</span></div>
              <div class="hero-fact"><b>录音共享复用</b><span>每段独立 WAV · 跨作业可选</span></div>
            </div>
          </div>
          ${heroArtHtml()}
        </section>
        <section class="account-section" id="account-section">
          <div class="section-head">
            <p class="eyebrow">STEP 01</p>
            <h2>选择账号</h2>
            <p class="section-note">管理员身份已验证。选一个已保存的账号，直接登录并读取剩余作业；账号与密码由管理员在后台配置，这里不需要再次输入密码。</p>
            <div class="section-head-actions"><a class="btn btn-secondary btn-sm" href="#/admin/accounts">${icon('user')} 账号管理</a></div>
          </div>
          <div class="accounts-panel" id="accounts-panel">${panelHtml}</div>
        </section>
        <section class="how-section" aria-label="使用说明">
          <div class="how-item">
            <span class="how-num">01 / 剩余作业</span>
            <h3>只显示仍可作答的</h3>
            <p>同时读取未提交与已完成列表，只保留开放时间内的作业。已完成但平台允许“重新作答”的作业也会出现，截止后自动隐藏。</p>
          </div>
          <div class="how-item">
            <span class="how-num">02 / 媒体缓存</span>
            <h3>图片音频不用再等</h3>
            <p>题目图片、音频、视频与乐谱首次访问时下载到服务器本地缓存，之后直接由本机提供，支持音频拖动进度。</p>
          </div>
          <div class="how-item">
            <span class="how-num">03 / 多段录音</span>
            <h3>每一次演唱都留存</h3>
            <p>现场录制或上传本地录音文件，都会转成独立的 16kHz 单声道 WAV 进入共享录音库，不覆盖旧录音。不同作业、不同账号都可选用；答案与草稿仍按作业分别保存。</p>
          </div>
        </section>
      </main>
      <footer class="site-footer">
        <span>艺测作业台 · 本地运行的作业练习与录音工作台</span>
        <span>账号密码加密保存 · 录音本地共享复用</span>
      </footer>`;

    const list = appEl.querySelector('.account-list');
    if (list) {
      list.addEventListener('click', (e) => {
        const row = e.target.closest('.account-row');
        if (!row) return;
        selectAccount(Number(row.dataset.accountId));
      });
    }
    const btn = appEl.querySelector('#landing-login-btn');
    if (btn) btn.addEventListener('click', () => loginSelectedAccount(btn));
  }

  function selectAccount(id) {
    state.selectedAccountId = id;
    state.landingError = '';
    const accounts = state.accounts || [];
    appEl.querySelectorAll('.account-row').forEach((row) => {
      const on = Number(row.dataset.accountId) === Number(id);
      row.classList.toggle('is-selected', on);
      row.setAttribute('aria-checked', String(on));
    });
    const selected = accounts.find((a) => Number(a.id) === Number(id));
    const summary = appEl.querySelector('#selected-account-summary');
    if (summary) {
      summary.innerHTML = selected
        ? `已选择：<strong>${esc(selected.display_name)}</strong> · ${esc(selected.login_name)}${selected.school_name ? ` · ${esc(selected.school_name)}` : ''}`
        : '请选择一个账号';
    }
    const err = appEl.querySelector('#landing-error');
    if (err) { err.hidden = true; err.innerHTML = ''; }
    const btn = appEl.querySelector('#landing-login-btn');
    if (btn) btn.disabled = !selected;
  }

  async function loginSelectedAccount(btn) {
    if (!state.selectedAccountId) return;
    const errEl = appEl.querySelector('#landing-error');
    if (errEl) { errEl.hidden = true; errEl.innerHTML = ''; }
    const original = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner spinner-sm" aria-hidden="true"></span> 正在登录艺测…';
    try {
      const res = await Y.api('/api/student/login', { method: 'POST', body: { account_id: state.selectedAccountId } });
      state.student = { account: res.account, user: res.user };
      state.homeworkSelected = [];
      toast(`已登录：${res.user.name || res.account.display_name}`, 'success', 2600);
      location.hash = '#/home';
    } catch (err) {
      if (err && err.status === 401 && String(err.message || '').includes('管理员')) {
        state.admin = null;
        toast('管理员登录已过期，请重新登录', 'error');
        route();
        return;
      }
      btn.disabled = false;
      btn.innerHTML = original;
      if (errEl) {
        errEl.hidden = false;
        errEl.innerHTML = `${icon('alert')}<span>登录失败：${esc(err.message || '请稍后重试')}。请到管理后台检查学号、密码和学校配置。</span>`;
      }
    }
  }

  // ================= 学生剩余作业列表 =================
  async function loadHome(seq) {
    let sess;
    try {
      sess = await Y.api('/api/student/session');
    } catch (err) {
      if (seq !== routeSeq) return;
      state.homeworks = null;
      state.homeError = err.message || '无法读取登录状态';
      state.student = null;
      paintHome();
      return;
    }
    if (seq !== routeSeq) return;
    if (!sess || !sess.authenticated) {
      state.student = null;
      toast('请先选择账号登录', 'info', 2400);
      location.hash = '#/';
      return;
    }
    state.student = { account: sess.account, user: sess.user };
    try {
      const data = await Y.api('/api/student/homeworks');
      if (seq !== routeSeq) return;
      state.homeworks = data;
      state.homeError = '';
      state.homeFilter = 'all';
      paintHome();
    } catch (err) {
      if (seq !== routeSeq) return;
      if (err.status === 401) {
        state.student = null;
        location.hash = '#/';
        return;
      }
      state.homeworks = null;
      state.homeError = err.message || '读取剩余作业失败';
      paintHome();
    }
  }

  function homeHeaderHtml() {
    const sess = state.student || {};
    const acc = sess.account || {};
    const user = sess.user || {};
    const name = user.name || acc.student_name || acc.display_name || '学生';
    const login = acc.login_name || user.sn || '';
    return `<header class="site-header">
      ${Y.brandHtml('#/home', 'YICE WORKBENCH')}
      <div class="header-actions">
        <div class="account-chip" title="${esc(name)} · ${esc(login)}">
          <span class="avatar" aria-hidden="true">${esc(Y.initialOf(name))}</span>
          <span class="chip-text"><strong>${esc(name)}</strong><small>${esc(login)} · ${esc(acc.school_name || '')}</small></span>
          <button type="button" class="chip-switch" data-global="switch-account">切换账号</button>
        </div>
      </div>
    </header>`;
  }

  function homeworkRowHtml(hw, idx) {
    const done = hw.status === 'done';
    const selectedForBatch = (state.homeworkSelected || []).includes(hw.id);
    const summary = hw.type_summary || [];
    const totalCount = summary.reduce((sum, x) => sum + Number(x.count || 0), 0) || hw.question_count || 1;
    const segments = summary.map((x) => `<span class="${Y.typeClass(x.type)}" style="width:${(Number(x.count || 0) / totalCount) * 100}%"></span>`).join('');
    const legend = summary.map((x) => `<span><i class="${Y.typeClass(x.type)}" style="background:currentColor"></i>${esc(x.name)} ${esc(x.count)}</span>`).join('');
    const fullScore = hw.score !== null && hw.score !== undefined ? hw.score : (hw.total_question_score || '—');
    let scoreLine = '';
    if (done) {
      if (hw.my_score !== null && hw.my_score !== undefined) scoreLine = `上次得分 ${esc(hw.my_score)} / ${esc(fullScore)}`;
      else if (hw.score_pending) scoreLine = '演唱题算分中，可稍后刷新';
      else scoreLine = '已提交 · 待出分';
    } else {
      scoreLine = '开放中 · 可重复作答';
    }
    return `<article class="hw-row${done ? ' is-done' : ''}">
      <div class="hw-index" aria-hidden="true">${String(idx + 1).padStart(2, '0')}</div>
      <div class="hw-main">
        <div class="hw-tags">
          <label class="hw-pick" title="勾选此作业，之后可批量一键完成">
            <input type="checkbox" data-homework-select="${esc(hw.id)}"${selectedForBatch ? ' checked' : ''} aria-label="选择作业 ${esc(hw.title)}">
            <span>选择</span>
          </label>
          <span class="tag tag-accent">${icon(Y.subjectIcon(hw.subject))} ${esc(hw.subject_name || '作业')}</span>
          <span class="tag ${done ? 'tag-green' : 'tag-gold'}">${done ? '已完成 · 可重答' : '未提交'}</span>
          <span class="tag">${esc(hw.homework_type_name || '必做')}</span>
          ${hw.score_pending ? '<span class="tag tag-gold">算分中</span>' : ''}
        </div>
        <h2 class="hw-title">${esc(hw.title)}</h2>
        <p class="hw-meta" title="${esc(hw.teacher_name || '')}${hw.type_name ? ' · ' + esc(hw.type_name) : ''}">${esc(hw.question_count)} 题 · 满分 ${esc(fullScore)} · 截止 ${esc(fmtDateTime(hw.deadline))}</p>
        ${summary.length ? `<div class="hw-typebar" aria-hidden="true">${segments}</div><div class="hw-type-legend">${legend}</div>` : ''}
      </div>
      <div class="hw-side">
        <span class="hw-deadline">截止 ${esc(fmtDateTime(hw.deadline))}</span>
        <span class="hw-remaining">剩余 ${esc(timeLeft(hw.remaining_ms))}</span>
        <span class="hw-score">${esc(scoreLine)}</span>
        <a class="btn btn-primary" href="#/work/${encodeURIComponent(hw.id)}">${done ? '重新作答' : '开始作答'} ${icon('arrow-right')}</a>
      </div>
    </article>`;
  }

  function paintHome() {
    const sess = state.student;
    if (!sess) { showLoading('正在返回选号首页…'); return; }
    const user = sess.user || {};
    const acc = sess.account || {};
    const name = user.name || acc.student_name || acc.display_name || '同学';
    if (state.homeError || !state.homeworks) {
      appEl.innerHTML = `${homeHeaderHtml()}
        <main class="home-main">
          ${Y.errorPanelHtml('读取剩余作业失败', state.homeError || '请稍后重试', 'retry-route')}
        </main>`;
      return;
    }
    const data = state.homeworks;
    const all = data.homeworks || [];
    const allIds = new Set(all.map((h) => h.id));
    state.homeworkSelected = (state.homeworkSelected || []).filter((id) => allIds.has(id));
    const todoCount = all.filter((h) => h.status !== 'done').length;
    const doneCount = all.filter((h) => h.status === 'done').length;
    const filter = state.homeFilter || 'all';
    const filtered = filter === 'all' ? all : all.filter((h) => (filter === 'done' ? h.status === 'done' : h.status !== 'done'));
    const selectedIds = state.homeworkSelected;
    const filteredSelectedCount = filtered.filter((h) => selectedIds.includes(h.id)).length;
    const allFilteredSelected = filtered.length > 0 && filteredSelectedCount === filtered.length;
    const warnings = [];
    if (data.warning) warnings.push(data.warning);
    if (Array.isArray(data.warnings)) data.warnings.forEach((w) => { if (w && w !== data.warning) warnings.push(w); });
    const listHtml = filtered.length
      ? `<div class="homework-list">${filtered.map((hw, idx) => homeworkRowHtml(hw, idx)).join('')}</div>`
      : (all.length
        ? `<div class="empty-state"><div class="empty-icon">${icon('list')}</div><h3>这个筛选下没有作业</h3><p>换一个筛选条件看看，或查看全部剩余作业。</p><button type="button" class="btn btn-secondary" id="home-clear-filter">${icon('list')} 查看全部</button></div>`
        : `<div class="empty-state"><div class="empty-icon">${icon('music')}</div><h3>目前没有可作答的作业</h3><p>这里只显示开放时间内仍可提交或重新作答的作业。已截止或尚未开始的作业不会出现在这里；老师发布新作业后刷新即可看到。</p><button type="button" class="btn btn-secondary" id="home-empty-refresh">${icon('refresh')} 刷新作业列表</button></div>`);
    appEl.innerHTML = `
      ${homeHeaderHtml()}
      <main class="home-main">
        <section class="home-hero">
          <div>
            <p class="eyebrow">剩余作业 · 可重复作答</p>
            <h1>${esc(name)}，这是你现在能作答的作业。</h1>
            <p class="lede" title="${esc(data.definition || '')}">只列出开放时间内仍可提交或重新作答的作业，包含已完成可重答的作业。</p>
          </div>
          <div class="home-stats" aria-label="作业统计">
            <div class="stat is-accent"><b>${all.length}</b><span>可作答</span></div>
            <div class="stat"><b>${todoCount}</b><span>未提交</span></div>
            <div class="stat"><b>${doneCount}</b><span>已完成可重答</span></div>
          </div>
        </section>
        ${warnings.length ? `<div class="inline-warning" style="margin-top:16px">${icon('alert')}<span>${esc(warnings.join('；'))}</span></div>` : ''}
        <div class="home-control-bar" id="home-control-bar">
          <div class="filter-tabs" role="tablist" aria-label="筛选作业">
            <button type="button" class="filter-tab${filter === 'all' ? ' is-active' : ''}" role="tab" aria-selected="${filter === 'all'}" data-filter="all">全部 <span class="count">${all.length}</span></button>
            <button type="button" class="filter-tab${filter === 'todo' ? ' is-active' : ''}" role="tab" aria-selected="${filter === 'todo'}" data-filter="todo">未提交 <span class="count">${todoCount}</span></button>
            <button type="button" class="filter-tab${filter === 'done' ? ' is-active' : ''}" role="tab" aria-selected="${filter === 'done'}" data-filter="done">已完成可重答 <span class="count">${doneCount}</span></button>
          </div>
          <div class="batch-inline" id="batch-bar" aria-label="批量完成作业">
            <label class="batch-select-all" title="全选当前列表">
              <input type="checkbox" id="batch-select-all"${allFilteredSelected ? ' checked' : ''}${filtered.length ? '' : ' disabled'}>
              <span>全选当前列表</span>
            </label>
            <span class="batch-summary" id="batch-summary">已选 ${selectedIds.length} 份作业</span>
            <button type="button" class="btn btn-primary" id="batch-complete-btn" title="后台按预设/标准答案填入并自动提交、读取得分"${selectedIds.length ? '' : ' disabled'}>${icon('check')} 一键完成${selectedIds.length ? `（${selectedIds.length}）` : ''}</button>
          </div>
          <div class="toolbar-right">
            <span class="sync-note">更新于 ${esc(fmtDateTime(data.fetched_at, 'short'))}${data.stale ? ' · 备用缓存' : (data.cached ? ' · 快速缓存' : '')}</span>
            <button type="button" class="btn btn-secondary btn-sm" id="home-refresh-btn">${icon('refresh')} 刷新</button>
          </div>
        </div>
        ${listHtml}
        <p class="home-note">${icon('info')}<span>剩余作业 = 开放时间内仍可提交或重新作答的作业；点击“一键完成”会按预设/标准答案填入并自动提交、读取得分，不影响其他账号。</span></p>
      </main>
      <footer class="site-footer">
        <span>${esc(acc.school_name || '')}${acc.school_name ? ' · ' : ''}${esc(gradeKlass(acc.grade, acc.klass) || '')}</span>
        <span>图片与音频已缓存到本机 · 录音仅保存在本机服务器</span>
      </footer>`;

    appEl.querySelectorAll('.filter-tab').forEach((tab) => {
      tab.addEventListener('click', () => {
        state.homeFilter = tab.dataset.filter;
        paintHome();
      });
    });
    const refreshBtn = appEl.querySelector('#home-refresh-btn');
    if (refreshBtn) refreshBtn.addEventListener('click', () => refreshHomeworks(refreshBtn));
    const emptyRefresh = appEl.querySelector('#home-empty-refresh');
    if (emptyRefresh) emptyRefresh.addEventListener('click', () => refreshHomeworks(emptyRefresh));
    const clearFilter = appEl.querySelector('#home-clear-filter');
    if (clearFilter) clearFilter.addEventListener('click', () => { state.homeFilter = 'all'; paintHome(); });

    const updateBatchBar = () => {
      const selected = state.homeworkSelected || [];
      const summaryEl = appEl.querySelector('#batch-summary');
      if (summaryEl) summaryEl.textContent = `已选 ${selected.length} 份作业`;
      const batchBtn = appEl.querySelector('#batch-complete-btn');
      if (batchBtn) {
        batchBtn.disabled = selected.length === 0;
        batchBtn.innerHTML = `${icon('check')} 一键完成${selected.length ? `（${selected.length}）` : ''}`;
      }
      const selectAll = appEl.querySelector('#batch-select-all');
      if (selectAll) {
        const visibleIds = filtered.map((h) => h.id);
        const chosen = visibleIds.filter((id) => selected.includes(id)).length;
        selectAll.checked = visibleIds.length > 0 && chosen === visibleIds.length;
        selectAll.indeterminate = chosen > 0 && chosen < visibleIds.length;
      }
      appEl.querySelectorAll('[data-homework-select]').forEach((cb) => {
        cb.checked = selected.includes(cb.dataset.homeworkSelect);
      });
    };

    appEl.querySelectorAll('[data-homework-select]').forEach((cb) => {
      cb.addEventListener('change', () => {
        const set = new Set(state.homeworkSelected || []);
        if (cb.checked) set.add(cb.dataset.homeworkSelect);
        else set.delete(cb.dataset.homeworkSelect);
        state.homeworkSelected = Array.from(set);
        updateBatchBar();
      });
    });
    const selectAllCb = appEl.querySelector('#batch-select-all');
    if (selectAllCb) {
      selectAllCb.addEventListener('change', () => {
        const set = new Set(state.homeworkSelected || []);
        filtered.forEach((h) => {
          if (selectAllCb.checked) set.add(h.id);
          else set.delete(h.id);
        });
        state.homeworkSelected = Array.from(set);
        updateBatchBar();
      });
    }
    const batchBtn = appEl.querySelector('#batch-complete-btn');
    if (batchBtn) batchBtn.addEventListener('click', () => batchCompleteSelected(batchBtn));
    updateBatchBar();
  }

  async function batchCompleteSelected(btn) {
    const ids = (state.homeworkSelected || []).slice();
    if (!ids.length) {
      toast('请先勾选要完成的作业', 'info', 2200);
      return;
    }
    const all = (state.homeworks && state.homeworks.homeworks) || [];
    const chosen = ids.map((id) => all.find((h) => h.id === id)).filter(Boolean);
    const listText = chosen.map((h) => `「${esc(h.title)}」${h.status === 'done' ? '（将重新作答）' : ''}`).join('、');
    const ok = await Y.confirmDialog({
      title: `一键完成已选的 ${chosen.length} 份作业？`,
      bodyHtml: `<p>将自动完成：${listText}</p><p>后台会按<strong>预设答案</strong>（未设置时用题目标准答案）填入客观题 / 节奏题，立即提交到艺测平台并读取得分，不再逐题确认。</p><p class="muted">已提交的作业会按平台“重新作答”再次提交；没有可自动答案的题型会留空，演唱题沿用当前已选录音（如有）。</p>`,
      confirmText: `填入并提交 ${chosen.length} 份`,
      cancelText: '取消',
    });
    if (!ok) return;
    const original = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner spinner-sm" aria-hidden="true"></span> 正在完成…';
    Y.showBlocking('正在一键完成作业…', '后台正在填入答案、提交并读取得分，请稍候');
    try {
      const res = await Y.api('/api/student/homeworks/batch-complete', { method: 'POST', body: { hw_ids: ids } });
      Y.hideBlocking();
      const results = res.results || [];
      const okIds = new Set(results.filter((r) => r.ok).map((r) => r.hw_id));
      state.homeworkSelected = (state.homeworkSelected || []).filter((id) => !okIds.has(id));
      try {
        const refreshed = await Y.api('/api/student/homeworks');
        state.homeworks = refreshed;
        state.homeError = '';
      } catch (err) {
        if (err.status === 401) {
          state.student = null;
          location.hash = '#/';
          return;
        }
        toast('作业已处理，但刷新作业列表失败：' + (err.message || '请稍后重试'), 'error');
      }
      paintHome();
      const rows = results.map((r) => {
        const hw = all.find((h) => h.id === r.hw_id);
        const title = r.title || (hw && hw.title) || r.hw_id;
        if (!r.ok) {
          return `<div class="batch-result-row is-error"><div class="batch-result-main"><strong>${esc(title)}</strong><small>${esc(r.error || '完成失败，请稍后重试')}</small></div><span class="tag tag-gold">失败</span></div>`;
        }
        let scoreText = '已提交';
        if (r.score_pending) scoreText = '算分中';
        else if (r.score !== null && r.score !== undefined) {
          scoreText = `${esc(r.score)} / ${esc(r.full_score !== null && r.full_score !== undefined ? r.full_score : '—')}`;
        }
        return `<div class="batch-result-row"><div class="batch-result-main"><strong>${esc(title)}</strong><small>自动填入 ${esc(r.filled || 0)} 题${r.question_count ? ` / 共 ${esc(r.question_count)} 题` : ''}</small></div><span class="tag ${r.score_pending ? 'tag-gold' : 'tag-green'}">${scoreText}</span></div>`;
      }).join('');
      await Y.showDialog({
        title: '一键完成结果',
        bodyHtml: `<p>${res.failed ? `成功 ${esc(res.completed || 0)} 份，失败 ${esc(res.failed)} 份。` : `已完成并提交 ${esc(res.completed || 0)} 份作业，得分如下：`}</p><div class="batch-result-list">${rows || '<p class="muted">没有返回结果</p>'}</div>`,
        confirmText: '知道了',
        showCancel: false,
      });
    } catch (err) {
      Y.hideBlocking();
      btn.disabled = false;
      btn.innerHTML = original;
      if (err.status === 401) {
        state.student = null;
        toast('登录已过期，请重新选择账号', 'error');
        location.hash = '#/';
        return;
      }
      await Y.alertDialog('一键完成失败', err.message || '请稍后重试');
    }
  }

  async function refreshHomeworks(btn) {
    if (!btn) return;
    const original = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner spinner-sm" aria-hidden="true"></span> 刷新中…';
    try {
      const data = await Y.api('/api/student/homeworks?refresh=1');
      state.homeworks = data;
      state.homeError = '';
      paintHome();
      toast('作业列表已刷新', 'success', 2200);
    } catch (err) {
      if (err.status === 401) {
        state.student = null;
        location.hash = '#/';
        return;
      }
      btn.disabled = false;
      btn.innerHTML = original;
      toast(err.message || '刷新失败，请稍后重试', 'error');
    }
  }

  // ================= 答题页 =================
  async function loadWork(seq, hwId) {
    let sess;
    try {
      sess = await Y.api('/api/student/session');
    } catch (err) {
      if (seq !== routeSeq) return;
      appEl.innerHTML = `<main class="home-main">${Y.errorPanelHtml('无法连接服务', err.message || '请稍后重试', 'retry-route')}</main>`;
      return;
    }
    if (seq !== routeSeq) return;
    if (!sess || !sess.authenticated) {
      state.student = null;
      toast('请先选择账号登录', 'info', 2400);
      location.hash = '#/';
      return;
    }
    state.student = { account: sess.account, user: sess.user };
    let detail;
    try {
      detail = await Y.api(`/api/student/homeworks/${encodeURIComponent(hwId)}`);
    } catch (err) {
      if (seq !== routeSeq) return;
      if (err.status === 401) {
        state.student = null;
        location.hash = '#/';
        return;
      }
      const title = err.status === 403 ? '这份作业当前无法作答' : err.status === 404 ? '没有找到这份作业' : '读取作业失败';
      appEl.innerHTML = `${homeHeaderHtml()}
        <main class="home-main">
          ${Y.errorPanelHtml(title, err.message || '请返回作业列表重试', 'retry-route')}
          <div style="text-align:center;margin-top:16px"><a class="btn btn-primary" href="#/home">${icon('arrow-left')} 返回剩余作业</a></div>
        </main>`;
      return;
    }
    if (seq !== routeSeq) return;
    const controller = new Y.WorkController(detail, hwId);
    state.workController = controller;
    controller.mount(appEl);
  }

  // ================= 全局交互 =================
  document.addEventListener('click', async (e) => {
    const el = e.target.closest && e.target.closest('[data-global]');
    if (!el) return;
    const action = el.dataset.global;
    if (action === 'switch-account' || action === 'student-logout') {
      e.preventDefault();
      try { await Y.api('/api/student/logout', { method: 'POST', body: {} }); } catch (_) {}
      state.student = null;
      state.selectedAccountId = null;
      state.homeworks = null;
      state.homeworkSelected = [];
      toast('已退出当前账号', 'info', 2000);
      if (location.hash === '#/' || location.hash === '') window.dispatchEvent(new HashChangeEvent('hashchange'));
      else location.hash = '#/';
    } else if (action === 'admin-logout') {
      e.preventDefault();
      try { await Y.api('/api/admin/logout', { method: 'POST', body: {} }); } catch (_) {}
      state.admin = null;
      state.adminOverview = null;
      state.adminAccounts = null;
      state.adminRecordings = null;
      state.adminPresets = null;
      state.adminPresetHomeworks = [];
      state.adminPresetStats = null;
      toast('已退出管理后台', 'info', 2000);
      if (location.hash === '#/admin' || location.hash === '#/admin/overview') window.dispatchEvent(new HashChangeEvent('hashchange'));
      else location.hash = '#/admin';
    } else if (action === 'retry-route') {
      e.preventDefault();
      route();
    }
  });

  window.addEventListener('hashchange', route);
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', route);
  else route();
})();
