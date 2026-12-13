const $ = id => document.getElementById(id);
const photo = $("photo"), board = $("board"), ink = ["#78e3cf","#ffc578"];
let info, row, image, actor, foot, puck, posts, polygons, polygon, plans, active, mode;
let version=0, loadId=0, timer, result, ready=false, since, busy=false;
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
}
function show() {
  const v=result.plans[active] ?? result.plans[0], d=v.defense, t=v.timing;
  const q=result.track_quality;
  $("quality").textContent="本次追蹤 ID 的 "+q.span_frames+" 幀中，取得 "+q.projected_frames+" 幀冰面座標，漏偵 "+q.missing_frames+" 幀，ID 中斷 "+q.id_gaps+" 次。有效距離段共 "+q.observed_seconds.toFixed(2)+" 秒。這些統計無法判斷是否換人。";
  status(!plans[active] ? "請在戰術板指定落點" : "方案 "+"AB"[active]+"　位移 "+v.distance_m.toFixed(2)+" m");
  if(!plans[active]){draw();buttons();return}
  $("cover").textContent=d.status==="ready" ? "水平角度覆蓋　原位 "+d.before.blocked_pct.toFixed(1)+"% → "+d.after.blocked_pct.toFixed(1)+"% · 中央"+(d.after.central_blocked?"封住":"開放") : d.reason;
  $("timing").textContent=t.status==="estimate"?"可用 "+t.seconds.toFixed(3)+" s · 最低平均速率 "+t.minimum_average_mps.toFixed(2)+" m/s · 觀察值 "+t.observed_average_mps.toFixed(2)+" m/s":"到位時間未知 · "+t.reason;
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
  $("cover").textContent=$("timing").textContent=$("quality").textContent="";buttons();draw();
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
  actor=row.tracks.find(t=>t.id===id);foot=actor?.foot;
  $("track").value=id;$("confirmed").checked=$("time-ok").checked=false;
  active=0;plans=[null,null];refresh();
}
async function load(index, preset=null) {
  const seq=++loadId;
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
    const h=preset?.matrix??row.image_to_ice;
    $("matrix").value=h?JSON.stringify(h):"";
    $("calibration").textContent="校正與標點 · 自動內點 "+row.inliers+" · "+(preset?"載入案例，請重新核對":"自動草稿");
    ready=true;since=performance.now();tool("select");refresh();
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
async function init(){
  info=await (await api("/info")).json();await rink.decode();
  $("source").textContent=info.video+" · "+info.frames.length+" 幀 · "+info.fps.toFixed(2)+" fps";
  $("examples").hidden=$("example").hidden=!info.examples.length;
  for(const entry of info.examples)$("examples").add(new Option("第 "+entry.frame+" 幀",entry.frame));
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
    if(mode==="puck")puck=null;
    if(mode==="posts")posts=[];
    if(mode==="foot"){foot=actor?.foot;$("confirmed").checked=false}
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
    if(mode==="foot"){foot=[x,y];$("confirmed").checked=false;$("time-ok").checked=false}
    if(mode==="puck"){puck=[x,y];$("shot").checked=false}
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
  for(const id of ["confirmed","shot","time-ok","release","side","matrix"])$(id).oninput=()=>{
    if(id==="matrix")$("confirmed").checked=false;
    if(["matrix","confirmed","release"].includes(id))$("time-ok").checked=false;
    if(["side","matrix"].includes(id))$("shot").checked=false;
    refresh();
  };
  $("restore").onclick=()=>{$("matrix").value=row.image_to_ice?JSON.stringify(row.image_to_ice):"";$("matrix").oninput()};
  $("peek").onclick=()=>{
    const n=Number($("release").value);
    if(!Number.isInteger(n)||n<=row.frame||n>info.end)return status("請輸入片段內較晚的幀號",true);
    $("future").src="/frame/"+n;$("modal").showModal();
  };
  $("report").onclick=()=>{if(result)download("review.json",new Blob([JSON.stringify({...result,active,preparation_s:(performance.now()-since)/1000},null,2)],{type:"application/json"}))};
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
      const draft=JSON.parse(await $("file").files[0].text()).request;
      if(draft?.run_id!==info.run_id)throw Error("分析版本不符");
      await api("/evaluate",draft);
      await load(draft.frame,draft);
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
