// 造相门户 Noir Rosé 视觉/交互回归：真实 Edge 无头 + CDP，不弹可见窗口。
// 覆盖：模型卡片、画幅卡片、自定义尺寸、双快捷入口、双视口布局、首屏请求顺序。
const { spawn } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');
const PORTAL = 'http://127.0.0.1:8000';
const CDP_PORT = 9334;
const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const OUT = 'D:\\ZaoXiang\\docs\\ui-check';
const H3 = 'minimax_h3_image_pruned_int8_convrot.safetensors';
const results = [];
const pageErrors = [];
let originalSettings = null;
const sleep = ms => new Promise(r => setTimeout(r, ms));
function record(name, pass, detail='') {
  results.push({name, pass, detail});
  console.log((pass ? 'PASS' : 'FAIL') + ' | ' + name + (detail ? ' | ' + detail : ''));
}
async function api(p, opt) { const r = await fetch(PORTAL + p, opt); return r.json(); }
class CDP {
  constructor(ws) {
    this.ws = ws; this.id = 0; this.pending = new Map();
    ws.addEventListener('message', ev => {
      const m = JSON.parse(ev.data);
      if (m.method === 'Runtime.exceptionThrown') pageErrors.push(m.params.exceptionDetails.text || 'exception');
      if (m.id && this.pending.has(m.id)) {
        const {resolve, reject, timer} = this.pending.get(m.id); this.pending.delete(m.id); clearTimeout(timer);
        m.error ? reject(new Error(JSON.stringify(m.error))) : resolve(m.result);
      }
    });
  }
  send(method, params={}) {
    const id = ++this.id;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => { if(this.pending.has(id)){this.pending.delete(id);reject(new Error(method+' timeout'));} }, 30000);
      this.pending.set(id, {resolve, reject, timer}); this.ws.send(JSON.stringify({id, method, params}));
    });
  }
  async eval(expression) {
    const r = await this.send('Runtime.evaluate', {expression, returnByValue:true, awaitPromise:true});
    if (r.exceptionDetails) throw new Error('page eval: '+JSON.stringify(r.exceptionDetails.exception));
    return r.result.value;
  }
  async waitEval(expression, timeout=20000) {
    const t0 = Date.now();
    while(Date.now()-t0 < timeout) { try { if(await this.eval(expression)) return true; } catch(e){} await sleep(250); }
    return false;
  }
}
async function main() {
  fs.mkdirSync(OUT, {recursive:true});
  const orig = await api('/api/mode');
  originalSettings = orig;
  const origUnet = orig.unet, origLoras = orig.loras || [];
  console.log('orig='+origUnet+' arch='+orig.arch);
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'zx_visual_'));
  const edge = spawn(EDGE, ['--headless=new','--disable-gpu','--no-first-run','--no-default-browser-check',
    '--remote-debugging-port='+CDP_PORT,'--remote-allow-origins=*','--user-data-dir='+profile,'about:blank'], {stdio:'ignore'});
  let target;
  for(let i=0;i<40 && !target;i++){ await sleep(400); try{const a=await (await fetch('http://127.0.0.1:'+CDP_PORT+'/json/list')).json();target=a.find(x=>x.type==='page');}catch(e){} }
  if(!target) throw new Error('no CDP target');
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((res,rej)=>{ws.addEventListener('open',res);ws.addEventListener('error',rej);});
  const cdp = new CDP(ws);
  await cdp.send('Page.enable'); await cdp.send('Runtime.enable');
  async function load(w,h,mobile){
    await cdp.send('Page.addScriptToEvaluateOnNewDocument',{source:"try{if(location.origin.indexOf('8000')>0)localStorage.setItem('zx_tour_done_v2','1')}catch(e){}"});
    await cdp.send('Emulation.setDeviceMetricsOverride',{width:w,height:h,deviceScaleFactor:mobile?3:1,mobile});
    await cdp.send('Page.navigate',{url:PORTAL+'/'});
    if(!await cdp.waitEval(`document.readyState==='complete' && window.state && state.caps && document.querySelectorAll('#modelGrid .model-card').length>0 && document.querySelectorAll('#sizeGrid .size-card').length>0`,20000)) throw new Error('page init timeout');
    await sleep(250);
    await cdp.waitEval(`(function(){var i=document.querySelector('.empty-muse');return !i||(i.complete&&i.naturalWidth>0)})()`,3000);
  }
  async function shot(name){
    const r = await cdp.send('Page.captureScreenshot',{format:'png',captureBeyondViewport:false});
    fs.writeFileSync(path.join(OUT,name+'.png'),Buffer.from(r.data,'base64'));
  }
  for(const vp of [{n:'desktop',w:1280,h:900,m:false},{n:'mobile',w:390,h:844,m:true}]){
    // 每个视口从同一用户基线出发，避免上一轮跨架构切换影响尺寸档位断言。
    await api('/api/mode',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({unet:origUnet,loras:origLoras})});
    await load(vp.w,vp.h,vp.m);
    const base = await cdp.eval(`(function(){return {
      vw:innerWidth,scrollW:document.documentElement.scrollWidth,
      models:document.querySelectorAll('#modelGrid .model-card').length,
      serverModels:document.querySelectorAll('#modelSel option').length,
      sizes:document.querySelectorAll('#sizeGrid .size-card').length,
      serverSizes:state.sizeOptions.length,
      quickModel:document.getElementById('modelQuickLabel').textContent,
      quickSize:document.getElementById('sizeQuickLabel').textContent,
      museLoaded:(function(){var i=document.querySelector('.empty-muse');return !!(i&&i.complete&&i.naturalWidth>0)})(),
      afterDark:document.querySelector('.drawer-title small').textContent.includes('AFTER DARK'),
      composer:(function(){var r=document.querySelector('.composer').getBoundingClientRect();return {left:r.left,right:r.right,width:r.width}})(),
      modelRect:(function(){var r=document.getElementById('modelQuick').getBoundingClientRect();return {width:r.width,height:r.height}})(),
      resources:performance.getEntriesByType('resource').map(function(r){return {name:r.name,start:r.startTime}})
    }})()`);
    record(vp.n+' 首屏无横向溢出',base.scrollW<=base.vw,'vw='+base.vw+' scrollW='+base.scrollW);
    record(vp.n+' 模型/分辨率卡片由服务端数据生成',base.models===base.serverModels && base.sizes===base.serverSizes,'models='+base.models+' sizes='+base.sizes);
    record(vp.n+' 底部当前模型/画幅已显示',base.quickModel.length>1 && !/读取中/.test(base.quickModel) && /×|跟随/.test(base.quickSize),base.quickModel+' / '+base.quickSize);
    record(vp.n+' After Dark 点缀与线稿素材就位',base.museLoaded&&base.afterDark,'muse='+base.museLoaded+' label='+base.afterDark);
    record(vp.n+' 创作台完整落在视口内',base.composer.left>=-1 && base.composer.right<=base.vw+1,JSON.stringify(base.composer));
    if(vp.m) record('手机快捷入口触控高度>=44px',base.modelRect.height>=44,'h='+base.modelRect.height);
    const imgReq=base.resources.find(r=>r.name.includes('/api/images?'));
    const scanReq=base.resources.find(r=>r.name.includes('/api/scan'));
    record(vp.n+' 图墙请求先于目录扫描（首屏不等扫描）',!!imgReq && !!scanReq && imgReq.start<scanReq.start,'images='+Math.round(imgReq&&imgReq.start)+' scan='+Math.round(scanReq&&scanReq.start));
    await shot(vp.n+'-home');

    // 从用户快捷入口进入分辨率，选 16:9 档并验证三处同步。
    await cdp.eval(`document.getElementById('sizeQuick').click()`);
    await cdp.waitEval(`document.getElementById('drawer').classList.contains('open')`);
    // 从当前架构的真实尺寸表挑一个横图档；没有横图就挑下一档，不写死某架构尺寸。
    const targetSize = await cdp.eval(`(function(){var o=(state.sizeOptions||[]).find(function(x){return x[0]>x[1]}) || (state.sizeOptions||[])[1] || state.sizeOptions[0];return {key:o[0]+'x'+o[1],w:o[0],h:o[1],label:o[2]}})()`);
    await cdp.eval(`(function(){var b=Array.from(document.querySelectorAll('#sizeGrid .size-card')).find(function(x){return x.getAttribute('data-size')==='${targetSize.key}'});if(!b)throw Error('size card missing');b.click();return true})()`);
    const sizeState = await cdp.eval(`({w:state.width,h:state.height,sel:document.getElementById('sizeSel').value,quick:document.getElementById('sizeQuickLabel').textContent,on:document.querySelectorAll('#sizeGrid .size-card.on').length})`);
    record(vp.n+' 图形化分辨率一点即选且三处同步',sizeState.w===targetSize.w&&sizeState.h===targetSize.h&&sizeState.sel===targetSize.key&&sizeState.on===1&&sizeState.quick.includes(targetSize.label),JSON.stringify(sizeState));

    // 自定义：按当前架构验证 16/32 对齐；H3 用 4MP 附近，MOSS 用 1.5MP 附近。
    const archNow = await cdp.eval('state.arch');
    const raw = archNow==='h3image'?[2001,2001]:[1100,1400];
    const expected = archNow==='h3image'?[2016,2016]:[1104,1408];
    await cdp.eval(`document.getElementById('customSizeToggle').click()`);
    await cdp.eval(`(function(){var w=document.getElementById('sizeW'),h=document.getElementById('sizeH');w.value='${raw[0]}';h.value='${raw[1]}';w.dispatchEvent(new Event('change'));h.dispatchEvent(new Event('change'));return true})()`);
    const custom = await cdp.eval(`({w:state.width,h:state.height,expanded:document.getElementById('customSizeToggle').getAttribute('aria-expanded'),shown:document.getElementById('sizeCustom').style.display})`);
    record(vp.n+' 自定义尺寸按 '+ (archNow==='h3image'?32:16) +' 对齐并即时回显',custom.w===expected[0]&&custom.h===expected[1]&&custom.expanded==='true'&&custom.shown==='grid',JSON.stringify(custom));

    // 模型卡片真实点击：跨架构后 LoRA/尺寸/选中态同步，不经过隐藏 select。
    await cdp.eval(`document.getElementById('modelQuick').click()`);
    const targetName = orig.arch==='moss'?H3:origUnet;
    await cdp.eval(`(function(){var b=document.querySelector('#modelGrid .model-card[data-unet="'+${JSON.stringify(targetName)}+'"]');if(!b)throw Error('model card missing');b.click();return true})()`);
    const switched = await cdp.waitEval(`state.unet===${JSON.stringify(targetName)} && state.modelSwitching===false`,25000);
    const after = await cdp.eval(`({arch:state.arch,selected:document.querySelectorAll('#modelGrid .model-card.on').length,aria:document.querySelector('#modelGrid .model-card.on')&&document.querySelector('#modelGrid .model-card.on').getAttribute('aria-selected'),loras:document.querySelectorAll('#loraList .lora-item').length,sizes:document.querySelectorAll('#sizeGrid .size-card').length,serverSizes:state.sizeOptions.length})`);
    const srv = await api('/api/mode');
    record(vp.n+' 模型卡片完成跨架构切换',switched && after.arch===srv.arch && after.selected===1 && after.aria==='true',JSON.stringify(after));
    record(vp.n+' 切换后 LoRA 与新尺寸表立即同步',after.loras===(srv.lora_options||[]).length && after.sizes===after.serverSizes,'loras='+after.loras+' sizes='+after.sizes);
    await shot(vp.n+'-drawer');
    await cdp.eval(`document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}))`);
    record(vp.n+' Escape 关闭抽屉',await cdp.waitEval(`!document.getElementById('drawer').classList.contains('open')`));
  }
  await api('/api/mode',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({unet:origUnet,loras:origLoras})});
  const fin=await api('/api/mode');
  record('测后恢复原底模与 LoRA',fin.unet===origUnet&&JSON.stringify(fin.loras)===JSON.stringify(origLoras),fin.unet);
  record('整轮无 JavaScript 未捕获异常',pageErrors.length===0,pageErrors.join(' | '));
  ws.close(); edge.kill();
  const fails=results.filter(r=>!r.pass); console.log('SUMMARY: '+(results.length-fails.length)+'/'+results.length+' passed');
  process.exit(fails.length?1:0);
}
main().catch(async e=>{
  console.log('FATAL: '+(e&&e.stack||e));
  if(originalSettings){
    try{await api('/api/mode',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({unet:originalSettings.unet,loras:originalSettings.loras||[]})});console.log('已恢复测试前设置');}catch(err){console.log('恢复设置失败：'+err);}
  }
  process.exit(2);
});
