// 无头 Edge 验证「视角跟随白模」本轮修复的真实前端链路（mock 拦截 /api/pose_gen，不弹窗不占 GPU）
const { spawn } = require('child_process');
const http = require('http');
const fs = require('fs');
const path = require('path');
const os = require('os');

const EDGE = process.argv[2] || 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = parseInt(process.argv[3] || '9352', 10);
const TMP = path.join(os.tmpdir(), 'zx_camfix_edge_' + Date.now());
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
      localStorage.setItem('zx_pose_enhance','1');
      window.__capturedBodies = [];
      const origFetch = window.fetch;
      window.fetch = function(u, opt){
        if(typeof u === 'string' && u.indexOf('/api/pose_gen') !== -1){
          const b = JSON.parse(opt && opt.body || '{}');
          window.__capturedBodies.push(b);
          return Promise.resolve(new Response(JSON.stringify({task_id:'mockcam_' + window.__capturedBodies.length, seed:123, engine:'pose_depth', width:b.width, height:b.height, pose_method:'depth', notes:['ok']}), {status:200, headers:{'Content-Type':'application/json'}}));
        }
        if(typeof u === 'string' && u.indexOf('/api/task/mockcam_') === 0){
          return Promise.resolve(new Response(JSON.stringify({status:'done', images:[], completed:1, count:1}), {status:200, headers:{'Content-Type':'application/json'}}));
        }
        return origFetch.apply(this, arguments);
      };
      if(typeof closeCoach === 'function') closeCoach();
      openPoseSheet();
      return true;
    })()`);
    let itemsReady = false;
    for (let i = 0; i < 24; i++) {
      await sleep(250);
      itemsReady = await ev(`(PS.pg && PS.pg.items && PS.pg.items.length > 0)`);
      if (itemsReady) break;
    }
    ok(itemsReady, `[${vp.name}] 姿势图库加载完成`);

    // 1) caps 下发默认深度参数真源 + 新草稿读取
    const dft = await ev(`(()=>{
      const d = state.caps && state.caps.pose_depth_defaults;
      const mk = makeDefaultGalleryDraft();
      return { capsD: d, mkS: mk.strength, mkE: mk.end };
    })()`);
    ok(dft.capsD && Math.abs(dft.mkS - dft.capsD.strength) < 1e-6 && Math.abs(dft.mkE - dft.capsD.end) < 1e-6,
      `[${vp.name}] makeDefaultGalleryDraft 默认值来自 caps.pose_depth_defaults (${JSON.stringify(dft.capsD)})`);

    // 2) 选白模、设方画布，验证「对齐白模比例」按钮与提示出现
    await ev(`(()=>{
      const arr = PS.pg.items || [];
      selectGalleryPose(arr[0]);
      PS.draft.method = 'depth';
      state.width = 1024; state.height = 1024;
      paintDraftMethodUI(); renderPoseDraftBar();
    })()`);
    await sleep(1200); // 等白模缩略图加载出 refRatio
    const sqInfo = await ev(`(()=>{
      const box = document.getElementById('pgMethodBar');
      const txt = box.innerText || '';
      const btns = Array.from(box.querySelectorAll('button'));
      const alignBtn = btns.find(b => (b.textContent || '').indexOf('对齐白模比例') !== -1);
      return {
        refRatio: PS.draft.refRatio || 0,
        hasAlign: !!alignBtn,
        btnOn: alignBtn ? alignBtn.classList.contains('on') : false,
        hasNoCamText: txt.indexOf('绝不') !== -1 && txt.indexOf('镜头词') !== -1,
        alignText: alignBtn ? alignBtn.textContent : '',
        txtHasOldBadClaim: txt.indexOf('自动补透视比例词') !== -1 || txt.indexOf('自动补全身平视') !== -1
      };
    })()`);
    ok(sqInfo.refRatio > 0.7 && sqInfo.refRatio < 0.8, `[${vp.name}] 正确读取图库白模原生比例 refRatio=${sqInfo.refRatio.toFixed(3)}`);
    ok(sqInfo.hasAlign && sqInfo.btnOn, `[${vp.name}] 方画布 1:1 配 3:4 白模时出现高亮「对齐白模比例」按钮 (${sqInfo.alignText})`);
    ok(sqInfo.hasNoCamText && !sqInfo.txtHasOldBadClaim, `[${vp.name}] 抽屉文案明确“不补镜头词”，无旧版“自动补透视词”宣传`);

    // 3) 点击「对齐白模比例」→ 画布切到 3:4 并同步 sizeSel / state.width/height
    const afterAlign = await ev(`(()=>{
      const box = document.getElementById('pgMethodBar');
      const btn = Array.from(box.querySelectorAll('button')).find(b => (b.textContent || '').indexOf('对齐白模比例') !== -1);
      btn.click();
      const box2 = document.getElementById('pgMethodBar');
      const b2 = Array.from(box2.querySelectorAll('button')).find(x => (x.textContent || '').indexOf('对齐白模比例') !== -1);
      return {
        w: state.width, h: state.height, sel: document.getElementById('sizeSel').value,
        noMismatchNow: (box2.innerText || '').indexOf('当前画布比例与白模一致') !== -1
      };
    })()`);
    ok(afterAlign.w === 1024 && afterAlign.h === 1360 && afterAlign.sel === '1024x1360' && afterAlign.noMismatchNow,
      `[${vp.name}] 点击对齐后画布变为 1024×1360、sizeSel 同步、提示切回一致状态 (${JSON.stringify(afterAlign)})`);

    // 4) 标准跟随胶囊 + 真实提交入口参数验证
    const sub = await ev(`(async()=>{
      PS.draft = null;
      PS.tab = 'gallery';
      // 模拟重开抽屉干净草稿后选中第一张白模
      openPoseSheet();
      await new Promise(r => setTimeout(r, 400));
      selectGalleryPose((PS.pg.items || [])[0]);
      await new Promise(r => setTimeout(r, 1500));
      const btns = Array.from(document.querySelectorAll('#pgMethodBar button'));
      const stdBtn = btns.find(b => (b.textContent || '').indexOf('标准跟随') !== -1);
      if(stdBtn) stdBtn.click();
      commitPoseSel();
      document.getElementById('prompt').value = '年轻女性，健美身材';
      window.__capturedBodies = [];
      tryCustomGenerate();
      await new Promise(r => setTimeout(r, 350));
      const d = state.caps.pose_depth_defaults;
      const b = window.__capturedBodies[0] || {};
      return { b, capsD: d };
    })()`);
    ok(sub.b && sub.b.width === 1024 && sub.b.height === 1360
       && Math.abs(sub.b.pose_strength - sub.capsD.strength) < 1e-6
       && Math.abs(sub.b.pose_end - sub.capsD.end) < 1e-6
       && !('enhance_intent' in sub.b) && Array.isArray(sub.b.loras),
      `[${vp.name}] tryCustomGenerate 提交携带对齐后 3:4 画布与标准跟随参数，且不携带 enhance_intent (${sub.b.pose_strength}/${sub.b.pose_end}, ${sub.b.width}x${sub.b.height})`);

    // 5) caps 门控：pose_depth 关闭时不渲染对齐按钮（无假控件），测完恢复
    const capGate = await ev(`(()=>{
      const oldCap = state.caps.pose_depth;
      state.caps.pose_depth = false;
      paintDraftMethodUI();
      const txt = document.getElementById('pgMethodBar').innerText || '';
      const hasAlign = Array.from(document.querySelectorAll('#pgMethodBar button')).some(b => (b.textContent || '').indexOf('对齐白模比例') !== -1);
      state.caps.pose_depth = oldCap;
      paintDraftMethodUI();
      return { hasAlignWhenOff: hasAlign, overflow: document.getElementById('poseSheet').scrollWidth - document.getElementById('poseSheet').clientWidth };
    })()`);
    ok(!capGate.hasAlignWhenOff, `[${vp.name}] caps.pose_depth=false 时不显示「对齐白模比例」按钮（caps 驱动无假控件）`);
    ok(capGate.overflow <= 2, `[${vp.name}] 姿势抽屉无横向溢出 (delta=${capGate.overflow})`);

    await ev(`(()=>{ const el = document.getElementById('pgMethodBar'); if(el) el.scrollIntoView({block:'center'}); })()`);
    await sleep(250);
    const shot = await send('Page.captureScreenshot', { format: 'png' });
    fs.writeFileSync(path.join(OUT, `camfix-drawer-${vp.name}.png`), Buffer.from(shot.data, 'base64'));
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
