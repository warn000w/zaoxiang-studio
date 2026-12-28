// 前端回归验证：①MOSS↔H3 切换时 LoRA 列表立即同步（不点 LoRA 面板）
// ②生成中刷新页面不吞图（接管后端任务，骨架重建，新图自动上墙）
// 用 Edge 无头 + CDP 驱动真实页面，桌面 1280×800 与手机 390×844 各跑一遍。
// 运行：node test_lora_sync_refresh.js   （需门户 8000 与 ComfyUI 8188 在线）
const { spawn } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const PORTAL = 'http://127.0.0.1:8000';
const CDP_PORT = 9333;
const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const H3 = 'minimax_h3_image_pruned_int8_convrot.safetensors';

const results = [];
function record(name, pass, detail) {
  results.push({ name, pass, detail });
  console.log((pass ? 'PASS' : 'FAIL') + ' | ' + name + (detail ? ' | ' + detail : ''));
}
const sleep = ms => new Promise(r => setTimeout(r, ms));

async function api(p, opt) {
  const r = await fetch(PORTAL + p, opt);
  return r.json();
}

class CDP {
  constructor(ws) { this.ws = ws; this.id = 0; this.pending = new Map();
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
    if (r.exceptionDetails) throw new Error('page eval: ' + JSON.stringify(r.exceptionDetails.exception));
    return r.result.value;
  }
  async waitEval(expression, timeoutMs = 20000, step = 400) {
    const t0 = Date.now();
    while (Date.now() - t0 < timeoutMs) {
      try { if (await this.eval(expression)) return true; } catch (e) {}
      await sleep(step);
    }
    return false;
  }
}

