const $ = id => document.getElementById(id);
const photo = $("photo"), board = $("board"), ink = ["#78e3cf","#ffc578"];
let info, row, image, actor, foot, puck, posts, polygons, polygon, plans, active, mode;
let version=0, loadId=0, timer, result, ready=false, since, busy=false;
let hint=null, useHint=false, origin=null, editUrl=null, editBlob=null, editKind, rendering=false, editInfo=null;
let eventSeq=0, eventIndex=0;
let editor={reset(){},draw(){},uncheck(){},snapshot(){return null}};
const rink = new Image();
rink.src="/rink.png";
function status(message, error=false) {
  $("status").textContent=message;
  $("status").className=error ? "error" : "";
}
async function api(path, data) {
  const response=await fetch(path,data ? {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)} : {});
  if (!response.ok) throw Error((await response.json()).error);
  return response;
}
function project(m,p) {
  const [x,y,w]=m.map(([a,b,c])=>a*p[0]+b*p[1]+c);
  return [x/w,y/w];
}
const boardXY = p => p.map((v,i)=>v/info.rink_size[i]*[board.width,board.height][i]);
function point(e,c) {
  const r=c.getBoundingClientRect();
  return [(e.clientX-r.left)/r.width*c.width,(e.clientY-r.top)/r.height*c.height];
}
function line(ctx,pts,color,fill=false,dash=false) {
  if (!pts.length || !pts.flat().every(Number.isFinite)) return;
  ctx.beginPath();ctx.moveTo(...pts[0]);
  for(const p of pts.slice(1)) ctx.lineTo(...p);
  ctx.setLineDash(dash?[9,7]:[]);ctx.lineWidth=3;ctx.strokeStyle=color;
  if(fill){ctx.closePath();ctx.fillStyle=color+"44";ctx.fill()}
  ctx.stroke();ctx.setLineDash([]);
}
function dot(ctx,xy,label,color,r=13) {
  if(!xy?.every(Number.isFinite))return;
  ctx.beginPath();ctx.arc(...xy,r,0,2*Math.PI);
  ctx.fillStyle=color;ctx.fill();ctx.lineWidth=3;ctx.strokeStyle="#10202c";ctx.stroke();
  ctx.fillStyle="#10202c";ctx.font="bold "+Math.round(r*1.1)+"px Arial";
  ctx.textAlign="center";ctx.textBaseline="middle";ctx.fillText(label,...xy);
}
function targets(ctx, positions, size) {
  // Keep the true contact visible. Offset the letter, never the contact.
  for(const [i,xy] of positions.entries()) {
    if(!xy)continue;
    const x=xy[0] + (xy[0]>ctx.canvas.width/2 ? -1 : 1)*size*1.45;
    const y=Math.max(size,Math.min(ctx.canvas.height-size,xy[1]+(i===0?-1:1)*size*2.25));
    const label=[x,y];
    line(ctx,[xy,label],"#10202c");
    dot(ctx,xy,"",ink[i],size*.34);
    dot(ctx,label,"AB"[i],ink[i],size*(i===active?1:.8));
  }
}
function draw() {
  if (!ready) return;
  const p=photo.getContext("2d"), b=board.getContext("2d");
  p.drawImage(image,0,0);b.drawImage(rink,0,0,board.width,board.height);
  const s=Math.max(0.28,photo.width/1600);
  if(mode==="select") for(const player of row.tracks) {
    const [x,y,r,t]=player.box;
    p.lineWidth=2*s;p.strokeStyle=player===actor ? ink[0] : "#305477";p.strokeRect(x,y,r-x,t-y);
    dot(p,[x,y],player.id,player===actor ? ink[0] : "#edf4fa",15*s);
  }
  for(const poly of polygons)line(p,poly,"#d04864",true);
  line(p,polygon,"#d04864");for(const xy of polygon)dot(p,xy,"","#d04864",5*s);
  if(foot)dot(p,foot,"D1","#fff",15*s);
  if(puck)dot(p,puck,"P","#ff8a86",11*s);
  else if(hint)dot(p,hint.point,"?",ink[1],11*s);
  for(const xy of posts)dot(p,xy,"","#ff8a86",7*s);
  if(result) {
    const plan=result.plans[active] ?? result.plans[0], d=plan.defense;
    if(d.status==="ready") {
      line(b,[d.puck_m,...d.goal_posts_m].map(boardXY),"#38b4d3",true);
      for(const span of d.after.blocked_goal_spans_m)line(b,[d.puck_m,...span].map(boardXY),"#ed8b35",true);
      dot(b,boardXY(d.puck_m),"P","#ff8a86");
    }
    for(const t of result.tracks)dot(b,boardXY(t.position),"",["#aaa","#3e9278","#eee"][t.team],9);
    dot(b,boardXY(plan.source_m),"D1","#fff",17);
    for(const [i,v] of result.plans.entries()) {
      line(b,[boardXY(v.source_m),boardXY(v.target_m)],"#33455a",false,true);
    }
    targets(p,result.plans.map((v,i)=>plans[i]?v.target_px:null),17*s);
  }
  targets(b,plans.map(v=>v?boardXY(v):null),18);
  $("coords").textContent="冰刀 "+JSON.stringify(foot)+" · 冰球 "+JSON.stringify(puck)+" · 門柱 "+JSON.stringify(posts)+" · 保護區 "+polygons.length;
}
function buttons() {
  for (const [i,id] of ["a","b"].entries()) {
    const v=result?.plans[i], xy=plans[i];
    $(id).setAttribute("aria-pressed",active===i);
    $(id).textContent="AB"[i]+"　"+(xy?xy.map(n=>n.toFixed(2)).join(", ")+" m":"待指定")+
      (v&&xy?"\n位移 "+v.distance_m.toFixed(2)+" m · "+(v.defense.after?v.defense.after.blocked_pct.toFixed(1)+"%"+(v.defense.after.central_blocked?" 中央封住":" 中央開放"):"覆蓋待確認"):"");
  }
  for(const id of ["movie","png","report"]) $(id).disabled=!result||!plans[active]||busy;
  $("b").disabled=!plans[0];
  const profile=info?.examples.find(e=>e.studio && e.frame===row?.frame);
  const draft=editor.snapshot();
  $("studio").hidden=!profile&&!draft;
  $("draft-panel").hidden=!info?.drafts||!ready||!actor;
  if(profile||draft){
    const valid=draft?draft.checked&&draft.stick.length===3&&result&&plans[active]:
      result && plans[active] && !polygons.length && actor?.id===profile.track_id &&
      JSON.stringify(foot)===JSON.stringify(profile.foot) &&
      JSON.stringify(result.image_to_ice)===JSON.stringify(profile.matrix);
    $("preview").disabled=!valid||rendering;
    $("generate").disabled=!valid||rendering||!!(draft&&!info.draft_generation);
    if(draft && !editBlob && !rendering){
      $("image-note").textContent=valid?"草稿模式 · 原位用 OpenCV 修補，請檢查殘影、標線與接地。":
        "請完成球桿三點、確認草稿和冰場校正，並選擇落點。";
      return;
    }
    if(!editBlob && !rendering)$("image-note").textContent=valid ?
      "只處理目前方案，重繪可能需數分鐘。成圖的冰刀接點仍需核對。" :
      "請載入此幀成圖範例，確認 D1 與校正。變更冰刀、矩陣或保護區後只保留幾何比較。";
  }
}
function show() {
  const v=result.plans[active] ?? result.plans[0], d=v.defense, t=v.timing;
  const q=result.track_quality;
  $("quality").textContent="本次追蹤 ID 的 "+q.span_frames+" 幀中，取得 "+q.projected_frames+" 幀冰面座標，漏偵 "+q.missing_frames+" 幀，ID 中斷 "+q.id_gaps+" 次。有效距離段共 "+q.observed_seconds.toFixed(2)+" 秒。這些統計無法判斷是否換人。";
  status(!plans[active] ? "請在戰術板指定落點" : "方案 "+"AB"[active]+"　位移 "+v.distance_m.toFixed(2)+" m");
  if(!plans[active]){draw();buttons();return}
  $("cover").textContent=d.status==="ready" ? "水平角度覆蓋　原位 "+d.before.blocked_pct.toFixed(1)+"% → "+d.after.blocked_pct.toFixed(1)+"% · 中央"+(d.after.central_blocked?"封住":"開放") : d.reason;
  $("timing").textContent=t.status==="estimate"?"可用 "+t.seconds.toFixed(3)+" s · 最低平均速率 "+t.minimum_average_mps.toFixed(2)+" m/s · 觀察值 "+t.observed_average_mps.toFixed(2)+" m/s":"到位時間未知 · "+t.reason;
  if(t.status==="interval")$("timing").textContent="可用 "+t.seconds_range.map(s=>s.toFixed(3)).join("–")+
    " s · 最低平均速率 "+t.minimum_average_mps_range.map(v=>v.toFixed(2)).join("–")+" m/s（出手區間估計）";
  draw();buttons();
}
function matrix() {
  if (!$("matrix").value.trim())return null;
  const h=JSON.parse($("matrix").value);
  if(!Array.isArray(h)||h.length!==3||!h.every(r=>Array.isArray(r)&&r.length===3&&r.every(Number.isFinite)))throw Error("H 需為 3 × 3 數值矩陣");
  return h;
}
function refresh() {
  const seq=++version;clearTimeout(timer);result=null;
  if(editUrl)URL.revokeObjectURL(editUrl);
  editUrl=editBlob=editInfo=null;rendering=false;
  $("contact-view").hidden=true;
  $("output").hidden=true;$("save-image").disabled=true;
  $("cover").textContent=$("timing").textContent=$("quality").textContent="";buttons();draw();editor.draw();
  if(!ready)return;
  if(!actor)return status("本幀找不到可選球員",true);
  if(polygon.length)return status("請完成或清除保護區",true);
  if(posts.length===1)return status("請標記第二根門柱",true);
  status("核對資料中…");
  timer=setTimeout(async()=>{
    try {
      const h=matrix();
      if(!h)throw Error("缺少冰場校正，請補上 H 或換幀");
      if(!$("confirmed").checked)throw Error("請核對 D1 與冰場校正");
      const body={run_id:info.run_id,frame:row.frame,track_id:actor.id,foot,puck,posts:posts.length?posts:null,
        protected:polygons,side:$("side").value,confirmed:true,shot_confirmed:$("shot").checked,
        release:$("release").value?Number($("release").value):null,time_confirmed:$("time-ok").checked,
        matrix:h,targets:plans[0]?plans.filter(Boolean):[project(h,foot)]};
      if(useHint)body.use_hint=true;
      if($("release-from").value)body.release_from=Number($("release-from").value);
      if(origin)body.transfer=origin;
      const value=await (await api("/evaluate",body)).json();
      if(version!==seq)return;
      result=value;show();
    }catch(error){if(version===seq)status(error.message,true)}
  },65);
}
function tool(name) {
  mode=name;
  for(const button of document.querySelectorAll("[data-mode]"))button.setAttribute("aria-pressed",button.dataset.mode===mode);
  $("finish").hidden=mode!=="protect";
  $("help").textContent={select:"點選球員框或從選單指定 D1。畫面下方可檢視校正矩陣。",foot:"點在承重冰刀與冰面接觸段的中點。",puck:"點冰球中心。看不清時請清除。",posts:"依序點兩根門柱內緣與冰面的交點。",protect:"依序點保護區邊界，至少三點後封閉。只檢查落點。"}[mode];
  draw();
}
function selectActor(id) {
  editor.reset();
  actor=row.tracks.find(t=>t.id===id);foot=actor?.foot;
  $("track").value=id;$("confirmed").checked=$("time-ok").checked=false;
  active=0;plans=[null,null];refresh();
}
async function load(index, preset=null) {
  editor.reset();
  const seq=++loadId;
  eventSeq++;hint=null;useHint=false;origin=null;$("puck-suggestion").hidden=true;
  $("flow-note").textContent="";
  ready=false;active=0;plans=[null,null];refresh();status("讀取影格…");
  for(const c of [photo,board]) c.getContext("2d").clearRect(0,0,c.width,c.height);
  const next=info.frames[index-info.start];
  if(!next)return status("幀號超出片段範圍",true);
  $("slider").value=$("frame").value=index;
  try {
    const bitmap=await createImageBitmap(await (await api("/frame/"+index)).blob());
    if(seq!==loadId){bitmap.close();return}
    image?.close();image=bitmap;row=next;
    photo.width=image.width;photo.height=image.height;
    $("timestamp").textContent=(index/info.fps).toFixed(2)+" s";
    $("track").replaceChildren(...row.tracks.map(t=>new Option("ID "+t.id,t.id)));
    actor=preset?row.tracks.find(t=>t.id===preset.track_id):row.tracks[0];
    if(preset&&!actor)throw Error("本幀沒有對應 ID");
    $("track").value=actor?.id??"";
    foot=preset?.foot??actor?.foot;puck=preset?preset.puck:row.puck_px;posts=preset?.posts??[];
    polygons=preset?.protected??[];polygon=[];
    plans=[preset?.targets?.[0]??null,preset?.targets?.[1]??null];
    $("confirmed").checked=$("shot").checked=$("time-ok").checked=false;
    $("side").value=preset?.side??"";$("release").value=preset?.release??"";
    $("release").min=index+1;$("release").max=info.end;
    $("release-from").value=preset?.release_from??"";
    $("release-from").min=index+1;$("release-from").max=info.end;
    const h=preset?.matrix??row.image_to_ice;
    $("matrix").value=h?JSON.stringify(h):"";
    $("neighbor").value=index<info.end?index+1:index-1;
    $("neighbor").min=Math.max(info.start,index-5);$("neighbor").max=Math.min(info.end,index+5);
    origin=preset?.transfer??null;useHint=!!preset?.use_hint;
    $("transfer").disabled=!!origin;
    $("flow-note").textContent=origin?"鄰幀校正草稿 · 不連續傳遞，請重新核對。":"";
    $("calibration").textContent="校正與標點 · 自動內點 "+row.inliers+" · "+(preset?"載入案例，請重新核對":"自動草稿");
    ready=true;since=performance.now();tool("select");refresh();
    if(preset?.draft_edits && info.drafts)await editor.extract(preset.draft_edits);
    if(seq!==loadId)return;
    if(!puck&&(!preset||origin)) {
      const suggestion=await (await api("/hint/"+index)).json();
      if(seq!==loadId || !suggestion || puck)return;
      hint=suggestion;$("puck-suggestion").hidden=false;
      $("puck-note").textContent="冰球候選來自第 "+hint.endpoints.join("、")+" 幀及本幀暗點檢查，尚未確認。";
      draw();
    }
  } catch(error){if(seq===loadId)status(error.message,true)}
}
function setTarget(e) {
  if(!ready||!actor)return;
  const xy=point(e,board).map((v,i)=>v/[board.width,board.height][i]*info.rink_size[i]);
  const center=xy.map((v,i)=>Math.max(4.4,Math.min(info.rink_size[i]-4.4,v)));
  const length=Math.hypot(xy[0]-center[0],xy[1]-center[1]);
  plans[active]=xy.map((v,i)=>center[i]+(v-center[i])*Math.min(1,3.15/Math.max(.001,length)));
  refresh();
}
function download(name,blob) {
  const a=document.createElement("a");a.href=URL.createObjectURL(blob);a.download="frame-"+row.frame+"-"+"AB"[active]+"-"+name;a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),30000);
}
async function carry(){
  if(!ready || !actor || origin || !$("confirmed").checked)return status("請先核對來源 D1 與冰場校正",true);
  const seq=version, to=Number($("neighbor").value), next=info.frames[to-info.start];
  if(!next?.tracks.some(t=>t.id===actor.id))return status("鄰幀無相同追蹤 ID，請改為手動選幀",true);
  try{
    const source={frame:row.frame,to,matrix:matrix(),posts:posts.length===2?posts:null,confirmed:true,run_id:info.run_id};
    $("flow-note").textContent="比對固定冰場特徵…";
    const mapped=await (await api("/transfer",source)).json();
    if(seq!==version)return;
    const nextLoad=loadId+1;
    await load(to,{track_id:actor.id,matrix:mapped.matrix,posts:mapped.posts,transfer:source,
      side:$("side").value,puck:next.puck_px,targets:plans});
    if(loadId!==nextLoad || !ready)return;
    $("flow-note").textContent="沿用第 "+source.frame+" 幀 · "+mapped.inliers+" 個內點，留出中位偏差 "+
      mapped.holdout_median_px.toFixed(2)+" px。保留 A/B，請重核冰刀、球門、冰球和保護區。";
  }catch(e){if(seq===version)$("flow-note").textContent=e.message}
}

