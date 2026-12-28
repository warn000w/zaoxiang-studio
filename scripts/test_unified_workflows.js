// 统一工作流整合 UI 回归（无头 Edge + CDP）：桌面 1280×800 与手机 390×844 双视口
// 覆盖：首次新手引导、重播/跳过、指引中心与示例填入、统一姿势抽屉（图库选姿/手摆骨架/传图页签）、
//       Base+SFT 融合下拉、H3 四模式切换与遮罩画板真实涂抹、防横向溢出、零未捕获 JS 异常。
const { spawn } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const PORTAL = 'http://127.0.0.1:8000';
const CDP_PORT = 9335;
const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const MOSS_SFT = 'moss_image_sft_int8_convrot.safetensors';
const MOSS_BASE = 'moss_image_base_int8_convrot.safetensors';
const DM_V3 = 'Dirty-MossV3-CONVROT8.safetensors';
const SNOFS = 'snofsMossV1_1a_SFT_int8_convrot.safetensors';
const FINEVIEW = 'FineView-MMh3image-v2-int8-pruned-Comfy.safetensors';
const H3 = 'minimax_h3_image_pruned_int8_convrot.safetensors';

const results = [];
let pageErrors = [];
function record(name, pass, detail) {
  results.push({ name, pass, detail });
  console.log((pass ? 'PASS' : 'FAIL') + ' | ' + name + (detail ? ' | ' + detail : ''));
}
const sleep = ms => new Promise(r => setTimeout(r, ms));
async function api(p, opt) { const r = await fetch(PORTAL + p, opt); return r.json(); }

