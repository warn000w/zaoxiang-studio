// 新整合面板截图自检（无头 Edge，不弹窗口；截图只用于布局/视觉核对，不展示用户图库图）
const { spawn } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');
const PORTAL = 'http://127.0.0.1:8000';
const CDP_PORT = 9337;
const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const OUT = 'D:\\ZaoXiang\\docs\\ui-check';
const MOSS_SFT = 'moss_image_sft_int8_convrot.safetensors';
const H3 = 'minimax_h3_image_pruned_int8_convrot.safetensors';
const sleep = ms => new Promise(r => setTimeout(r, ms));
async function api(p, opt) { const r = await fetch(PORTAL + p, opt); return r.json(); }

class CDP {
  constructor(ws) {
    this.ws = ws; this.id = 0; this.pending = new Map();
    ws.addEventListener('message', ev => {
      const m = JSON.parse(ev.data);
      if (m.id && this.pending.has(m.id)) {
        const { resolve, reject } = this.pending.get(m.id);
        this.pending.delete(m.id);
        m.error ? reject(new Error(JSON.stringify(m.error))) : resolve(m.result);
      }
    });
  }
  send(method, params = {}) {
    const id = ++this.id;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
      setTimeout(() => { if (this.pending.has(id)) { this.pending.delete(id); reject(new Error(method + ' timeout')); } }, 30000);
    });
  }
  async eval(expression) {
    const r = await this.send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
    if (r.exceptionDetails) throw new Error(JSON.stringify(r.exceptionDetails.exception));
    return r.result.value;
  }
  async waitEval(expression, timeoutMs = 20000) {
    const t0 = Date.now();
    while (Date.now() - t0 < timeoutMs) {
      try { if (await this.eval(expression)) return true; } catch (e) {}
      await sleep(350);
    }
    return false;
  }
}