async function inspectRelease(end){
  if(!ready||!actor||!Number.isInteger(end)||end<=row.frame||end>info.end)
    return status("請輸入片段內較晚的出手幀",true);
  const seq=++eventSeq;
  eventIndex=end;
  $("choose-start").disabled=$("choose-release").disabled=true;
  $("earlier").disabled=end<=row.frame+1;$("later").disabled=end>=info.end;
  $("strip").replaceChildren();$("future").width=1;
  $("event-note").textContent="讀取前後影格…";
  if(!$("modal").open)$("modal").showModal();
  try {
    const windowData=await (await api("/release",{frame:row.frame,release:end,track_id:actor.id})).json();
    if(seq!==eventSeq)return;
    for(const item of windowData.frames){
      const button=document.createElement("button"), img=new Image();
      img.src="/frame/"+item.frame;img.alt="第 "+item.frame+" 幀";
      button.append(img,String(item.frame));button.setAttribute("aria-pressed",item.frame===end);
      button.disabled=item.frame<=row.frame;
      button.onclick=()=>inspectRelease(item.frame);$("strip").append(button);
      if(item.frame===end)img.decode().then(()=>{
        if(seq!==eventSeq)return;
        const canvas=$("future"), ctx=canvas.getContext("2d");
        canvas.width=img.naturalWidth;canvas.height=img.naturalHeight;ctx.drawImage(img,0,0);
        ctx.lineWidth=2;
        if(item.d1){
          const [l,t,r,b]=item.d1;ctx.strokeStyle=ink[0];ctx.strokeRect(l,t,r-l,b-t);
        }
        if(item.puck){
          ctx.strokeStyle="#f34343";ctx.beginPath();ctx.arc(...item.puck,14,0,2*Math.PI);ctx.stroke();
        }
        $("choose-start").disabled=$("choose-release").disabled=false;
        $("event-note").textContent="第 "+end+" 幀 · "+windowData.seconds.toFixed(3)+" 秒"+
          (!item.d1?" · 缺 D1":"")+(!item.puck?" · 缺冰球偵測":"");
      }).catch(()=>{if(seq===eventSeq)$("event-note").textContent="影格載入失敗"});
    }
  }catch(error){if(seq===eventSeq)$("event-note").textContent=error.message}
}

