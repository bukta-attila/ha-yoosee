const AHEAD_S = 60;
const BEHIND_S = 30;
const STALL_S = 5;
const ZV = [86400, 3600, 600, 60];
const ZK = [10, 30, 60, 300, 600, 1800, 3600, 10800];

const pad = n => String(n).padStart(2, '0');
const dkey = d => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const dadd = (d, n) => { const x = new Date(d + 'T12:00:00'); x.setDate(x.getDate() + n); return dkey(x); };
const sec = s => { const [h, m, x] = s.split(':').map(Number); return h * 3600 + m * 60 + x; };
const hms = v => `${pad(Math.floor(v / 3600))}:${pad(Math.floor(v / 60) % 60)}:${pad(Math.floor(v) % 60)}`;
const hm = v => `${pad(Math.floor(v / 3600))}:${pad(Math.floor(v / 60) % 60)}`;
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const ms = v => `${Math.floor(v / 60)}:${pad(Math.floor(v) % 60)}`;
const XMAX = 1800;
const nowSec = () => { const d = new Date(); return d.getHours() * 3600 + d.getMinutes() * 60 + d.getSeconds(); };
const esc = s => String(s).replace(/[&<>"]/g, c => `&#${c.charCodeAt(0)};`);
const addr = a => !a ? 'hidden' : a.endsWith('.local') ? 'mDNS' : /^127\.|^::1$/.test(a) ? 'loopback' : a.includes(':') ? 'IPv6' : /^(10|192\.168|169\.254|172\.(1[6-9]|2\d|3[01])|100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7]))\./.test(a) ? 'private' : 'public';
const cand = x => `${x?.candidateType} ${x?.protocol} ${addr(x?.address)} ${x?.port}`;
const hevc = () => { const MS = window.ManagedMediaSource || window.MediaSource, mime = 'video/mp4; codecs="hvc1.1.6.L153.B0"'; return !!(MS ? MS.isTypeSupported(mime) : document.createElement('video').canPlayType(mime)); };
const icon = n => `<ha-icon icon="mdi:${n}"></ha-icon>`;
const put = (sb, fn) => new Promise((y, n) => { sb.addEventListener('updateend', y, { once: true }); sb.addEventListener('error', n, { once: true }); fn(); });

