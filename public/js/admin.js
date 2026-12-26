/* 管理后台：登录、选号界面入口、账号管理、题库预设、录音库、设置。 */
(function () {
  'use strict';

  const Y = window.Yice;
  const { esc, icon, fmtDateTime, fmtBytes, fmtDuration, gradeKlass, state, api, toast } = Y;

  const TOP_TABS = [
    { key: 'select', label: '选号界面', icon: 'user', href: '#/' },
    { key: 'accounts', label: '账号管理', icon: 'plus', href: '#/admin/accounts' },
    { key: 'questions', label: '题库界面', icon: 'list', href: '#/admin/questions' },
    { key: 'recordings', label: '录音库页面', icon: 'mic', href: '#/admin/recordings' },
    { key: 'settings', label: '设置', icon: 'settings', href: '#/admin/settings' },
  ];

  function appEl() { return document.getElementById('app'); }

  function activeKeyForTab(tab) {
    if (tab === 'select') return 'select';
    if (tab === 'accounts') return 'accounts';
    if (tab === 'questions' || tab === 'recordings' || tab === 'settings') return tab;
    return 'select';
  }

  function topbarHtml(activeKey) {
    const admin = state.admin || {};
    const active = activeKey || 'select';
    const nav = TOP_TABS.map((t) => `<a href="${t.href}" class="${t.key === active ? 'is-active' : ''}"${t.key === active ? ' aria-current="page"' : ''}>${icon(t.icon)} ${t.label}</a>`).join('');
    return `<header class="admin-header admin-topbar">
      <div class="admin-header-inner">
        ${Y.brandHtml('#/', 'ADMIN CONSOLE')}
        <nav class="topbar-nav" aria-label="后台导航">${nav}</nav>
        <div class="admin-header-right">
          <span class="admin-user">${icon('shield')} 管理员 · ${esc(admin.username || 'admin')}</span>
          <button type="button" class="btn btn-ghost btn-sm" data-global="admin-logout">${icon('logout')} 退出</button>
        </div>
      </div>
    </header>`;
  }

  function paintLogin() {
    document.title = '管理员登录 · 艺测作业台';
    const app = appEl();
    app.innerHTML = `
      <header class="site-header">
        ${Y.brandHtml('#/', 'ADMIN GATEWAY')}
        <div class="header-actions"><span class="entry-hint">${icon('lock')} 管理员验证入口</span></div>
      </header>
      <main class="admin-login">
        <section class="admin-login-card">
          <p class="eyebrow">SECURE ENTRY</p>
          <h1>管理员登录</h1>
          <p>这是进入艺测作业台的入口。验证管理员身份后，才可选择学生账号、查看剩余作业，并开始答题与录音。</p>
          <form id="admin-login-form" novalidate>
            <div class="form-field">
              <label for="admin-username">管理员账号</label>
              <input id="admin-username" name="username" type="text" autocomplete="username" required value="admin">
            </div>
            <div class="form-field">
              <label for="admin-password">管理员密码</label>
              <input id="admin-password" name="password" type="password" autocomplete="current-password" required placeholder="请输入管理员密码">
            </div>
            <div class="inline-error form-error" id="admin-login-error" hidden></div>
            <div class="form-actions" style="justify-content:flex-start">
              <button type="submit" class="btn btn-primary btn-block" id="admin-login-submit">${icon('lock')} 登录并进入工作台</button>
            </div>
          </form>
          <div class="login-points" aria-label="登录后可用功能">
            <span>${icon('user')} 选号登录</span>
            <span>${icon('list')} 剩余作业</span>
            <span>${icon('mic')} 在线演唱</span>
            <span>${icon('cache')} 媒体缓存</span>
          </div>
        </section>
        <aside class="admin-login-art" aria-hidden="true">
          <div class="art-mark">${icon('shield')}</div>
          <div class="art-quote">
            <p class="eyebrow no-rule">YICE WORKBENCH</p>
            <blockquote>先验证身份，<br>再开始<em>每一次练习</em>。</blockquote>
          </div>
          <div class="art-foot">账号选择 · 剩余作业 · 在线演唱 · 本地录音库<br>管理员会话 HttpOnly Cookie · 7 天有效</div>
        </aside>
      </main>`;
    const form = document.getElementById('admin-login-form');
    const errorEl = document.getElementById('admin-login-error');
    const submitBtn = document.getElementById('admin-login-submit');
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      errorEl.hidden = true;
      const fd = new FormData(form);
      const username = String(fd.get('username') || '').trim();
      const password = String(fd.get('password') || '');
      if (!username || !password) {
        errorEl.hidden = false;
        errorEl.innerHTML = `${icon('alert')}<span>请输入管理员账号和密码。</span>`;
        return;
      }
      submitBtn.disabled = true;
      submitBtn.innerHTML = '<span class="spinner spinner-sm" aria-hidden="true"></span> 正在登录…';
      try {
        const res = await api('/api/admin/login', { method: 'POST', body: { username, password } });
        state.admin = res.admin;
        toast('管理员验证通过，欢迎进入工作台', 'success');
        // 入口页（/、#/admin）登录后统一进入选号首页；直接访问受保护子页面则留在原目标
        const current = location.hash || '';
        if (current === '' || current === '#/' || current === '#/admin' || current === '#/admin/') {
          if (location.hash !== '#/') location.hash = '#/';
          else window.dispatchEvent(new HashChangeEvent('hashchange'));
        } else {
          window.dispatchEvent(new HashChangeEvent('hashchange'));
        }
      } catch (err) {
        errorEl.hidden = false;
        errorEl.innerHTML = `${icon('alert')}<span>${esc(err.message || '登录失败')}</span>`;
        submitBtn.disabled = false;
        submitBtn.innerHTML = `${icon('lock')} 登录并进入工作台`;
        const pwd = document.getElementById('admin-password');
        if (pwd) { pwd.focus(); pwd.select(); }
      }
    });
    const pwd = document.getElementById('admin-password');
    if (pwd) pwd.focus();
  }

  function paintShell(tab) {
    appEl().innerHTML = `
      ${topbarHtml(activeKeyForTab(tab))}
      <div class="admin-shell admin-shell-top">
        <main class="admin-main" id="admin-main">
          <div class="view-loading"><div class="spinner" aria-hidden="true"></div><p>正在加载…</p></div>
        </main>
      </div>`;
  }

  async function renderRoute(seq, tab, isCurrent) {
    if (tab === 'overview' || tab === '') {
      if (!isCurrent()) return;
      const legacy = location.hash === '#/admin/overview' || location.hash === '#/admin/overview/';
      location.hash = legacy ? '#/admin/settings' : '#/';
      return;
    }
    if (!['accounts', 'questions', 'recordings', 'settings'].includes(tab)) {
      if (!isCurrent()) return;
      location.hash = '#/admin/questions';
      return;
    }
    let session;
    try {
      session = await api('/api/admin/session');
    } catch (err) {
      if (!isCurrent()) return;
      appEl().innerHTML = `<header class="site-header">${Y.brandHtml('#/', 'ADMIN CONSOLE')}</header><main class="home-main">${Y.errorPanelHtml('无法连接服务', err.message || '请稍后重试', 'retry-route')}</main>`;
      return;
    }
    if (!isCurrent()) return;
    if (!session || !session.authenticated) {
      state.admin = null;
      paintLogin();
      return;
    }
    state.admin = session.admin;
    // 进入管理页时清空上一次的搜索/筛选，避免残留筛选看起来像数据消失
    state.adminAccountQuery = '';
    state.adminRecordingQuery = '';
    state.adminPresetQuery = '';
    state.adminPresetStatus = 'all';
    state.adminPresetFilter = '';
    state.adminRecFilter = '';
    state.adminTab = activeKeyForTab(tab);
    paintShell(tab);
    const main = document.getElementById('admin-main');
    const reloadTab = () => loadTab(seq, tab, isCurrent);
    main.addEventListener('click', (e) => handleMainClick(e, tab, reloadTab));
    await loadTab(seq, tab, isCurrent);
  }

  async function loadTab(seq, tab, isCurrent) {
    const main = document.getElementById('admin-main');
    if (!main) return;
    try {
      if (tab === 'accounts') {
        const res = await api('/api/admin/accounts');
        if (!isCurrent()) return;
        state.adminAccounts = res.accounts || [];
        paintAccounts(state.adminAccounts);
      } else if (tab === 'questions') {
        const res = await api('/api/admin/presets');
        if (!isCurrent()) return;
        state.adminPresets = res.presets || [];
        state.adminPresetHomeworks = res.homeworks || [];
        state.adminPresetStats = res.stats || null;
        paintQuestions();
      } else if (tab === 'recordings') {
        const filter = state.adminRecFilter || '';
        const [accRes, recRes] = await Promise.all([
          api('/api/admin/accounts'),
          api('/api/admin/recordings' + (filter ? `?account_id=${encodeURIComponent(filter)}` : '')),
        ]);
        if (!isCurrent()) return;
        state.adminAccounts = accRes.accounts || [];
        state.adminRecordings = recRes.recordings || [];
        paintRecordings(state.adminAccounts, state.adminRecordings);
      } else if (tab === 'settings') {
        const ov = await api('/api/admin/overview');
        if (!isCurrent()) return;
        state.adminOverview = ov;
        paintSettings(ov);
      }
    } catch (err) {
      if (!isCurrent()) return;
      if (err.status === 401) {
        state.admin = null;
        paintLogin();
        toast('管理员登录已过期，请重新登录', 'error');
        return;
      }
      main.innerHTML = Y.errorPanelHtml('加载失败', err.message || '请稍后重试', 'retry-route');
    }
  }

  function handleMainClick(e, tab, reload) {
    const btn = e.target.closest && e.target.closest('[data-admin-action]');
    if (!btn) return;
    const action = btn.dataset.adminAction;
    if (action === 'retry') {
      reload();
      return;
    }
    if (tab === 'accounts') {
      if (action === 'add-account') openAccountDialog(null, reload);
      else if (action === 'edit-account') {
        const acc = (state.adminAccounts || []).find((a) => Number(a.id) === Number(btn.dataset.id));
        if (acc) openAccountDialog(acc, reload);
      } else if (action === 'delete-account') {
        const acc = (state.adminAccounts || []).find((a) => Number(a.id) === Number(btn.dataset.id));
        if (acc) confirmDeleteAccount(acc, reload);
      } else if (action === 'test-account') {
        testAccount(Number(btn.dataset.id), btn, reload);
      }
    } else if (tab === 'questions') {
      if (action === 'sync-presets') {
        syncPresets(btn, reload);
        return;
      }
      const preset = (state.adminPresets || []).find((p) => Number(p.id) === Number(btn.dataset.id));
      if (!preset) return;
      if (action === 'edit-preset') openPresetDialog(preset, reload);
      else if (action === 'delete-preset') confirmDeletePreset(preset, reload);
      else if (action === 'reset-preset') confirmResetPreset(preset, reload);
    } else if (tab === 'recordings') {
      const rec = (state.adminRecordings || []).find((r) => Number(r.id) === Number(btn.dataset.id));
      if (!rec) return;
      if (action === 'edit-recording') openRecordingNoteDialog(rec, reload);
      else if (action === 'delete-recording') confirmDeleteRecording(rec, reload);
    } else if (tab === 'settings' && action === 'clear-cache') {
      confirmClearCache(reload);
    }
  }

  // ================= 概览 =================
  function paintOverview(ov) {
    const main = document.getElementById('admin-main');
    const stats = ov.stats || {};
    const rec = stats.recordings || { count: 0, bytes: 0 };
    const media = stats.media || { files: 0, bytes: 0, hits: 0 };
    const rows = (ov.recent_submissions || []).map((s) => {
      let score = '—';
      if (s.score_pending) {
        score = '算分中';
      } else if (s.total_score !== null && s.total_score !== undefined) {
        score = s.full_score !== null && s.full_score !== undefined ? `${s.total_score} / ${s.full_score}` : String(s.total_score);
      }
      return `<tr>
        <td class="mono">${esc(fmtDateTime(s.submitted_at, 'short'))}</td>
        <td><div class="cell-main"><strong>${esc(s.account_label)}</strong><small>${esc(s.account_login_name)}</small></div></td>
        <td><div class="cell-main"><strong>${esc(s.hw_title || s.hw_id)}</strong><small>${esc(s.hw_id)}</small></div></td>
        <td class="mono">${esc(score)}</td>
      </tr>`;
    }).join('');
    main.innerHTML = `
      <div class="admin-page-head">
        <div><h1>概览</h1><p>账号、录音、媒体缓存与最近提交情况。数据都保存在这台服务器的本地目录。</p></div>
        <div class="head-actions"><a class="btn btn-secondary btn-sm" href="#/" target="_self">${icon('external')} 打开选号首页</a></div>
      </div>
      ${state.admin && state.admin.must_change_password ? `<div class="banner-warning">${icon('alert')}<span>当前仍在使用初始管理员密码，请尽快修改，避免他人进入后台查看或修改账号配置。</span><a class="btn btn-secondary btn-sm" href="#/admin/settings">去修改密码</a></div>` : ''}
      <div class="kpi-grid">
        <div class="kpi"><p class="kpi-label">已配置账号</p><p class="kpi-value">${esc(stats.accounts || 0)}</p><div class="kpi-sub">可被前台选号登录</div></div>
        <div class="kpi"><p class="kpi-label">本地录音</p><p class="kpi-value">${esc(rec.count || 0)}</p><div class="kpi-sub">${esc(fmtBytes(rec.bytes || 0))} · 每段独立保存不覆盖</div></div>
        <div class="kpi"><p class="kpi-label">媒体缓存</p><p class="kpi-value">${esc(media.files || 0)}</p><div class="kpi-sub">${esc(fmtBytes(media.bytes || 0))} · 命中 ${esc(media.hits || 0)} 次</div></div>
        <div class="kpi"><p class="kpi-label">累计提交</p><p class="kpi-value">${esc(stats.submissions || 0)}</p><div class="kpi-sub">含重复作答提交</div></div>
      </div>
      <section class="admin-section">
        <h2>最近提交</h2>
        <div class="table-wrap">
          <table>
            <thead><tr><th>时间</th><th>账号</th><th>作业</th><th>得分 / 满分</th></tr></thead>
            <tbody>${rows || '<tr><td colspan="4" class="table-empty">还没有提交记录。学生提交作业后会显示在这里。</td></tr>'}</tbody>
          </table>
        </div>
      </section>
      <div class="banner-info">${icon('info')}<div><strong>剩余作业口径：</strong>同时读取艺测的未提交（type=3）与已完成（type=4）列表，只保留当前时间位于开放区间内（开始时间 ≤ 现在 ≤ 截止时间）的作业。已完成但可“重新作答”的作业也会出现在前台，已截止或尚未开始的作业不会出现。</div></div>`;
  }

  // ================= 账号管理 =================
  function accountRowHtml(a) {
    const info = gradeKlass(a.grade, a.klass);
    return `<tr>
      <td><div class="cell-main"><strong>${esc(a.display_name)}</strong><small>${esc(a.login_name)}</small></div></td>
      <td><div class="cell-main"><strong>${esc(a.school_name || '—')}</strong><small>${esc(a.area_code || '')}</small></div></td>
      <td><div class="cell-main"><strong>${esc(a.student_name || '—')}</strong><small>${esc(info || '未获取班级')}</small></div></td>
      <td class="mono">${esc(fmtDateTime(a.last_login_at, 'short'))}</td>
      <td><div class="cell-main"><strong>${esc(a.recording_count || 0)} 段录音</strong><small>${esc(a.submission_count || 0)} 次提交</small></div></td>
      <td>
        <div class="table-actions">
          <button type="button" class="btn btn-secondary btn-xs" data-admin-action="test-account" data-id="${a.id}">${icon('shield')} 测试</button>
          <button type="button" class="btn btn-secondary btn-xs" data-admin-action="edit-account" data-id="${a.id}">${icon('edit')} 编辑</button>
          <button type="button" class="btn btn-ghost btn-xs" data-admin-action="delete-account" data-id="${a.id}">${icon('trash')} 删除</button>
        </div>
      </td>
    </tr>`;
  }

  function filterAccounts(accounts, query) {
    const q = String(query || '').trim().toLowerCase();
    if (!q) return accounts.slice();
    return accounts.filter((a) => [a.display_name, a.login_name, a.student_name, a.school_name, a.remark, a.area_code]
      .some((v) => String(v || '').toLowerCase().includes(q)));
  }

  function paintAccounts(accounts) {
    const main = document.getElementById('admin-main');
    const totalRec = accounts.reduce((sum, a) => sum + Number(a.recording_count || 0), 0);
    const totalSub = accounts.reduce((sum, a) => sum + Number(a.submission_count || 0), 0);
    const lastLogin = accounts.reduce((latest, a) => (a.last_login_at && a.last_login_at > latest ? a.last_login_at : latest), '');
    const query = String(state.adminAccountQuery || '');
    const filtered = filterAccounts(accounts, query);
    const rows = filtered.map(accountRowHtml).join('');
    main.innerHTML = `
      <div class="admin-page-head">
        <div><span class="page-kicker">ACCOUNTS</span><h1>账号管理</h1><p>配置前台“选号界面”可用的学生账号与密码。密码加密保存在本地；新增或修改凭据前会先登录艺测校验，校验失败不会保存。</p></div>
        <div class="head-actions"><a class="btn btn-secondary" href="#/">${icon('arrow-left')} 返回选号界面</a><button type="button" class="btn btn-primary" data-admin-action="add-account">${icon('plus')} 添加账号</button></div>
      </div>
      ${accounts.length ? `
      <div class="kpi-grid">
        <div class="kpi"><p class="kpi-label">已配置账号</p><p class="kpi-value">${esc(accounts.length)}</p><div class="kpi-sub">可用于选号登录</div></div>
        <div class="kpi"><p class="kpi-label">本地录音</p><p class="kpi-value">${esc(totalRec)}</p><div class="kpi-sub">跨账号共享复用</div></div>
        <div class="kpi"><p class="kpi-label">累计提交</p><p class="kpi-value">${esc(totalSub)}</p><div class="kpi-sub">含重复作答提交</div></div>
        <div class="kpi"><p class="kpi-label">最近登录</p><p class="kpi-value kpi-value-sm">${esc(lastLogin ? fmtDateTime(lastLogin, 'short') : '—')}</p><div class="kpi-sub">前台选号登录时间</div></div>
      </div>
      <div class="admin-toolbar">
        <div class="admin-search-field">
          ${icon('search')}
          <input class="input" id="account-search" type="search" value="${esc(query)}" placeholder="搜索姓名、学号、学校或备注" autocomplete="off">
        </div>
        <span class="toolbar-count" id="account-count">${query ? `筛选出 ${filtered.length} / ${accounts.length} 个账号` : `共 ${accounts.length} 个账号`}</span>
        <button type="button" class="btn btn-ghost btn-sm" id="account-clear"${query ? '' : ' hidden'}>${icon('x')} 清除筛选</button>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>账号</th><th>学校</th><th>学生信息</th><th>最近登录</th><th>本地数据</th><th>操作</th></tr></thead>
          <tbody id="account-rows">${rows || '<tr><td colspan="6" class="table-empty">没有匹配的账号，换个关键词试试。</td></tr>'}</tbody>
        </table>
      </div>` : `<div class="empty-state">
        <div class="empty-icon">${icon('user')}</div>
        <h3>还没有配置学生账号</h3>
        <p>添加一个艺测学生账号后，前台就能选择该账号登录并读取仍可重复作答的剩余作业。</p>
        <button type="button" class="btn btn-primary" data-admin-action="add-account">${icon('plus')} 添加第一个账号</button>
      </div>`}`;
    const search = document.getElementById('account-search');
    const clearBtn = document.getElementById('account-clear');
    const applyAccountFilter = (value) => {
      state.adminAccountQuery = value;
      const list = filterAccounts(accounts, value);
      const tbody = document.getElementById('account-rows');
      const count = document.getElementById('account-count');
      if (tbody) tbody.innerHTML = list.map(accountRowHtml).join('') || '<tr><td colspan="6" class="table-empty">没有匹配的账号，换个关键词试试。</td></tr>';
      if (count) count.textContent = value.trim() ? `筛选出 ${list.length} / ${accounts.length} 个账号` : `共 ${accounts.length} 个账号`;
      if (clearBtn) clearBtn.hidden = !value.trim();
    };
    if (search) search.oninput = () => applyAccountFilter(search.value);
    if (clearBtn) clearBtn.onclick = () => { if (search) search.value = ''; applyAccountFilter(''); if (search) search.focus(); };
  }

  async function testAccount(id, btn, reload) {
    const original = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = `${icon('refresh')} 测试中…`;
    try {
      const res = await api(`/api/admin/accounts/${id}/test`, { method: 'POST', body: {} });
      const u = res.user || {};
      const info = gradeKlass(u.grade, u.klass);
      toast(`登录成功：${u.name || '学生'}${u.school ? ' · ' + u.school : ''}${info ? ' · ' + info : ''}`, 'success', 4200);
      await reload();
    } catch (err) {
      btn.disabled = false;
      btn.innerHTML = original;
      await Y.alertDialog('测试登录失败', err.message || '请检查账号密码与学校');
    }
  }

  async function confirmDeleteAccount(acc, reload) {
    const ok = await Y.confirmDialog({
      title: `删除账号「${acc.display_name}」？`,
      bodyHtml: `<p>该账号的草稿、提交记录与会话会一并删除，且无法恢复；它录制/上传的本地音频会保留在<strong>共享录音库</strong>中，其他账号与作业仍可选用（当前该账号来源录音 ${acc.recording_count || 0} 段）。</p><p class="muted">艺测平台上的作业与已提交记录不受影响。</p>`,
      confirmText: '删除账号',
      cancelText: '取消',
      danger: true,
    });
    if (!ok) return;
    try {
      await api(`/api/admin/accounts/${acc.id}`, { method: 'DELETE' });
      toast('账号及本地数据已删除', 'success');
      await reload();
    } catch (err) {
      await Y.alertDialog('删除失败', err.message || '请稍后重试');
    }
  }

  async function openAccountDialog(account, onSaved) {
    if (!state.areas) {
      try {
        const areaRes = await api('/api/admin/areas');
        state.areas = areaRes.areas || [];
      } catch (err) {
        state.areas = null;
        if (err.status === 401) {
          state.admin = null;
          toast('管理员登录已过期，请重新登录', 'error');
          window.dispatchEvent(new HashChangeEvent('hashchange'));
          return;
        }
        toast('区县列表加载失败，可展开手动填写学校 ID', 'error', 3600);
      }
    }
    const dialog = Y.dialogs.accountDialog;
    const isEdit = !!account;
    const areas = state.areas || [];
    const areaOptions = areas.map((a) => `<option value="${esc(a.code)}"${account && String(account.area_code) === String(a.code) ? ' selected' : ''}>${esc(a.full_name)}</option>`).join('');
    dialog.innerHTML = `<div class="modal-card" role="document">
      <div class="modal-head">
        <div><p class="eyebrow">${isEdit ? 'EDIT ACCOUNT' : 'NEW ACCOUNT'}</p><h2 class="modal-title" id="account-dialog-title">${isEdit ? '编辑学生账号' : '添加学生账号'}</h2></div>
        <button type="button" class="icon-btn" data-acc-close aria-label="关闭">${icon('x')}</button>
      </div>
      <form id="account-form" novalidate>
        <div class="form-grid">
          <div class="form-field">
            <label for="acc-label">备注名称</label>
            <input id="acc-label" name="label" type="text" maxlength="60" placeholder="例如：张三（音乐）" value="${esc(isEdit ? account.label : '')}">
          </div>
          <div class="form-field">
            <label for="acc-login">学号 / 手机号<span class="req">*</span></label>
            <input id="acc-login" name="login_name" type="text" autocomplete="off" required placeholder="艺测登录账号" value="${esc(isEdit ? account.login_name : '')}">
          </div>
          <div class="form-field">
            <label for="acc-password">登录密码${isEdit ? '' : '<span class="req">*</span>'}</label>
            <input id="acc-password" name="password" type="password" autocomplete="new-password" ${isEdit ? '' : 'required'} placeholder="${isEdit ? '留空表示不修改' : '艺测登录密码'}">
          </div>
          <div class="form-field">
            <label for="acc-area">区县</label>
            <select id="acc-area" name="area_code">
              <option value="">请选择区县</option>
              ${areaOptions}
            </select>
          </div>
        </div>
        <div class="school-picker">
          <div class="school-picker-head"><strong>学校<span class="req">*</span></strong><small id="school-count"></small></div>
          <input class="input" id="school-search" type="search" placeholder="输入学校名称筛选" autocomplete="off">
          <div class="school-list" id="school-list"><div class="table-empty">请先选择区县</div></div>
          <p class="selected-school" id="selected-school"></p>
          <details>
            <summary>学校列表里没有？手动填写学校 ID</summary>
            <div class="manual-grid">
              <input class="input" id="manual-school-id" placeholder="学校 ID" value="${esc(isEdit ? account.school_id : '')}">
              <input class="input" id="manual-school-name" placeholder="学校名称" value="${esc(isEdit ? account.school_name : '')}">
            </div>
          </details>
          <input type="hidden" name="school_id" id="acc-school-id" value="${esc(isEdit ? account.school_id : '')}">
          <input type="hidden" name="school_name" id="acc-school-name" value="${esc(isEdit ? account.school_name : '')}">
        </div>
        <div class="form-field">
          <label for="acc-remark">备注</label>
          <textarea id="acc-remark" name="remark" rows="2" maxlength="300" placeholder="可选，例如班级或用途说明">${esc(isEdit ? account.remark : '')}</textarea>
        </div>
        <p class="form-hint">保存前会先用该账号登录艺测校验，校验失败不会保存。密码会加密保存在本地数据库，不会在页面或接口中回显。</p>
        <div class="inline-error form-error" id="account-error" hidden></div>
        <div class="form-actions">
          <button type="button" class="btn btn-secondary" data-acc-close>取消</button>
          <button type="submit" class="btn btn-primary" id="account-submit">${isEdit ? '保存修改' : '校验并保存'}</button>
        </div>
      </form>
    </div>`;
    const qs = (sel) => dialog.querySelector(sel);
    let schools = [];
    let selectedSchoolId = isEdit ? String(account.school_id || '') : '';
    let selectedSchoolName = isEdit ? String(account.school_name || '') : '';
    let schoolsLoading = false;

    function renderSelected() {
      qs('#acc-school-id').value = selectedSchoolId;
      qs('#acc-school-name').value = selectedSchoolName;
      const el = qs('#selected-school');
      if (selectedSchoolId) {
        el.textContent = `已选学校：${selectedSchoolName || selectedSchoolId}（ID: ${selectedSchoolId}）`;
      } else {
        el.textContent = '尚未选择学校：搜索并点击学校，或展开下方手动填写学校 ID。';
      }
    }

    function renderSchoolList() {
      const list = qs('#school-list');
      const count = qs('#school-count');
      if (schoolsLoading) {
        list.innerHTML = '<div class="table-empty">正在加载学校列表…</div>';
        count.textContent = '';
        return;
      }
      const keyword = (qs('#school-search').value || '').trim().toLowerCase();
      const filtered = keyword ? schools.filter((s) => s.name.toLowerCase().includes(keyword)) : schools;
      count.textContent = schools.length ? `共 ${schools.length} 所${keyword ? `，匹配 ${filtered.length} 所` : ''}` : '';
      if (!schools.length) {
        list.innerHTML = '<div class="table-empty">这个区县没有加载到学校列表，可尝试切换区县或手动填写学校 ID。</div>';
        return;
      }
      if (!filtered.length) {
        list.innerHTML = '<div class="table-empty">没有匹配的学校，换个关键词试试。</div>';
        return;
      }
      list.innerHTML = filtered.map((s) => `<button type="button" class="school-option${String(s.id) === selectedSchoolId ? ' is-selected' : ''}" data-school-id="${esc(s.id)}" data-school-name="${esc(s.name)}"><span>${esc(s.name)}</span><small>${esc(s.id)}</small></button>`).join('');
    }

    async function loadSchools(areaCode, keepId) {
      if (!areaCode) {
        schools = [];
        if (!keepId) { selectedSchoolId = ''; selectedSchoolName = ''; }
        renderSelected();
        renderSchoolList();
        return;
      }
      schoolsLoading = true;
      renderSchoolList();
      try {
        const res = await api(`/api/admin/schools?ac3=${encodeURIComponent(areaCode)}`);
        schools = res.schools || [];
        if (selectedSchoolId && !schools.some((s) => String(s.id) === selectedSchoolId) && !keepId) {
          selectedSchoolId = '';
          selectedSchoolName = '';
        }
        schoolsLoading = false;
        renderSelected();
        renderSchoolList();
      } catch (err) {
        schoolsLoading = false;
        schools = [];
        renderSchoolList();
      }
    }

    qs('[data-acc-close]').onclick = () => dialog.close();
    dialog.querySelectorAll('[data-acc-close]').forEach((b) => { b.onclick = () => dialog.close(); });
    dialog.oncancel = (e) => { e.preventDefault(); dialog.close(); };
    dialog.onclick = (e) => { if (e.target === dialog) dialog.close(); };
    dialog.onclose = () => Y.syncBodyScroll();

    const areaSelect = qs('#acc-area');
    areaSelect.onchange = () => {
      selectedSchoolId = '';
      selectedSchoolName = '';
      qs('#manual-school-id').value = '';
      qs('#manual-school-name').value = '';
      renderSelected();
      loadSchools(areaSelect.value, false);
    };
    qs('#school-search').oninput = () => renderSchoolList();
    qs('#school-list').onclick = (e) => {
      const btn = e.target.closest('.school-option');
      if (!btn) return;
      selectedSchoolId = btn.dataset.schoolId;
      selectedSchoolName = btn.dataset.schoolName;
      qs('#manual-school-id').value = selectedSchoolId;
      qs('#manual-school-name').value = selectedSchoolName;
      renderSelected();
      renderSchoolList();
    };
    qs('#manual-school-id').oninput = () => {
      const val = qs('#manual-school-id').value.trim();
      if (val) {
        selectedSchoolId = val;
        selectedSchoolName = qs('#manual-school-name').value.trim() || selectedSchoolName;
      } else if (!schools.some((s) => String(s.id) === selectedSchoolId)) {
        selectedSchoolId = '';
        selectedSchoolName = '';
      }
      renderSelected();
      renderSchoolList();
    };
    qs('#manual-school-name').oninput = () => {
      if (selectedSchoolId) selectedSchoolName = qs('#manual-school-name').value.trim();
      renderSelected();
    };

    const form = qs('#account-form');
    const errorEl = qs('#account-error');
    const submitBtn = qs('#account-submit');
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      errorEl.hidden = true;
      const fd = new FormData(form);
      const label = String(fd.get('label') || '').trim();
      const loginName = String(fd.get('login_name') || '').trim();
      const password = String(fd.get('password') || '');
      const areaCode = String(fd.get('area_code') || '');
      const schoolId = String(fd.get('school_id') || '').trim();
      const schoolName = String(fd.get('school_name') || '').trim();
      const remark = String(fd.get('remark') || '').trim();
      const showError = (msg, focusSel) => {
        errorEl.hidden = false;
        errorEl.innerHTML = `${icon('alert')}<span>${esc(msg)}</span>`;
        errorEl.scrollIntoView({ block: 'nearest' });
        if (focusSel) { const el = qs(focusSel); if (el) el.focus(); }
      };
      if (!loginName) { showError('请填写学号或手机号。', '#acc-login'); return; }
      if (!isEdit && !password) { showError('请填写艺测登录密码。', '#acc-password'); return; }
      if (!schoolId) { showError('请选择或手动填写学校。', '#school-search'); return; }
      submitBtn.disabled = true;
      const original = submitBtn.innerHTML;
      submitBtn.innerHTML = '<span class="spinner spinner-sm" aria-hidden="true"></span> 正在校验账号…';
      try {
        const payload = { label, login_name: loginName, password, school_id: schoolId, school_name: schoolName, area_code: areaCode, remark };
        const res = isEdit
          ? await api(`/api/admin/accounts/${account.id}`, { method: 'PUT', body: payload })
          : await api('/api/admin/accounts', { method: 'POST', body: payload });
        const saved = res.account || {};
        const verified = res.verification;
        dialog.close();
        toast(isEdit ? `账号已更新${verified ? '并通过艺测校验' : ''}` : `账号已添加并通过艺测校验：${verified && verified.name ? verified.name : saved.display_name || loginName}`, 'success', 4200);
        if (onSaved) await onSaved();
      } catch (err) {
        submitBtn.disabled = false;
        submitBtn.innerHTML = original;
        if (err.status === 401) {
          dialog.close();
          toast('管理员登录已过期，请重新登录', 'error');
          window.dispatchEvent(new HashChangeEvent('hashchange'));
          return;
        }
        showError(err.message || '保存失败，请稍后重试');
      }
    });

    if (dialog.open) dialog.close();
    dialog.showModal();
    Y.syncBodyScroll();
    renderSelected();
    renderSchoolList();
    const area = areaSelect.value;
    if (area) loadSchools(area, true);
    const focusEl = isEdit ? qs('#acc-label') : qs('#acc-login');
    if (focusEl) focusEl.focus();
  }

  // ================= 录音库 =================
  function recordingOrigin(rec) {
    const parts = [rec.account_label || rec.origin_label || `账号 ${rec.account_id}`];
    if (rec.hw_title) parts.push(rec.hw_title);
    if (rec.song_name) parts.push(`《${rec.song_name}》`);
    return parts.join(' · ');
  }

  function recordingsTableHtml(recs) {
    if (!recs.length) {
      return `<div class="empty-state"><div class="empty-icon">${icon('mic')}</div><h3>还没有本地录音</h3><p>学生在答题页录制或上传的每一段音频都会保存为独立 WAV 文件，并出现在共享录音库中；可在这里添加备注或删除。</p></div>`;
    }
    return `<div class="admin-rec-list">${recs.map((r) => `<article class="admin-rec-card">
      <div class="admin-rec-top">
        <div class="admin-rec-title">
          <strong>共享第 ${esc(r.take_no || r.id)} 段 · ${esc(r.label && r.label !== '新录音' ? r.label : '未命名录音')}</strong>
          ${r.uploaded ? '<span class="tag tag-green">已上传云端</span>' : '<span class="tag">仅本地</span>'}
          ${r.song_name ? `<span class="tag">《${esc(r.song_name)}》</span>` : ''}
        </div>
        <div class="table-actions">
          <button type="button" class="btn btn-secondary btn-xs" data-admin-action="edit-recording" data-id="${r.id}">${icon('edit')} 备注</button>
          <button type="button" class="btn btn-ghost btn-xs" data-admin-action="delete-recording" data-id="${r.id}">${icon('trash')} 删除</button>
        </div>
      </div>
      <div class="admin-rec-body">
        <div class="admin-rec-info">
          <span>保存于 <b>${esc(fmtDateTime(r.created_at, 'short'))}</b> · ${esc(fmtDuration(r.duration_ms))} · ${esc(fmtBytes(r.size_bytes))}</span>
          <span>来源：<b>${esc(recordingOrigin(r))}</b></span>
          <span>作业：<b>${esc(r.hw_title || r.hw_id)}</b> · 题目 ${esc(r.q_id)}</span>
        </div>
        <div class="admin-rec-audio">${Y.audioPlayerHtml(r.play_url, '试听录音')}</div>
      </div>
      ${r.note ? `<p class="admin-rec-note">${icon('info')}<span>备注：${esc(r.note)}</span></p>` : '<p class="admin-rec-note is-empty">暂无备注，可点击右上角“备注”添加。</p>'}
    </article>`).join('')}</div>`;
  }

  function openRecordingNoteDialog(rec, onSaved) {
    const dlg = Y.dialogs.modalDialog;
    dlg.innerHTML = `<div class="modal-card" role="document">
      <div class="modal-head">
        <div><p class="eyebrow">录音管理</p><h2 class="modal-title" id="modal-title">编辑录音备注</h2></div>
        <button type="button" class="icon-btn" data-note-close aria-label="关闭">${icon('x')}</button>
      </div>
      <div class="rec-note-summary">
        <strong>共享第 ${rec.id} 段 · ${esc(rec.label || '未命名录音')}</strong>
        <small>${esc(recordingOrigin(rec))} · ${esc(fmtDuration(rec.duration_ms))} · ${esc(fmtBytes(rec.size_bytes))}</small>
      </div>
      <form id="recording-note-form" novalidate>
        <div class="form-field">
          <label for="recording-note">备注</label>
          <textarea id="recording-note" name="note" rows="3" maxlength="300" placeholder="例如：范唱对齐版，优先选用；或标注来源与用途">${esc(rec.note || '')}</textarea>
        </div>
        <p class="form-hint">备注会显示在共享录音库中，所有账号与作业都能看到；留空保存即清除备注，最多 300 字。</p>
        <div class="inline-error form-error" id="recording-note-error" hidden></div>
        <div class="form-actions">
          <button type="button" class="btn btn-secondary" data-note-cancel>取消</button>
          <button type="submit" class="btn btn-primary" id="recording-note-submit">${icon('save')} 保存备注</button>
        </div>
      </form>
    </div>`;
    const qs = (sel) => dlg.querySelector(sel);
    const close = () => {
      dlg.onclick = null;
      dlg.oncancel = null;
      if (dlg.open) dlg.close();
    };
    qs('[data-note-close]').onclick = close;
    qs('[data-note-cancel]').onclick = close;
    dlg.onclick = (e) => { if (e.target === dlg) close(); };
    dlg.oncancel = (e) => { e.preventDefault(); close(); };
    dlg.onclose = () => Y.syncBodyScroll();
    if (dlg.open) dlg.close();
    dlg.showModal();
    Y.syncBodyScroll();
    const textarea = qs('#recording-note');
    if (textarea) { textarea.focus(); textarea.setSelectionRange(textarea.value.length, textarea.value.length); }
    const form = qs('#recording-note-form');
    const errorEl = qs('#recording-note-error');
    const submitBtn = qs('#recording-note-submit');
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      errorEl.hidden = true;
      const note = String(textarea.value || '').trim();
      if (note.length > 300) {
        errorEl.hidden = false;
        errorEl.innerHTML = `${icon('alert')}<span>备注最多 300 个字。</span>`;
        return;
      }
      submitBtn.disabled = true;
      const original = submitBtn.innerHTML;
      submitBtn.innerHTML = '<span class="spinner spinner-sm" aria-hidden="true"></span> 正在保存…';
      try {
        await api(`/api/admin/recordings/${rec.id}`, { method: 'PUT', body: { note } });
        close();
        toast('录音备注已保存', 'success');
        if (onSaved) await onSaved();
      } catch (err) {
        if (err.status === 401) {
          close();
          state.admin = null;
          toast('管理员登录已过期，请重新登录', 'error');
          window.dispatchEvent(new HashChangeEvent('hashchange'));
          return;
        }
        submitBtn.disabled = false;
        submitBtn.innerHTML = original;
        errorEl.hidden = false;
        errorEl.innerHTML = `${icon('alert')}<span>${esc(err.message || '保存失败，请稍后重试')}</span>`;
      }
    });
  }

  async function confirmDeleteRecording(rec, reload) {
    const ok = await Y.confirmDialog({
      title: `删除共享第 ${rec.id} 段录音？`,
      bodyHtml: `<p>将删除本地文件 <strong>${esc(rec.label || '未命名录音')}</strong>（${esc(fmtDuration(rec.duration_ms))} · ${esc(fmtBytes(rec.size_bytes))}，来源：${esc(recordingOrigin(rec))}）。</p><p>它属于共享录音库，删除后所有账号与作业都无法再选用；已经提交到艺测平台的作业记录不受影响，但本地文件无法恢复。</p>`,
      confirmText: '删除录音',
      cancelText: '取消',
      danger: true,
    });
    if (!ok) return;
    try {
      await api(`/api/admin/recordings/${rec.id}`, { method: 'DELETE' });
      toast('录音已从共享录音库删除', 'success');
      await reload();
    } catch (err) {
      if (err.status === 401) {
        state.admin = null;
        toast('管理员登录已过期，请重新登录', 'error');
        window.dispatchEvent(new HashChangeEvent('hashchange'));
        return;
      }
      await Y.alertDialog('删除录音失败', err.message || '请稍后重试');
    }
  }

  function filterRecordings(recs, query) {
    const q = String(query || '').trim().toLowerCase();
    if (!q) return recs.slice();
    return recs.filter((r) => [
      r.label, r.song_name, r.hw_title, r.hw_id, r.q_id, r.note,
      r.account_label, r.origin_label, r.account_login_name, r.origin_account_label,
    ].some((v) => String(v || '').toLowerCase().includes(q)));
  }

  function paintRecordings(accounts, recs) {
    const main = document.getElementById('admin-main');
    const filter = state.adminRecFilter || '';
    const query = String(state.adminRecordingQuery || '');
    const options = accounts.map((a) => `<option value="${a.id}"${String(filter) === String(a.id) ? ' selected' : ''}>${esc(a.display_name)}（${esc(a.login_name)}）</option>`).join('');
    const uploadedCount = recs.filter((r) => r.uploaded).length;
    const totalBytes = recs.reduce((sum, r) => sum + Number(r.size_bytes || 0), 0);
    const totalMs = recs.reduce((sum, r) => sum + Number(r.duration_ms || 0), 0);
    const filtered = filterRecordings(recs, query);
    const emptyFiltered = allEmptyFilteredHtml(recs, filtered);
    main.innerHTML = `
      <div class="admin-page-head">
        <div><span class="page-kicker">AUDIO LIBRARY</span><h1>录音库</h1><p>共享录音库：所有账号与作业共用同一份本地音频；每次录音或上传都保存为独立 WAV 文件，不覆盖旧录音。可按来源账号与关键词筛选、试听，并为录音添加备注或删除。</p></div>
        <div class="head-actions">
          <label class="sr-only" for="rec-filter">按来源账号筛选录音</label>
          <select class="input" id="rec-filter">
            <option value="">全部来源账号</option>${options}
          </select>
        </div>
      </div>
      <div class="kpi-grid">
        <div class="kpi"><p class="kpi-label">当前录音</p><p class="kpi-value">${esc(recs.length)}</p><div class="kpi-sub">当前来源范围</div></div>
        <div class="kpi"><p class="kpi-label">已上传云端</p><p class="kpi-value">${esc(uploadedCount)}</p><div class="kpi-sub">可在提交时复用</div></div>
        <div class="kpi"><p class="kpi-label">占用空间</p><p class="kpi-value kpi-value-sm">${esc(fmtBytes(totalBytes))}</p><div class="kpi-sub">独立 WAV 本地保存</div></div>
        <div class="kpi"><p class="kpi-label">录音总时长</p><p class="kpi-value kpi-value-sm">${esc(fmtDuration(totalMs))}</p><div class="kpi-sub">所有账号共享</div></div>
      </div>
      <div class="admin-toolbar">
        <div class="admin-search-field">
          ${icon('search')}
          <input class="input" id="rec-search" type="search" value="${esc(query)}" placeholder="搜索曲目、作业、账号或备注" autocomplete="off">
        </div>
        <span class="toolbar-count" id="rec-count">${query.trim() ? `筛选出 ${filtered.length} / ${recs.length} 段录音` : `共 ${recs.length} 段录音`}</span>
        <button type="button" class="btn btn-ghost btn-sm" id="rec-clear"${query.trim() ? '' : ' hidden'}>${icon('x')} 清除筛选</button>
      </div>
      <div id="recordings-table-wrap">${filtered.length ? recordingsTableHtml(filtered) : emptyFiltered}</div>`;
    const sel = document.getElementById('rec-filter');
    sel.onchange = async () => {
      state.adminRecFilter = sel.value;
      const wrap = document.getElementById('recordings-table-wrap');
      wrap.innerHTML = '<div class="view-loading"><div class="spinner" aria-hidden="true"></div><p>正在筛选录音…</p></div>';
      try {
        const res = await api('/api/admin/recordings' + (sel.value ? `?account_id=${encodeURIComponent(sel.value)}` : ''));
        state.adminRecordings = res.recordings || [];
        paintRecordings(accounts, state.adminRecordings);
      } catch (err) {
        wrap.innerHTML = Y.errorPanelHtml('加载录音失败', err.message || '请稍后重试', null);
      }
    };
    const search = document.getElementById('rec-search');
    const clearBtn = document.getElementById('rec-clear');
    const applyRecFilter = (value) => {
      state.adminRecordingQuery = value;
      const list = filterRecordings(recs, value);
      const wrap = document.getElementById('recordings-table-wrap');
      const count = document.getElementById('rec-count');
      if (wrap) wrap.innerHTML = list.length ? recordingsTableHtml(list) : allEmptyFilteredHtml(recs, list);
      if (count) count.textContent = value.trim() ? `筛选出 ${list.length} / ${recs.length} 段录音` : `共 ${recs.length} 段录音`;
      if (clearBtn) clearBtn.hidden = !value.trim();
      window.YiceAudio.init(wrap);
    };
    if (search) search.oninput = () => applyRecFilter(search.value);
    if (clearBtn) clearBtn.onclick = () => { if (search) search.value = ''; applyRecFilter(''); if (search) search.focus(); };
    window.YiceAudio.init(main);
  }

  function allEmptyFilteredHtml(recs, filtered) {
    if (filtered.length) return '';
    if (!recs.length) return recordingsTableHtml([]);
    return `<div class="empty-state"><div class="empty-icon">${icon('search')}</div><h3>没有匹配的录音</h3><p>换个关键词或来源账号筛选试试。</p></div>`;
  }

  // ================= 题库界面（预设答案管理） =================
  function findOpt(list, index) {
    const arr = Array.isArray(list) ? list : [];
    let pos = arr.findIndex((o) => Number(o.index) === Number(index));
    if (pos < 0) pos = arr.findIndex((_, i) => i === Number(index));
    return { opt: pos >= 0 ? arr[pos] : null, pos };
  }

  function optLabel(opt, pos, side) {
    if (opt && String(opt.text || '').trim()) return String(opt.text).trim();
    const type = (opt && opt.type) || 'text';
    if (type === 'image') return side === 'right' ? `图片 ${pos + 1}` : `图片 ${Y.choiceLabel(pos)}`;
    if (type === 'audio') return side === 'right' ? `音频 ${pos + 1}` : `音频 ${Y.choiceLabel(pos)}`;
    if (type === 'video') return side === 'right' ? `视频 ${pos + 1}` : `视频 ${Y.choiceLabel(pos)}`;
    return side === 'right' ? `项目 ${pos + 1}` : `选项 ${Y.choiceLabel(pos)}`;
  }

  function leftLabelFor(q, index) {
    const { opt, pos } = findOpt(q.options, index);
    return optLabel(opt, pos >= 0 ? pos : Number(index), 'left');
  }

  function rightLabelFor(q, index) {
    const { opt, pos } = findOpt(q.right, index);
    const p = pos >= 0 ? pos : Number(index);
    const text = opt && String(opt.text || '').trim();
    return `${p + 1}. ${text || optLabel(opt, p, 'right')}`;
  }

  function choiceAnswerLabel(q, index) {
    const kind = q.answer_kind || q.type;
    if (kind === 'judge') return Number(index) === 1 ? '正确' : '错误';
    const { opt, pos } = findOpt(q.options, index);
    const p = pos >= 0 ? pos : Number(index);
    const type = (opt && opt.type) || 'text';
    const text = opt && String(opt.text || '').trim();
    const label = text || (type === 'image' ? '图片选项' : type === 'audio' ? '音频选项' : type === 'video' ? '视频选项' : optLabel(opt, p, 'left'));
    return `${Y.choiceLabel(p)}. ${label}`;
  }

  function presetAnswerHtml(p) {
    const ans = p.answer;
    if (ans === null || ans === undefined) return '<span class="muted">未设置预设答案</span>';
    const q = p.question || {};
    const kind = q.answer_kind || p.q_type;
    if (kind === 'single' || kind === 'judge') {
      const v = Array.isArray(ans) && ans.length ? Number(ans[0]) : null;
      if (v === null || Number.isNaN(v)) return '<span class="muted">未设置预设答案</span>';
      return `<span class="bank-ans-chip">${esc(choiceAnswerLabel(q, v))}</span>`;
    }
    if (kind === 'multi') {
      const vals = Array.isArray(ans) ? ans.map(Number).filter((v) => !Number.isNaN(v)) : [];
      if (!vals.length) return '<span class="muted">未设置预设答案</span>';
      return vals.map((v) => `<span class="bank-ans-chip">${esc(choiceAnswerLabel(q, v))}</span>`).join('');
    }
    if (kind === 'gapfilling') {
      if (!ans || typeof ans !== 'object' || Array.isArray(ans)) return '<span class="muted">未设置预设答案</span>';
      const keys = Object.keys(ans);
      if (!keys.length) return '<span class="muted">未设置预设答案</span>';
      return keys.map((k) => `<span class="bank-ans-chip">空位 ${esc(k)}：${esc(ans[k])}</span>`).join('');
    }
    if (kind === 'pair') {
      if (!ans || typeof ans !== 'object' || Array.isArray(ans)) return '<span class="muted">未设置预设答案</span>';
      const keys = Object.keys(ans).sort((a, b) => Number(a) - Number(b));
      if (!keys.length) return '<span class="muted">未设置预设答案</span>';
      return keys.map((k) => `<span class="bank-ans-chip">${esc(leftLabelFor(q, k))} → ${esc(rightLabelFor(q, ans[k]))}</span>`).join('');
    }
    if (kind === 'dnd') {
      if (!ans || typeof ans !== 'object' || Array.isArray(ans)) return '<span class="muted">未设置预设答案</span>';
      const keys = Object.keys(ans).sort((a, b) => Number(a) - Number(b));
      if (!keys.length) return '<span class="muted">未设置预设答案</span>';
      return keys.map((k) => {
        const arr = Array.isArray(ans[k]) ? ans[k] : [ans[k]];
        return `<span class="bank-ans-chip">${esc(leftLabelFor(q, k))} → ${esc(arr.map((r) => optLabel((findOpt(q.right, r).opt), findOpt(q.right, r).pos, 'right')).join('、'))}</span>`;
      }).join('');
    }
    if (kind === 'rhythm') {
      if (!Array.isArray(ans) || !ans.length) return '<span class="muted">未设置预设答案</span>';
      const text = ans.map((bar, i) => `第${i + 1}节：${(Array.isArray(bar) ? bar : []).map((v) => (Number(v) === 1 ? '×' : '·')).join(' ')}`).join('；');
      return `<span class="bank-ans-chip">${esc(text)}</span>`;
    }
    return `<span class="bank-ans-chip mono">${esc(JSON.stringify(ans))}</span>`;
  }

  function presetStatusTag(p) {
    if (!p.has_answer) return '<span class="tag tag-gold">未设置</span>';
    if (p.customized) return '<span class="tag tag-accent">已自定义</span>';
    if (p.standard_answer !== null && p.standard_answer !== undefined) return '<span class="tag tag-green">标准答案</span>';
    return '<span class="tag">预设</span>';
  }

  function bankFiltered() {
    const presets = state.adminPresets || [];
    const filter = state.adminPresetFilter || '';
    const status = state.adminPresetStatus || 'all';
    const query = String(state.adminPresetQuery || '').trim().toLowerCase();
    return presets.filter((p) => {
      if (filter && p.hw_id !== filter) return false;
      if (status === 'custom' && !p.customized) return false;
      if (status === 'standard' && (!p.has_answer || p.customized)) return false;
      if (status === 'unset' && p.has_answer) return false;
      if (!query) return true;
      return [p.hw_title, p.hw_id, p.q_id, p.question_text, p.q_type_name]
        .some((v) => String(v || '').toLowerCase().includes(query));
    });
  }

  function bankRowHtml(p, fallbackIndex) {
    const q = p.question || {};
    const typeName = p.q_type_name || q.type_name || p.q_type || '题目';
    const order = Number(p.q_order || (fallbackIndex + 1));
    const canReset = p.customized && p.standard_answer !== null && p.standard_answer !== undefined;
    return `<article class="bank-row">
      <div class="bank-num" aria-hidden="true">${String(order).padStart(2, '0')}</div>
      <div class="bank-main">
        <div class="bank-row-meta">
          <span class="tag">${esc(typeName)}</span>
          ${presetStatusTag(p)}
          <span class="bank-qid mono">${esc(p.q_id)}</span>
        </div>
        <p class="bank-text">${esc(p.question_text || q.text || '（无题干）')}</p>
        <div class="bank-answer"><span class="bank-answer-label">${icon('check')} 预设答案</span><div class="bank-answer-values">${presetAnswerHtml(p)}</div></div>
      </div>
      <div class="bank-actions">
        <button type="button" class="btn btn-secondary btn-xs" data-admin-action="edit-preset" data-id="${p.id}">${icon('edit')} 编辑</button>
        ${canReset ? `<button type="button" class="btn btn-secondary btn-xs" data-admin-action="reset-preset" data-id="${p.id}">${icon('rotate')} 恢复标准</button>` : ''}
        <button type="button" class="btn btn-ghost btn-xs" data-admin-action="delete-preset" data-id="${p.id}">${icon('trash')} 删除</button>
      </div>
    </article>`;
  }

  function bankGroupsHtml(items) {
    if (!items.length) {
      const total = (state.adminPresets || []).length;
      if (!total) {
        return `<div class="empty-state">
          <div class="empty-icon">${icon('list')}</div>
          <h3>题库预设还是空的</h3>
          <p>点击“从艺测同步题库”，系统会遍历已配置账号的开放作业，把题目与标准答案导入预设。导入后可以逐题编辑、恢复标准或删除。</p>
          <button type="button" class="btn btn-primary" data-admin-action="sync-presets">${icon('refresh')} 从艺测同步题库</button>
        </div>`;
      }
      return `<div class="empty-state">
        <div class="empty-icon">${icon('search')}</div>
        <h3>没有匹配的预设题目</h3>
        <p>换一个作业筛选或搜索关键词试试。</p>
      </div>`;
    }
    const groups = [];
    const map = new Map();
    items.forEach((p) => {
      let grp = map.get(p.hw_id);
      if (!grp) {
        grp = {
          hw_id: p.hw_id,
          hw_title: p.hw_title || p.hw_id,
          subject_name: p.subject_name || '作业',
          items: [],
        };
        map.set(p.hw_id, grp);
        groups.push(grp);
      }
      grp.items.push(p);
    });
    return groups.map((g) => `<section class="bank-group">
      <div class="bank-group-head">
        <div class="bank-group-title">
          <span class="tag tag-accent">${esc(g.subject_name)}</span>
          <h2>${esc(g.hw_title)}</h2>
        </div>
        <div class="bank-group-meta"><span>${g.items.length} 道题</span><span class="mono">${esc(g.hw_id)}</span></div>
      </div>
      <div class="bank-list">${g.items.map((p, i) => bankRowHtml(p, i)).join('')}</div>
    </section>`).join('');
  }

  function refreshBankResults() {
    const items = bankFiltered();
    const wrap = document.getElementById('bank-results');
    if (wrap) wrap.innerHTML = bankGroupsHtml(items);
    const count = document.getElementById('bank-count');
    if (count) count.textContent = `显示 ${items.length} / ${(state.adminPresets || []).length} 道预设`;
    const status = state.adminPresetStatus || 'all';
    document.querySelectorAll('[data-bank-status]').forEach((btn) => {
      const on = btn.dataset.bankStatus === status;
      btn.classList.toggle('is-active', on);
      btn.setAttribute('aria-selected', String(on));
    });
  }

  function paintQuestions() {
    const main = document.getElementById('admin-main');
    if (!main) return;
    const presets = state.adminPresets || [];
    const homeworks = state.adminPresetHomeworks || [];
    const stats = state.adminPresetStats || {};
    if (state.adminPresetFilter && !homeworks.some((h) => h.hw_id === state.adminPresetFilter)) {
      state.adminPresetFilter = '';
    }
    const filter = state.adminPresetFilter || '';
    const status = state.adminPresetStatus || 'all';
    const statusCounts = {
      all: presets.length,
      custom: presets.filter((p) => p.customized).length,
      unset: presets.filter((p) => !p.has_answer).length,
    };
    statusCounts.standard = Math.max(0, statusCounts.all - statusCounts.custom - statusCounts.unset);
    const options = homeworks.map((h) => `<option value="${esc(h.hw_id)}"${h.hw_id === filter ? ' selected' : ''}>${esc(h.subject_name)} · ${esc(h.hw_title)}（${esc(h.count)} 题）</option>`).join('');
    const items = bankFiltered();
    main.innerHTML = `
      <div class="admin-page-head">
        <div><span class="page-kicker">QUESTION BANK</span><h1>题库界面</h1><p>预设答案管理。学生答题页的“填入预设答案 / 一键填入本作业客观题”会优先使用这里的预设答案；未设置时回退到题目自带标准答案。可按作业、状态筛选与搜索，逐题编辑，或从艺测同步开放作业的题目。</p></div>
        <div class="head-actions">
          <button type="button" class="btn btn-primary" data-admin-action="sync-presets">${icon('refresh')} 从艺测同步题库</button>
        </div>
      </div>
      <div class="kpi-grid">
        <div class="kpi"><p class="kpi-label">预设题目</p><p class="kpi-value">${esc(stats.total || 0)}</p><div class="kpi-sub">覆盖 ${esc(stats.homeworks || 0)} 份作业</div></div>
        <div class="kpi"><p class="kpi-label">已设置答案</p><p class="kpi-value">${esc(stats.answered || 0)}</p><div class="kpi-sub">学生一键填入可用</div></div>
        <div class="kpi"><p class="kpi-label">已自定义</p><p class="kpi-value">${esc(stats.customized || 0)}</p><div class="kpi-sub">覆盖题目自带标准答案</div></div>
        <div class="kpi"><p class="kpi-label">待设置</p><p class="kpi-value">${esc(stats.unanswered || 0)}</p><div class="kpi-sub">最近更新 ${esc(fmtDateTime(stats.updated_at, 'short'))}</div></div>
      </div>
      <div class="banner-info" style="margin-bottom:18px">${icon('info')}<div><strong>预设规则：</strong>预设按“作业 + 题目”保存，修改后学生下次打开作业即可生效；同步题库不会覆盖你已自定义的答案。删除预设后，该题会回退到题目自带标准答案（若存在）。</div></div>
      <div class="bank-status-row">
        <div class="bank-status-filter" role="tablist" aria-label="按预设状态筛选">
          <button type="button" class="filter-chip${status === 'all' ? ' is-active' : ''}" role="tab" aria-selected="${status === 'all'}" data-bank-status="all">全部 <span>${statusCounts.all}</span></button>
          <button type="button" class="filter-chip${status === 'custom' ? ' is-active' : ''}" role="tab" aria-selected="${status === 'custom'}" data-bank-status="custom">已自定义 <span>${statusCounts.custom}</span></button>
          <button type="button" class="filter-chip${status === 'standard' ? ' is-active' : ''}" role="tab" aria-selected="${status === 'standard'}" data-bank-status="standard">标准答案 <span>${statusCounts.standard}</span></button>
          <button type="button" class="filter-chip${status === 'unset' ? ' is-active' : ''}" role="tab" aria-selected="${status === 'unset'}" data-bank-status="unset">未设置 <span>${statusCounts.unset}</span></button>
        </div>
        <span class="bank-count" id="bank-count">显示 ${items.length} / ${presets.length} 道预设</span>
      </div>
      <div class="bank-toolbar">
        <label class="sr-only" for="bank-hw-filter">按作业筛选</label>
        <select class="input" id="bank-hw-filter">
          <option value="">全部作业（${esc(homeworks.length)} 份 / ${esc(presets.length)} 题）</option>
          ${options}
        </select>
        <label class="sr-only" for="bank-search">搜索预设题目</label>
        <input class="input" id="bank-search" type="search" value="${esc(state.adminPresetQuery || '')}" placeholder="搜索题干、题目 ID 或作业名" autocomplete="off">
      </div>
      <div id="bank-results">${bankGroupsHtml(items)}</div>`;
    const hwSel = document.getElementById('bank-hw-filter');
    if (hwSel) hwSel.onchange = () => { state.adminPresetFilter = hwSel.value; refreshBankResults(); };
    const search = document.getElementById('bank-search');
    if (search) search.oninput = () => { state.adminPresetQuery = search.value; refreshBankResults(); };
    main.querySelectorAll('[data-bank-status]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.adminPresetStatus = btn.dataset.bankStatus || 'all';
        refreshBankResults();
      });
    });
  }

  function presetOptionHtml(opt, pos, side) {
    const type = (opt && opt.type) || 'text';
    const text = String((opt && opt.text) || '').trim();
    let media = '';
    if (opt && opt.url && (type === 'image' || /\.(jpe?g|png|webp|gif)(\?|$)/i.test(opt.url))) {
      media = `<img class="preset-opt-img" src="${esc(opt.url)}" alt="${esc(text || '选项图片')}" loading="lazy">`;
    } else if (type === 'audio') {
      media = '<span class="tag">音频</span>';
    } else if (type === 'video') {
      media = '<span class="tag">视频</span>';
    }
    return `${media}${text ? `<span class="preset-opt-text">${esc(text)}</span>` : ''}`;
  }

  function presetEditorHtml(q, kind, initial) {
    if (kind === 'single' || kind === 'judge' || kind === 'multi') {
      const options = kind === 'judge'
        ? [{ index: 0, type: 'text', text: '错误' }, { index: 1, type: 'text', text: '正确' }]
        : (q.options || []);
      if (!options.length) return '<p class="muted">题目缺少选项，无法编辑预设答案。</p>';
      const inputType = kind === 'multi' ? 'checkbox' : 'radio';
      const initialArr = Array.isArray(initial) ? initial.map(Number) : [];
      const rows = options.map((opt, pos) => {
        const idx = Number(opt.index !== undefined ? opt.index : pos);
        const checked = inputType === 'checkbox' ? initialArr.includes(idx) : (initialArr.length > 0 && initialArr[0] === idx);
        return `<label class="preset-choice${checked ? ' is-selected' : ''}">
          <input type="${inputType}" name="preset-choice" value="${esc(idx)}"${checked ? ' checked' : ''}>
          <span class="preset-choice-key">${Y.choiceLabel(pos)}</span>
          <span class="preset-choice-content">${presetOptionHtml(opt, pos, 'left')}</span>
        </label>`;
      }).join('');
      const hint = kind === 'multi' ? '可多选；选择后保存。' : '点击选项选择正确答案。';
      return `<div class="preset-options" role="${kind === 'multi' ? 'group' : 'radiogroup'}">${rows}</div><p class="form-hint">${hint}</p>`;
    }
    if (kind === 'gapfilling') {
      const gap = q.gap || {};
      let positions = Array.isArray(gap.positions) ? gap.positions.slice() : [];
      if (!positions.length && initial && typeof initial === 'object' && !Array.isArray(initial)) {
        positions = Object.keys(initial).sort((a, b) => Number(a) - Number(b));
      }
      if (!positions.length) positions = [0, 1];
      return positions.map((p, i) => {
        const val = initial && typeof initial === 'object' && !Array.isArray(initial) && initial[String(p)] !== undefined ? initial[String(p)] : '';
        return `<div class="form-field">
          <label for="preset-gap-${i}">第 ${i + 1} 空${positions.length > 1 ? `（空位 ${esc(p)}）` : ''}</label>
          <input class="input preset-gap" id="preset-gap-${i}" data-key="${esc(p)}" type="text" value="${esc(val)}" autocomplete="off" placeholder="填写该空答案">
        </div>`;
      }).join('');
    }
    if (kind === 'pair') {
      const left = q.options || [];
      const right = q.right || [];
      if (!left.length || !right.length) return '<p class="muted">题目缺少连线项，无法编辑预设答案。</p>';
      const init = initial && typeof initial === 'object' && !Array.isArray(initial) ? initial : {};
      return `<div class="preset-pair-list">${left.map((opt, pos) => {
        const idx = Number(opt.index !== undefined ? opt.index : pos);
        const cur = init[String(idx)];
        const opts = right.map((r, ri) => {
          const ridx = Number(r.index !== undefined ? r.index : ri);
          return `<option value="${ridx}"${cur !== undefined && Number(cur) === ridx ? ' selected' : ''}>${esc((ri + 1) + '. ' + optLabel(r, ri, 'right'))}</option>`;
        }).join('');
        return `<div class="preset-pair-row">
          <div class="preset-pair-left"><span class="pair-key">${Y.choiceLabel(pos)}</span><div class="preset-pair-content">${presetOptionHtml(opt, pos, 'left')}</div></div>
          <span class="preset-pair-arrow" aria-hidden="true">→</span>
          <select class="input preset-pair-select" data-left="${esc(idx)}" aria-label="左侧第 ${pos + 1} 项对应右侧"><option value="">未选择</option>${opts}</select>
        </div>`;
      }).join('')}</div><p class="form-hint">为每个左侧项目选择对应的右侧匹配项。</p>`;
    }
    if (kind === 'dnd') {
      const left = q.options || [];
      const right = q.right || [];
      if (!left.length || !right.length) return '<p class="muted">题目缺少归类项，无法编辑预设答案。</p>';
      const init = initial && typeof initial === 'object' && !Array.isArray(initial) ? initial : {};
      return `<div class="preset-dnd-list">${left.map((opt, pos) => {
        const idx = Number(opt.index !== undefined ? opt.index : pos);
        const cur = Array.isArray(init[String(idx)]) ? init[String(idx)].map(Number) : [];
        const opts = right.map((r, ri) => {
          const ridx = Number(r.index !== undefined ? r.index : ri);
          return `<label class="preset-check-chip"><input type="checkbox" class="preset-dnd-check" data-left="${esc(idx)}" value="${ridx}"${cur.includes(ridx) ? ' checked' : ''}><span>${esc(optLabel(r, ri, 'right'))}</span></label>`;
        }).join('');
        return `<div class="preset-dnd-row">
          <div class="preset-pair-left"><span class="pair-key">${Y.choiceLabel(pos)}</span><div class="preset-pair-content">${presetOptionHtml(opt, pos, 'left')}</div></div>
          <div class="preset-dnd-opts">${opts}</div>
        </div>`;
      }).join('')}</div><p class="form-hint">勾选每个左侧项目应归入的右侧类别（可多选）。</p>`;
    }
    if (kind === 'rhythm') {
      const nodule = (q.rhythm && Array.isArray(q.rhythm.nodule)) ? q.rhythm.nodule : [];
      const shape = nodule.map((bar) => (Array.isArray(bar) ? bar.length : 1));
      if (!shape.length) return '<p class="muted">题目缺少节奏小节信息，无法编辑预设答案。</p>';
      const init = (Array.isArray(initial) && initial.length === shape.length) ? initial : shape.map(() => null);
      return `<div class="preset-rhythm-list">${shape.map((n, bi) => {
        const barInit = Array.isArray(init[bi]) && init[bi].length === n ? init[bi] : Array(n).fill(0);
        const cells = Array.from({ length: n }, (_, ti) => {
          const on = Number(barInit[ti]) === 1;
          return `<button type="button" class="preset-rhythm-cell${on ? ' is-on' : ''}" data-bar="${bi}" data-beat="${ti}" data-on="${on ? 1 : 0}" aria-pressed="${on}" title="点击切换敲击 / 休止">×</button>`;
        }).join('');
        return `<div class="preset-rhythm-bar"><span class="preset-rhythm-label">第 ${bi + 1} 小节</span><div class="preset-rhythm-cells">${cells}</div></div>`;
      }).join('')}</div><p class="form-hint">点击方格切换“敲击 / 休止”，至少保留一个敲击点。</p>`;
    }
    return '<p class="muted">该题型不支持预设答案。</p>';
  }

  function collectPresetAnswer(kind, dialog) {
    const qsa = (sel) => Array.from(dialog.querySelectorAll(sel));
    if (kind === 'single' || kind === 'judge') {
      const el = dialog.querySelector('input[name="preset-choice"]:checked');
      return el ? [Number(el.value)] : null;
    }
    if (kind === 'multi') {
      const vals = qsa('input[name="preset-choice"]:checked').map((el) => Number(el.value)).sort((a, b) => a - b);
      return vals.length ? vals : null;
    }
    if (kind === 'gapfilling') {
      const out = {};
      qsa('.preset-gap').forEach((inp) => {
        const v = String(inp.value || '').trim();
        if (v) out[String(inp.dataset.key)] = v;
      });
      return Object.keys(out).length ? out : null;
    }
    if (kind === 'pair') {
      const out = {};
      qsa('.preset-pair-select').forEach((sel) => {
        if (sel.value !== '') out[String(sel.dataset.left)] = Number(sel.value);
      });
      return Object.keys(out).length ? out : null;
    }
    if (kind === 'dnd') {
      const out = {};
      qsa('.preset-dnd-check:checked').forEach((cb) => {
        const k = String(cb.dataset.left);
        if (!out[k]) out[k] = [];
        out[k].push(Number(cb.value));
      });
      return Object.keys(out).length ? out : null;
    }
    if (kind === 'rhythm') {
      const cells = qsa('.preset-rhythm-cell');
      if (!cells.length) return null;
      const bars = {};
      cells.forEach((c) => {
        const b = Number(c.dataset.bar);
        if (!bars[b]) bars[b] = [];
        bars[b][Number(c.dataset.beat)] = c.dataset.on === '1' ? 1 : 0;
      });
      const out = Object.keys(bars).sort((a, b) => Number(a) - Number(b)).map((k) => bars[k].map((v) => (v === 1 ? 1 : 0)));
      return out.some((bar) => bar.some((v) => v === 1)) ? out : null;
    }
    return null;
  }

  function openPresetDialog(preset, onSaved) {
    const dlg = Y.dialogs.accountDialog;
    const q = preset.question || {};
    const kind = q.answer_kind || preset.q_type || '';
    const initial = preset.answer !== null && preset.answer !== undefined ? preset.answer : preset.standard_answer;
    const images = (q.images || []).slice(0, 3);
    const mediaHtml = images.length
      ? `<div class="preset-question-media">${images.map((src) => `<img src="${esc(src)}" alt="题目图片" loading="lazy">`).join('')}</div>`
      : '';
    dlg.innerHTML = `<div class="modal-card" role="document">
      <div class="modal-head">
        <div><p class="eyebrow">题库预设</p><h2 class="modal-title" id="account-dialog-title">编辑预设答案</h2></div>
        <button type="button" class="icon-btn" data-preset-close aria-label="关闭">${icon('x')}</button>
      </div>
      <div class="preset-summary">
        <span class="tag tag-accent">${esc(preset.subject_name || '作业')}</span>
        <strong>${esc(preset.hw_title || preset.hw_id)}</strong>
        <small>第 ${esc(preset.q_order)} 题 · ${esc(preset.q_type_name || q.type_name || kind)} · ${esc(preset.q_id)}</small>
      </div>
      <p class="preset-question-text">${esc(preset.question_text || q.text || '（无题干）')}</p>
      ${mediaHtml}
      <form id="preset-form" novalidate>
        <div class="preset-editor">${presetEditorHtml(q, kind, initial)}</div>
        <div class="inline-error form-error" id="preset-error" hidden></div>
        <div class="form-actions">
          <button type="button" class="btn btn-secondary" data-preset-close>取消</button>
          <button type="submit" class="btn btn-primary" id="preset-submit">${icon('save')} 保存预设答案</button>
        </div>
      </form>
    </div>`;
    const close = () => {
      dlg.onclick = null;
      dlg.oncancel = null;
      dlg.onclose = null;
      if (dlg.open) dlg.close();
      Y.syncBodyScroll();
    };
    dlg.querySelectorAll('[data-preset-close]').forEach((b) => { b.onclick = close; });
    dlg.onclick = (e) => { if (e.target === dlg) close(); };
    dlg.oncancel = (e) => { e.preventDefault(); close(); };
    dlg.onclose = () => Y.syncBodyScroll();
    if (dlg.open) dlg.close();
    dlg.showModal();
    Y.syncBodyScroll();

    const form = dlg.querySelector('#preset-form');
    const errorEl = dlg.querySelector('#preset-error');
    const submitBtn = dlg.querySelector('#preset-submit');
    const showError = (msg) => {
      errorEl.hidden = false;
      errorEl.innerHTML = `${icon('alert')}<span>${esc(msg)}</span>`;
      errorEl.scrollIntoView({ block: 'nearest' });
    };
    form.addEventListener('change', (e) => {
      const label = e.target.closest && e.target.closest('.preset-choice');
      if (label) {
        const input = label.querySelector('input');
        if (input && input.type === 'radio') {
          dlg.querySelectorAll('.preset-choice').forEach((el) => el.classList.toggle('is-selected', el === label));
        } else {
          label.classList.toggle('is-selected', !!(input && input.checked));
        }
      }
    });
    form.addEventListener('click', (e) => {
      const cell = e.target.closest && e.target.closest('.preset-rhythm-cell');
      if (!cell) return;
      const on = cell.dataset.on !== '1';
      cell.dataset.on = on ? '1' : '0';
      cell.classList.toggle('is-on', on);
      cell.setAttribute('aria-pressed', String(on));
    });
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      errorEl.hidden = true;
      const answer = collectPresetAnswer(kind, dlg);
      if (answer === null) {
        showError(kind === 'multi' ? '请至少选择一个选项。' : '请设置预设答案后再保存。');
        return;
      }
      submitBtn.disabled = true;
      const original = submitBtn.innerHTML;
      submitBtn.innerHTML = '<span class="spinner spinner-sm" aria-hidden="true"></span> 正在保存…';
      try {
        await api(`/api/admin/presets/${preset.id}`, { method: 'PUT', body: { answer } });
        close();
        toast('预设答案已保存，学生下次打开作业即可使用', 'success', 3600);
        if (onSaved) await onSaved();
      } catch (err) {
        submitBtn.disabled = false;
        submitBtn.innerHTML = original;
        if (err.status === 401) {
          close();
          state.admin = null;
          toast('管理员登录已过期，请重新登录', 'error');
          window.dispatchEvent(new HashChangeEvent('hashchange'));
          return;
        }
        showError(err.message || '保存失败，请稍后重试');
      }
    });
  }

  async function syncPresets(btn, reload) {
    if (btn) btn.disabled = true;
    Y.showBlocking('正在同步题库…', '读取已配置账号的开放作业、题目与标准答案，请稍候');
    try {
      const res = await api('/api/admin/presets/sync', { method: 'POST', body: {} });
      Y.hideBlocking();
      const parts = [`同步 ${res.homeworks || 0} 份作业`, `新增 ${res.added || 0} 道`, `更新 ${res.updated || 0} 道`];
      if (res.custom_kept) parts.push(`保留自定义 ${res.custom_kept} 道`);
      if (res.skipped) parts.push(`跳过 ${res.skipped} 道`);
      toast(`题库同步完成：${parts.join('，')}`, 'success', 4800);
      if (Array.isArray(res.warnings) && res.warnings.length) {
        toast(`部分内容未同步：${res.warnings[0]}`, 'error', 5600);
      }
      await reload();
    } catch (err) {
      Y.hideBlocking();
      if (btn) btn.disabled = false;
      if (err.status === 401) {
        state.admin = null;
        toast('管理员登录已过期，请重新登录', 'error');
        window.dispatchEvent(new HashChangeEvent('hashchange'));
        return;
      }
      await Y.alertDialog('同步题库失败', err.message || '请稍后重试');
    }
  }

  async function confirmDeletePreset(preset, reload) {
    const fallback = preset.standard_answer !== null && preset.standard_answer !== undefined
      ? '删除后该题会回退使用题目自带标准答案。'
      : '该题没有题目自带标准答案，删除后学生将无法一键填入这道题。';
    const ok = await Y.confirmDialog({
      title: `删除预设「${preset.hw_title || preset.hw_id} · 第 ${preset.q_order} 题」？`,
      bodyHtml: `<p>将删除这道题的题库预设记录。${fallback}</p><p class="muted">不会影响学生已保存的草稿、已提交记录或艺测平台数据。</p>`,
      confirmText: '删除预设',
      cancelText: '取消',
      danger: true,
    });
    if (!ok) return;
    try {
      await api(`/api/admin/presets/${preset.id}`, { method: 'DELETE' });
      toast('预设已删除', 'success');
      await reload();
    } catch (err) {
      if (err.status === 401) {
        state.admin = null;
        toast('管理员登录已过期，请重新登录', 'error');
        window.dispatchEvent(new HashChangeEvent('hashchange'));
        return;
      }
      await Y.alertDialog('删除预设失败', err.message || '请稍后重试');
    }
  }

  async function confirmResetPreset(preset, reload) {
    const ok = await Y.confirmDialog({
      title: `恢复「第 ${preset.q_order} 题」的题目标准答案？`,
      bodyHtml: '<p>将用题目自带的标准答案覆盖当前自定义的预设答案。</p>',
      confirmText: '恢复标准答案',
      cancelText: '取消',
    });
    if (!ok) return;
    try {
      await api(`/api/admin/presets/${preset.id}/reset`, { method: 'POST', body: {} });
      toast('已恢复题目标准答案', 'success');
      await reload();
    } catch (err) {
      if (err.status === 401) {
        state.admin = null;
        toast('管理员登录已过期，请重新登录', 'error');
        window.dispatchEvent(new HashChangeEvent('hashchange'));
        return;
      }
      await Y.alertDialog('恢复失败', err.message || '请稍后重试');
    }
  }

  // ================= 系统设置 =================
  function paintSettings(ov) {
    const main = document.getElementById('admin-main');
    const stats = ov.stats || {};
    const rec = stats.recordings || { count: 0, bytes: 0 };
    const media = stats.media || { files: 0, bytes: 0, hits: 0 };
    const submissionRows = (ov.recent_submissions || []).map((s) => {
      let score = '—';
      if (s.score_pending) score = '算分中';
      else if (s.total_score !== null && s.total_score !== undefined) {
        score = s.full_score !== null && s.full_score !== undefined ? `${s.total_score} / ${s.full_score}` : String(s.total_score);
      }
      return `<tr>
        <td class="mono">${esc(fmtDateTime(s.submitted_at, 'short'))}</td>
        <td><div class="cell-main"><strong>${esc(s.account_label)}</strong><small>${esc(s.account_login_name)}</small></div></td>
        <td><div class="cell-main"><strong>${esc(s.hw_title || s.hw_id)}</strong><small>${esc(s.hw_id)}</small></div></td>
        <td class="mono">${esc(score)}</td>
      </tr>`;
    }).join('');
    main.innerHTML = `
      <div class="admin-page-head">
        <div><span class="page-kicker">SETTINGS</span><h1>设置</h1><p>修改管理员密码、查看运行概览、媒体缓存与本地数据目录。所有设置立即生效，无需重启服务。</p></div>
      </div>
      ${state.admin && state.admin.must_change_password ? `<div class="banner-warning">${icon('alert')}<span>当前仍在使用初始管理员密码，请尽快修改，避免他人进入后台查看或修改账号配置。</span></div>` : ''}
      <div class="quick-grid" aria-label="管理快捷入口">
        <a class="quick-card" href="#/admin/accounts"><span class="quick-icon">${icon('user')}</span><div><strong>账号管理</strong><small>添加学生账号、测试登录与编辑凭据</small></div>${icon('arrow-right')}</a>
        <a class="quick-card" href="#/admin/questions"><span class="quick-icon">${icon('list')}</span><div><strong>题库界面</strong><small>维护预设答案、筛选搜索与同步题库</small></div>${icon('arrow-right')}</a>
        <a class="quick-card" href="#/admin/recordings"><span class="quick-icon">${icon('mic')}</span><div><strong>录音库页面</strong><small>试听录音、搜索备注与管理本地音频</small></div>${icon('arrow-right')}</a>
      </div>
      <div class="kpi-grid">
        <div class="kpi"><p class="kpi-label">已配置账号</p><p class="kpi-value">${esc(stats.accounts || 0)}</p><div class="kpi-sub">可被前台选号登录</div></div>
        <div class="kpi"><p class="kpi-label">本地录音</p><p class="kpi-value">${esc(rec.count || 0)}</p><div class="kpi-sub">${esc(fmtBytes(rec.bytes || 0))} · 每段独立保存不覆盖</div></div>
        <div class="kpi"><p class="kpi-label">媒体缓存</p><p class="kpi-value">${esc(media.files || 0)}</p><div class="kpi-sub">${esc(fmtBytes(media.bytes || 0))} · 命中 ${esc(media.hits || 0)} 次</div></div>
        <div class="kpi"><p class="kpi-label">累计提交</p><p class="kpi-value">${esc(stats.submissions || 0)}</p><div class="kpi-sub">含重复作答提交</div></div>
      </div>
      <div class="admin-two-col">
        <section class="panel">
          <h2>修改管理员密码</h2>
          <p class="panel-desc">修改后，其他已登录的管理员会话会失效。管理员密码使用 PBKDF2 不可逆哈希保存。</p>
          <form id="admin-password-form" novalidate>
            <div class="form-field"><label for="pw-current">当前密码</label><input id="pw-current" name="current_password" type="password" autocomplete="current-password" required></div>
            <div class="form-field"><label for="pw-new">新密码</label><input id="pw-new" name="new_password" type="password" autocomplete="new-password" required placeholder="至少 6 位"></div>
            <div class="form-field"><label for="pw-confirm">确认新密码</label><input id="pw-confirm" name="confirm_password" type="password" autocomplete="new-password" required></div>
            <div class="inline-error form-error" id="pw-error" hidden></div>
            <div class="form-actions" style="justify-content:flex-start">
              <button type="submit" class="btn btn-primary" id="pw-submit">${icon('lock')} 更新密码</button>
            </div>
          </form>
        </section>
        <section class="panel">
          <h2>媒体缓存</h2>
          <p class="panel-desc">题目图片、音频、视频与乐谱首次访问时从 CDN 下载到本地缓存，之后直接由本机提供，并支持拖动进度（Range）。</p>
          <div class="stat-line"><span>缓存文件</span><strong>${esc(media.files || 0)} 个</strong></div>
          <div class="stat-line"><span>占用空间</span><strong>${esc(fmtBytes(media.bytes || 0))}</strong></div>
          <div class="stat-line"><span>累计命中</span><strong>${esc(media.hits || 0)} 次</strong></div>
          <div class="form-actions" style="justify-content:flex-start;margin-top:16px">
            <button type="button" class="btn btn-secondary" data-admin-action="clear-cache">${icon('trash')} 清理媒体缓存</button>
          </div>
          <p class="form-hint">清理后不会删除账号、录音或提交记录；下次打开作业时会重新下载媒体。</p>
        </section>
      </div>
      <section class="panel" style="margin-top:13px">
        <h2>运行信息</h2>
        <dl class="kv-list kv-grid">
          <div><dt>服务版本</dt><dd>${esc(ov.version || '—')}</dd></div>
          <div><dt>管理员</dt><dd>${esc(state.admin ? state.admin.username : 'admin')}</dd></div>
          <div><dt>数据目录</dt><dd>${esc(ov.data_dir || '—')}</dd></div>
          <div><dt>本地数据库</dt><dd>${esc((ov.data_dir || '') + '/app.db')}</dd></div>
          <div><dt>录音目录</dt><dd>${esc((ov.data_dir || '') + '/recordings')}</dd></div>
          <div><dt>媒体缓存目录</dt><dd>${esc((ov.data_dir || '') + '/cache/media')}</dd></div>
        </dl>
      </section>
      <section class="admin-section" style="margin-top:14px">
        <h2>最近提交</h2>
        <div class="table-wrap">
          <table>
            <thead><tr><th>时间</th><th>账号</th><th>作业</th><th>得分 / 满分</th></tr></thead>
            <tbody>${submissionRows || '<tr><td colspan="4" class="table-empty">还没有提交记录。学生提交作业后会显示在这里。</td></tr>'}</tbody>
          </table>
        </div>
      </section>`;
    const form = document.getElementById('admin-password-form');
    const errorEl = document.getElementById('pw-error');
    const submitBtn = document.getElementById('pw-submit');
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      errorEl.hidden = true;
      const fd = new FormData(form);
      const current = String(fd.get('current_password') || '');
      const next = String(fd.get('new_password') || '');
      const confirm = String(fd.get('confirm_password') || '');
      const showError = (msg, focusSel) => {
        errorEl.hidden = false;
        errorEl.innerHTML = `${icon('alert')}<span>${esc(msg)}</span>`;
        if (focusSel) { const el = document.querySelector(focusSel); if (el) el.focus(); }
      };
      if (!current) { showError('请输入当前密码。', '#pw-current'); return; }
      if (next.length < 6) { showError('新密码至少需要 6 位。', '#pw-new'); return; }
      if (next !== confirm) { showError('两次输入的新密码不一致。', '#pw-confirm'); return; }
      submitBtn.disabled = true;
      const original = submitBtn.innerHTML;
      submitBtn.innerHTML = '<span class="spinner spinner-sm" aria-hidden="true"></span> 正在更新…';
      try {
        await api('/api/admin/password', { method: 'POST', body: { current_password: current, new_password: next } });
        if (state.admin) state.admin.must_change_password = false;
        form.reset();
        toast('管理员密码已更新', 'success');
      } catch (err) {
        if (err.status === 401) {
          state.admin = null;
          toast('管理员登录已过期，请重新登录', 'error');
          window.dispatchEvent(new HashChangeEvent('hashchange'));
          return;
        }
        showError(err.message || '更新失败，请稍后重试');
      } finally {
        submitBtn.disabled = false;
        submitBtn.innerHTML = original;
      }
    });
  }

  async function confirmClearCache(reload) {
    const ok = await Y.confirmDialog({
      title: '清理媒体缓存？',
      bodyHtml: '<p>将删除所有已缓存的题目图片、音频、视频和乐谱文件。下次打开作业时会重新从 CDN 下载。</p><p class="muted">账号、录音与提交记录不会受影响。</p>',
      confirmText: '清理缓存',
      cancelText: '取消',
      danger: true,
    });
    if (!ok) return;
    try {
      await api('/api/admin/cache/clear', { method: 'POST', body: {} });
      toast('媒体缓存已清理', 'success');
      await reload();
    } catch (err) {
      await Y.alertDialog('清理失败', err.message || '请稍后重试');
    }
  }

  Y.Admin = { renderRoute, paintLogin, topbarHtml };
})();