function inspectContact(record){
  const canvas=$("contact-zoom"),ctx=canvas.getContext("2d"),output=$("output");
  const target=result.plans[active].target_px;
  const x=Math.round(target[0])-90,y=Math.round(target[1])-50;
  let revision=0;
  function drawCrop(){
    ctx.clearRect(0,0,180,100);
    ctx.drawImage(output,-x,-y);
  }
  const note=$("contact-note");
  function clear(){
    revision++;delete record.contact_check;
    note.textContent="尚未標記";drawCrop();
  }
  clear();$("contact-view").hidden=false;
  $("clear-contact").onclick=clear;
  canvas.onclick=async event=>{
    clear();const id=revision;
    const [u,v]=point(event,canvas).map(Math.floor);
    note.textContent="核對中…";
    try{
      const value=await (await api("/draft/contact",{id:record.job.id,point:[x+u,y+v]})).json();
      if(editInfo!==record||id!==revision)return;
      if(value.sha256!==record.job.sha256||value.id!==record.job.id)throw Error("成圖版本已變更");
      record.contact_check=value;
      const m=value.measurement;
      ctx.strokeStyle="#b61646";ctx.lineWidth=1;ctx.beginPath();ctx.arc(u+.5,v+.5,3,0,Math.PI*2);ctx.stroke();
      ctx.strokeStyle="#00796a";ctx.strokeRect(target[0]-x-2,target[1]-y-2,5,5);
      const status={estimated_within_threshold:"門檻內",near_threshold:"接近門檻",outside_threshold:"超出門檻"};
      note.textContent="紅圈為標記，綠框為目標 · "+m.error_px.toFixed(2)+" px / "+m.error_m.toFixed(3)+" m · "+status[m.status];
    }catch(e){if(id===revision&&record===editInfo)note.textContent=e.message}
  };
}