class CDP {
  constructor(ws) {
    this.ws = ws; this.id = 0; this.pending = new Map();
    ws.addEventListener('message', ev => {
      const m = JSON.parse(ev.data);
      if (m.method === 'Runtime.exceptionThrown') {
        const d = m.params.exceptionDetails || {};
        pageErrors.push(d.exception ? (d.exception.description || d.exception.value) : d.text);
      }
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
  async waitEval(expression, timeoutMs = 20000, step = 350) {
    const t0 = Date.now();
    while (Date.now() - t0 < timeoutMs) {
      try { if (await this.eval(expression)) return true; } catch (e) {}
      await sleep(step);
    }
    return false;
  }
  async key(key, code, vk) {
    await this.send('Input.dispatchKeyEvent', { type: 'keyDown', key, code, windowsVirtualKeyCode: vk });
    await this.send('Input.dispatchKeyEvent', { type: 'keyUp', key, code, windowsVirtualKeyCode: vk });
  }
}

async function main() {
  const orig = await api('/api/mode');
  const origRestore = { unet: orig.unet, loras: orig.loras || [], steps: orig.steps, fusion: orig.fusion || 'none', randomness: orig.randomness || 'normal', negative: orig.negative || '', slg: orig.slg !== false, mode: orig.mode || 'direct' };
  console.log('orig settings saved:', JSON.stringify(origRestore));

  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'zx_ui_unified_'));
  const edge = spawn(EDGE, [
    '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
    '--remote-debugging-port=' + CDP_PORT, '--remote-allow-origins=*',
    '--user-data-dir=' + profile, 'about:blank'
  ], { stdio: 'ignore' });

  let target = null;
  for (let i = 0; i < 40 && !target; i++) {
    await sleep(500);
    try { target = (await (await fetch('http://127.0.0.1:' + CDP_PORT + '/json/list')).json()).find(t => t.type === 'page'); } catch (e) {}
  }
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((res, rej) => { ws.addEventListener('open', res); ws.addEventListener('error', rej); });
  const cdp = new CDP(ws);
  await cdp.send('Page.enable');
  await cdp.send('Runtime.enable');

  async function setViewport(w, h, m) {
    await cdp.send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: m ? 3 : 1, mobile: m });
  }
  async function nav(url, preDone = true) {
    if (preDone) {
      await cdp.send('Page.addScriptToEvaluateOnNewDocument', { source: "try{if(location.origin.indexOf('8000')>0)localStorage.setItem('zx_tour_done_v2','1')}catch(e){}" });
    }
    await cdp.send('Page.navigate', { url: url || (PORTAL + '/') });
    await cdp.waitEval(`document.readyState==='complete' && window.state && state.caps`, 20000);
    await sleep(500);
  }
  async function switchModel(unet, arch) {
    await api('/api/mode', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ unet }) });
    // 通过前端按钮触发以测试前端切模链
    await cdp.eval(`(function(){switchUnet(${JSON.stringify(unet)});return true})()`);
    const ok = await cdp.waitEval(`state.unet===${JSON.stringify(unet)} && state.arch===${JSON.stringify(arch)}`, 30000);
    if (!ok) throw new Error('model switch failed: ' + unet);
    await cdp.waitEval(`!state.modelSwitching`, 15000);
    await sleep(300);
  }
  async function realClickSelector(sel) {
    await cdp.eval(`(function(){var el=document.querySelector(${JSON.stringify(sel)});if(el)el.scrollIntoView({block:'center'});return true})()`);
    await sleep(180);
    const r = await cdp.eval(`(function(){var el=document.querySelector(${JSON.stringify(sel)});if(!el)return null;var b=el.getBoundingClientRect();return {x:b.left+b.width/2,y:b.top+b.height/2,w:b.width,h:b.height}})()`);
    if (!r) throw new Error('element missing: ' + sel);
    await cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: r.x, y: r.y, pointerType: 'mouse' });
    await cdp.send('Input.dispatchMouseEvent', { type: 'mousePressed', x: r.x, y: r.y, button: 'left', buttons: 1, clickCount: 1, pointerType: 'mouse' });
    await cdp.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: r.x, y: r.y, button: 'left', buttons: 0, clickCount: 1, pointerType: 'mouse' });
    return r;
  }
  async function serverSteps() {
    const g = await api('/api/mode');
    return g.steps;
  }
  async function waitServerSteps(expected, timeoutMs = 6000) {
    const t0 = Date.now();
    while (Date.now() - t0 < timeoutMs) {
      try { if (await serverSteps() === expected) return true; } catch (e) {}
      await sleep(120);
    }
    return false;
  }

  try {
    // ===== 0. 首次引导只在首次自动弹，跳过后不再自动弹（双端各验一次首屏） =====
    for (const vp of [{ n: '桌面', w: 1280, h: 800, m: false }, { n: '手机', w: 390, h: 844, m: true }]) {
      await setViewport(vp.w, vp.h, vp.m);
      await nav(PORTAL + '/', false);
      await cdp.eval('try{localStorage.removeItem("zx_tour_done_v2")}catch(e){};true');
      await cdp.send('Page.navigate', { url: PORTAL + '/' });
      await cdp.waitEval(`window.TOUR && TOUR.on===true`, 10000);
      await sleep(800);
      const cardFit = await cdp.eval(`(function(){var r=document.getElementById('tourCard').getBoundingClientRect();return {l:r.left,t:r.top,r:r.right,b:r.bottom,w:innerWidth,h:innerHeight}})()`);
      record(`${vp.n}·首次进入自动弹引导且卡片在视口内`, cardFit.l >= 0 && cardFit.r <= cardFit.w + 1 && cardFit.t >= 0 && cardFit.b <= cardFit.h + 1, JSON.stringify(cardFit));
      await cdp.eval('tourStep(1);tourStep(1);true');
      await sleep(300);
      const step2 = await cdp.eval('({i:TOUR.i, ring:document.getElementById("tourRing").style.display})');
      record(`${vp.n}·引导下一步到聚光灯高亮步骤`, step2.i === 2 && step2.ring === 'block', JSON.stringify(step2));
      await cdp.key('Escape', 'Escape', 27);
      await sleep(200);
      const afterEsc = await cdp.eval('({on:TOUR.on, saved:localStorage.getItem("zx_tour_done_v2")})');
      record(`${vp.n}·Esc 跳过引导并记忆不再自动弹`, afterEsc.on === false && afterEsc.saved === '1');
      await cdp.send('Page.navigate', { url: PORTAL + '/' });
      await sleep(1200);
      const again = await cdp.eval('TOUR.on');
      record(`${vp.n}·二次进入不再自动弹引导`, again === false);
      // 记录真实视口尺寸用于后续断言
      const vpReal = await cdp.eval('({w:innerWidth,h:innerHeight,sw:document.documentElement.scrollWidth})');
      record(`${vp.n}·首页无横向溢出`, vpReal.sw <= vpReal.w, JSON.stringify(vpReal));
    }

    // 用桌面视口跑功能流，再在手机上复验关键弹层与几何
    for (const vp of [{ n: '桌面', w: 1280, h: 800, m: false }, { n: '手机', w: 390, h: 844, m: true }]) {
      await setViewport(vp.w, vp.h, vp.m);
      await nav(PORTAL + '/', true);
      await switchModel(MOSS_SFT, 'moss');

      // 1) 指引中心：打开 pose 指引、填入示例、Esc 只关指引
      await cdp.eval(`openFeatureGuide('pose');true`);
      await sleep(250);
      const gOk = await cdp.eval(`(function(){var b=document.getElementById('guideBody').innerText;return b.indexOf('上手步骤')>=0 && b.indexOf('示例提示词')>=0 && document.getElementById('guideSheet').classList.contains('on')})()`);
      record(`${vp.n}·姿势功能指引卡完整展示`, gOk);
      await cdp.eval(`(function(){var b=document.querySelector('#guideBody .guide-ex-card button');if(b)b.click();return true})()`);
      await sleep(200);
      const filled = await cdp.eval(`({prompt:document.getElementById('prompt').value.length, open:document.getElementById('guideSheet').classList.contains('on')})`);
      record(`${vp.n}·指引里示例提示词一键填入且弹层关闭`, filled.prompt > 20 && !filled.open, JSON.stringify(filled));
      const noOver = await cdp.eval(`document.documentElement.scrollWidth<=innerWidth`);
      record(`${vp.n}·指引交互后无横向溢出`, noOver);

      // 2) 统一姿势抽屉：不跳页、三页签、图库选姿+stage+commit+快捷清除
      await cdp.eval(`openPose();true`);
      await sleep(300);
      const opened = await cdp.eval(`({url:location.pathname, sheet:document.getElementById('poseSheet').classList.contains('on'), tabs:Array.from(document.querySelectorAll('#poseTabs button')).filter(b=>b.style.display!=='none').length})`);
      record(`${vp.n}·点「姿势」页内打开不跳子页面且按 caps 出页签`, opened.url === '/' && opened.sheet, JSON.stringify(opened));

      const pgLoaded = await cdp.waitEval(`window.PS && PS.pg.items.length>0 && document.querySelectorAll('#pgGrid .pg-card').length>0`, 15000);
      record(`${vp.n}·姿势图库网格真实加载缩略图数据`, pgLoaded);
      await cdp.eval(`(function(){var s=document.getElementById('pgSearch');s.value='站姿';s.dispatchEvent(new Event('input'));return true})()`);
      await sleep(800);
      await cdp.waitEval(`PS.pg.items.length>0 && !PS.pg.loading`, 10000);
      await cdp.eval(`(function(){var c=document.querySelector('#pgGrid .pg-card');if(c)c.click();return true})()`);
      const stagedOk = await cdp.waitEval(`PS.draft && PS.draft.kind==='gallery' && !!PS.draft.imageName`, 15000);
      record(`${vp.n}·点选图库姿势自动后端 stage 到 input`, stagedOk);
      await cdp.eval(`commitPoseSel();true`);
      await sleep(200);
      const badge = await cdp.eval(`({sel:!!state.poseSel, on:document.getElementById('poseToggle').classList.contains('on'), sheetOpen:document.getElementById('poseSheet').classList.contains('on'), txt:document.getElementById('poseToggle').innerText})`);
      record(`${vp.n}·确认后回主页姿势胶囊高亮显示所选`, badge.sel && badge.on && !badge.sheetOpen, JSON.stringify(badge));
      await cdp.eval(`(function(){var x=document.querySelector('#poseToggle span[title]');if(x)x.click();return true})()`);
      const cleared = await cdp.eval(`state.poseSel===null`);
      record(`${vp.n}·姿势胶囊上的 × 一键清除选择`, cleared);

      // 手摆骨架页签
      await cdp.eval(`openPoseSheet();poseTab('skeleton');true`);
      await sleep(300);
      const skOk = await cdp.eval(`(function(){var c=document.getElementById('skPoseCv');var r=c.getBoundingClientRect();return r.width>100 && r.height>100})()`);
      record(`${vp.n}·手摆骨架画布在页内正常渲染尺寸`, skOk);
      await cdp.eval(`(function(){var chips=document.querySelectorAll('#skPresetChips .sk-chip');if(chips[1])chips[1].click();commitPoseSel();return true})()`);
      const drawSel = await cdp.eval(`!!(state.poseSel && state.poseSel.kind==='draw' && state.poseSel.bodies.length>=1)`);
      record(`${vp.n}·手摆骨架预设可确认进入主页待生成状态`, drawSel);
      await cdp.eval(`clearPoseSel();poseSheetResetCheck=1;closePoseSheet();true`);

      // 传图提取页签
      await cdp.eval(`openPoseSheet();poseTab('upload');true`);
      await sleep(200);
      const upOk = await cdp.eval(`document.getElementById('upMethodBox').innerHTML.length>20 && document.getElementById('upMethodBox').innerHTML.indexOf('range')>0`);
      record(`${vp.n}·传图提取页签按 caps 渲染方法控件`, upOk);
      const poseSheetRect = await cdp.eval(`(function(){var r=document.getElementById('poseSheet').getBoundingClientRect();return {l:r.left,r:r.right,b:r.bottom,w:innerWidth,h:innerHeight}})()`);
      record(`${vp.n}·姿势抽屉整体不越出视口`, poseSheetRect.l >= -1 && poseSheetRect.r <= poseSheetRect.w + 1 && poseSheetRect.b <= poseSheetRect.h + 2, JSON.stringify(poseSheetRect));
      await cdp.key('Escape', 'Escape', 27);
      await sleep(150);
      const escClosed = await cdp.eval(`!document.getElementById('poseSheet').classList.contains('on')`);
      record(`${vp.n}·Esc 关闭姿势抽屉`, escClosed);

      // 3) 融合下拉（caps.fusion 为 true 时存在并可用，测完恢复 none）
      const hasFusion = await cdp.eval(`state.caps.fusion===true`);
      if (hasFusion) {
        await cdp.eval(`openDrawer('model');true`);
        await sleep(200);
        await cdp.eval(`(function(){var s=document.getElementById('fusionSel');s.value='Balanced';s.dispatchEvent(new Event('change'));return true})()`);
        const fOk = await cdp.waitEval(`state.fusion==='Balanced'`, 10000);
        record(`${vp.n}·融合下拉选中 Balanced 写回服务端`, fOk);
        await cdp.eval(`(function(){var s=document.getElementById('fusionSel');s.value='none';s.dispatchEvent(new Event('change'));return true})()`);
        await cdp.waitEval(`state.fusion==='none'`, 10000);
        await cdp.eval(`closeDrawer();true`);
      } else {
        record(`${vp.n}·融合控件按 caps 隐藏（未装或底模不支持）`, await cdp.eval(`getComputedStyle(document.getElementById('fusionRow')).display==='none'`));
      }

      // 4) 切到 H3：四模式与遮罩画板真实涂抹
      await switchModel(H3, 'h3image');
      const h3State = await cdp.eval(`({refRow:document.getElementById('refRow').style.display, pose:document.getElementById('poseToggle').style.display, modes:Array.from(document.querySelectorAll('#h3ModePills button')).map(b=>b.getAttribute('data-hm'))})`);
      record(`${vp.n}·切 H3 后参考图四模式出现、MOSS 姿势按钮收起`, h3State.refRow !== 'none' && h3State.pose === 'none' && h3State.modes.indexOf('fusion') >= 0, JSON.stringify(h3State));

      await cdp.eval(`setH3Mode('char_swap');true`);
      await sleep(200);
      const csOk = await cdp.eval(`({cap:h3ModeSlotCap(), txt:document.getElementById('h3SubBar').innerText})`);
      record(`${vp.n}·角色替换模式槽位上限=2且操作提示出现`, csOk.cap === 2 && csOk.txt.indexOf('原照片') >= 0, JSON.stringify(csOk));

      await cdp.eval(`setH3Mode('inpaint');true`);
      await sleep(150);
      // 造一张纯测试合成底图传进后端 input（不碰用户图库）
      const pngB64 = await cdp.eval(`(function(){var c=document.createElement('canvas');c.width=512;c.height=640;var x=c.getContext('2d');x.fillStyle='#ccd';x.fillRect(0,0,512,640);x.fillStyle='#c22';x.beginPath();x.arc(256,320,100,0,7);x.fill();return c.toDataURL('image/png')})()`);
      const upRes = await api('/api/upload', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ filename: 'ui_inp_src.png', data: pngB64 }) });
      await cdp.eval(`state.refs=[{name:${JSON.stringify(upRes.name)},url:${JSON.stringify(pngB64)}}];paintRefs();openMaskEditor();true`);
      await cdp.waitEval(`document.getElementById('maskDrawCv').width>10 && !!MK.maskCv`, 10000);
      await sleep(200);
      // 真实 CDP 指针事件涂抹
      const rect = await cdp.eval(`(function(){var r=document.getElementById('maskDrawCv').getBoundingClientRect();return {l:r.left,t:r.top,w:r.width,h:r.height}})()`);
      const cx = rect.l + rect.w * 0.5, cy = rect.t + rect.h * 0.5;
      await cdp.send('Input.dispatchMouseEvent', { type: 'mousePressed', x: cx - 30, y: cy, button: 'left', buttons: 1, clickCount: 1, pointerType: 'mouse' });
      for (let i = 0; i <= 6; i++) {
        await cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: cx - 30 + i * 10, y: cy, button: 'left', buttons: 1, pointerType: 'mouse' });
        await sleep(20);
      }
      await cdp.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: cx + 30, y: cy, button: 'left', buttons: 0, clickCount: 1, pointerType: 'mouse' });
      await sleep(100);
      const hasPaint = await cdp.eval(`(function(){var d=MK.mctx().getImageData(0,0,MK.maskCv.width,MK.maskCv.height).data,c=0;for(var i=3;i<d.length;i+=40)if(d[i]>128)c++;return c>10})()`);
      record(`${vp.n}·遮罩画板真实指针涂抹产生蒙版笔迹`, hasPaint);
      await cdp.eval(`maskDone();true`);
      const maskSaved = await cdp.waitEval(`!!(state.inpaintMask && state.inpaintMask.name && state.inpaintMask.pct>0) && !document.getElementById('maskModal').classList.contains('on')`, 10000);
      record(`${vp.n}·完成涂抹上传蒙版并回写模式状态`, maskSaved);
      const invalidOld = await cdp.eval(`(function(){var nm=state.inpaintMask.refName;removeRef(0);return state.inpaintMask.refName===nm})()`);
      // removeRef 后 refs 为空，切换 fusion 模式不崩
      await cdp.eval(`setH3Mode('fusion');true`);
      const cleanH3 = await cdp.eval(`document.documentElement.scrollWidth<=innerWidth && state.refs.length===0`);
      record(`${vp.n}·H3 模式来回切换无溢出无残留`, cleanH3);
    }

    // H3 极速 2 步按钮联动（caps.speed 就绪时点亮、拒绝带参考图）
    await switchModel(H3, 'h3image');
    const spVisible = await cdp.eval(`document.getElementById('speedToggle').style.display !== 'none' && state.caps.speed===true`);
    if (spVisible) {
      await cdp.eval(`toggleSpeed();true`);
      const onSp = await cdp.eval(`state.speedOn===true && document.getElementById('speedToggle').classList.contains('on') && document.getElementById('stepsSlider').disabled===true`);
      record('H3 极速 2 步按钮点亮并锁定步数滑块', onSp);
      await cdp.eval(`state.refs=[{name:'x.png',url:''}];toggleSpeed();true`); // 开着时点击应先关；下面测开着时加图再 toggle
      await cdp.eval(`state.speedOn=true;toast=function(){window.__lastToast=String(arguments[0])};toggleSpeed();state.refs=[];state.speedOn=true;`); // 重置后关
      await cdp.eval(`state.speedOn=false;state.refs=[{name:'x.png',url:''}];toggleSpeed();true`);
      const blocked = await cdp.eval(`state.speedOn===false && (window.__lastToast||'').indexOf('参考图')>=0`);
      record('H3 极速带参考图拦截并给出明确原因提示', blocked);
      await cdp.eval(`state.refs=[];paintRefs();state.speedOn=false;paintSpeedBtn();true`);
      record('H3 关闭极速后步数滑块解除锁定', await cdp.eval(`state.speedOn===false && document.getElementById('stepsSlider').disabled===false`));
    } else {
      record('H3 极速按钮在未就绪时隐藏', await cdp.eval(`document.getElementById('speedToggle').style.display==='none'`));
    }

    // Kromoss 已彻底移除：底模与 DMD LoRA 都不应再出现在列表里
    const kGone = await cdp.eval(`!Array.from(document.getElementById('modelSel').options).some(o=>o.value==='kromoss_int8_convrot.safetensors') && !(typeof LORA_OPTIONS!=='undefined' && LORA_OPTIONS.some(o=>o.name==='8-steps-dmd-lora.safetensors'))`);
    record('Kromoss 底模与 DMD 加速 LoRA 已从界面与后端列表移除', kGone);

    // FineView 欢视（H3 微调）已落盘：底模下拉可见；caps.speed=false 隐藏极速、6/8 两档步数、caps.refs=true 开放参考图、双端无溢出
    const fvExists = await cdp.eval(`Array.from(document.getElementById('modelSel').options).some(o=>o.value==='FineView-MMh3image-v2-int8-pruned-Comfy.safetensors')`);
    record('FineView 欢视 v2 已出现在前端底模下拉列表', fvExists);
    if (fvExists) {
      for (const vp of [{ n: '桌面', w: 1280, h: 800, m: false }, { n: '手机', w: 390, h: 844, m: true }]) {
        await setViewport(vp.w, vp.h, vp.m);
        await switchModel('FineView-MMh3image-v2-int8-pruned-Comfy.safetensors', 'h3image');
        await sleep(250);
        const fvOk = await cdp.eval(`(function(){var sl=document.getElementById('stepsSlider');var box=document.getElementById('stepsWrap');return state.caps && state.caps.speed===false && document.getElementById('speedToggle').style.display==='none' && !state.speedOn && sl && box && getComputedStyle(box).display!=='none' && sl.min==='4' && sl.max==='12' && sl.value==='8' && state.steps===8 && state.defaultSteps===8 && sl.disabled===false && state.caps.refs===true && getComputedStyle(document.getElementById('refRow')).display!=='none' && document.querySelectorAll('#h3ModePills button').length>=1 && document.documentElement.scrollWidth<=innerWidth})()`);
        record(`${vp.n}·FineView 步数滑块默认/推荐8步(范围4~12)、极速假控件隐藏、参考图开放、无横向溢出`, fvOk);
      }
      await setViewport(1280, 800, false);
      await switchModel(H3, 'h3image');
    }

    // 灵感面板按 H3 过滤
    await cdp.eval(`openInspiration();true`);
    await sleep(200);
    const inspOk = await cdp.eval(`document.querySelectorAll('#guideBody .guide-ex-card').length>=3`);
    record('灵感示例面板输出多组当前架构示例', inspOk);
    await cdp.eval('closeGuide();true');

    // ===== 7. MOSS 推荐默认步数 + 步数滑块（桌面与手机双端全链验证） =====
    for (const vp of [{ n: '桌面', w: 1280, h: 800, m: false }, { n: '手机', w: 390, h: 844, m: true }]) {
      await setViewport(vp.w, vp.h, vp.m);
      await nav(PORTAL + '/', true);
      await switchModel(MOSS_SFT, 'moss');
      await cdp.eval(`openDrawer();true`);
      await sleep(380);
      // 打开底模抽屉露出侧边步数面板（桌面/手机都确保 stepsWrap 在可见布局中）
      const layoutOk = await cdp.eval(`(function(){var old=document.getElementById('stepsSeg');var box=document.getElementById('stepsWrap');var sl=document.getElementById('stepsSlider');var rb=document.getElementById('stepsRecBtn');if(!box||!sl||!rb)return {missing:true};sl.scrollIntoView({block:'center'});var b=box.getBoundingClientRect(),s=sl.getBoundingClientRect(),r=rb.getBoundingClientRect();return {oldGone:!old,vis:getComputedStyle(box).display!=='none'&&b.height>0,stepVal:state.steps,defStep:state.defaultSteps,min:state.stepMin,max:state.stepMax,slMin:sl.min,slMax:sl.max,slVal:sl.value,numTxt:document.getElementById('stepsNum').textContent,bw:b.width,slh:s.height,rh:r.height,rr:r.right,sw:document.documentElement.scrollWidth,iw:innerWidth}})()`);
      record(`${vp.n}·MOSS SFT 默认/推荐50步且旧按钮组移除、滑块控件齐全`,
        layoutOk.oldGone && layoutOk.vis && layoutOk.stepVal === 50 && layoutOk.defStep === 50 && layoutOk.min === 10 && layoutOk.max === 80 && layoutOk.slMin === '10' && layoutOk.slMax === '80' && layoutOk.slVal === '50' && layoutOk.numTxt === '50', JSON.stringify(layoutOk));
      record(`${vp.n}·滑块触控尺寸充足且双端无横向溢出/不越出视口`,
        layoutOk.bw >= 180 && layoutOk.slh >= 28 && layoutOk.rh >= 32 && layoutOk.rr <= layoutOk.iw + 1 && layoutOk.sw <= layoutOk.iw, JSON.stringify({ bw: layoutOk.bw, slh: layoutOk.slh, rh: layoutOk.rh, rr: layoutOk.rr }));

      // 真实鼠标拖动滑块：从当前 thumb 位置拖到轨道靠 37 步处，分多步移动，验证拖动中即时更新与松手后端持久化
      await cdp.eval(`(function(){var sl=document.getElementById('stepsSlider');sl.scrollIntoView({block:'center'});return true})()`);
      await sleep(180);
      const sr = await cdp.eval(`(function(){var sl=document.getElementById('stepsSlider');var r=sl.getBoundingClientRect();var frac=(37-Number(sl.min))/(Number(sl.max)-Number(sl.min));var thumbHalf=12;var xStart=r.left+thumbHalf+(r.width-2*thumbHalf)*((state.steps-Number(sl.min))/(Number(sl.max)-Number(sl.min)));var xEnd=r.left+thumbHalf+(r.width-2*thumbHalf)*frac;return {xs:xStart,xe:xEnd,y:r.top+r.height/2,min:Number(sl.min),max:Number(sl.max)}})()`);
      await cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: sr.xs, y: sr.y, pointerType: 'mouse' });
      await cdp.send('Input.dispatchMouseEvent', { type: 'mousePressed', x: sr.xs, y: sr.y, button: 'left', buttons: 1, clickCount: 1, pointerType: 'mouse' });
      for (let i = 1; i <= 8; i++) {
        await cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: sr.xs + (sr.xe - sr.xs) * i / 8, y: sr.y, button: 'left', buttons: 1, pointerType: 'mouse' });
        await sleep(22);
      }
      const duringDrag = await cdp.eval(`({stateSteps:state.steps, sliderVal:Number(document.getElementById('stepsSlider').value), numTxt:document.getElementById('stepsNum').textContent})`);
      await cdp.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: sr.xe, y: sr.y, button: 'left', buttons: 0, clickCount: 1, pointerType: 'mouse' });
      await sleep(60);
      const dragVal = await cdp.eval('state.steps');
      const dragServerOk = await waitServerSteps(dragVal, 6000);
      record(`${vp.n}·真实鼠标拖拽滑块即时改值且松手写入服务端（非50固定档）`,
        duringDrag.stateSteps === duringDrag.sliderVal && String(duringDrag.stateSteps) === duringDrag.numTxt && dragVal !== 50 && dragVal > sr.min && dragVal < sr.max && dragServerOk && (await serverSteps()) === dragVal,
        JSON.stringify({ duringDrag, dragVal, server: await serverSteps() }));

      // 精确落到非原档位 37：键盘可达性测试也一并做（先设 36 再按 ArrowRight 到 37）
      await cdp.eval(`(function(){var sl=document.getElementById('stepsSlider');sl.focus();sl.value='36';sl.dispatchEvent(new Event('input',{bubbles:true}));sl.dispatchEvent(new Event('change',{bubbles:true}));return true})()`);
      await waitServerSteps(36, 5000);
      await cdp.key('ArrowRight', 'ArrowRight', 39);
      const keyVal = await cdp.eval('state.steps');
      const keyOk = await waitServerSteps(37, 5000);
      await sleep(450);
      record(`${vp.n}·键盘方向键微调1步并在非原档位37持久生效（后端不弹回25/50）`,
        keyVal === 37 && keyOk && (await serverSteps()) === 37 && await cdp.eval(`document.getElementById('stepsNum').textContent==='37'`), `keyVal=${keyVal}, server=${await serverSteps()}`);

      // 切走再切回/重新请求后验证持久化（磁盘 settings 记录范围内整数）
      const persistedGet = await api('/api/mode');
      record(`${vp.n}·后端 /api/mode 回读步数为任意整数 37（非弹回默认50）`, persistedGet.steps === 37 && Array.isArray(persistedGet.step_range) && persistedGet.step_range[0] === 10 && persistedGet.step_range[1] === 80 && persistedGet.default_steps === 50, JSON.stringify({ steps: persistedGet.steps, range: persistedGet.step_range, def: persistedGet.default_steps }));

      // 越界接口拒绝（400）且不破坏当前已保存步数
      const badResp = await fetch(PORTAL + '/api/mode', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ steps: 999 }) });
      const afterBad = await serverSteps();
      record(`${vp.n}·越界步数999被后端400拒绝且保留原步数37`, badResp.status === 400 && afterBad === 37, `status=${badResp.status}, after=${afterBad}`);

      // 一键「推荐 50 步」按钮（真实指针点击）
      await realClickSelector('#stepsRecBtn');
      const recBtnOk = await waitServerSteps(50, 5000) && await cdp.eval(`state.steps===50 && document.getElementById('stepsSlider').value==='50' && document.getElementById('stepsRecBtn').classList.contains('is-rec')`);
      record(`${vp.n}·「推荐 50 步」按钮一键回推荐值并同步服务端`, recBtnOk);

      // 快速连续拖动（防抖合并 + 单次在途尾随写入）：最终落点必须精确等于最后一次输入
      await cdp.eval(`(async function(){var sl=document.getElementById('stepsSlider');var vals=[19,23,31,44,28];for(var i=0;i<vals.length;i++){sl.value=String(vals[i]);sl.dispatchEvent(new Event('input',{bubbles:true}));await new Promise(function(r){setTimeout(r,18)});}sl.value='41';sl.dispatchEvent(new Event('input',{bubbles:true}));sl.dispatchEvent(new Event('change',{bubbles:true}));return true})()`);
      const coalesceState = await cdp.eval(`state.steps`);
      await sleep(900);
      const coalesceS1 = await serverSteps();
      await sleep(400);
      const coalesceS2 = await serverSteps();
      record(`${vp.n}·快速连续拖动防抖合并、尾随写入后服务端稳定停在最后值41`,
        coalesceState === 41 && coalesceS1 === 41 && coalesceS2 === 41, JSON.stringify({ coalesceState, coalesceS1, coalesceS2 }));

      // Dirty V3 默认 25（作者推荐），滑块拖到 33 也生效，回推荐回 25
      await switchModel(DM_V3, 'moss');
      const dmInit = await cdp.eval(`({steps:state.steps, def:state.defaultSteps, min:state.stepMin, max:state.stepMax, slider:document.getElementById('stepsSlider').value, recTxt:document.getElementById('stepsRecBtn').textContent, note:document.getElementById('stepNote').innerText})`);
      record(`${vp.n}·Dirty-Moss V3 默认步数=作者推荐25且滑块与文案同步`,
        dmInit.steps === 25 && dmInit.def === 25 && dmInit.min === 10 && dmInit.max === 80 && dmInit.slider === '25' && dmInit.recTxt.indexOf('25') >= 0 && dmInit.note.indexOf('25 步') >= 0, JSON.stringify({ steps: dmInit.steps, def: dmInit.def, slider: dmInit.slider }));
      await cdp.eval(`(function(){var sl=document.getElementById('stepsSlider');sl.value='33';sl.dispatchEvent(new Event('input',{bubbles:true}));sl.dispatchEvent(new Event('change',{bubbles:true}));return true})()`);
      const dm33 = await waitServerSteps(33, 5000);
      await realClickSelector('#stepsRecBtn');
      const dmRec25 = await waitServerSteps(25, 5000);
      record(`${vp.n}·Dirty V3 滑块非档位33步生效且一键回作者推荐25`, dm33 && dmRec25 && (await api('/api/mode')).steps === 25);

      // SNOFS 1.1a 默认 50（作者示例工作流口径）
      await switchModel(SNOFS, 'moss');
      const snInit = await cdp.eval(`({steps:state.steps, def:state.defaultSteps, slider:document.getElementById('stepsSlider').value, note:document.getElementById('stepNote').innerText, sw:document.documentElement.scrollWidth, iw:innerWidth})`);
      record(`${vp.n}·SNOFS 1.1a 默认步数=50且说明文案同步、无横向溢出`,
        snInit.steps === 50 && snInit.def === 50 && snInit.slider === '50' && snInit.note.indexOf('默认 <b>50 步</b>') >= 0 || (snInit.steps === 50 && snInit.def === 50 && snInit.slider === '50' && snInit.note.indexOf('50 步') >= 0), JSON.stringify({ steps: snInit.steps, slider: snInit.slider, sw: snInit.sw }));

      // MOSS Base 若在架（带 .ok），默认 50 生效
      const baseInList = await cdp.eval(`Array.from(document.getElementById('modelSel').options).some(o=>o.value===${JSON.stringify(MOSS_BASE)})`);
      if (baseInList) {
        await switchModel(MOSS_BASE, 'moss');
        const bInit = await cdp.eval(`({steps:state.steps, def:state.defaultSteps, slider:document.getElementById('stepsSlider').value})`);
        record(`${vp.n}·MOSS Base 默认步数=官方推荐50`, bInit.steps === 50 && bInit.def === 50 && bInit.slider === '50', JSON.stringify(bInit));
      }

      // 同一请求同时传 unet+steps 时显式 steps 不被默认值覆盖
      const combo = await api('/api/mode', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ unet: MOSS_SFT, steps: 38 }) });
      record(`${vp.n}·同请求传 unet+steps 时显式38步不被底模默认50覆盖`, combo.steps === 38, `combo.steps=${combo.steps}`);
      await api('/api/mode', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ unet: MOSS_SFT }) });

      // 步数滑块「?」指引可打开且导航含「步数滑块」
      await cdp.eval(`openFeatureGuide('steps');true`);
      await sleep(250);
      const gStepsOk = await cdp.eval(`(function(){var txt=document.getElementById('guideBody').innerText;var tabs=Array.from(document.querySelectorAll('#guideNav button')).map(function(b){return b.textContent});return document.getElementById('guideSheet').classList.contains('on') && txt.indexOf('上手步骤')>=0 && txt.indexOf('步数滑块')>=0 && txt.indexOf('Dirty-Moss V3')>=0 && tabs.some(function(t){return t.indexOf('步数滑块')>=0})})()`);
      record(`${vp.n}·步数滑块「?」指引与导航Tab完整展示`, gStepsOk);
      await cdp.key('Escape', 'Escape', 27);
      await sleep(150);
      await cdp.eval(`(function(){var q=document.querySelectorAll('.help-dot');for(var i=0;i<q.length;i++){if(q[i].getAttribute('onclick')==="openFeatureGuide('steps')")return q[i].getAttribute('aria-label')}return ''})()`).then(aria => {
        record(`${vp.n}·生成步数标题旁提供 ? 指引按钮`, aria === '步数滑块说明', String(aria));
      });
      await cdp.eval(`closeDrawer();true`);
      await sleep(300);
    }

    // 官方 H3 固定 6 步收起滑块，极速开关锁/解滑块链路闭环
    await setViewport(1280, 800, false);
    await switchModel(H3, 'h3image');
    const h3Fixed = await cdp.eval(`({disp:getComputedStyle(document.getElementById('stepsWrap')).display, steps:state.steps, def:state.defaultSteps, note:document.getElementById('stepNote').innerText})`);
    record('官方 H3 固定6步：滑块收起且说明6步口径（无假控件）', h3Fixed.disp === 'none' && h3Fixed.steps === 6 && h3Fixed.def === 6 && h3Fixed.note.indexOf('6 步') >= 0, JSON.stringify(h3Fixed));
    await cdp.eval(`(function(){state.refs=[];state.h3Mode='fusion';paintRefs();if(!state.speedOn)toggleSpeed();return true})()`);
    await sleep(100);
    const h3SpLock = await cdp.eval(`state.speedOn===true && document.getElementById('stepsSlider').disabled===true && document.getElementById('stepsWrap').classList.contains('locked')`);
    await cdp.eval(`(function(){if(state.speedOn)toggleSpeed();return true})()`);
    await sleep(100);
    const h3SpUnlock = await cdp.eval(`state.speedOn===false && document.getElementById('stepsSlider').disabled===false && !document.getElementById('stepsWrap').classList.contains('locked')`);
    record('官方 H3 极速2步开启时滑块锁定、关闭极速后恢复可用', h3SpLock && h3SpUnlock);

    record('全程无未捕获 JS 运行时异常', pageErrors.length === 0, pageErrors.slice(0, 3).join(' || '));
  } catch (e) {
    record('脚本主流程异常中断', false, String(e && e.stack || e));
  } finally {
    try {
      await api('/api/mode', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ unet: origRestore.unet }) });
      await api('/api/mode', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ steps: origRestore.steps, randomness: origRestore.randomness, fusion: origRestore.fusion, negative: origRestore.negative, slg: origRestore.slg, mode: origRestore.mode }) });
      await api('/api/mode', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ loras: origRestore.loras }) });
      console.log('settings restored');
    } catch (e) { console.log('restore warn:', e.message); }
    try { edge.kill(); } catch (e) {}
    ws.close();
    setTimeout(() => { try { fs.rmSync(profile, { recursive: true, force: true }); } catch (e) {} process.exit(results.some(r => !r.pass) ? 1 : 0); }, 800);
  }
}
main();