const CSS = `
:host{display:block;height:100%;--bg:var(--primary-background-color);--fg:var(--primary-text-color);--mu:var(--secondary-text-color);--sf:var(--secondary-background-color);--ln:var(--divider-color);--ac:var(--primary-color);--acf:var(--text-primary-color,#fff);--sh:var(--card-background-color);--bad:var(--error-color)}
.app{height:100%;display:flex;flex-direction:column;background:var(--bg);color:var(--fg);font-family:var(--ha-font-family-body,var(--paper-font-body1_-_font-family,system-ui,sans-serif));position:relative}
button{font:inherit;color:inherit;background:none;border:0;padding:0;cursor:pointer;-webkit-tap-highlight-color:transparent}
button:disabled{cursor:default;opacity:.35}
ha-icon{--mdc-icon-size:22px;display:flex}
.top{display:flex;align-items:center;gap:4px;height:56px;padding:0 4px 0 calc(4px + var(--safe-area-inset-left,0px));flex:none;background:var(--app-header-background-color,var(--bg));color:var(--app-header-text-color,var(--fg));border-bottom:var(--app-header-border-bottom,1px solid var(--ln))}
.top h1{margin:0 0 0 8px;font-size:20px;font-weight:400;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.cams{position:relative;z-index:4;min-width:0;max-width:70%;margin-left:8px}
.cbtn{display:flex;align-items:center;gap:4px;max-width:100%;height:40px;padding:0 6px 0 8px;border-radius:8px;font-size:18px}
.cbtn span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.cbtn ha-icon{flex:none;transition:transform .16s}
.cams.on .cbtn ha-icon{transform:rotate(180deg)}
.cl{position:absolute;left:0;top:calc(100% + 4px);box-sizing:border-box;width:max-content;min-width:max(100%,200px);max-width:min(360px,calc(100vw - 72px));max-height:60vh;overflow:auto;padding:6px;border-radius:14px;background:var(--sh);color:var(--fg);box-shadow:0 0 0 1px var(--ln),0 12px 32px rgba(0,0,0,.3);visibility:hidden;opacity:0;transform:translateY(-6px);transition:opacity .16s,transform .16s cubic-bezier(.2,.8,.2,1),visibility 0s .16s}
.cams.on .cl{visibility:visible;opacity:1;transform:none;transition-delay:0s}
.cl div{display:flex;align-items:center;justify-content:space-between;gap:12px;min-height:44px;box-sizing:border-box;padding:8px 10px 8px 12px;border-radius:9px;font-size:15px;overflow-wrap:anywhere;cursor:pointer;outline:0;user-select:none}
.cl div+div{margin-top:4px}
.cl div:hover,.cl div:focus{background:color-mix(in srgb,var(--fg) 9%,transparent)}
.cl ha-icon{--mdc-icon-size:20px;flex:none;visibility:hidden}
.cl [aria-selected=true]{color:var(--ac);font-weight:500}
.cl [aria-selected=true] ha-icon{visibility:inherit}
.scr{flex:1;overflow-y:auto;overscroll-behavior:contain}
.wrap{display:grid;grid-template-columns:1fr;gap:16px;max-width:900px;margin:0 auto;padding:16px 16px calc(24px + var(--safe-area-inset-bottom,0px))}
.rest{display:flex;flex-direction:column;gap:14px;min-width:0}
.stage{position:relative;aspect-ratio:16/9;overflow:hidden;background:#000;border-radius:12px;user-select:none;-webkit-user-select:none}
.stage:fullscreen{aspect-ratio:auto;border-radius:0}
.stage .post,.stage .box,.stage video,.stage .box>*{position:absolute;inset:0;width:100%;height:100%;object-fit:contain;display:block}
.stage .box{--video-max-height:none}
.stage .hide{visibility:hidden}
.ov{position:absolute;inset:0;z-index:3}
.fd{transition:opacity .45s cubic-bezier(.2,.8,.2,1)}
.stage.idle .fd{opacity:0;pointer-events:none}
.gls{background:rgba(22,22,22,.42);-webkit-backdrop-filter:blur(16px) saturate(1.5);backdrop-filter:blur(16px) saturate(1.5);border:1px solid rgba(255,255,255,.14);color:#f1f1f1}
.tl{position:absolute;top:10px;left:10px;display:flex;gap:6px}
.chp{height:26px;padding:0 10px 0 9px;border-radius:13px;display:inline-flex;align-items:center;gap:6px;font-size:11px;font-weight:600;letter-spacing:.09em;white-space:nowrap;text-transform:uppercase}
.chp.tm{letter-spacing:.01em;font-size:12px;font-weight:500;font-variant-numeric:tabular-nums;text-transform:none}
.chp i{width:6px;height:6px;border-radius:50%;background:var(--bad);animation:lp 2.2s ease-in-out infinite}
@keyframes lp{0%,100%{opacity:1}50%{opacity:.35}}
.ld{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);display:flex;align-items:center;gap:9px;box-sizing:border-box;width:max-content;max-width:calc(100% - 24px);min-height:36px;padding:8px 15px 8px 12px;border-radius:18px;font-size:13px}
.ld ha-icon,.live ha-icon{--mdc-icon-size:16px}
.spin{width:16px;height:16px;border-radius:50%;border:2px solid rgba(255,255,255,.25);border-top-color:#fff;animation:spin .8s linear infinite}
@keyframes spin{to{transform:rotate(360deg)}}
.live{position:absolute;left:50%;bottom:12px;transform:translateX(-50%);height:34px;padding:0 14px 0 11px;border-radius:17px;display:flex;align-items:center;gap:7px;font-size:13px;font-weight:500;white-space:nowrap}
.fsx{display:none;position:absolute;top:16px;right:16px;width:40px;height:40px;border-radius:50%;place-items:center}
.stage:fullscreen .fsx{display:grid}
.flash{position:absolute;inset:0;background:#fff;opacity:0;pointer-events:none;z-index:4}
.flash.go{animation:fl .55s ease-out}
@keyframes fl{0%{opacity:.85}100%{opacity:0}}
.cbar{display:flex;justify-content:space-around;margin-top:-6px}
.cbar button{width:52px;height:52px;border-radius:50%;display:grid;place-items:center;color:var(--ac);transition:transform .2s,background .2s}
.cbar ha-icon{--mdc-icon-size:24px}
.cbar button:active{transform:scale(.9)}
.cbar button.on{background:var(--ac);color:var(--acf)}
.gh{display:flex;align-items:center;justify-content:space-between;gap:10px;margin:4px 0 -2px;font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:var(--mu);font-weight:500}
.daybtn{display:inline-flex;align-items:center;gap:6px;height:34px;padding:0 13px;border-radius:17px;background:var(--sf);color:var(--fg);font-size:13px;text-transform:none;letter-spacing:0}
.daybtn.on{background:var(--ac);color:var(--acf)}
.daybtn ha-icon{--mdc-icon-size:18px}
.zt{position:relative;height:56px;border-radius:10px;background:var(--sf);overflow:hidden;--zw:0}
.zq{position:absolute;inset:0;overflow-x:scroll;overflow-y:hidden;touch-action:pan-x;scrollbar-width:none;overscroll-behavior-x:contain;-webkit-overflow-scrolling:touch;user-select:none;-webkit-user-select:none;cursor:grab}
.zq::-webkit-scrollbar{display:none}
.zq:active{cursor:grabbing}
.zw{display:flex;width:max-content;height:100%}
.zp{flex:none;width:50vw}
.zs{position:relative;flex:none;height:100%;width:calc(24px * var(--zw))}
.zs>.rrbox,.zs>.zk{position:absolute;inset:0}
.zs .zk{pointer-events:none}
.zs .rr{position:absolute;top:20px;bottom:0;background:color-mix(in srgb,var(--fg) 22%,transparent);min-width:2px}
.zs .zk i{position:absolute;bottom:0;width:1px;height:6px;background:var(--mu)}
.zs .zk i.b{height:12px}
.zs .zk .zn{position:absolute;top:4px;transform:translateX(-50%);font-size:10px;color:var(--mu);font-variant-numeric:tabular-nums}
.zc{position:absolute;left:50%;top:0;bottom:0;width:2px;margin-left:-1px;background:var(--ac);box-shadow:0 0 0 1px rgba(0,0,0,.4);pointer-events:none}
.zl{position:absolute;left:50%;top:2px;transform:translateX(-50%);padding:1px 6px;border-radius:6px;background:var(--fg);color:var(--bg);font-size:11px;font-variant-numeric:tabular-nums;z-index:1;pointer-events:none}
.seek{display:flex;justify-content:center;align-items:center;gap:10px}
.seek button{display:inline-flex;align-items:center;justify-content:center;width:46px;height:38px;border-radius:19px;background:var(--sf);color:var(--fg)}
.seek button:active{transform:scale(.94)}
.seek ha-icon{--mdc-icon-size:20px}
.hint{font-size:13px;color:var(--mu);text-align:center;margin:0}
.hint:empty{display:none}

.shade.dcal{background:transparent;display:block;animation:fd .15s}
.dcalbox{position:fixed;width:320px;max-width:calc(100vw - 24px);max-height:76vh;overflow:auto;background:var(--sh);border-radius:16px;padding:14px 16px;display:flex;flex-direction:column;gap:12px;box-shadow:0 12px 44px rgba(0,0,0,.5);animation:pop .16s ease}
@keyframes pop{from{opacity:0;transform:scale(.96)}}
.shade{position:fixed;inset:0;background:rgba(0,0,0,.6);z-index:5;touch-action:none;display:flex;justify-content:center;align-items:flex-end;animation:fd .28s}
.sheet{width:100%;max-width:480px;background:var(--sh);border-radius:24px 24px 0 0;padding:10px 20px calc(22px + var(--safe-area-inset-bottom,0px));display:flex;flex-direction:column;gap:16px;max-height:88%;overflow:auto;touch-action:none;animation:up .36s cubic-bezier(.32,.72,0,1)}
@keyframes fd{from{opacity:0}}
@keyframes up{from{transform:translateY(100%)}}
.grab{width:40px;height:4px;border-radius:2px;background:var(--ln);margin:0 auto}
.sheet h3{margin:0;font-size:18px;font-weight:500;text-align:center}
.pmh{display:flex;align-items:center;justify-content:space-between}
.pmh b{font-weight:500;text-transform:capitalize}
.pmh button{width:40px;height:40px;border-radius:50%;display:grid;place-items:center}
.pcal{display:grid;grid-template-columns:repeat(7,1fr);gap:4px}
.pcal .dn{font-size:11px;color:var(--mu);text-align:center;padding-bottom:4px;text-transform:capitalize}
.pcal button{aspect-ratio:1;border-radius:50%;display:grid;place-items:center;font-variant-numeric:tabular-nums;font-size:15px}
.pcal button.td{color:var(--ac);font-weight:600}
.pcal button.on{background:var(--ac);color:var(--acf)}
.toast{position:fixed;left:50%;bottom:calc(24px + var(--safe-area-inset-bottom,0px));transform:translateX(-50%);background:var(--fg);color:var(--bg);padding:10px 16px;border-radius:20px;font-size:14px;z-index:6;max-width:90%;text-align:center}
.xsel{position:absolute;top:0;bottom:0;background:color-mix(in srgb,var(--ac) 22%,transparent);border-block:2px solid var(--ac);box-sizing:border-box;pointer-events:none;z-index:1}
.xsel .xf{position:absolute;left:0;top:0;bottom:0;background:color-mix(in srgb,var(--ac) 40%,transparent)}
.xh{position:absolute;top:-2px;bottom:-2px;width:14px;background:var(--ac);pointer-events:auto;touch-action:none;cursor:ew-resize;display:grid;place-items:center}
.xh::before{content:"";position:absolute;inset:0 -10px}
.xh::after{content:"";width:2px;height:18px;border-radius:1px;background:var(--acf)}
.xh.a{left:0;border-radius:6px 0 0 6px}
.xh.b{right:0;border-radius:0 6px 6px 0}
.xbar{background:var(--sh);border:1px solid var(--ln);border-radius:14px;padding:12px 12px 12px 16px;animation:dn .28s cubic-bezier(.2,.8,.2,1)}
@keyframes dn{from{opacity:0;transform:translateY(-10px)}}
.xbar .xc{display:flex;align-items:center;gap:12px;min-height:48px}
.xs{position:fixed;left:0;right:0;bottom:0;max-width:480px;margin:0 auto;z-index:5;background:var(--sh);border-radius:20px 20px 0 0;box-shadow:0 -8px 30px rgba(0,0,0,.35);padding:0 20px calc(22px + var(--safe-area-inset-bottom,0px));animation:up .32s cubic-bezier(.2,.8,.2,1)}
.xs.drag{transition:none}
.xs.shut{transition:transform .26s cubic-bezier(.2,.8,.2,1)}
.xg{height:28px;margin:0 -20px 4px;display:grid;place-items:center;touch-action:none;cursor:grab}
.xg i{width:40px;height:5px;border-radius:3px;background:var(--ln)}
.xs .xc{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.xs .xc>.xl,.xs .xc>.xgo{grid-column:1/-1}
.xs .xc.run{display:flex;align-items:center;gap:16px}
.xs .xc.done{grid-template-columns:auto 1fr auto auto;align-items:center}
.app.xo .wrap{padding-bottom:calc(300px + var(--safe-area-inset-bottom,0px))}
.xt{height:56px;padding:0 14px;border-radius:12px;background:var(--sf);display:flex;flex-direction:column;align-items:center;justify-content:center;gap:1px}
.xbar .xt{height:48px;align-items:flex-start}
.xt span{font-size:11px;color:var(--mu)}
.xt b{font-size:19px;font-weight:400;font-variant-numeric:tabular-nums}
.xl{display:flex;gap:6px}
.xs .xl button{flex:1}
.xl button{height:38px;padding:0 14px;border-radius:19px;background:var(--sf);font-size:13px}
.xl button.on,.xgo{background:var(--ac);color:var(--acf)}
.xbar .xl{margin-left:4px}
.xgo{height:48px;padding:0 26px;border-radius:24px;font-size:15px;font-weight:500;display:flex;align-items:center;justify-content:center;gap:8px}
.xbar .xgo{height:44px;margin-left:auto}
.xgo ha-icon{--mdc-icon-size:20px}
.xi{width:44px;height:44px;flex:none;border-radius:50%;background:var(--sf);display:grid;place-items:center}
.xi.bad{color:var(--bad)}
.xi ha-icon{--mdc-icon-size:20px}
.xpw{flex:1;display:flex;flex-direction:column;gap:9px;min-width:0}
.xph{display:flex;justify-content:space-between;font-size:15px;font-variant-numeric:tabular-nums}
.xph span+span{color:var(--mu)}
.xp{height:8px;border-radius:4px;background:var(--sf);overflow:hidden}
.xp i{display:block;height:100%;background:var(--ac);border-radius:4px;transition:width .4s linear}
.xok{width:44px;height:44px;flex:none;border-radius:50%;display:grid;place-items:center;color:var(--success-color,#43a047);background:color-mix(in srgb,var(--success-color,#43a047) 18%,transparent);animation:ok .3s cubic-bezier(.2,.8,.2,1)}
@keyframes ok{from{transform:scale(.6);opacity:0}}
.xinfo{display:flex;flex-direction:column;gap:2px;min-width:0;font-variant-numeric:tabular-nums}
.xbar .xinfo{flex-direction:row;align-items:baseline;gap:10px}
.xinfo b{font-size:16px;font-weight:400;white-space:nowrap}
.xinfo span{font-size:13px;color:var(--mu)}
.xbar .xc.done .xgo{margin-left:0}
.xbar .xc.done .xinfo{margin-right:auto}
.xbar{container-type:inline-size}
@container (max-width:560px){
.xbar .xc{display:grid;grid-template-columns:1fr 1fr}
.xbar .xc.run{display:flex}
.xbar .xc.done{grid-template-columns:auto 1fr auto auto}
.xbar .xc>.xl,.xbar .xc>.xgo{grid-column:1/-1;margin-left:0}
.xbar .xl button{flex:1}
.xbar .xinfo{flex-direction:column;gap:2px}
.xbar .xinfo b{white-space:normal}
}
@media (max-width:600px){.wrap{padding-top:0}.stage{margin:0 -16px;border-radius:0}}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
`;