async function render(generate){
  if(!result||rendering||!plans[active])return;
  const seq=version, payload={request:result.request,index:active};
  const draft=editor.snapshot();
  const endpoint=draft?"/draft/":"/studio/";
  if(draft){
    if(!draft.checked)return;
    payload.edits=draft;
    payload.request={...payload.request};
    for(const key of ["release","time_confirmed","side"])if(!payload.request[key])delete payload.request[key];
    if(!payload.request.posts)delete payload.request.posts;
    if(!payload.request.protected?.length)delete payload.request.protected;
  }
  const note=$("image-note");
  rendering=true;buttons();$("save-image").disabled=true;$("output").hidden=true;
  $("contact-view").hidden=true;
  if(editUrl)URL.revokeObjectURL(editUrl);
  editBlob=editUrl=editInfo=null;
  try{
    note.textContent=generate?"核對快取或提交本機生成…":"正在合成…";
    let job, alreadyReady=false;
    if(generate){
      do{
        job=await (await api(endpoint+"job",payload.id&&draft?{id:payload.id}:payload)).json();
        if(seq!==version)return;
        if(!payload.id && job.state==="ready")alreadyReady=true;
        payload.id=job.id;
        if(job.state==="ready")break;
        if(!["queued","running"].includes(job.state))throw Error(job.error||"工作中止");
        note.textContent="正在重繪 · "+job.id.slice(0,8);
        await new Promise(resolve=>setTimeout(resolve,1000));
      }while(seq===version);
      if(seq!==version)return;
    }
    if(job && (job.frame!==row.frame || job.track_id!==actor.id ||
      job.target_m.some((v,i)=>v!==result.plans[active].target_m[i]) || (draft&&job.binding!==draft.binding)))
      throw Error("來源或目標已改變");
    const blob=await (await api(endpoint+(generate?"image":"preview"),draft&&generate?{id:payload.id}:payload)).blob();
    if(seq!==version)return;
    editUrl=URL.createObjectURL(blob);editBlob=blob;editKind=generate?"redraw":"preview";
    editInfo={kind:editKind,plan_index:active,target_m:result.plans[active].target_m,job,
      cached:generate && (alreadyReady || (draft?job.cached:job.provenance!=="new_generation")),
      contact_status:generate?"not_verified":"composite_anchor"};
    $("output").src=editUrl;$("output").hidden=false;$("save-image").disabled=false;
    note.textContent="方案 "+"AB"[active]+" · "+(generate?
      (editInfo.cached?"既有重繪":"姿態重繪")+" · seed "+job.seed+" · 冰刀待核對":"OpenCV 合成預覽");
    if(draft&&generate){
      await $("output").decode();
      if(seq===version)inspectContact(editInfo);
    }
  }catch(error){if(seq===version)note.textContent=error.message}
  finally{if(seq===version){rendering=false;$("preview").disabled=false;$("generate").disabled=!!(draft&&!info.draft_generation)}}
}