async function main() {
  // 记录用户当前设置，测完原样恢复
  const beforeImgs = await api('/api/images?limit=200&offset=0');
  const beforeIds = new Set(beforeImgs.map(r => r.id));
  globalThis.__beforeIds = beforeIds;
  const orig = await api('/api/mode');
  const origUnet = orig.unet, origLoras = orig.loras || [];
  console.log('orig unet=' + origUnet + ' loras=' + JSON.stringify(origLoras));

  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'zx_headless_'));
  const edge = spawn(EDGE, [
    '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
    '--remote-debugging-port=' + CDP_PORT, '--remote-allow-origins=*',
    '--user-data-dir=' + profile, 'about:blank'
  ], { stdio: 'ignore' });

  let target = null;
  for (let i = 0; i < 40 && !target; i++) {
    await sleep(500);
    try {
      const list = await (await fetch('http://127.0.0.1:' + CDP_PORT + '/json/list')).json();
      target = list.find(t => t.type === 'page');
    } catch (e) {}
  }
  if (!target) { console.log('FATAL: no CDP target'); edge.kill(); process.exit(2); }

  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((res, rej) => { ws.addEventListener('open', res); ws.addEventListener('error', rej); });
  const cdp = new CDP(ws);
  await cdp.send('Page.enable');
  await cdp.send('Runtime.enable');
  await cdp.send('Page.addScriptToEvaluateOnNewDocument', { source: "try{if(location.origin.indexOf('8000')>0)localStorage.setItem('zx_tour_done_v2','1')}catch(e){}" });

  const loraLabels = `Array.from(document.querySelectorAll('#loraList .lora-item .nm b')).map(function(b){return b.textContent})`;
  const loraChecked = `Array.from(document.querySelectorAll('#loraList .lora-item')).filter(function(r){return r.querySelector('.lk').checked}).map(function(r){return r.querySelector('.nm b').textContent})`;
  const drawerOpen = `document.getElementById('drawer').classList.contains('open')`;

  async function loadPage(w, h, mobile) {
    await cdp.send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: mobile ? 3 : 1, mobile });
    await cdp.send('Page.navigate', { url: PORTAL + '/' });
    const ok = await cdp.waitEval(`document.readyState==='complete' && window.state && state.caps && document.querySelectorAll('#loraList .lora-item').length>0`, 20000);
    if (!ok) throw new Error('page init timeout');
  }

  async function switchTo(name, arch) {
    await cdp.eval(`(function(){var s=document.getElementById('modelSel');s.value=${JSON.stringify(name)};s.dispatchEvent(new Event('change'));return true})()`);
    const ok = await cdp.waitEval(`state.unet===${JSON.stringify(name)} && state.arch===${JSON.stringify(arch)}`, 20000);
    if (!ok) throw new Error('switch to ' + name + ' timeout');
    await sleep(300); // applyLoraState 与 applyArch 同一同步块，留一点余量
  }

  // ===== 测试 A：切架构 LoRA 立即同步（桌面 + 手机） =====
  for (const vp of [{ n: 'desktop', w: 1280, h: 800, m: false }, { n: 'mobile', w: 390, h: 844, m: true }]) {
    await loadPage(vp.w, vp.h, vp.m);
    const startArch = await cdp.eval('state.arch');
    const startLabels = await cdp.eval(loraLabels);
    // 切到与当前不同的架构
    const targetUnet = startArch === 'moss' ? H3 : origUnet;
    const targetArch = startArch === 'moss' ? 'h3image' : 'moss';
    await switchTo(targetUnet, targetArch);
    const labels1 = await cdp.eval(loraLabels);
    const checked1 = await cdp.eval(loraChecked);
    const drawer1 = await cdp.eval(drawerOpen);
    const srv1 = await api('/api/mode');
    const srvLabels1 = (srv1.lora_options || []).map(o => o.label);
    const srvChecked1 = (srv1.loras || []).map(x => (srv1.lora_options.find(o => o.name === x.name) || {}).label);
    record(vp.n + ' 切到 ' + targetArch + ' 后 LoRA 列表立即同步',
      JSON.stringify(labels1) === JSON.stringify(srvLabels1) && JSON.stringify(labels1) !== JSON.stringify(startLabels),
      'ui=' + JSON.stringify(labels1.slice(0, 3)) + '…(' + labels1.length + ') srv=' + srvLabels1.length);
    record(vp.n + ' 勾选状态与服务端一致', JSON.stringify(checked1.sort()) === JSON.stringify(srvChecked1.sort()), 'checked=' + JSON.stringify(checked1));
    record(vp.n + ' 全程未打开 LoRA 面板/抽屉', drawer1 === false);
    // 切回原架构
    await switchTo(origUnet, startArch);
    const labels2 = await cdp.eval(loraLabels);
    const checked2 = await cdp.eval(loraChecked);
    const srv2 = await api('/api/mode');
    const srvLabels2 = (srv2.lora_options || []).map(o => o.label);
    const srvChecked2 = (srv2.loras || []).map(x => (srv2.lora_options.find(o => o.name === x.name) || {}).label);
    record(vp.n + ' 切回 ' + startArch + ' 列表与勾选恢复',
      JSON.stringify(labels2) === JSON.stringify(srvLabels2) && JSON.stringify(checked2.sort()) === JSON.stringify(srvChecked2.sort()),
      'n=' + labels2.length + ' checked=' + checked2.length);
  }

  // ===== 测试 B：生成中刷新不吞图（桌面 + 手机） =====
  for (const vp of [{ n: 'desktop', w: 1280, h: 800, m: false }, { n: 'mobile', w: 390, h: 844, m: true }]) {
    await loadPage(vp.w, vp.h, vp.m);
    const mode = await api('/api/mode');
    const before = await api('/api/images?limit=1&offset=0');
    const beforeId = before.length ? before[0].id : 0;
    const size = mode.arch === 'h3image' ? [2048, 2048] : [1024, 1360];
    // 每轮用全新种子：同 prompt+seed 会命中 ComfyUI 节点缓存秒完成，
    // 任务在「刷新」前就结束，测不到接管逻辑（上一轮 mobile 两项 FAIL 即此因）
    const seed = (Math.floor(Date.now() / 1000) % 2147483000) + (vp.n === 'mobile' ? 1 : 0);
    const gen = await api('/api/generate', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ prompt: 'a red apple on a wooden table, soft studio light, photorealistic', count: 1, width: size[0], height: size[1], seed: seed, mode: 'direct' })
    });
    if (!gen.task_id) throw new Error('generate failed: ' + JSON.stringify(gen));
    await sleep(300);
    const running = await api('/api/tasks/running');
    record(vp.n + ' 生成中 /api/tasks/running 能查到任务', (running.tasks || []).some(t => t.task_id === gen.task_id), JSON.stringify(running.tasks));
    // 模拟刷新：重新导航同一页面
    await cdp.send('Page.navigate', { url: PORTAL + '/' });
    const tookOver = await cdp.waitEval(`document.querySelectorAll('[data-skeleton="1"]').length>0 && state.generating===true`, 15000);
    record(vp.n + ' 刷新后接管任务（骨架重建+generating）', tookOver);
    // 等任务完成
    let st = '';
    for (let i = 0; i < 120; i++) {
      await sleep(2000);
      try { const t = await api('/api/task/' + gen.task_id); st = t.status; if (st !== 'running') break; } catch (e) {}
    }
    await sleep(3500); // 留前端轮询+loadImages 余量
    const after = await api('/api/images?limit=1&offset=0');
    const newId = after.length ? after[0].id : 0;
    const cardThere = await cdp.eval(`!!document.getElementById('card${newId}')`);
    const skelLeft = await cdp.eval(`document.querySelectorAll('[data-skeleton="1"]').length`);
    const genFlag = await cdp.eval('state.generating');
    record(vp.n + ' 任务完成 status=' + st, st === 'done');
    record(vp.n + ' 刷新后新图自动上墙（不点任何按钮）', newId > beforeId && cardThere === true, 'newId=' + newId + ' beforeId=' + beforeId);
    record(vp.n + ' 骨架收干净、generating 复位', skelLeft === 0 && genFlag === false, 'skel=' + skelLeft);
  }

  // ===== 恢复用户原设置 =====
  await api('/api/mode', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ unet: origUnet, loras: origLoras })
  });
  const imgsAfter = await api('/api/images?limit=200&offset=0');
  const deletedTestFiles = imgsAfter.filter(r => !beforeIds.has(r.id)).map(r => r.filename).filter(Boolean);
  for (const iid of imgsAfter.filter(r => !beforeIds.has(r.id)).map(r => r.id)) {
    await fetch(PORTAL + '/api/images/' + iid, { method: 'DELETE' });
  }
  const fin = await api('/api/mode');
  record('测后恢复原底模与 LoRA', fin.unet === origUnet && JSON.stringify(fin.loras) === JSON.stringify(origLoras), fin.unet);

  // 删掉自测原图对应的无用缩略图（只按本次测试生成的文件名删）
  try {
    const fs2 = require('fs');
    for (const fn of deletedTestFiles) {
      const stem = fn.replace(/\.[^.]+$/, '');
      const tp = path.join('D:\\ZaoXiang\\gallery\\_thumbs', stem + '.jpg');
      if (fs2.existsSync(tp)) fs2.unlinkSync(tp);
      const gp = path.join('D:\\ZaoXiang\\gallery', fn);
      if (fs2.existsSync(gp)) fs2.unlinkSync(gp);
    }
  } catch (e) {}
  ws.close();
  edge.kill();
  const fails = results.filter(r => !r.pass);
  console.log('SUMMARY: ' + (results.length - fails.length) + '/' + results.length + ' passed');
  process.exit(fails.length ? 1 : 0);
}

main().catch(e => { console.log('FATAL: ' + (e && e.stack || e)); process.exit(2); });