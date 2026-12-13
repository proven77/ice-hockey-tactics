// Requires serve-test servers, a fresh isolated review directory, and headless Chrome CDP 9234.
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {mkdir, readFile, readdir, writeFile} from "node:fs/promises";
import {resolve, join} from "node:path";
import {request as httpRequest} from "node:http";
const api = (url,body)=>new Promise((yes,no)=>{
  const content=body===undefined?null:JSON.stringify(body);
  const req=httpRequest(url,{method:content?"POST":"GET",headers:content?{"Content-Type":"application/json","Content-Length":Buffer.byteLength(content)}:{}},res=>{
    const chunks=[];res.on("data",data=>chunks.push(data));res.on("error",no);
    res.on("end",()=>{try{yes({status:res.statusCode,value:JSON.parse(Buffer.concat(chunks).toString("utf8"))});}catch(error){no(error);}});
  });req.on("error",no);req.end(content);
});
const out = resolve(process.argv[2] || "output-videos/whatif-defense-step5-4-7/browser");
const ports = [Number(process.argv[3] || 8891), Number(process.argv[4] || 8892)];
await mkdir(out, {recursive: true});
const tab = await (await fetch("http://127.0.0.1:9234/json/new?about:blank", {method:"PUT"})).json();
const ws = new WebSocket(tab.webSocketDebuggerUrl);
await new Promise((yes,no)=>{ws.onopen=yes;ws.onerror=no;});
let id=0;
const pending = new Map();
ws.onmessage = ({data})=>{const m=JSON.parse(data);if(!m.id)return;const p=pending.get(m.id);pending.delete(m.id);m.error?p.no(Error(JSON.stringify(m.error))):p.yes(m.result);};
const call = (method,params={})=>new Promise((yes,no)=>{pending.set(++id,{yes,no});ws.send(JSON.stringify({id,method,params}));});
const pause = ms=>new Promise(yes=>setTimeout(yes,ms));
const js = async expression=>{const r=await call("Runtime.evaluate",{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(r.exceptionDetails.exception?.description||r.exceptionDetails.text);return r.result.value;};
const wait=async(predicate,timeout=18000)=>{const until=Date.now()+timeout;while(Date.now()<until){const r=await predicate();if(r)return r;await pause(80);}throw Error("Timed out: "+await js("[document.querySelector('#archive-error')?.textContent,document.querySelector('#human-save-status')?.textContent].join(' / ')"));};
const click = selector=>js(`document.querySelector(${JSON.stringify(selector)}).click()`);
const change = (selector,value)=>js(`(()=>{const e=document.querySelector(${JSON.stringify(selector)});e.value=${JSON.stringify(value)};e.dispatchEvent(new Event('change',{bubbles:true}));return true})()`);
const humanReady=()=>wait(()=>js("document.querySelector('#human-panel') && !document.querySelector('#human-panel').hidden && !document.querySelector('#save-report').disabled"));
async function load(entry){
  await change("#archive-select",entry.id);await click("#archive-load");
  await wait(()=>js(`!document.querySelector('#pose-result').disabled && document.querySelector('#redraw-status').textContent.includes(${JSON.stringify(entry.image_sha256.slice(0,12))})`));
  if(await js("document.querySelector('#human-panel').hidden"))await click("#pose-result");
  await humanReady();
}
async function saved(){await wait(()=>js("document.querySelector('#human-save-status').textContent.includes('已儲存') && !document.querySelector('#save-report').disabled"));}
async function exports(directory,animation=false){
  await mkdir(directory,{recursive:true});
  await call("Page.setDownloadBehavior",{behavior:"allow",downloadPath:directory});
  for(const kind of ["clean","annotated","report",...(animation?["animation"]:[])])await click("#save-"+kind);
  const files=["what-if.png","what-if-annotated.png","report.json",...(animation?["tactical-path.mp4"]:[])];
  await wait(async()=>{const names=await readdir(directory);return files.every(n=>names.includes(n));});
  return JSON.parse(await readFile(join(directory,"report.json"),"utf8"));
}
const records=[];
async function conflictCheck(host,entry){
  await load(entry);
  const snapshot=(await api(host+"/archive/result?id="+entry.id)).value;
  const response=await api(host+"/archive/review",{
    id:entry.id,binding_hash:snapshot.binding_hash,revision:snapshot.report.human_review.revision,decision:"unclear",
    point:null,plausible:false,repair_quality:"unclear",notes:"外部分頁合成修改，不是人工品質證據"});
  assert.equal(response.status,200);
  await click("#plausible");
  await wait(()=>js("document.querySelector('#human-save-status').textContent.includes('請重新載入')"));
  assert.equal(await js("document.querySelector('#save-report').disabled"),true);
  await load(entry);
  assert.equal(await js("document.querySelector('#human-notes').value"),"外部分頁合成修改，不是人工品質證據");
  assert.equal(await js("document.querySelector('#save-report').disabled"),false);
}
async function validationCheck(entry){
  await load(entry);
  for(const value of await js("[...document.querySelectorAll('#failure-reasons input:checked')].map(e=>e.value)")){
    await click(`#failure-reasons input[value="${value}"]`);await saved();
  }
  await click("#human-reject");
  await wait(()=>js("document.querySelector('#human-save-status').textContent.includes('請檢查欄位')"));
  assert.equal(await js("document.querySelector('#save-report').disabled"),true);
  await click('#failure-reasons input[value="source_repair"]');await saved();
  await click("#human-reject");await saved();
  await click("#pose-result");await humanReady();
  assert.match(await js("document.querySelector('#human-status').textContent"),/不採用/);
}
try{
  await call("Emulation.setDeviceMetricsOverride",{width:1440,height:1100,deviceScaleFactor:1,mobile:false});
  for(let i=0;i<ports.length;i++){
    const host="http://127.0.0.1:"+ports[i];
    const frame=i?592:150;
    await call("Page.navigate",{url:host});await call("Page.bringToFront");
    await wait(()=>js("document.querySelector('#archive-select')?.options.length===3"));
    const catalog=(await api(host+"/archive")).value;
    assert.equal(catalog.review_test_mode,true,"Use an isolated serve-test server, never real human records");
    assert.equal(catalog.user_accepted_count,0);
    if(process.argv[5]==="conflicts"){
      await validationCheck(catalog.results[0]);
      await conflictCheck(host,catalog.results[0]);
      records.push({frame,invalid_reject_can_be_corrected:true,conflict_blocks_stale_exports:true,reload_restores_latest_record:true});
      continue;
    }
    await js(`window.baseFetch=fetch;window.requestPaths=[];window.holdId=null;window.fetch=async(url,options)=>{window.requestPaths.push(String(url));const r=await baseFetch(url,options);if(window.holdId && String(url).startsWith('/archive/result?id='+window.holdId)) await new Promise(y=>setTimeout(y,900));return r;};true`);
    for(let j=0;j<catalog.results.length;j++){
      const entry=catalog.results[j];
      assert.equal(entry.available,true);
      await load(entry);
      assert.equal(await js("document.querySelector('#markers').checked"),false);
      assert.equal(await js("document.querySelector('#show-target').checked"),false);
      assert.equal(await js("document.querySelector('#human-accept').disabled"),true);
      const base=join(out,"frame"+frame);
      const initial=await exports(join(base,j+"-initial"));
      assert.equal(initial.archive_id,entry.id);
      assert.deepEqual(initial.target_m,entry.target_m);
      assert.equal(initial.seed,entry.seed);
      assert.equal(initial.human_review.decision,"pending");
      assert.equal(initial.contact_comparison.status,"unmarked");
      const digest=createHash("sha256").update(await readFile(join(base,j+"-initial/what-if.png"))).digest("hex");
      assert.equal(digest,entry.image_sha256);
      if(j===0){
        await click("#original");const original=await exports(join(base,"original"));assert.equal(original.result_kind,"original");assert.deepEqual(original.target_m,original.source_m);
        await click("#result");const preview=await exports(join(base,"preview"));assert.equal(preview.result_kind,"opencv_preview");assert.deepEqual(preview.target_m,entry.target_m);
        await click("#pose-result");
      }
      await click("#contact-mode");
      await js(`(()=>{const c=document.querySelector('#contact-zoom');const r=c.getBoundingClientRect();c.dispatchEvent(new MouseEvent('click',{clientX:r.x+r.width/2,clientY:r.y+r.height/2,bubbles:true}));return true})()`);
      // Deliberately change fields before the contact request returns: the draft point must survive.
      await click("#plausible");await change("#repair-quality","pass");
      await change("#human-reviewer","自動化測試者");await change("#human-notes","合成標點測試，不列為真人品質證據");
      await saved();
      await click("#human-confirmed");
      await wait(()=>js("!document.querySelector('#human-accept').disabled"));
      await click("#human-accept");await saved();
      const accepted=await exports(join(base,j+"-accepted"));
      assert.equal(accepted.human_review.decision,"accept");assert.equal(accepted.human_review.origin,"automated_ui_test");
      assert.ok(accepted.human_review.contact_measurement.error_px<1);
      assert.equal(accepted.user_accepted,false);
      assert.equal(accepted.contact_comparison.status,"estimated_within_threshold");
      assert.equal(accepted.contact_comparison.marked_pct !== undefined, frame===592);
      assert.match(await js("document.querySelector('#human-status').textContent"),/不列入使用者驗收/);
      assert.equal((await api(host+"/archive")).value.user_accepted_count,0);
      await click('#failure-reasons input[value="source_repair"]');await change("#human-notes","合成測試：原位修補殘影");await saved();
      await click("#human-reject");await saved();
      await change("#archive-select",entry.id);await click("#archive-load");
      await wait(()=>js("!document.querySelector('#pose-result').disabled && document.querySelector('#result').getAttribute('aria-pressed') === 'true'"));
      await click("#pose-result");await humanReady();
      await click("#contact-clear");await saved();await click("#human-unclear");await saved();
      await call("Page.reload");await call("Page.bringToFront");
      await wait(()=>js("document.querySelector('#archive-select')?.options.length===3"));await load(entry);
      assert.match(await js("document.querySelector('#human-status').textContent"),/待複核/);
      const final=await exports(join(base,j+"-final"),true);
      assert.equal(final.human_review.contact_measurement,null);assert.equal(final.human_review.decision,"unclear");
      assert.equal(final.human_review.notes,"合成測試：原位修補殘影");
      assert.ok(final.human_review.history.some(r=>r.decision==="reject"));
      const capture=await call("Page.captureScreenshot",{format:"png",captureBeyondViewport:true});
      await writeFile(join(base,j+"-final/interface.png"),Buffer.from(capture.data,"base64"));
      records.push({frame,id:entry.id,target_m:final.target_m,image_sha256:digest,exact_image:true,
        draft_survives_rapid_changes:true,accept_reject_unclear:true,reload_persistence:true,synthetic_not_human:true});
      console.log(JSON.stringify(records.at(-1)));
    }
    // Reinstall instrumentation after reload; a late result cannot replace the latest selected image.
    await js(`window.baseFetch=fetch;window.requestPaths=[];window.holdId=${JSON.stringify(catalog.results[0].id)};window.fetch=async(url,options)=>{window.requestPaths.push(String(url));const r=await baseFetch(url,options);if(String(url).startsWith('/archive/result?id='+window.holdId)) await new Promise(y=>setTimeout(y,900));return r;};true`);
    await change("#archive-select",catalog.results[0].id);await click("#archive-load");await pause(100);await load(catalog.results[1]);await pause(1200);
    const late=await exports(join(out,"frame"+frame,"late-selection"));assert.equal(late.archive_id,catalog.results[1].id);
    await change("#archive-select",catalog.results[0].id);await click("#archive-load");await pause(100);await click("#reference");await pause(1400);
    assert.equal(await js("document.querySelector('#pose-result').disabled"),true);
    assert.equal(await js("document.querySelector('#save-report').disabled"),true);
    assert.equal(await js("window.requestPaths.some(p=>p==='/redraw'||p==='/prepare')"),false);
    records.push({frame,late_selection_rejected:true,reference_invalidates_result:true,no_generation_requests:true});
  }
  await writeFile(join(out,"acceptance.json"),JSON.stringify({records,all_passed:true},null,2)+"\n");
  console.log(JSON.stringify({all_passed:true,reviewed_images:records.filter(r=>r.exact_image).length,real_human_acceptances:0}));
}finally{ws.close();}