class YooseePanel extends HTMLElement {
  set hass(h) {
    const first = !this._hass;
    this._hass = h;
    if (this._menu) this._menu.hass = h;
    if (first) this.setup();
  }
  set narrow(n) { this._narrow = n; if (this._menu) this._menu.narrow = n; }
  set panel(p) { }

  t(k) { return this.L?.[k] ?? k; }
  ws(msg) { return this._hass.callWS({ ...msg, entry_id: this.c.entry_id, device_id: this.c.device_id }); }

  note(...a) {
    const s = a.map(x => x?.message || x?.code || x).join(' ').slice(0, 400);
    this._hass.callWS({ type: 'yoosee_cloud/note', text: s, ...(this.c && { entry_id: this.c.entry_id, device_id: this.c.device_id }) }).catch(() => { });
  }

  async lang() {
    const l = (this._hass.locale?.language || this._hass.language || 'en').toLowerCase(), v = new URL(import.meta.url).search;
    for (const x of [l, l.split('-')[0], 'en']) {
      try { const r = await fetch(new URL(`i18n/${x}.json${v}`, import.meta.url)); if (r.ok) return r.json(); } catch (e) { }
    }
    return {};
  }

  async setup() {
    this.L = await this.lang();
    this.fmt = (o, d) => new Intl.DateTimeFormat(this._hass.locale?.language || this._hass.language, o).format(d);
    const t = k => this.t(k);
    const r = this.attachShadow({ mode: 'open' });
    r.innerHTML = `<style>${CSS}</style><div class="app"><div class="top"><span class="mb"></span><h1></h1><div class="cams" hidden><button class="cbtn" id="cbtn" data-a="cams" aria-haspopup="listbox" aria-expanded="false"><span></span>${icon('chevron-down')}</button><div class="cl" role="listbox" aria-labelledby="cbtn"></div></div></div>
      <div class="scr"><div class="wrap"><div class="stage"><img class="post hide" alt=""><div class="box"><video class="lv" playsinline autoplay muted></video><video class="rv hide" playsinline muted></video></div><div class="ov"></div><div class="flash"></div></div>
      <div class="rest"><div class="cbar"></div>
        <div class="gh"><span>${t('playback')}</span><button class="daybtn" data-a="cal"></button></div>
        <div class="zt"><div class="zq"><div class="zw"><i class="zp"></i><div class="zs"><div class="rrbox"></div><div class="zk"></div><div class="xsel" hidden><i class="xf"></i><b class="xh a" data-h="a"></b><b class="xh b" data-h="b"></b></div></div><i class="zp"></i></div></div><i class="zc"></i><span class="zl"></span></div>
        <div class="xbar" hidden><div class="xc"></div></div>
        <div class="seek"><button data-a="seek:-10" aria-label="${t('seek_back')}">${icon('rewind-10')}</button><button class="z" data-a="zoom:-1" aria-label="${t('zoom_out')}">${icon('magnify-minus-outline')}</button><button class="z" data-a="zoom:1" aria-label="${t('zoom_in')}">${icon('magnify-plus-outline')}</button><button data-a="seek:10" aria-label="${t('seek_fwd')}">${icon('fast-forward-10')}</button></div>
        <p class="hint"></p><div class="calin"></div></div></div></div>
      <div class="xs" hidden><div class="xg"><i></i></div><div class="xc"></div></div><div class="sh"></div><div class="toast" hidden></div></div>`;
    const $ = s => r.querySelector(s);
    Object.assign(this, { scr: $('.scr'), h1: $('h1'), csel: $('.cams'), cbtn: $('.cbtn'), cl: $('.cl'), stage: $('.stage'), post: $('.post'), box: $('.box'), lv: $('.lv'), rv: $('.rv'), ov: $('.ov'), rest: $('.rest'), sh: $('.sh'), tst: $('.toast'), cbar: $('.cbar'), daybtn: $('.daybtn'), zt: $('.zt'), zq: $('.zq'), zw: $('.zw'), zs: $('.zs'), rrbox: $('.rrbox'), zk: $('.zk'), zl: $('.zl'), hintEl: $('.hint'), calin: $('.calin'), app: $('.app'), xsel: $('.xsel'), xf: $('.xf'), xbar: $('.xbar'), xs: $('.xs') });
    this.zIn = r.querySelector('[data-a="zoom:1"]');
    this.zOut = r.querySelector('[data-a="zoom:-1"]');
    this.Z = { w: 0, prog: null, f: false, u: false, raf: null, pn: null, t0: null, m: null, kr: null, c: null, st: null };
    this.desktop = window.matchMedia('(any-pointer: fine)').matches; this.zDay = null;
    if (customElements.get('ha-menu-button')) {
      this._menu = document.createElement('ha-menu-button');
      Object.assign(this._menu, { hass: this._hass, narrow: this._narrow });
      $('.mb').append(this._menu);
    }
    r.addEventListener('click', e => this.click(e));
    this.stage.addEventListener('pointerdown', () => this.wake());
    this.csel.addEventListener('keydown', e => this.camKey(e));
    addEventListener('pointerdown', e => { if (!e.composedPath().includes(this.csel)) this.camMenu(false); }, true);
    this.lv.addEventListener('resize', () => { if (this.lv.videoWidth) this.note('live picture', `${this.lv.videoWidth}x${this.lv.videoHeight}`); });
    this.lv.addEventListener('playing', () => { clearTimeout(this.lto); if (!this.liveOk) { this.note('live playing'); this.lto = setTimeout(() => { if (!this.lv.videoWidth) this.note('live view failed: sound only, no picture'); }, 5000); this.liveOk = true; this.tries = 0; this.render(); } });
    const rv = this.rv;
    rv.addEventListener('timeupdate', () => { const p = this.rec; if (!p || p.load) return; p.t = p.b + rv.currentTime; const tm = this.ov.querySelector('.chp.tm'); if (tm) tm.textContent = this.tm(p); });
    rv.addEventListener('waiting', () => { const p = this.rec; if (p && !p.load && !p.done) { p.wait = true; this.render(); } });
    rv.addEventListener('playing', () => { const p = this.rec; if (p?.wait) { p.wait = false; this.render(); } });
    rv.addEventListener('ended', () => { const p = this.rec, s = this.D[p?.day]?.segs || [], i = s.findIndex(x => x[2] === p?.name), n = s[i + 1]; if (n && n[0] - s[i][1] < 5) this.play(n[0], p.day); });
    const mine = s => /yoosee/.test(s || '');
    addEventListener('error', e => { if (mine(e.filename) || mine(e.error?.stack)) this.note('panel error:', e.message); });
    addEventListener('unhandledrejection', e => { if (mine(e.reason?.stack)) this.note('panel error:', e.reason); });
    document.addEventListener('visibilitychange', () => (document.hidden ? this.stopLive() : this.sync()));
    this.zBind();
    this.xBind();
    this.calBind();
    new ResizeObserver(() => this.zResize()).observe(this.scr);
    this.cams = (await this._hass.callWS({ type: 'yoosee_cloud/cameras' })).cameras;
    this.csel.hidden = this.cams.length < 2;
    this.h1.hidden = !this.csel.hidden;
    this.note('panel opened', innerWidth + 'x' + innerHeight, navigator.userAgent);
    const MS = window.ManagedMediaSource || window.MediaSource, v = document.createElement('video');
    const can = c => `${c} ${MS ? MS.isTypeSupported(`video/mp4; codecs="${c}"`) : v.canPlayType(`video/mp4; codecs="${c}"`) || 'no'}`;
    const rtc = new Set(window.RTCRtpReceiver?.getCapabilities?.('video')?.codecs.map(c => c.mimeType.split('/')[1]));
    this.note('browser can play:', MS ? 'mse' : 'video tag', ['hvc1.1.6.L153.B0', 'hev1.1.6.L153.B0', 'avc1.42E01E'].map(can).join(', ') + ', webrtc', [...rtc].join(' ') || 'none');
    this.use(this.cams[0]);
  }

  connectedCallback() { if (this.c) this.sync(); }
  disconnectedCallback() { this.toLive(true); this.stopLive(); clearTimeout(this.X?.pt); }

  use(c) {
    if (!c) return;
    this.toLive(true);
    this.stopLive();
    Object.assign(this, { c, D: {}, dl: {}, first: null, day: dkey(new Date()), liveErr: null, cal: null, tries: 0, zDay: null });
    clearTimeout(this.X?.pt);
    this.X = { open: false, a: 0, b: 0, len: 5, day: null, job: null, file: null, pt: null };
    this.xPoll();
    if (this.Z) this.Z.c = null;
    this.h1.textContent = this.cbtn.firstChild.textContent = c.name;
    this.cl.innerHTML = this.cams.map((x, i) => `<div role="option" tabindex="-1" data-a="cam:${i}" aria-selected="${x === c}">${esc(x.name)}${icon('check')}</div>`).join('');
    this.post.classList.add('hide');
    this.snap();
    this.ws({ type: 'yoosee_cloud/days' }).then(r => { if (this.c === c && r.days?.length) { this.first = [...r.days].sort()[0]; this.render(); } }).catch(() => { });
    this.sync();
  }

  camMenu(on) {
    this.csel.classList.toggle('on', on);
    this.cbtn.setAttribute('aria-expanded', on);
    if (on) this.cl.querySelector('[aria-selected=true]').focus();
  }