async function init(){
  info=await (await api("/info")).json();await rink.decode();
  if(info.drafts){
    const {draftEditor}=await import("./draft.js");
    editor=draftEditor({api,download,refresh,current:()=>({info,row,actor,foot,puck,posts,polygons,image}),
      setFoot:pixel=>{foot=pixel;$("confirmed").checked=$("time-ok").checked=false}});
  }
  $("source").textContent=info.video+" · "+info.frames.length+" 幀 · "+info.fps.toFixed(2)+" fps";
  $("examples").hidden=$("example").hidden=!info.examples.length;
  for(const entry of info.examples)$("examples").add(new Option("第 "+entry.frame+" 幀"+(entry.studio?" · 成圖":entry.draft_edits?" · 草稿":""),entry.frame));
  $("example").onclick=()=>{
    const entry=info.examples[$("examples").selectedIndex];
    return load(entry.frame,structuredClone(entry));
  };
  for(const id of ["frame","slider"]){$(id).min=info.start;$(id).max=info.end;$(id).onchange=()=>load(Number($(id).value))}
  $("prev").onclick=()=>load(Math.max(info.start,Number($("frame").value)-1));
  $("next").onclick=()=>load(Math.min(info.end,Number($("frame").value)+1));
  $("track").onchange=()=>selectActor(Number($("track").value));
  for(const button of document.querySelectorAll("[data-mode]"))button.onclick=()=>tool(button.dataset.mode);
  $("finish").onclick=()=>{if(polygon.length<3)return status("保護區至少三點",true);polygons.push(polygon);polygon=[];refresh()};
  $("clear").onclick=()=>{
    if(mode==="puck"){puck=null;useHint=false;$("puck-suggestion").hidden=!hint}
    if(mode==="posts")posts=[];
    if(mode==="foot"){editor.uncheck();foot=actor?.foot;$("confirmed").checked=$("time-ok").checked=false}
    if(mode==="protect"){if(polygon.length)polygon=[];else polygons.pop()}
    $("shot").checked=false;refresh();
  };
  photo.onclick=e=>{
    if(!ready)return;
    const [x,y]=point(e,photo);
    if(mode==="select"){
      const hit=row.tracks.filter(({box:[l,t,r,b]})=>x>=l&&x<=r&&y>=t&&y<=b)
        .sort((a,b)=>Math.abs(x-a.foot[0])-Math.abs(x-b.foot[0]))[0];
      if(hit)selectActor(hit.id);
      return;
    }
    if(mode==="foot"){editor.uncheck();foot=[x,y];$("confirmed").checked=false;$("time-ok").checked=false}
    if(mode==="puck"){puck=[x,y];useHint=false;$("puck-suggestion").hidden=true;$("shot").checked=false}
    if(mode==="posts"){if(posts.length===2)posts=[];posts.push([x,y]);$("shot").checked=false}
    if(mode==="protect")polygon.push([x,y]);
    refresh();
  };
  board.onpointerdown=e=>{board.setPointerCapture(e.pointerId);setTarget(e)};
  board.onpointermove=e=>{if(board.hasPointerCapture(e.pointerId))setTarget(e)};
  board.onpointerup=e=>{if(board.hasPointerCapture(e.pointerId))setTarget(e)};
  for(const [i,id] of ["a","b"].entries())$(id).onclick=()=>{active=i;refresh()};
  $("reset").onclick=()=>{active=0;plans=[null,null];refresh()};
  $("discard").onclick=()=>{plans[1]=null;active=0;refresh()};
  for(const id of ["confirmed","shot","time-ok","release","release-from","side","matrix"])$(id).oninput=()=>{
    if(id==="matrix"){$("confirmed").checked=false;origin=null;$("transfer").disabled=false;$("flow-note").textContent=""}
    if(["matrix","confirmed","release","release-from"].includes(id))$("time-ok").checked=false;
    if(["side","matrix"].includes(id))$("shot").checked=false;
    refresh();
  };
  $("restore").onclick=()=>{$("matrix").value=row.image_to_ice?JSON.stringify(row.image_to_ice):"";$("matrix").oninput()};
  $("peek").onclick=()=>inspectRelease(Number($("release").value||row.frame+1));
  $("choose-start").onclick=()=>{
    $("release-from").value=eventIndex;$("release-from").oninput();
    $("event-note").textContent="已選最早幀 "+eventIndex+"，請再選出手上限。";
  };
  $("earlier").onclick=()=>inspectRelease(eventIndex-1);
  $("later").onclick=()=>inspectRelease(eventIndex+1);
  $("modal").onclose=()=>eventSeq++;
  $("choose-release").onclick=()=>{
    $("release").value=eventIndex;$("release").oninput();$("modal").close();
  };
  $("use-hint").onclick=()=>{
    if(!hint||puck)return;
    puck=hint.point;useHint=true;$("puck-suggestion").hidden=true;$("shot").checked=false;refresh();
  };
  $("transfer").onclick=carry;
  $("preview").onclick=()=>render(false);$("generate").onclick=()=>render(true);
  $("save-image").onclick=()=>{if(editBlob)download(editKind+".png",editBlob)};
  $("report").onclick=()=>{if(result)download("review.json",new Blob([JSON.stringify({...result,active,
    draft_edits:editor.snapshot(),image_comparison:editInfo,preparation_s:(performance.now()-since)/1000},null,2)],{type:"application/json"}))};
  $("movie").onclick=async()=>{
    const seq=version;busy=true;buttons();
    try{
      const blob=await (await api("/animation",{request:result.request,index:active})).blob();
      if(seq===version)download("tactical.mp4",blob);
    }catch(error){if(seq===version)status(error.message,true)}
    finally{busy=false;buttons()}
  };
  $("png").onclick=()=>{
    const seq=version,c=document.createElement("canvas"),ctx=c.getContext("2d");
    c.width=1260;c.height=665;ctx.fillStyle="#101923";ctx.fillRect(0,0,c.width,c.height);
    ctx.drawImage(board,30,114,760,323);
    const scale=Math.min(400/photo.width,323/photo.height);
    ctx.drawImage(photo,820,114,photo.width*scale,photo.height*scale);
    ctx.fillStyle="#edf4fa";ctx.font="bold 26px sans-serif";ctx.fillText("What-If   /   "+info.video+"   ·   Frame "+row.frame+"   ·   D1 #"+actor.id,30,56,1200);
    ctx.font="21px sans-serif";ctx.fillText("指定站位 "+"AB"[active]+"　｜　"+$("cover").textContent,30,94);
    for(const [i,id] of ["a","b"].entries()){ctx.fillStyle=ink[i];ctx.fillText($(id).textContent.replace("\n","　"),30,490+i*38)}
    ctx.fillStyle="#edf4fa";ctx.fillText($("timing").textContent,30,585,1200);ctx.fillText("平面幾何示意 · 原畫面人物未移動 · 不代表射門成敗或可達性",30,630);
    c.toBlob(blob=>{if(blob&&seq===version)download("analysis.png",blob)});
  };
  $("open").onclick=()=>$("file").click();
  $("file").onchange=async()=>{
    try{
      const saved=JSON.parse(await $("file").files[0].text()),draft=saved.request;
      if(draft?.run_id!==info.run_id)throw Error("分析版本不符");
      await api("/evaluate",draft);
      await load(draft.frame,{...draft,draft_edits:saved.draft_edits});
    }catch(error){status(error.message,true)}finally{$("file").value=""}
  };
  const n=Number(new URLSearchParams(location.search).get("frame")??info.start);
  const selected=new URLSearchParams(location.search).get("example");
  if(selected && info.examples.some(entry=>String(entry.frame)===selected)){
    $("examples").value=selected;
    await $("example").onclick();
  }else await load(n);
}
init().catch(error=>status(error.message,true));
