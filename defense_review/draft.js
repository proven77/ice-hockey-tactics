// Drafts are scoped to a single run, decoded frame, D1 and model output.
const $=id=>document.getElementById(id);
const labels={nose:"鼻",neck:"頸",shoulder:"肩",elbow:"肘",wrist:"腕",hip:"髖",knee:"膝",ankle:"踝",eye:"眼",ear:"耳"};
function label(name){
  if(labels[name])return labels[name];
  const [side,part]=name.split("_");
  return (side==="l"?"左":"右")+labels[part];
}

export function draftEditor({api,current,setFoot,refresh,download}){
  const canvas=$("detail"),ctx=canvas.getContext("2d");
  const layer=document.createElement("canvas"),mask=layer.getContext("2d");
  let serial=0,data=null,edits=null,history=[],stroke=null;
  const state=text=>{$("draft-state").textContent=text};
  const checked=$("draft-checked");
  const mode=()=>$("brush").value;

  function reset(){
    serial++; data=edits=stroke=null;history=[];checked.checked=false;
    $("editor").hidden=true;$("extract").disabled=false;state("");
  }
  function changed(){
    checked.checked=false;refresh();
  }
  function save(){
    history.push(structuredClone({edits,foot:current().foot}));
    if(history.length>24)history.shift();
  }
  function draw(){
    if(!data)return;
    const {image,row,actor,foot,puck,posts,polygons}=current();
    const [x,y,w,h]=data.crop;
    canvas.width=layer.width=w;canvas.height=layer.height=h;
    ctx.drawImage(image,x,y,w,h,0,0,w,h);
    for(const option of $("joint").options)
      option.textContent=label(option.value)+(edits.joints[option.value]?"":" · 缺");
    $("undo").disabled=!history.length;
    $("ankle").value=edits.ankle;
    $("use-ankle").disabled=!data.contacts.some(p=>p.ankle===edits.ankle);
    $("draft-guide").textContent="球桿 "+edits.stick.length+"/3 · 關節 "+Object.keys(edits.joints).length+
      " · 筆跡 "+edits.strokes.length+" · 接點 "+foot.map(n=>n.toFixed(1)).join(", ")+
      (data.contacts.length===2 && data.contacts[0].point[0]===data.contacts[1].point[0]?" · 雙腳候選重疊，請手動核對":"");
    if(!$("layers").checked)return;
    ctx.translate(-x,-y);mask.translate(-x,-y);
    function path(c,points,fill){
      if(!points.length)return;
      c.beginPath();c.moveTo(...points[0]);
      for(const q of points.slice(1))c.lineTo(...q);
      if(fill){c.closePath();c.fill()}else c.stroke();
    }
    function dot(c,p,r){c.beginPath();c.arc(...p,r,0,Math.PI*2);c.fill()}
    mask.fillStyle=mask.strokeStyle="#04cda1";
    for(const shape of data.body)path(mask,shape,true);
    mask.lineCap=mask.lineJoin="round";
    for(const op of edits.strokes){
      mask.globalCompositeOperation=op.add?"source-over":"destination-out";
      mask.lineWidth=op.width;path(mask,op.points,false);dot(mask,op.points[0],op.width/2);
    }
    ctx.globalAlpha=.36;ctx.drawImage(layer,x,y);
    ctx.fillStyle="#ff4343";
    for(const t of row.tracks)if(t.id!==actor.id){
      const [l,t0,r,b]=t.box;ctx.fillRect(l-3,t0-3,r-l+6,b-t0+6);
    }
    for(const poly of polygons)path(ctx,poly,true);
    if(posts.length===2){
      const [a,b]=posts,dy=Math.hypot(a[0]-b[0],a[1]-b[1])*1.1;
      path(ctx,[a,b,[b[0],b[1]-dy],[a[0],a[1]-dy]],true);
    }
    if(row.puck_px)dot(ctx,row.puck_px,9);
    if(puck)dot(ctx,puck,9);
    ctx.globalAlpha=1;
    ctx.strokeStyle="#104066";ctx.lineWidth=1.25;
    for(const [a,b] of data.limbs){
      const u=edits.joints[a],v=edits.joints[b];if(u&&v)path(ctx,[u,v],false);
    }
    for(const [name,p] of Object.entries(edits.joints)){
      ctx.fillStyle=name===$("joint").value && mode()==="joint"?"#ff4c58":"#ffd456";dot(ctx,p,2.3);
    }
    ctx.strokeStyle=ctx.fillStyle="#f47a19";path(ctx,edits.stick,false);
    for(const p of edits.stick)dot(ctx,p,2.2);
    ctx.strokeStyle="#b61646";ctx.beginPath();ctx.arc(...foot,5,0,Math.PI*2);ctx.stroke();
    ctx.fillStyle="#b61646";dot(ctx,foot,1.25);
  }
  function validate(d){
    if(!d||d.binding!==data.binding)throw Error("草稿來源或模型版本不同，請重新擷取");
    const [x,y,w,h]=data.crop;
    const valid=p=>Array.isArray(p)&&p.length===2&&p.every(Number.isFinite)&&p[0]>=x&&p[1]>=y&&p[0]<x+w&&p[1]<y+h;
    if(!Array.isArray(d.stick)||d.stick.length>3||!d.stick.every(valid)||
       !Object.values(d.joints).every(valid)||!["r_ankle","l_ankle"].includes(d.ankle)||
       !d.strokes.every(s=>typeof s.add==="boolean"&&s.points.length&&s.points.every(valid)&&Number.isInteger(s.width)&&s.width>=1&&s.width<=24))
      throw Error("草稿標點或筆跡不符");
    return structuredClone({binding:d.binding,joints:d.joints,stick:d.stick,ankle:d.ankle,strokes:d.strokes,checked:false});
  }
  function initial(){
    return {binding:data.binding,joints:structuredClone(data.joints),ankle:data.contacts[0]?.ankle??"r_ankle",
      stick:[],strokes:[],checked:false};
  }
  async function extract(saved){
    const {row,actor,info}=current();
    if(!actor)return state("請先選取 D1");
    reset();refresh();const seq=serial;
    $("extract").disabled=true;state("正在擷取輪廓和關節…");
    try{
      const item=await (await api("/draft/extract",{frame:row.frame,track_id:actor.id,run_id:info.run_id})).json();
      if(seq!==serial)return;
      if(item.frame_sha256!==row.frame_sha256||item.track_id!==actor.id)throw Error("影格或 D1 已變更");
      data=item;edits=initial();
      $("joint").replaceChildren(...[...new Set(data.limbs.flat())].map(k=>new Option(label(k)+(edits.joints[k]?"":" · 缺"),k)));
      checked.disabled=!!item.flags.length;
      $("editor").hidden=false;
      state(item.flags.length?item.flags.join("、")+"，只供檢查":"已取得模型草稿，請核對接點和球桿");
      if(saved)edits=validate(saved);
      if(!item.flags.length && saved)state("已載入草稿，請重新核對標點");
    }catch(e){if(seq===serial)state(e.message)}
    finally{if(seq===serial){$("extract").disabled=false;draw();refresh()}}
  }
  function pointer(e){
    const [x,y,w,h]=data.crop,r=canvas.getBoundingClientRect();
    return [x+Math.max(0,Math.min(w-1,Math.floor((e.clientX-r.x)*w/r.width))),
            y+Math.max(0,Math.min(h-1,Math.floor((e.clientY-r.y)*h/r.height)))];
  }
  canvas.onpointerdown=e=>{
    if(!data||!e.isPrimary)return;
    $("layers").checked=true;save();const pixel=pointer(e);
    if(mode()==="foot")setFoot(pixel);
    else if(mode()==="stick"){
      if(edits.stick.length===3)edits.stick=[];
      edits.stick.push(pixel);
    }else if(mode()==="joint")edits.joints[$("joint").value]=pixel;
    else {
      canvas.setPointerCapture(e.pointerId);
      const width=Math.min(24,Math.max(1,Math.round(Number($("stroke-width").value)||6)));
      stroke={add:mode()==="add",width,points:[pixel]};edits.strokes.push(stroke);
    }
    changed();
  };
  canvas.onpointermove=e=>{
    if(!data||!stroke||!canvas.hasPointerCapture(e.pointerId))return;
    const p=pointer(e),last=stroke.points.at(-1);
    if(Math.hypot(p[0]-last[0],p[1]-last[1])>=1.5){stroke.points.push(p);draw()}
  };
  canvas.onpointerup=canvas.onlostpointercapture=()=>{stroke=null};
  $("brush").onchange=()=>{
    $("joint").hidden=mode()!=="joint";$("width-label").hidden=!["add","erase"].includes(mode());draw();
  };
  $("layers").onchange=$("joint").onchange=draw;
  $("ankle").onchange=()=>{save();edits.ankle=$("ankle").value;changed()};
  $("use-ankle").onclick=()=>{save();setFoot([...data.contacts.find(p=>p.ankle===edits.ankle).point]);changed()};
  $("undo").onclick=()=>{if(history.length){const last=history.pop();edits=last.edits;setFoot(last.foot);changed()}};
  $("reset-draft").onclick=()=>{save();edits=initial();changed()};
  $("extract").onclick=()=>extract();
  $("close-draft").onclick=()=>{reset();refresh()};
  checked.onchange=refresh;
  $("export-draft").onclick=()=>download("draft.json",new Blob([JSON.stringify({source:data,edits,foot:current().foot},null,2)],{type:"application/json"}));
  $("restore-draft").onclick=()=>$("draft-file").click();
  $("draft-file").onchange=async()=>{
    const seq=serial;
    try{
      const file=JSON.parse(await $("draft-file").files[0].text());
      if(seq!==serial)return;
      const updated=validate(file.edits), p=file.foot;
      if(!Array.isArray(p)||p.length!==2||!p.every((v,i)=>Number.isFinite(v)&&v>=0&&v<current().row.size[i]))throw Error("接點無效");
      save();edits=updated;setFoot(p);changed();
    }catch(e){state(e.message)}finally{$("draft-file").value=""}
  };
  return {reset,extract,draw,uncheck:()=>{checked.checked=false},
    snapshot:()=>data&&edits?{...edits,checked:checked.checked&&!checked.disabled}:null};
}