  camKey(e) {
    const on = this.csel.classList.contains('on'), o = [...this.cl.children], i = o.indexOf(e.target), k = e.key;
    const n = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: o.length - 1 }[k];
    if (n !== undefined) { if (on) o[clamp(n, 0, o.length - 1)].focus(); else this.camMenu(true); }
    else if (on && i >= 0 && (k === 'Enter' || k === ' ')) e.target.click();
    else if (on && (k === 'Escape' || k === 'Tab')) { this.camMenu(false); this.cbtn.focus(); if (k === 'Tab') return; }
    else return;
    e.preventDefault();
  }

  sync() {
    if (!this.c || !this.isConnected || document.hidden) return;
    if (!this.rec && !this.pc && !this.alt && !this.liveErr) this.live();
    const D = this.D[this.day];
    if (!this.dl[this.day] && (!D || (this.day === dkey(new Date()) && Date.now() - D.at > 60000))) this.load(this.day);
    this.render();
  }

  async load(day) {
    const c = this.c, D = { segs: [], at: Date.now() };
    this.dl[day] = true;
    try {
      D.segs = (await this.ws({ type: 'yoosee_cloud/recordings', date: day })).segs.map(s => { const a = sec(s[0]), b = sec(s[1]); return [a, b > a ? b : 86400, s[2]]; }).sort((a, b) => a[0] - b[0]);
    } catch (e) { if (this.c !== c) return; this.note('recordings failed:', e); D.err = e?.code === 'login_unavailable' ? 'login' : 'load_err'; }
    if (this.c !== c) return;
    this.D[day] = D;
    delete this.dl[day];
    if (this.day === day) { if (day !== dkey(new Date())) this.zDay = null; this.render(); }
  }

  async snap() {
    const c = this.c, ent = c.live_camera;
    if (!ent || !this._hass.states[ent]) return;
    try {
      const r = await this._hass.fetchWithAuth(`/api/camera_proxy/${ent}?t=${Date.now()}`);
      if (!r.ok || this.c !== c) return;
      const old = this.post.src;
      this.post.src = URL.createObjectURL(await r.blob());
      this.post.classList.remove('hide');
      if (old) URL.revokeObjectURL(old);
    } catch (e) { }
  }

  async live() {
    const ent = this.c.live_camera, st = ent && this._hass.states[ent], h = this._hass;
    this.note('live start', st ? st.state : 'no entity');
    if (!st) { this.liveErr = 'no_live'; return this.render(); }
    if (this.c.hls) return this.hlsLive(ent, st);
    if (this.busy) return;
    this.busy = true;
    let conf = null, err = null;
    try { conf = (await h.callWS({ type: 'camera/webrtc/get_client_config', entity_id: ent })).configuration || {}; } catch (e) { err = await this.liveCheck(); }
    this.busy = false;
    if (ent !== this.c.live_camera) return this.sync();
    if (this.pc || this.alt || this.rec || !this.isConnected || document.hidden) return;
    if (err) return this.liveFail('camera not found on the local network', err);
    if (!conf) { this.note('no webrtc, using the stream element'); return this.altLive(ent, st); }
    const pc = this.pc = new RTCPeerConnection(conf), q = [], ms = new MediaStream();
    let sid = null;
    this.liveOk = false;
    pc.addTransceiver('video', { direction: 'recvonly' });
    pc.addTransceiver('audio', { direction: 'recvonly' });
    pc.ontrack = e => { ms.addTrack(e.track); if (this.lv.srcObject !== ms) this.lv.srcObject = ms; this.lv.play().catch(() => { }); };
    const send = c => h.callWS({ type: 'camera/webrtc/candidate', entity_id: ent, session_id: sid, candidate: c }).catch(() => { });
    pc.onicecandidate = e => { if (!e.candidate) return; const c = e.candidate.toJSON(); if (sid) send(c); else q.push(c); };
    pc.onconnectionstatechange = () => { if (pc.connectionState !== 'connecting') this.rtc(pc, pc.connectionState === 'failed' && 'connection failed'); };
    clearTimeout(this.lto);
    this.lto = setTimeout(() => { if (this.pc === pc && !this.liveOk) this.rtc(pc, 'no picture in 20 s'); }, 20000);
    try {
      const off = await pc.createOffer();
      await pc.setLocalDescription(off);
      const un = await h.connection.subscribeMessage(m => {
        if (this.pc !== pc) return;
        if (m.type === 'session') { sid = m.session_id; q.splice(0).forEach(send); }
        else if (m.type === 'answer') pc.setRemoteDescription({ type: 'answer', sdp: m.answer }).then(() => { if (this.pc === pc && pc.getTransceivers()[0].currentDirection === 'inactive') this.rtcErr(pc, 'no video in the answer', ent, st); }).catch(e => this.liveFail(e));
        else if (m.type === 'candidate') pc.addIceCandidate(m.candidate).catch(() => { });
        else if (m.type === 'error') this.rtcErr(pc, m, ent, st);
      }, { type: 'camera/webrtc/offer', entity_id: ent, offer: off.sdp });
      if (this.pc === pc) this.unsub = un; else un();
    } catch (e) { if (this.pc === pc) this.liveFail(e); }
    this.render();
  }

  liveCheck() { return this.ws({ type: 'yoosee_cloud/live_check' }).then(r => r.error, () => null); }

  async rtc(pc, why) {
    const st = pc.connectionState, ice = pc.iceConnectionState, s = [...(await pc.getStats()).values()];
    if (this.pc !== pc) return;
    const of = k => s.filter(x => x.type === k), by = id => s.find(x => x.id === id), ps = of('candidate-pair');
    const p = ps.find(x => x.nominated && x.state === 'succeeded');
    const list = (k, f) => [...new Set(of(k).map(f))].join(', ') || 'none';
    const tried = x => [...new Set(ps.filter(y => y.remoteCandidateId === x.id).map(y => y.state))].join('/') || 'not tried';
    this.note(`webrtc ${st}, ice ${ice},`, p ? `local ${cand(by(p.localCandidateId))}, remote ${cand(by(p.remoteCandidateId))}`
      : `remote: ${list('remote-candidate', x => `${cand(x)} ${tried(x)}`)}, local: ${list('local-candidate', cand)}`);
    if (why) this.liveFail(why);
  }

  async rtcErr(pc, e, ent, st) {
    const c = this.c, r = await this._hass.callWS({ type: 'yoosee_cloud/cameras' }).catch(() => ({ cameras: [] }));
    if (this.pc !== pc) return;
    if (r.cameras.find(x => x.entry_id === c.entry_id && x.device_id === c.device_id)?.codec !== 'hevc') {
      const err = await this.liveCheck();
      if (this.pc === pc) this.liveFail(err ? 'camera not found on the local network' : e, err);
      return;
    }
    this.note('webrtc failed:', e);
    this.hlsLive(ent, st);
  }

  hlsLive(ent, st) {
    if (!hevc()) return this.mseLive();
    this.note('no common video format, using the stream player');
    this.stopLive();
    this.c.hls = true;
    this.altLive(ent, st, true);
  }

  altLive(ent, st, hls) {
    const tag = hls ? 'ha-hls-player' : 'ha-camera-stream';
    let el;
    if (hls || customElements.get(tag)) {
      el = document.createElement(tag);
      Object.assign(el, { hass: this._hass, stateObj: st, muted: !this.un, controls: false }, hls && { entityid: ent, autoPlay: true, playsInline: true });
    } else {
      el = document.createElement('img');
      el.src = `/api/camera_proxy_stream/${ent}?token=${st.attributes.access_token}`;
    }
    this.alt = el;
    this.lv.classList.add('hide');
    this.box.append(el);
    this.liveOk = !hls;
    if (hls) this.hlsWait(el, ent);
    this.render();
  }

  async mseLive() {
    this.note('no common video format, converting to h264');
    this.stopLive();
    const el = this.alt = document.createElement('video'), ac = this.lab = new AbortController();
    Object.assign(el, { muted: !this.un, playsInline: true });
    this.lv.classList.add('hide');
    this.box.append(el);
    this.lto = setTimeout(() => { if (this.alt === el && !this.liveOk) this.liveFail('no converted picture in 20 s'); }, 20000);
    this.render();
    try {
      const { url } = await this.ws({ type: 'yoosee_cloud/clip', name: 'live' });
      const res = await fetch(url, { signal: ac.signal });
      if (!res.ok) throw new Error(`converted live view: http ${res.status}`);
      await this.mse(res, el, ac, 0, () => { this.note('converted live view playing'); this.liveOk = true; this.tries = 0; this.render(); });
      if (this.alt === el) this.liveFail('converted live view ended');
    } catch (e) { if (this.alt === el) this.liveFail(e); }
  }

  hlsWait(el, ent) {
    if (!customElements.get(el.localName)) window.loadCardHelpers?.().then(x => x.createCardElement({ type: 'picture-entity', entity: ent })).catch(() => { });
    const arm = n => { clearTimeout(this.lto); this.lto = setTimeout(() => this.liveFail(`no picture from the stream player in ${n} s, ${el.shadowRoot?.querySelector('ha-alert')?.textContent.trim() || 'no error shown'}`), n * 1000); };
    arm(20);
    el.addEventListener('streams', e => {
      if (this.alt !== el) return;
      this.note('stream player streams: video', e.detail.hasVideo, 'audio', e.detail.hasAudio);
      if (!e.detail.hasVideo && !hevc()) this.liveFail('the stream player cannot show hevc', 'no_codec');
    });
    el.addEventListener('load', () => {
      if (this.alt !== el || this.liveOk) return;
      const v = el.shadowRoot.querySelector('video');
      if (!v?.videoWidth) return this.liveFail('no picture in the stream player', 'no_codec');
      arm(10);
      v.addEventListener('timeupdate', () => { if (this.alt === el) arm(10); });
      this.note('stream player picture', `${v.videoWidth}x${v.videoHeight}`);
      this.liveOk = true;
      this.tries = 0;
      this.render();
    });
  }

  stopLive() {
    const pc = this.pc;
    this.pc = null;
    this.liveOk = false;
    clearTimeout(this.lto);
    if (this.unsub) { try { this.unsub(); } catch (e) { } this.unsub = null; }
    if (this.lab) { this.lab.abort(); this.lab = null; }
    if (pc) pc.close();
    if (this.lv) this.lv.srcObject = null;
    if (this.alt) { this.alt.remove(); this.alt = null; this.lv.classList.remove('hide'); }
  }

  liveFail(why, err) {
    this.note('live failed:', why);
    this.stopLive();
    if (!err && (this.tries = (this.tries || 0) + 1) < 3) { setTimeout(() => this.sync(), 3000); return this.render(); }
    this.liveErr = err || 'live_err';
    this.render();
  }

  abort() {
    if (this.ab) { this.ab.abort(); this.ab = null; }
    if (!this.rv) return;
    this.rv.pause();
    this.rv.removeAttribute('src');
    this.rv.load();
  }

  toLive(quiet) {
    const was = !!this.rec;
    this.abort();
    this.rec = null;
    this.liveErr = null;
    this.rv?.classList.add('hide');
    if (was && this.c) this.ws({ type: 'yoosee_cloud/stop' }).catch(() => { });
    if (!quiet) this.sync();
  }

  async play(t, day = this.day) {
    const D = this.D[day];
    if (!D) return;
    if (this.X.job?.state === 'running') return this.toast(this.t('save_busy'));
    const seg = D.segs.find(s => t >= s[0] && t < s[1]) || D.segs.find(s => s[0] >= t);
    if (!seg) return this.toast(this.t('no_rec_at'));
    this.note('play', day, hms(t));
    const off = Math.max(0, t - seg[0]), rv = this.rv;
    this.stopLive();
    this.abort();
    const rec = this.rec = { name: seg[2], b: seg[0], t: seg[0] + off, day, load: true, pct: 0 };
    rv.muted = !this.un;
    rv.classList.remove('hide');
    this.render();
    const ac = this.ab = new AbortController();
    const ready = () => { if (this.rec !== rec || !rec.load) return; rec.load = false; this.render(); };
    try {
      const { url } = await this.ws({ type: 'yoosee_cloud/clip', name: seg[2], offset: Math.floor(off), h264: !hevc() });
      const res = await fetch(url, { signal: ac.signal });
      if (!res.ok) throw new Error();
      if (await this.mse(res, rv, ac, off, ready)) rec.done = true;
    } catch (e) {
      if (ac.signal.aborted || this.rec !== rec) return;
      this.note('playback failed:', e);
      this.toast(this.t(e?.code === 'no_codec' ? 'no_codec' : 'play_err'), 4000);
      this.toLive();
    }
  }

  async mse(res, v, ac, off, ready) {
    const mime = `video/mp4; codecs="${res.headers.get('X-Codecs') || 'avc1.42E01E'}"`;
    const MS = window.ManagedMediaSource || window.MediaSource, on = { signal: ac.signal }, tag = `${mime}, h264 ${/\/live\?|[?&]h264=/.test(res.url)}`;
    const bad = (...a) => { const t = Date.now(); this.bads = (this.bads || []).filter(x => t - x < 60000); if (ac.signal.aborted || this.bads.length >= 5) return; this.bads.push(t); this.note('player', ...a, tag); };
    const ranges = () => [...Array(v.buffered.length).keys()].map(i => `${v.buffered.start(i).toFixed(1)}-${v.buffered.end(i).toFixed(1)}`).join(' ') || 'none';
    let last = -1, still = 0;
    const tick = setInterval(() => { if (v.paused || v.ended || v.currentTime !== last) { last = v.currentTime; still = 0; } else if (++still === STALL_S) bad(`stalled ${STALL_S} s at`, last.toFixed(1), 'buffered', ranges(), 'ready', v.readyState); }, 1000);
    ac.signal.addEventListener('abort', () => clearInterval(tick));
    v.addEventListener('error', () => bad('video error', v.error?.code, v.error?.message), on);
    const src = x => { const u = URL.createObjectURL(x); ac.signal.addEventListener('abort', () => URL.revokeObjectURL(u)); v.src = u; };
    if (!MS || !MS.isTypeSupported(mime)) {
      if (!v.canPlayType(mime)) throw { code: 'no_codec', message: 'unsupported ' + mime };
      const b = await res.blob();
      if (ac.signal.aborted) return;
      src(b);
      v.addEventListener('loadedmetadata', () => { v.currentTime = off; v.play().catch(() => { }); ready(); }, { once: true });
      return;
    }
    const ms = new MS();
    v.disableRemotePlayback = true;
    src(ms);
    await new Promise(y => ms.addEventListener('sourceopen', y, { once: true }));
    const sb = ms.addSourceBuffer(mime), rd = res.body.getReader();
    sb.addEventListener('error', () => bad('source buffer error, media source', ms.readyState), on);
    let pend = [], len = 0, go = false;
    const flush = async () => {
      if (!len) return;
      const buf = new Uint8Array(len);
      let o = 0;
      for (const p of pend) { buf.set(p, o); o += p.length; }
      pend = []; len = 0;
      await put(sb, () => sb.appendBuffer(buf));
      const st = sb.buffered.length ? sb.buffered.start(0) : 0, end = sb.buffered.length ? sb.buffered.end(sb.buffered.length - 1) : 0;
      if (!go && end > Math.max(off, st) + 1.5) { go = true; v.currentTime = Math.max(off, st); v.play().catch(() => { }); ready(); }
    };
    for (;;) {
      const { done, value } = await rd.read();
      if (ac.signal.aborted) return;
      if (done) break;
      pend.push(value); len += value.length;
      if (len >= 262144 || !go) await flush();
      if (go && sb.buffered.length) {
        const ct = v.currentTime;
        if (ct - sb.buffered.start(0) > BEHIND_S + 10) await put(sb, () => sb.remove(0, ct - BEHIND_S));
        while (sb.buffered.length && sb.buffered.end(sb.buffered.length - 1) - v.currentTime > AHEAD_S) {
          await new Promise(y => setTimeout(y, 500));
          if (ac.signal.aborted) return;
        }
      }
    }
    await flush();
    if (ms.readyState === 'open') ms.endOfStream();
    if (!go && !sb.buffered.length) throw new Error();
    if (!go) { v.currentTime = sb.buffered.start(0); v.play().catch(() => { }); ready(); }
    return true;
  }

  dayLb(day) {
    const T = dkey(new Date());
    if (day === T) return this.t('today');
    if (day === dadd(T, -1)) return this.t('yesterday');
    return this.fmt({ month: 'short', day: 'numeric' }, new Date(day + 'T12:00:00'));
  }

  tm(p) { return `${this.dayLb(p.day)} ${hms(p.t)}`; }

  render() {
    if (!this.c || !this.ov) return;
    const t = k => this.t(k), rec = this.rec, D = this.D[this.day], T = dkey(new Date()), day = this.day;
    const ld = rec ? (rec.load || rec.wait ? t('loading') : '') : !this.liveOk && !this.liveErr ? t('connecting') : '';
    this.stage.classList.toggle('idle', !!this.idle && !ld);
    this.ov.innerHTML = `<div class="tl fd">${rec ? `<span class="chp gls tm">${this.tm(rec)}</span>` : this.liveOk ? `<span class="chp gls"><i></i>${t('live')}</span>` : ''}</div>
      ${ld ? `<div class="ld gls"><span class="spin"></span>${ld}</div>` : ''}
      ${!rec && ['live_err', 'not_local'].includes(this.liveErr) ? `<button class="ld gls" data-a="retry">${icon('refresh')}${t(this.liveErr)}</button>` : ''}
      ${!rec && ['no_live', 'no_codec'].includes(this.liveErr) ? `<div class="ld gls">${t(this.liveErr)}</div>` : ''}
      ${rec ? `<button class="live gls fd" data-a="live">${icon('play')}${t('back_live')}</button>` : ''}
      <button class="fsx gls" data-a="fs" aria-label="${t('exit_fullscreen')}">${icon('fullscreen-exit')}</button>`;
    const xj = this.X.job?.state === 'running';
    this.cbar.innerHTML = `<button data-a="snd" class="${this.un ? 'on' : ''}" aria-label="${t('sound')}" aria-pressed="${!!this.un}">${icon(this.un ? 'volume-high' : 'volume-off')}</button>
      <button data-a="shot" aria-label="${t('snapshot')}">${icon('camera')}</button><button data-a="dl" class="${this.X.open ? 'on' : ''}" aria-label="${t('save_clip')}" aria-expanded="${this.X.open}">${icon(xj && !this.X.open ? 'progress-download' : 'download')}</button><button data-a="fs" aria-label="${t('fullscreen')}">${icon('fullscreen')}</button>`;
    this.daybtn.className = 'daybtn' + (this.cal ? ' on' : '');
    this.daybtn.innerHTML = `${icon('calendar-month')}<span>${day === T ? t('calendar') : esc(this.dayLb(day))}</span>`;
    this.hintEl.textContent = D?.err ? t(D.err) : (D && !D.segs.length ? t('no_rec') : '');
    const cw = this.zq.clientWidth;
    this.zOut.disabled = !!cw && this.Z.w > 0 && this.Z.w <= cw / 24 * 1.01;
    this.zIn.disabled = !!cw && this.Z.w >= cw * 60 * 0.99;
    this.zDraw();
    this.zInit();
    this.xRender();
    const calInner = this.cal ? this.calHtml() : '';
    if (this.desktop) {
      this.calin.innerHTML = '';
      this.sh.innerHTML = this.cal ? `<div class="shade dcal" data-a="close"><div class="dcalbox"><h3 style="margin:0;font-size:15px;font-weight:500;text-align:center">${t('pick_day')}</h3>${calInner}</div></div>` : '';
      if (this.cal) this.posPop();
    } else {
      this.calin.innerHTML = '';
      this.sh.innerHTML = this.cal ? `<div class="shade" data-a="close"><div class="sheet"><div class="grab"></div><h3>${t('pick_day')}</h3>${calInner}</div></div>` : '';
    }
  }

  zpw() { return this.zw.firstElementChild.offsetWidth; }
  zx(x) { return this.zpw() - this.zq.clientWidth / 2 + x / 3600 * this.Z.w; }
  zat(dx = 0) { return clamp((this.zq.scrollLeft + this.zq.clientWidth / 2 + dx - this.zpw()) / this.Z.w * 3600, 0, this.maxT()); }
  maxT(day = this.day) { return day === dkey(new Date()) ? nowSec() : 86399; }
  zCap() { if (!this.Z.w || this.day !== dkey(new Date())) return; const mx = this.zx(this.maxT()); if (this.zq.scrollLeft > mx) this.zq.scrollLeft = mx; }

  zDef() {
    if (this.Z.c != null) return this.Z.c;
    if (this.day === dkey(new Date())) return nowSec();
    const segs = this.D[this.day]?.segs || [];
    return segs.length ? segs[segs.length - 1][1] : 43200;
  }

  zDraw() {
    const segs = this.D[this.day]?.segs || [];
    this.rrbox.innerHTML = segs.map(s => `<i class="rr" style="left:calc(${(s[0] / 3600).toFixed(6)}px * var(--zw));width:calc(${(Math.max(0, s[1] - s[0]) / 3600).toFixed(6)}px * var(--zw))"></i>`).join('');
    this.zTicks(true);
  }

  zTicks(force) {
    const cw = this.zq.clientWidth;
    if (!cw || !this.Z.w) return;
    const a = (this.zq.scrollLeft - this.zpw()) / this.Z.w * 3600, sp = cw / this.Z.w * 3600;
    const lab = ZK.find(k => k / 3600 * this.Z.w >= 64) || 10800, mn = [...ZK].reverse().find(k => k < lab && lab % k === 0 && k / 3600 * this.Z.w >= 8) || lab;
    const from = Math.max(0, Math.floor((a - sp) / lab) * lab), to = Math.min(86400, a + 2 * sp), key = `${this.Z.w}|${this.day}|${from}`;
    if (!force && this.Z.kr === key) return;
    this.Z.kr = key;
    let out = '';
    for (let x = from; x <= to; x += mn) {
      const l = (x / 3600 * this.Z.w).toFixed(1), b = x % lab === 0;
      out += `<i class="${b ? 'b' : ''}" style="left:${l}px"></i>`;
      if (b) out += `<span class="zn" style="left:${l}px">${x >= 86400 ? '24:00' : lab < 60 ? hms(x) : hm(x)}</span>`;
    }
    this.zk.innerHTML = out;
  }

  zGo(x) {
    if (!this.zq.clientWidth || !this.Z.w) return;
    this.zq.scrollLeft = this.zx(x);
    this.Z.prog = this.zq.scrollLeft;
    this.Z.c = x;
    this.zl.textContent = hms(x);
    this.zTicks();
  }

  zSetW(w, x, px) {
    const cw = this.zq.clientWidth;
    if (!cw) return;
    this.Z.w = clamp(w, cw / 24, cw * 60);
    this.zt.style.setProperty('--zw', this.Z.w);
    this.zq.scrollLeft = this.zpw() + x / 3600 * this.Z.w - (px ?? cw / 2);
    this.Z.prog = this.zq.scrollLeft;
    this.Z.c = this.zat();
    this.zl.textContent = hms(this.Z.c);
    this.zTicks(true);
  }

  zInit() {
    if (this.Z.f || this.Z.u || !this.zq.clientWidth) return;
    if (this.zDay === this.day) return;
    if (this.day !== dkey(new Date()) && !this.D[this.day]) return;
    if (!this.Z.w) this.zSetW(this.zq.clientWidth * 6, this.zDef()); else this.zGo(this.zDef());
    this.zDay = this.day;
  }

  zResize() {
    if (!this.c || !this.zq.clientWidth) return;
    if (!this.Z.w) return this.zInit();
    this.zSetW(this.Z.w, this.zat());
  }

  segAt(x) {
    const segs = this.D[this.day]?.segs || [];
    if (!segs.length) return null;
    if (segs.some(s => x >= s[0] && x < s[1])) return x;
    const next = segs.find(s => s[0] >= x), last = segs[segs.length - 1];
    return next ? next[0] : Math.max(last[0], last[1] - 1);
  }

  zPick(x) { const tt = this.segAt(x); if (tt == null) return; this.zGo(tt); this.play(tt, this.day); }
  zSettle() { if (this.Z.f || !this.Z.u) return; this.Z.u = false; this.zPick(this.zat()); }
  zArm() { clearTimeout(this.Z.st); this.Z.st = setTimeout(() => this.zSettle(), 250); }
  zTap(cx) { const r = this.zq.getBoundingClientRect(); this.Z.u = false; clearTimeout(this.Z.st); this.zPick(this.zat(cx - (r.left + r.width / 2))); }

  zStep(dir) {
    const cw = this.zq.clientWidth;
    if (!cw || !this.Z.w) return;
    const v = cw * 3600 / this.Z.w, n = dir > 0 ? ZV.find(x => x < v * 0.95) ?? ZV[ZV.length - 1] : [...ZV].reverse().find(x => x > v * 1.05) ?? ZV[0];
    this.zSetW(cw * 3600 / n, this.zat());
    this.render();
  }

  seekBy(d) {
    if (this.rec) this.play(clamp((this.rec.t || 0) + d, 0, this.maxT(this.rec.day)), this.rec.day);
    else if (this.Z.w) this.zGo(clamp(this.zat() + d, 0, this.maxT()));
  }

  posPop() {
    const box = this.sh.querySelector('.dcalbox');
    if (!box) return;
    const b = this.daybtn.getBoundingClientRect(), vw = innerWidth, vh = innerHeight, gap = 8, m = 12;
    const w = box.offsetWidth, h = box.offsetHeight;
    const below = vh - b.bottom - gap, above = b.top - gap;
    let top = (h <= below || below >= above) ? b.bottom + gap : b.top - gap - h;
    box.style.top = clamp(top, m, vh - h - m) + 'px';
    box.style.left = clamp(b.right - w, m, vw - w - m) + 'px';
  }

  zBind() {
    const zq = this.zq;
    zq.addEventListener('scroll', () => {
      if (this.Z.pn) return;
      this.zCap();
      if (!this.Z.f && Math.abs(zq.scrollLeft - (this.Z.prog ?? -1)) < 1) return;
      this.Z.u = true; this.Z.prog = null;
      if (!this.Z.raf) this.Z.raf = requestAnimationFrame(() => { this.Z.raf = null; if (!this.Z.w) return; const x = this.zat(); this.Z.c = x; this.zl.textContent = hms(x); this.zTicks(); });
      this.zArm();
    }, { passive: true });
    zq.addEventListener('touchstart', e => {
      this.Z.f = true;
      if (e.touches.length === 2) {
        const [a, b] = e.touches, r = zq.getBoundingClientRect(), mx = (a.clientX + b.clientX) / 2 - r.left;
        this.Z.pn = { d: Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY) || 1, w: this.Z.w, x: this.zat(mx - r.width / 2) };
        this.Z.t0 = null; this.Z.u = false; clearTimeout(this.Z.st);
        return;
      }
      const p = e.touches[0];
      this.Z.t0 = { x: p.clientX, y: p.clientY, sl: zq.scrollLeft, n: e.touches.length };
    }, { passive: true });
    zq.addEventListener('touchmove', e => {
      const P = this.Z.pn;
      if (!P || e.touches.length < 2) return;
      const [a, b] = e.touches, r = zq.getBoundingClientRect();
      this.zSetW(P.w * (Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY) || 1) / P.d, P.x, (a.clientX + b.clientX) / 2 - r.left);
    }, { passive: true });
    const zEnd = e => {
      if (this.Z.pn && e.touches.length < 2) { this.Z.pn = null; this.Z.prog = zq.scrollLeft; }
      if (!this.Z.f || e.touches.length) return;
      this.Z.f = false;
      const d = this.Z.t0, p = e.changedTouches[0];
      this.Z.t0 = null;
      if (e.type === 'touchend' && d && d.n === 1 && !this.Z.u && Math.abs(zq.scrollLeft - d.sl) < 1 && Math.hypot(p.clientX - d.x, p.clientY - d.y) < 8) { this.zTap(p.clientX); return; }
      this.zArm();
    };
    zq.addEventListener('touchend', zEnd);
    zq.addEventListener('touchcancel', zEnd);
    zq.addEventListener('pointerdown', e => {
      if (e.pointerType === 'touch' || e.button !== 0) return;
      try { zq.setPointerCapture(e.pointerId); } catch (x) { }
      this.Z.f = true;
      this.Z.m = { id: e.pointerId, x: e.clientX, sl: zq.scrollLeft, m: false };
    });
    zq.addEventListener('pointermove', e => {
      const d = this.Z.m;
      if (!d || e.pointerId !== d.id) return;
      const dx = e.clientX - d.x;
      if (Math.abs(dx) > 4) d.m = true;
      if (d.m) { zq.scrollLeft = d.sl - dx; this.zCap(); }
    });
    const zUp = e => {
      const d = this.Z.m;
      if (!d || e.pointerId !== d.id) return;
      this.Z.m = null; this.Z.f = false;
      if (e.type === 'pointerup' && !d.m) { this.zTap(e.clientX); return; }
      this.zArm();
    };
    zq.addEventListener('pointerup', zUp);
    zq.addEventListener('pointercancel', zUp);
    zq.addEventListener('wheel', e => {
      if (!e.ctrlKey || !this.Z.w) return;
      e.preventDefault();
      const r = zq.getBoundingClientRect(), x = e.clientX - r.left;
      this.zSetW(this.Z.w * Math.exp(-e.deltaY * 0.01), this.zat(x - r.width / 2), x);
      this.render();
    }, { passive: false });
  }

  calHtml() {
    const T = dkey(new Date()), first = this.first || dadd(T, -14), m = this.cal, d0 = new Date(m + '-01T12:00:00');
    const nd = new Date(d0.getFullYear(), d0.getMonth() + 1, 0).getDate(), off = (d0.getDay() + 6) % 7;
    let c = [...Array(7)].map((_, i) => `<span class="dn">${this.fmt({ weekday: 'narrow' }, new Date(2024, 0, 1 + i))}</span>`).join('') + '<span></span>'.repeat(off);
    for (let d = 1; d <= nd; d++) { const k = `${m}-${pad(d)}`; c += `<button class="${k === T ? 'td' : ''} ${k === this.day ? 'on' : ''}" data-a="day:${k}" ${k >= first && k <= T ? '' : 'disabled'}>${d}</button>`; }
    return `<div class="pmh"><button data-a="m:-1" ${m <= first.slice(0, 7) ? 'disabled' : ''} aria-label="${this.t('prev_month')}">${icon('chevron-left')}</button><b>${esc(this.fmt({ month: 'long', year: 'numeric' }, d0))}</b><button data-a="m:1" ${m >= T.slice(0, 7) ? 'disabled' : ''} aria-label="${this.t('next_month')}">${icon('chevron-right')}</button></div><div class="pcal">${c}</div>`;
  }

  click(e) {
    const el = e.target.closest('[data-a]');
    if (!el) return;
    if (el.classList.contains('shade') && e.target !== el) return;
    const [a, v] = el.dataset.a.split(/:(.*)/);
    if (a === 'cams') return this.camMenu(!this.csel.classList.contains('on'));
    if (a === 'cam') { this.camMenu(false); this.cbtn.focus(); if (this.cams[v] !== this.c) this.use(this.cams[v]); return; }
    if (a === 'snd') {
      this.un = !this.un;
      this.lv.muted = this.rv.muted = !this.un;
      if (this.alt) this.alt.muted = !this.un;
      if (this.un) this.lv.play().catch(() => { });
      return this.render();
    }
    if (a === 'shot') return this.shot();
    if (a === 'fs') return this.fs();
    if (a === 'live') return this.toLive();
    if (a === 'retry') { this.liveErr = null; this.tries = 0; return this.sync(); }
    if (a === 'seek') return this.seekBy(+v);
    if (a === 'zoom') return this.zStep(+v);
    if (a === 'cal') { this.cal = this.cal ? null : this.day.slice(0, 7); return this.render(); }
    if (a === 'close') { this.cal = null; return this.render(); }
    if (a === 'm') { const d = new Date(this.cal + '-15T12:00:00'); d.setMonth(d.getMonth() + +v); this.cal = dkey(d).slice(0, 7); return this.render(); }
    if (a === 'day') { this.day = v; this.cal = null; this.Z.c = null; this.zDay = null; return this.sync(); }
    if (a === 'dl') return this.X.open ? this.xClose() : this.xOpen();
    if (a === 'xset') return this.xSet(v, this.rec && this.rec.day === this.X.day ? this.rec.t : this.zat());
    if (a === 'xlen') return this.xLen(+v);
    if (a === 'xgo') return this.xGo();
    if (a === 'xdel') return this.xDel();
    if (a === 'xplay') return this.xPlay();
    if (a === 'xsave') return this.xSave();
  }

  xOpen() {
    const X = this.X;
    X.open = true;
    if (!X.job) {
      const n = X.len || 5, mx = this.maxT();
      X.day = this.day;
      X.a = Math.floor(this.rec && this.rec.day === this.day ? this.rec.t : this.zat());
      X.b = Math.min(X.a + n * 60, mx);
      X.a = Math.max(0, Math.min(X.a, X.b - n * 60));
      X.len = n;
    }
    this.xs.classList.remove('shut', 'drag');
    this.xs.style.transform = '';
    this.render();
  }

  xClose() {
    const X = this.X;
    if (!X.open) return;
    if (this.desktop || this.xs.hidden || matchMedia('(prefers-reduced-motion: reduce)').matches) { X.open = false; return this.render(); }
    this.xs.classList.remove('drag');
    this.xs.classList.add('shut');
    this.xs.style.transform = 'translateY(100%)';
    setTimeout(() => { X.open = false; this.xs.classList.remove('shut'); this.xs.style.transform = ''; this.render(); }, 260);
  }

  xSet(h, x) {
    const X = this.X, mx = this.maxT(X.day);
    x = Math.floor(x);
    if (h === 'a') { X.a = clamp(x, Math.max(0, X.b - XMAX), X.b - 1); }
    else { X.b = clamp(x, X.a + 1, Math.min(mx, X.a + XMAX)); }
    X.len = [1, 5, 10].find(n => n * 60 === X.b - X.a) || null;
    this.xRender();
  }

  xLen(n) {
    const X = this.X;
    X.b = Math.min(X.a + n * 60, this.maxT(X.day));
    X.a = Math.max(0, X.b - n * 60);
    X.len = n;
    this.xRender();
  }

  async xGo() {
    const X = this.X;
    try {
      X.job = (await this.ws({ type: 'yoosee_cloud/export', date: X.day, start: X.a, seconds: X.b - X.a })).job;
    } catch (e) { this.note('save failed:', e); return this.toast(this.t('save_err'), 4000); }
    this.note('save', X.day, hms(X.a), X.b - X.a, 's');
    if (this.rec) this.toLive();
    this.render();
    this.xPoll(1000);
  }

  async xPoll(wait = 0) {
    const X = this.X, c = this.c;
    clearTimeout(X.pt);
    if (wait) { X.pt = setTimeout(() => this.xPoll(), wait); return; }
    let j = null;
    try { j = (await this.ws({ type: 'yoosee_cloud/export_status' })).job; } catch (e) { return; }
    if (this.c !== c || this.X !== X) return;
    const was = X.job?.state;
    X.job = j;
    if (j?.state === 'error') {
      X.job = null;
      this.toast(this.t('save_err'), 4000);
      this.ws({ type: 'yoosee_cloud/export_delete' }).catch(() => { });
    }
    if (j && j.state !== 'error' && !X.day) { X.day = j.start.slice(0, 10); X.a = sec(j.start.slice(11, 19)); X.b = X.a + j.seconds; }
    if (j?.state === 'done' && was !== 'done') this.xFetch(j);
    if (j?.state === 'running') X.pt = setTimeout(() => this.xPoll(), 1000);
    this.render();
  }

  xName(j) { return `${this.c.name} ${j.start.slice(0, 10)} ${j.start.slice(11, 16).replace(':', '.')}.mp4`; }

  async xFetch(j) {
    const X = this.X;
    X.file = null;
    if (this.desktop || !navigator.canShare || !j.url) return;
    try {
      const r = await fetch(j.url);
      if (!r.ok) return;
      const f = new File([await r.blob()], this.xName(j), { type: 'video/mp4' });
      if (this.X === X && X.job?.id === j.id && navigator.canShare({ files: [f] })) { X.file = f; this.xRender(); }
    } catch (e) { }
  }

  async xSave() {
    const X = this.X, j = X.job;
    if (!j) return;
    if (X.file) { try { await navigator.share({ files: [X.file] }); return; } catch (e) { if (e?.name === 'AbortError') return; } }
    let url = null;
    try { url = (await this.ws({ type: 'yoosee_cloud/export_status' })).job?.url; } catch (e) { }
    if (!url) return this.toast(this.t('save_err'), 4000);
    const a = document.createElement('a');
    a.href = url; a.download = this.xName(j);
    document.body.append(a); a.click(); a.remove();
  }

  async xDel() {
    const X = this.X, run = X.job?.state === 'running';
    clearTimeout(X.pt);
    X.job = null; X.file = null;
    await this.ws({ type: 'yoosee_cloud/export_delete' }).catch(() => { });
    if (run) return this.render();
    this.xClose();
  }

  async xPlay() {
    const X = this.X;
    if (!this.D[X.day]) await this.load(X.day);
    if (this.day !== X.day) { this.day = X.day; this.zDay = null; }
    this.zGo(X.a);
    this.play(X.a, X.day);
  }

  xHtml() {
    const t = k => this.t(k), X = this.X, j = X.job;
    if (j?.state === 'running') {
      const pct = j.seconds ? Math.min(100, j.done / j.seconds * 100) : 0;
      return ['run', `<div class="xpw"><div class="xph"><span>${t('saving')}</span><span>${ms(j.done)} / ${ms(j.seconds)}</span></div><div class="xp" role="progressbar" aria-label="${t('saving')}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(pct)}"><i style="width:${pct.toFixed(1)}%"></i></div></div>
        <button class="xi bad" data-a="xdel" aria-label="${t('cancel')}">${icon('close')}</button>`];
    }
    if (j?.state === 'done') {
      const mb = j.size / 1048576, len = j.seconds % 60 ? ms(j.seconds) : `${j.seconds / 60} ${t('min')}`;
      const wait = !this.desktop && navigator.canShare && !X.file;
      return ['done', `<div class="xok">${icon('check')}</div><div class="xinfo"><b>${j.start.slice(11, 16)} · ${len}</b><span>${mb < 10 ? mb.toFixed(1) : Math.round(mb)} MB</span></div>
        <button class="xi" data-a="xplay" aria-label="${t('play_clip')}">${icon('play')}</button><button class="xi bad" data-a="xdel" aria-label="${t('delete')}">${icon('delete-outline')}</button>
        <button class="xgo" data-a="xsave" ${wait ? 'disabled' : ''}>${wait ? '<span class="spin"></span>' : icon(this.desktop ? 'download' : 'export-variant')}${t(this.desktop ? 'download' : 'save_phone')}</button>`];
    }
    return ['sel', `<button class="xt" data-a="xset:a"><span>${t('clip_start')}</span><b>${hms(X.a)}</b></button><button class="xt" data-a="xset:b"><span>${t('clip_end')}</span><b>${hms(X.b)}</b></button>
      <div class="xl">${[1, 5, 10].map(n => `<button data-a="xlen:${n}" class="${X.len === n ? 'on' : ''}" aria-pressed="${X.len === n}">${n} ${t('min')}</button>`).join('')}</div>
      <button class="xgo" data-a="xgo">${t('save')}</button>`];
  }

  xRender() {
    const X = this.X;
    if (!X || !this.xs) return;
    const j = X.job, show = X.open && X.day === this.day && j?.state !== 'done';
    this.xsel.hidden = !show;
    if (show) {
      this.xsel.style.left = `calc(${(X.a / 3600).toFixed(6)}px * var(--zw))`;
      this.xsel.style.width = `calc(${((X.b - X.a) / 3600).toFixed(6)}px * var(--zw))`;
      this.xf.style.width = j?.state === 'running' && j.seconds ? `${Math.min(100, j.done / j.seconds * 100)}%` : '0';
    }
    const box = this.desktop ? this.xbar : this.xs, other = this.desktop ? this.xs : this.xbar;
    other.hidden = true;
    this.app.classList.toggle('xo', X.open && !this.desktop);
    if (!X.open) { box.hidden = true; return; }
    const [k, html] = this.xHtml(), xc = box.querySelector('.xc');
    xc.className = 'xc ' + k;
    if (xc._h !== html) { xc.innerHTML = html; xc._h = html; }
    box.hidden = false;
  }

  xBind() {
    let d = null;
    this.xsel.addEventListener('pointerdown', e => {
      const h = e.target.closest('.xh');
      if (!h) return;
      e.stopPropagation();
      try { h.setPointerCapture(e.pointerId); } catch (x) { }
      d = { id: e.pointerId, x: e.clientX, h: h.dataset.h, v: this.X[h.dataset.h] };
    });
    this.xsel.addEventListener('pointermove', e => {
      if (!d || e.pointerId !== d.id || !this.Z.w) return;
      this.xSet(d.h, d.v + (e.clientX - d.x) / this.Z.w * 3600);
    });
    const up = e => { if (d && e.pointerId === d.id) d = null; };
    this.xsel.addEventListener('pointerup', up);
    this.xsel.addEventListener('pointercancel', up);
    this.xsel.addEventListener('touchstart', e => { if (e.target.closest('.xh')) e.stopPropagation(); }, { passive: true });
    const g = this.xs.querySelector('.xg'), xs = this.xs;
    let s = null;
    g.addEventListener('pointerdown', e => {
      try { g.setPointerCapture(e.pointerId); } catch (x) { }
      s = { id: e.pointerId, y: e.clientY, dy: 0 };
      xs.classList.add('drag');
    });
    g.addEventListener('pointermove', e => {
      if (!s || e.pointerId !== s.id) return;
      s.dy = Math.max(0, e.clientY - s.y);
      xs.style.transform = `translateY(${s.dy}px)`;
    });
    const end = e => {
      if (!s || e.pointerId !== s.id) return;
      const dy = s.dy;
      s = null;
      xs.classList.remove('drag');
      if (dy > 70) return this.xClose();
      xs.classList.add('shut');
      xs.style.transform = '';
      setTimeout(() => xs.classList.remove('shut'), 260);
    };
    g.addEventListener('pointerup', end);
    g.addEventListener('pointercancel', end);
  }

  calBind() {
    const sh = this.sh;
    let s = null, moved = false;
    sh.addEventListener('pointerdown', e => {
      const el = sh.querySelector('.sheet');
      moved = false;
      if (el) s = { id: e.pointerId, y: e.clientY, top: el.scrollTop, dy: 0, el };
    });
    sh.addEventListener('pointermove', e => {
      if (!s || e.pointerId !== s.id) return;
      const st = s.top - (e.clientY - s.y);
      if (Math.abs(e.clientY - s.y) > 8) moved = true;
      s.el.scrollTop = Math.max(0, st);
      s.dy = Math.max(0, -st);
      s.el.style.transition = 'none';
      s.el.style.transform = `translateY(${s.dy}px)`;
    });
    const end = e => {
      if (!s || e.pointerId !== s.id) return;
      const { el, dy } = s;
      s = null;
      el.style.transition = 'transform .26s cubic-bezier(.2,.8,.2,1)';
      if (dy <= 70) { el.style.transform = ''; return; }
      el.style.transform = 'translateY(100%)';
      el.parentNode.style.transition = 'opacity .26s';
      el.parentNode.style.opacity = '0';
      setTimeout(() => { this.cal = null; this.render(); }, 260);
    };
    sh.addEventListener('pointerup', end);
    sh.addEventListener('pointercancel', end);
    sh.addEventListener('click', e => { if (moved) e.stopPropagation(); }, true);
  }

  wake() {
    this.idle = false;
    this.stage.classList.remove('idle');
    clearTimeout(this.it);
    this.it = setTimeout(() => { this.idle = true; this.render(); }, 3500);
  }

  async shot() {
    const v = this.rec ? this.rv : this.alt ? null : this.lv;
    let blob = null;
    try {
      if (v?.videoWidth) {
        const c = document.createElement('canvas');
        c.width = v.videoWidth; c.height = v.videoHeight;
        c.getContext('2d').drawImage(v, 0, 0);
        blob = await new Promise(y => c.toBlob(y, 'image/jpeg', 0.92));
      } else {
        const r = await this._hass.fetchWithAuth(`/api/camera_proxy/${this.c.live_camera}?t=${Date.now()}`);
        if (r.ok) blob = await r.blob();
      }
    } catch (e) { }
    if (!blob) return this.toast(this.t('snap_err'));
    const fl = this.shadowRoot.querySelector('.flash');
    fl.classList.remove('go'); void fl.offsetWidth; fl.classList.add('go');
    const d = new Date(), name = `${this.c.name}-${dkey(d)}-${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}.jpg`.replace(/[\\/:*?"<>|\s]+/g, '_');
    const file = new File([blob], name, { type: 'image/jpeg' });
    if (navigator.canShare?.({ files: [file] })) { try { await navigator.share({ files: [file] }); return; } catch (e) { if (e?.name === 'AbortError') return; } }
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob); a.download = name;
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 4000);
    this.toast(this.t('snap_ok'));
  }

  fs() {
    const v = this.rec ? this.rv : this.lv;
    if (document.fullscreenElement) return document.exitFullscreen();
    if (this.stage.requestFullscreen) this.stage.requestFullscreen().then(() => screen.orientation?.lock?.('landscape').catch(() => { })).catch(() => v.webkitEnterFullscreen?.());
    else v.webkitEnterFullscreen?.();
  }

  toast(s, ms = 2500) {
    this.tst.textContent = s;
    this.tst.hidden = false;
    clearTimeout(this.tt);
    this.tt = setTimeout(() => { this.tst.hidden = true; }, ms);
  }
}

if (customElements.get('yoosee-cloud-panel') && sessionStorage.yooseePanel !== import.meta.url) {
  sessionStorage.yooseePanel = import.meta.url;
  location.reload();
} else {
  customElements.define('yoosee-cloud-panel', YooseePanel);
}
