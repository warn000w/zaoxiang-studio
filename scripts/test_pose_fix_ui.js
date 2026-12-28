// 无头 Edge 验证白模修复后的真实前端链路（拦截 /api/pose_gen，不占显卡）
const { spawn } = require('child_process');
const http = require('http');
const fs = require('fs');
const path = require('path');
const os = require('os');

const EDGE = process.argv[2] || 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = parseInt(process.argv[3] || '9334', 10);
const TMP = path.join(os.tmpdir(), 'zx_posefix_edge_' + Date.now());
const OUT = 'D:\\ZaoXiang\\docs\\ui-check';
fs.mkdirSync(OUT, { recursive: true });

function getJson(url) {
  return new Promise((resolve, reject) => {
    http.get(url, r => { let d = ''; r.on('data', c => d += c); r.on('end', () => { try { resolve(JSON.parse(d)); } catch (e) { reject(e); } }); }).on('error', reject);
  });
}
const sleep = ms => new Promise(r => setTimeout(r, ms));

async function main() {
  const proc = spawn(EDGE, ['--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
    `--remote-debugging-port=${PORT}`, `--user-data-dir=${TMP}`, '--window-size=1440,900', 'about:blank'], { stdio: 'ignore' });
  let wsUrl = null;
  for (let i = 0; i < 60; i++) {
    await sleep(250);
    try { const list = await getJson(`http://127.0.0.1:${PORT}/json`); const pg = list.find(x => x.type === 'page'); if (pg) { wsUrl = pg.webSocketDebuggerUrl; break; } } catch (e) {}
  }
  if (!wsUrl) throw new Error('CDP connect timeout');
  const ws = new WebSocket(wsUrl);
  await new Promise(r => ws.onopen = r);
  let seq = 1; const pend = new Map(); const errors = [];
  ws.onmessage = ev => {
    const m = JSON.parse(ev.data);
    if (m.id && pend.has(m.id)) { const { resolve, reject } = pend.get(m.id); pend.delete(m.id); m.error ? reject(new Error(JSON.stringify(m.error))) : resolve(m.result); }
    if (m.method === 'Runtime.exceptionThrown') errors.push(JSON.stringify(m.params.exceptionDetails).slice(0, 300));
  };
  const send = (method, params = {}) => new Promise((resolve, reject) => { const id = seq++; pend.set(id, { resolve, reject }); ws.send(JSON.stringify({ id, method, params })); });
  const ev = async expr => { const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error(JSON.stringify(r.exceptionDetails)); return r.result.value; };

  await send('Page.enable'); await send('Runtime.enable');
  let pass = 0, fail = 0;
  const ok = (cond, msg) => { if (cond) { pass++; console.log('PASS', msg); } else { fail++; console.log('FAIL', msg); } };

  for (const vp of [{ name: 'm', w: 390, h: 844, mobile: true }, { name: 'd', w: 1440, h: 900, mobile: false }]) {
    await send('Emulation.setDeviceMetricsOverride', { width: vp.w, height: vp.h, deviceScaleFactor: 2, mobile: vp.mobile });
    await send('Page.navigate', { url: 'http://127.0.0.1:8000/?_ts=' + Date.now() });
    await sleep(2600);
    await ev(`(async()=>{
      localStorage.setItem('zx_tour_done_v2','1');
      window.__capturedBodies = [];
      const origFetch = window.fetch;
      window.fetch = function(u, opt){
        if(typeof u === 'string' && u.indexOf('/api/pose_gen') !== -1){
          const b = JSON.parse(opt && opt.body || '{}');
          window.__capturedBodies.push(b);
          return Promise.resolve(new Response(JSON.stringify({task_id:'mock_' + window.__capturedBodies.length, seed:123, engine:'pose_depth', width:b.width, height:b.height, pose_method:'depth', notes:[]}), {status:200, headers:{'Content-Type':'application/json'}}));
        }
        if(typeof u === 'string' && u.indexOf('/api/task/mock_') === 0){
          return Promise.resolve(new Response(JSON.stringify({status:'done', images:[], completed:1, count:1}), {status:200, headers:{'Content-Type':'application/json'}}));
        }
        return origFetch.apply(this, arguments);
      };
      // 确保主页当前有勾选 LoRA 时如实反映（不强改老大模式，只测真实状态）
      if(typeof closeCoach === 'function') closeCoach();
      if(typeof openPose === 'function') openPose(); else openPoseSheet();
      return true;
    })()`);
    // 等图库加载
    let itemsReady = false;
    for (let i = 0; i < 20; i++) {
      await sleep(250);
      itemsReady = await ev(`(PS.pg && PS.pg.items && PS.pg.items.length > 0)`);
      if (itemsReady) break;
    }
    ok(itemsReady, `[${vp.name}] 姿势图库列表加载完成`);

    // 优先点白模体系（名字/体系含白模或标准/性感），实在没有取第一张
    await ev(`(()=>{
      const arr = PS.pg.items || [];
      const target = arr.find(x => (x.name||'').indexOf('白模')!==-1 || (x.system||'').indexOf('白模')!==-1 || (x.system||'').indexOf('标准')!==-1) || arr[0];
      selectGalleryPose(target);
    })()`);
    // 等 stage 返回 imageName
    let staged = false;
    for (let i = 0; i < 20; i++) {
      await sleep(250);
      staged = await ev(`!!(PS.draft && PS.draft.imageName)`);
      if (staged) break;
    }
    ok(staged, `[${vp.name}] 白模图 staging 就绪 imageName 已生成`);

    const domInfo = await ev(`(()=>{
      const box = document.getElementById('pgMethodBar');
      const labels = Array.from(box.querySelectorAll('label')).map(e => e.textContent.trim());
      const cb = box.querySelector('input[type=checkbox]');
      const txt = box.innerText || '';
      return { method: PS.draft.method, withLoras: PS.draft.withLoras, cbChecked: cb ? cb.checked : null,
               hasSliderNote: txt.indexOf('强度照主页滑块') !== -1,
               hasEnhanceBtn: txt.indexOf('意图词增强') !== -1, labels };
    })()`);
    ok(domInfo.withLoras === true && domInfo.cbChecked === true, `[${vp.name}] 点选白模后草稿 withLoras 与复选框均默认 true`);
    ok(domInfo.hasSliderNote && !domInfo.hasEnhanceBtn, `[${vp.name}] 图库方法栏保留「强度照主页滑块」且不再出现「意图词增强」按钮`);

    // 先切 depth 方法保证三档松紧胶囊出现
    await ev(`(()=>{ PS.draft.method = 'depth'; paintDraftMethodUI(); })()`);
    await sleep(150);
    const softRes = await ev(`(()=>{
      const btns = Array.from(document.querySelectorAll('#pgMethodBar button')).filter(b => (b.textContent || '').indexOf('宽松改体型') !== -1);
      if(!btns.length) return 'missing';
      btns[0].click();
      return { s: PS.draft.strength, e: PS.draft.end };
    })()`);
    ok(softRes && softRes.s === 0.45 && softRes.e === 0.25, `[${vp.name}] 宽松改体型胶囊联动草稿参数 0.45/0.25`);

    // 意图增强已彻底删除：state 与 localStorage 均不得有残留开关读写
    const togRes = await ev(`(()=>{
      const hasStateKey = ('poseEnhance' in state);
      const lsVal = localStorage.getItem('zx_pose_enhance');
      const btnCount = Array.from(document.querySelectorAll('#poseSheet button')).filter(b => (b.textContent || '').indexOf('意图') !== -1).length;
      return { hasStateKey, lsVal, btnCount };
    })()`);
    ok(togRes && !togRes.hasStateKey && togRes.lsVal === null && togRes.btnCount === 0,
      `[${vp.name}] state.poseEnhance 已移除、localStorage 无 zx_pose_enhance、抽屉内无增强按钮 (${JSON.stringify(togRes)})`);

    // 截图检查视觉（滚到方法栏）
    await ev(`(()=>{ const el = document.getElementById('pgMethodBar'); if(el) el.scrollIntoView({block:'center'}); })()`);
    await sleep(300);
    const shot = await send('Page.captureScreenshot', { format: 'png' });
    fs.writeFileSync(path.join(OUT, `posefix-drawer-${vp.name}.png`), Buffer.from(shot.data, 'base64'));

    // 提交到拦截器（使用这套姿势 → tryCustomGenerate）
    const payload = await ev(`(async()=>{
      commitPoseSel();
      document.getElementById('prompt').value = '年轻女性，无衣物，裸体，健美身材';
      window.__capturedBodies = [];
      tryCustomGenerate();
      await new Promise(r => setTimeout(r, 300));
      return { body: window.__capturedBodies[0] || null, poseSelW: state.poseSel && state.poseSel.withLoras };
    })()`);
    ok(payload.body && Array.isArray(payload.body.loras) && !('enhance_intent' in payload.body) && payload.body.pose_strength !== undefined,
      `[${vp.name}] tryCustomGenerate 传 pose_strength、loras 且不传 enhance_intent（实际 loras=${payload.body ? payload.body.loras.length : 'null'} strength=${payload.body && payload.body.pose_strength} end=${payload.body && payload.body.pose_end}）`);
    if (payload.body) {
      ok(Math.abs(payload.body.pose_strength - 0.45) < 1e-6 && Math.abs(payload.body.pose_end - 0.25) < 1e-6,
        `[${vp.name}] payload 实际携带 pose_strength=0.45 与 pose_end=0.25`);
    }

    // 手摆骨架 tab
    const drawRes = await ev(`(async()=>{
      state.generating = false; // 清掉上一条 mock 任务占位，避免防重拦截
      openPoseSheet();
      poseTab('skeleton');
      await new Promise(r => setTimeout(r, 300));
      const box = document.getElementById('skLoraPickBox');
      const cb = box ? box.querySelector('input[type=checkbox]') : null;
      const enhBtn = box ? Array.from(box.querySelectorAll('button')).find(b => (b.textContent || '').indexOf('意图') !== -1) : null;
      // 模拟选手摆骨架提交
      PS.draft = SK.makeDraft();
      commitPoseSel();
      document.getElementById('prompt').value = '年轻女性，站立，白衬衣';
      window.__capturedBodies = [];
      tryCustomGenerate();
      await new Promise(r => setTimeout(r, 250));
      return { skLoraOn: SK.loraOn, cbChecked: cb ? cb.checked : null, hasEnhBtn: !!enhBtn,
               body: window.__capturedBodies[0] || null };
    })()`);
    ok(drawRes.skLoraOn === true && drawRes.cbChecked === true && !drawRes.hasEnhBtn && drawRes.body && Array.isArray(drawRes.body.loras) && drawRes.body.loras.length >= 0 && !('enhance_intent' in drawRes.body),
      `[${vp.name}] 手摆骨架 LoRA 默认开、无增强按钮、提交体含 bodies/loras 且不含 enhance_intent（loras=${drawRes.body ? drawRes.body.loras.length : 'null'}）`);
    await ev(`closePoseSheet()`);
  }

  ok(errors.length === 0, `无未捕获 JS 异常 (${errors.length}: ${errors.slice(0, 2).join(';')})`);
  console.log(`RESULT: ${pass} PASS, ${fail} FAIL`);
  ws.close();
  proc.kill('SIGKILL');
  try { fs.rmSync(TMP, { recursive: true, force: true }); } catch (e) {}
  process.exit(fail ? 1 : 0);
}
main().catch(e => { console.error(e); process.exit(1); });
