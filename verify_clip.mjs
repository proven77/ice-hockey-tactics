// Run against a dedicated headless Chrome and the three geometry-only services.
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {mkdir, readFile, readdir, writeFile} from "node:fs/promises";
import {resolve, join} from "node:path";
const out=resolve(process.argv[2]);
const basePort=Number(process.argv[3]??8780);
await mkdir(out,{recursive:true});
assert.equal((await readdir(out)).length,0,"Choose an empty download directory");
const cdp="http://127.0.0.1:9234";
const tab=await (await fetch(cdp+"/json/new?about:blank",{method:"PUT"})).json();
const ws=new WebSocket(tab.webSocketDebuggerUrl);
await new Promise((ok,fail)=>{ws.onopen=ok;ws.onerror=fail});
let seq=0;
const tasks=new Map();
ws.onmessage=({data})=>{
  const {id,result,error}=JSON.parse(data);
  if(!tasks.has(id))return;
  const task=tasks.get(id);tasks.delete(id);
  if(error)task.fail(Error(error.message));else task.ok(result);
};
const call=(method,params={})=>new Promise((ok,fail)=>{
  tasks.set(++seq,{ok,fail});ws.send(JSON.stringify({id:seq,method,params}));
});
async function js(expression) {
  const result=await call("Runtime.evaluate",{expression,returnByValue:true,awaitPromise:true});
  if(result.exceptionDetails)throw Error(result.exceptionDetails.exception?.description||result.exceptionDetails.text);
  return result.result.value;
}
const pause=ms=>new Promise(ok=>setTimeout(ok,ms));
async function wait(test,attempts=450) {
  for(let i=0;i<attempts;i++){if(await test())return;await pause(100)}
  throw Error("Timed out: "+await js("document.body.innerText"));
}
const check=expr=>wait(()=>js(expr));
const generated=async expr=>{
  await wait(()=>js("("+expr+") || (!el('generate').disabled && el('output').hidden)"),6000);
  assert.ok(await js(expr),await js("el('image-note').textContent"));
};
const click=id=>js("document.getElementById('"+id+"').click()");
async function visit(port,frame){
  await call("Page.navigate",{url:"http://127.0.0.1:"+port+"/?frame="+frame});
  await call("Page.bringToFront");
  await check("location.port==='"+port+"' && document.querySelector('#timestamp')?.textContent && document.querySelector('#status').textContent !== '讀取影格…'");
  await js("window.el=id=>document.getElementById(id);true");
}
async function screenshot(name){
  const capture=await call("Page.captureScreenshot",{format:"png",captureBeyondViewport:true});
  await writeFile(join(out,name+".png"),Buffer.from(capture.data,"base64"));
}
async function exportPlan(frame,letter){
  for(const id of ["report","png","movie"])await click(id);
  const base="frame-"+frame+"-"+letter+"-";
  await wait(async()=>{const names=await readdir(out);return ["review.json","analysis.png","tactical.mp4"].every(k=>names.includes(base+k))});
  return JSON.parse(await readFile(join(out,base+"review.json"),"utf8"));
}
async function target(x,y) {
  const r=await js("el('board').getBoundingClientRect().toJSON()");
  const pos={x:r.x+x*r.width/60.96,y:r.y+y*r.height/25.908,button:"left",clickCount:1};
  await call("Input.dispatchMouseEvent",{...pos,type:"mousePressed",buttons:1});
  await call("Input.dispatchMouseEvent",{...pos,x:pos.x+3,type:"mouseMoved",buttons:1});
  await call("Input.dispatchMouseEvent",{...pos,type:"mouseReleased",buttons:0});
  await check("!el('report').disabled");
}
const rows=[];
async function canvasDrag(id,fx,fy,delta=0){
  const rect=await js("el('"+id+"').scrollIntoView({block:'center'});el('"+id+"').getBoundingClientRect().toJSON()");
  const pos={x:rect.x+fx*rect.width,y:rect.y+fy*rect.height,button:"left",clickCount:1};
  await call("Input.dispatchMouseEvent",{...pos,type:"mousePressed",buttons:1});
  if(delta)await call("Input.dispatchMouseEvent",{...pos,x:pos.x+delta,type:"mouseMoved",buttons:1});
  await call("Input.dispatchMouseEvent",{...pos,x:pos.x+delta,type:"mouseReleased",buttons:0});
}
async function loadLocal(selector,name){
  const {root}=await call("DOM.getDocument");
  const {nodeId}=await call("DOM.querySelector",{nodeId:root.nodeId,selector});
  await call("DOM.setFileInputFiles",{nodeId,files:[join(out,name)]});
}
async function checkDraft(){
  await js("el('examples').value='506';true");await click("example");
  await check("!el('editor').hidden && el('draft-guide').textContent.includes('3/3')");
  assert.equal(await js("!el('confirmed').checked && !el('draft-checked').checked && el('generate').disabled"),true);
  await click("export-draft");
  const base="frame-506-A-";
  await wait(async()=> (await readdir(out)).includes(base+"draft.json"));
  await click("confirmed");await click("draft-checked");await check("!el('preview').disabled");
  await click("preview");await check("!el('output').hidden && !el('save-image').disabled");
  await click("save-image");await wait(async()=> (await readdir(out)).includes(base+"preview.png"));
  await click("generate");await generated("!el('contact-view').hidden && !el('generate').disabled");
  await click("save-image");await wait(async()=> (await readdir(out)).includes(base+"redraw.png"));
  await screenshot("draft-studio");
  // Exercise the measurement widget with a synthetic offset, then clear it before export.
  await canvasDrag("contact-zoom",.61,.5);
  await check("el('contact-note').textContent.includes('超出門檻')");
  await click("clear-contact");
  const item=await exportPlan(506,"A");
  const comparison=item.image_comparison;
  assert.equal(comparison.contact_check,undefined);
  assert.equal(comparison.cached,true);
  assert.equal(item.draft_edits.binding,comparison.job.binding);
  assert.equal(item.evidence.puck,"gap_candidate");
  assert.equal(createHash("sha256").update(await readFile(join(out,base+"redraw.png"))).digest("hex"),comparison.job.sha256);
  await js("el('brush').value='erase';el('brush').onchange();true");
  await canvasDrag("detail",.46,.48,24);
  assert.equal(await js("el('output').hidden && el('contact-view').hidden && !el('draft-checked').checked && el('draft-guide').textContent.includes('筆跡 2')"),true);
  await click("undo");await check("el('draft-guide').textContent.includes('筆跡 1')");
  await js("el('brush').value='joint';el('brush').onchange();el('joint').value='nose';true");
  await canvasDrag("detail",.56,.32);
  await check("el('draft-guide').textContent.includes('關節 15')");
  await click("reset-draft");await check("el('draft-guide').textContent.includes('0/3')");
  const {source,edits,foot}=JSON.parse(await readFile(join(out,base+"draft.json"),"utf8"));
  const [x,y,w,h]=source.crop;
  const mark=async ([u,v],du=0)=>{
    const width=await js("el('detail').getBoundingClientRect().width");
    await canvasDrag("detail",(u-x+.5)/w,(v-y+.5)/h,du*width/w);
  };
  await js("el('brush').value='foot';el('brush').onchange();true");
  await mark(foot);
  assert.equal(await js("el('confirmed').checked"),false);
  await js("el('brush').value='joint';el('brush').onchange();el('joint').value='l_wrist';true");
  await mark(edits.joints.l_wrist);
  await js("el('brush').value='stick';el('brush').onchange();true");
  for(const pixel of edits.stick)await mark(pixel);
  await click("confirmed");await click("draft-checked");await check("!el('preview').disabled");
  await click("preview");
  await check("el('image-note').textContent.includes('保護區') && el('output').hidden");
  await js("el('brush').value='erase';el('brush').onchange();el('stroke-width').value='10';true");
  await mark([778,418],23);
  await click("draft-checked");await check("!el('preview').disabled");
  await click("preview");await check("!el('output').hidden && !el('save-image').disabled");
  await click("reset-draft");
  await loadLocal("#draft-file",base+"draft.json");
  await check("el('draft-guide').textContent.includes('3/3') && !el('confirmed').checked && !el('draft-checked').checked");
  await click("close-draft");await check("el('editor').hidden && el('studio').hidden");
  await loadLocal("#file",base+"review.json");
  await check("!el('editor').hidden && !el('confirmed').checked && !el('draft-checked').checked && el('output').hidden");
  await js("el('examples').value='827';true");await click("example");
  await check("el('frame').value==='827' && el('track').value==='64' && !el('draft-panel').hidden");
  await click("extract");await check("!el('editor').hidden && el('draft-checked').disabled && el('generate').disabled");
  await loadLocal("#draft-file",base+"draft.json");
  await check("el('draft-state').textContent.includes('版本不同')");
  rows.push({frame:506,checked_cache:true,reset:true,stale_rejected:true,occlusion_flag:true,contact_widget:true,
    confirmed_protection:true,reconstructed_draft:true});
}
try{
  await call("Emulation.setDeviceMetricsOverride",{width:1440,height:1080,deviceScaleFactor:1,mobile:false});
  await call("Page.setDownloadBehavior",{behavior:"allow",downloadPath:out});
  await visit(basePort,12);
  await click("example");
  await check("el('calibration').textContent.includes('載入案例')");
  await click("confirmed");await click("shot");
  await check("el('cover').textContent.includes('93.6%')");
  await screenshot("comparison");
  const a=await exportPlan(12,"A");assert.equal(a.plans[0].defense.after.central_blocked,true);
  await click("b");await check("!el('report').disabled");
  const b=await exportPlan(12,"B");assert.equal(b.plans[1].defense.after.central_blocked,false);
  assert.deepEqual(a.plans,b.plans);
  const times=[];
  for(let i=0;i<20;i++){
    const start=performance.now();
    await target(55.5+i*.015,14.2);
    await js("new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(()=>ok(true))))");
    times.push(performance.now()-start);
  }
  await click("next");
  await check("el('frame').value==='13' && !el('confirmed').checked && el('report').disabled");
  const doc=await call("DOM.getDocument");
  const {nodeId}=await call("DOM.querySelector",{nodeId:doc.root.nodeId,selector:"#file"});
  await call("DOM.setFileInputFiles",{nodeId,files:[join(out,"frame-12-A-review.json")]});
  await check("el('frame').value==='12' && el('calibration').textContent.includes('載入案例') && !el('confirmed').checked");
  await click("confirmed");await click("shot");
  await check("el('cover').textContent.includes('93.6%')");
  rows.push({example:true,load_export_roundtrip:true,targets:a.request.targets,drag_ms:times,
    p95_ms:times.slice().sort((a,b)=>a-b)[Math.ceil(times.length*.95)-1]});
  await click("transfer");
  await check("el('frame').value==='13' && el('flow-note').textContent.includes('留出') && !el('confirmed').checked");
  assert.equal(await js("el('transfer').disabled && el('report').disabled"),true);
  await click("confirmed");await click("shot");
  await check("!el('report').disabled");
  const carried=await exportPlan(13,"A");
  assert.equal(carried.evidence.calibration,"optical_flow");
  assert.deepEqual(carried.request.targets,a.request.targets);
  assert.equal(carried.request.track_id,a.request.track_id);
  rows.push({frame:13,from:12,holdout:carried.evidence.transfer.holdout_median_px});
  await js("el('examples').value='827';true");await click("example");
  await check("el('frame').value==='827' && el('track').value==='64' && !el('confirmed').checked");
  await click("confirmed");await click("shot");
  await check("el('b').textContent.includes('28.5%')");
  const second=await exportPlan(827,"A");
  assert.equal(second.evidence.puck,"manual");
  assert.deepEqual(second.plans.map(p=>p.defense.after.central_blocked),[true,false]);
  rows.push({frame:827,manual_puck:true,targets:second.request.targets});
  await visit(basePort,397);await check("!el('puck-suggestion').hidden");
  await click("use-hint");await check("el('puck-suggestion').hidden && !el('shot').checked");
  await js("document.querySelector('[data-mode=puck]').click()");
  await click("clear");await check("!el('puck-suggestion').hidden");
  rows.push({frame:397,unconfirmed_candidate:true});
  if(process.argv[5]==="drafts")await checkDraft();
  if(process.argv[4]==="studio"){
    await js("el('examples').value='592';true");await click("example");
    await check("el('frame').value==='592' && el('track').value==='32' && !el('confirmed').checked");
    await click("confirmed");await click("shot");await check("!el('preview').disabled");
    await click("preview");await check("!el('output').hidden && !el('save-image').disabled");
    await click("save-image");await wait(async()=> (await readdir(out)).includes("frame-592-A-preview.png"));
    await click("generate");await generated("!el('generate').disabled && !el('output').hidden");
    await click("save-image");await wait(async()=> (await readdir(out)).includes("frame-592-A-redraw.png"));
    const studioReport=await exportPlan(592,"A");
    assert.equal(studioReport.image_comparison.job.source_track_id,6);
    assert.equal(studioReport.image_comparison.job.track_id,32);
    await screenshot("studio");
    await click("b");await check("el('output').hidden && el('save-image').disabled && !el('preview').disabled");
    await js("el('track').value='17';el('track').dispatchEvent(new Event('change'));true");
    assert.equal(await js("el('preview').disabled && el('generate').disabled"),true);
    rows.push({frame:592,preview:true,redraw:true,wrong_player_disabled:true});
  }
  await visit(basePort,829);await js("el('track').value='56';el('track').dispatchEvent(new Event('change'));true");
  await click("confirmed");await target(52,12);await click("b");await target(53,13);
  const partial=await exportPlan(829,"B");assert.equal(partial.plans[1].defense.status,"needs_review");
  // Simulated release times for exercising the UI only. No event label is saved.
  await js("el('release').value=838;el('release').dispatchEvent(new Event('input'));true");
  await click("peek");await check("el('strip').children.length===5 && !el('choose-release').disabled");
  await click("earlier");await check("!el('choose-release').disabled && el('event-note').textContent.includes('837')");
  await click("later");await check("!el('choose-release').disabled && el('event-note').textContent.includes('838')");
  await screenshot("release-window");await click("choose-release");
  assert.equal(await js("el('time-ok').checked"),false);
  await click("time-ok");await check("el('timing').textContent.includes('最低平均速率')");
  await js("el('release-from').value=836;el('release-from').dispatchEvent(new Event('input'));true");
  assert.equal(await js("el('time-ok').checked"),false);
  await click("time-ok");await check("el('timing').textContent.includes('出手區間估計')");
  rows.push({simulated_release_interval:true});
  await js("el('release').value=845;el('release').dispatchEvent(new Event('input'));true");
  await click("time-ok");await check("el('timing').textContent.includes('跳點')");
  rows.push({frame:829,missing_posts:true});
  await visit(basePort+1,192);await js("el('track').value='20';el('track').dispatchEvent(new Event('change'));true");
  await click("confirmed");await target(10,9);
  const missing=await exportPlan(192,"A");assert.equal(missing.evidence.puck,"missing");
  assert.equal(missing.plans[0].defense.after,undefined);
  rows.push({frame:192,missing_puck:true});
  await visit(basePort+2,48);await check("el('status').textContent.includes('缺少冰場校正')");
  if(process.argv[5]==="drafts"){
    await js("el('track').value='14';el('track').dispatchEvent(new Event('change'));true");
    await click("extract");await check("el('draft-state').textContent.includes('64 px') && el('editor').hidden");
  }
  assert.equal(await js("el('report').disabled && el('movie').disabled"),true);
  rows.push({frame:48,missing_matrix:true});
  await writeFile(join(out,"checks.json"),JSON.stringify(rows,null,2));
  console.log(JSON.stringify(rows));
}finally{ws.close();await fetch(cdp+"/json/close/"+tab.id)}
