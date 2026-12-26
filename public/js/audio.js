/* 统一的音频播放器：真实媒体事件驱动，支持播放/暂停、拖动进度、失败重试。 */
(function () {
  'use strict';

  const players = new Set();

  function fmtTime(sec) {
    if (!isFinite(sec) || sec < 0) return '0:00';
    const s = Math.floor(sec);
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
  }

  function iconSvg(name) {
    return `<svg class="icon" aria-hidden="true"><use href="#i-${name}"></use></svg>`;
  }

  class AudioPlayer {
    constructor(el) {
      this.el = el;
      this.src = el.dataset.audioSrc || '';
      this.playBtn = el.querySelector('.ap-play');
      this.seek = el.querySelector('.ap-seek');
      this.timeEl = el.querySelector('.ap-time');
      this.stateEl = el.querySelector('.ap-state');
      this.audio = new Audio();
      this.audio.preload = 'metadata';
      this.audio.src = this.src;
      this.duration = 0;
      this.dragging = false;
      this.error = false;
      this.bind();
      players.add(this);
    }

    bind() {
      if (!this.src) {
        this.setState('error', '没有音频地址');
        return;
      }
      this.playBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        this.toggle();
      });
      this.seek.addEventListener('input', (e) => {
        e.stopPropagation();
        this.dragging = true;
        const frac = Number(this.seek.value) / 1000;
        if (isFinite(this.duration) && this.duration > 0) {
          const t = frac * this.duration;
          this.timeEl.textContent = `${fmtTime(t)} / ${fmtTime(this.duration)}`;
        }
      });
      const commitSeek = (e) => {
        e.stopPropagation();
        this.dragging = false;
        const frac = Number(this.seek.value) / 1000;
        if (isFinite(this.duration) && this.duration > 0) {
          try { this.audio.currentTime = frac * this.duration; } catch (_) {}
        }
      };
      this.seek.addEventListener('change', commitSeek);
      this.audio.addEventListener('loadedmetadata', () => {
        this.duration = this.audio.duration;
        if (isFinite(this.duration) && this.duration > 0) {
          this.seek.disabled = false;
          this.timeEl.textContent = `0:00 / ${fmtTime(this.duration)}`;
        }
        if (!this.audio.paused) this.setState('playing', '播放中');
      });
      this.audio.addEventListener('durationchange', () => {
        this.duration = this.audio.duration;
        if (isFinite(this.duration) && this.duration > 0) {
          this.seek.disabled = false;
          this.timeEl.textContent = `${fmtTime(this.audio.currentTime)} / ${fmtTime(this.duration)}`;
        }
      });
      this.audio.addEventListener('timeupdate', () => {
        if (!this.dragging) {
          const cur = this.audio.currentTime || 0;
          const dur = isFinite(this.duration) && this.duration > 0 ? this.duration : 0;
          if (dur) {
            this.seek.value = String(Math.round((cur / dur) * 1000));
            this.timeEl.textContent = `${fmtTime(cur)} / ${fmtTime(dur)}`;
          } else {
            this.timeEl.textContent = fmtTime(cur);
          }
        }
      });
      this.audio.addEventListener('play', () => {
        stopOthers(this);
        this.el.classList.add('is-playing');
        this.el.classList.remove('is-error');
        this.error = false;
        this.playBtn.innerHTML = iconSvg('pause');
        this.playBtn.setAttribute('aria-label', '暂停音频');
      });
      this.audio.addEventListener('playing', () => {
        this.setState('playing', '播放中');
      });
      this.audio.addEventListener('waiting', () => {
        if (!this.audio.paused) this.setState('loading', '缓冲中…');
      });
      this.audio.addEventListener('pause', () => {
        this.el.classList.remove('is-playing');
        this.playBtn.innerHTML = iconSvg('play');
        this.playBtn.setAttribute('aria-label', '播放音频');
        if (!this.error && !this.audio.ended) this.setState('paused', '已暂停');
      });
      this.audio.addEventListener('ended', () => {
        this.el.classList.remove('is-playing');
        this.playBtn.innerHTML = iconSvg('play');
        this.playBtn.setAttribute('aria-label', '重新播放');
        this.seek.value = '0';
        this.setState('idle', '播放完毕');
      });
      this.audio.addEventListener('error', () => {
        this.error = true;
        this.el.classList.remove('is-playing');
        this.el.classList.add('is-error');
        this.playBtn.innerHTML = iconSvg('play');
        this.playBtn.setAttribute('aria-label', '重试播放');
        this.setState('error', '加载失败，点击重试');
      });
    }

    setState(kind, text) {
      if (this.stateEl) this.stateEl.textContent = text;
      if (this.el) this.el.dataset.state = kind;
    }

    async toggle() {
      if (this.error) {
        this.error = false;
        this.el.classList.remove('is-error');
        this.audio.load();
      }
      if (this.audio.paused) {
        try {
          await this.audio.play();
        } catch (err) {
          // 用户手势外或媒体错误；错误事件会更新 UI，这里只做兜底提示
          if (!this.error) {
            this.error = true;
            this.el.classList.add('is-error');
            this.setState('error', '无法播放，点击重试');
          }
        }
      } else {
        this.audio.pause();
      }
    }

    destroy() {
      try { this.audio.pause(); } catch (_) {}
      this.audio.removeAttribute('src');
      try { this.audio.load(); } catch (_) {}
      players.delete(this);
    }
  }

  function stopOthers(current) {
    for (const p of players) {
      if (p !== current) {
        try { p.audio.pause(); } catch (_) {}
      }
    }
  }

  function prune() {
    for (const p of Array.from(players)) {
      if (!p.el.isConnected) p.destroy();
    }
  }

  function init(root) {
    prune();
    const scope = root || document;
    scope.querySelectorAll('[data-audio-player]:not([data-audio-ready])').forEach((el) => {
      el.dataset.audioReady = '1';
      try {
        new AudioPlayer(el);
      } catch (err) {
        console.error('audio player init failed', err);
      }
    });
  }

  function stopAll() {
    for (const p of players) {
      try { p.audio.pause(); } catch (_) {}
    }
  }

  window.YiceAudio = { init, stopAll, fmtTime };
})();