async function main() {
  fs.mkdirSync(OUT, { recursive: true });
  const orig = await api('/api/mode');
  const origU = orig.unet, origL = orig.loras || [];
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'zx_uishot_'));
  const edge = spawn(EDGE, ['--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
    '--remote-debugging-port=' + CDP_PORT, '--remote-allow-origins=*', '--user-data-dir=' + profile, 'about:blank'], { stdio: 'ignore' });
  let target;
  for (let i = 0; i < 40 && !target; i++) {
    await sleep(400);
    try { target = (await (await fetch('http://127.0.0.1:' + CDP_PORT + '/json/list')).json()).find(x => x.type === 'page'); } catch (e) {}
  }
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((res, rej) => { ws.addEventListener('open', res); ws.addEventListener('error', rej); });
  const cdp = new CDP(ws);
  await cdp.send('Page.enable'); await cdp.send('Runtime.enable');
  await cdp.send('Page.addScriptToEvaluateOnNewDocument', { source: "try{if(location.origin.indexOf('8000')>0)localStorage.setItem('zx_tour_done_v2','1')}catch(e){}" });

  async function vp(w, h, m) { await cdp.send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: m ? 2 : 1, mobile: m }); }
  async function load() {
    await cdp.send('Page.navigate', { url: PORTAL + '/' });
    await cdp.waitEval(`document.readyState==='complete' && window.state && state.caps`, 20000);
    await sleep(700);
  }
  async function shot(n) {
    await sleep(500);
    const r = await cdp.send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false });
    fs.writeFileSync(path.join(OUT, n + '.png'), Buffer.from(r.data, 'base64'));
    console.log('saved', n);
  }

  try {
    await api('/api/mode', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ unet: MOSS_SFT }) });
    for (const [tag, w, h, m] of [['m', 390, 844, true], ['d', 1280, 900, false]]) {
      await vp(w, h, m); await load();
      await cdp.eval(`openPoseSheet();true`);
      await cdp.waitEval(`document.querySelectorAll('#pgGrid .pg-card').length>0`, 15000);
      await cdp.eval(`(function(){var c=document.querySelector('#pgGrid .pg-card');if(c)c.click();return true})()`);
      await cdp.waitEval(`PS.draft && !!PS.draft.imageName`, 10000);
      await sleep(400);
      await shot('u2-pose-gallery-' + tag);

      await cdp.eval(`poseTab('skeleton');true`);
      await sleep(500);
      await shot('u2-pose-skeleton-' + tag);
      await cdp.eval(`closePoseSheet(false);true`);

      await cdp.eval(`openGuideCenter();openFeatureGuide('pose');true`);
      await shot('u2-guide-' + tag);
      await cdp.eval(`closeGuide();true`);
    }

    // H3 遮罩画板（纯代码合成测试底图，与任何真实图库无关）
    await api('/api/mode', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ unet: H3 }) });
    for (const [tag, w, h, m] of [['m', 390, 844, true], ['d', 1280, 900, false]]) {
      await vp(w, h, m); await load();
      await cdp.eval(`setH3Mode('char_swap');true`);
      await shot('u2-h3-cs-bar-' + tag);
      await cdp.eval(`setH3Mode('inpaint');true`);
      const b64 = await cdp.eval(`(function(){var c=document.createElement('canvas');c.width=768;c.height=1024;var x=c.getContext('2d');var g=x.createLinearGradient(0,0,768,1024);g.addColorStop(0,'#d8b49a');g.addColorStop(1,'#8f6a56');x.fillStyle=g;x.fillRect(0,0,768,1024);x.fillStyle='#3b2b3f';x.beginPath();x.arc(384,300,120,0,7);x.fill();x.fillStyle='#e8c6b2';x.fillRect(270,420,228,360);return c.toDataURL('image/png')})()`);
      await cdp.eval(`state.refs=[{name:'synth_demo_only.png',url:${JSON.stringify(b64)}}];paintRefs();openMaskEditor();true`);
      await cdp.waitEval(`document.getElementById('maskDrawCv').width>10 && !!MK.maskCv`, 10000);
      await sleep(300);
      const r = await cdp.eval(`(function(){var r=document.getElementById('maskDrawCv').getBoundingClientRect();return {l:r.left,t:r.top,w:r.width,h:r.height}})()`);
      await cdp.send('Input.dispatchMouseEvent', { type: 'mousePressed', x: r.l + r.w * 0.36, y: r.t + r.h * 0.42, button: 'left', buttons: 1, clickCount: 1 });
      for (let i = 0; i <= 10; i++) {
        await cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: r.l + r.w * (0.36 + i * 0.028), y: r.t + r.h * (0.42 + i * 0.012), button: 'left', buttons: 1 });
      }
      await cdp.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: r.l + r.w * 0.64, y: r.t + r.h * 0.54, button: 'left', buttons: 0, clickCount: 1 });
      await shot('u2-mask-editor-' + tag);
      await cdp.eval(`closeMaskEditor();state.refs=[];paintRefs();state.inpaintMask=null;setH3Mode('fusion');true`);
    }

    // 新手引导聚光第 3 步（工具栏高亮）
    await api('/api/mode', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ unet: MOSS_SFT }) });
    await vp(390, 844, true);
    await cdp.send('Page.navigate', { url: PORTAL + '/?tour=1' });
    await cdp.waitEval('window.TOUR && TOUR.on', 10000);
    await sleep(400);
    await cdp.eval('tourStep(1);tourStep(1);true');
    await shot('u2-tour-spotlight-m');
  } finally {
    try {
      await api('/api/mode', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ unet: origU }) });
      await api('/api/mode', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ loras: origL }) });
    } catch (e) {}
    try { edge.kill(); } catch (e) {}
    ws.close();
    setTimeout(() => { try { fs.rmSync(profile, { recursive: true, force: true }); } catch (e) {} process.exit(0); }, 800);
  }
}
main().catch(e => { console.error('FATAL', e && e.stack || e); process.exit(2); });