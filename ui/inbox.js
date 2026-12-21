"use strict";
const $ = id => document.getElementById(id);
const icons = {
  pencil:"M14 5l5 5M4 16 16.5 3.5a2.1 2.1 0 0 1 3 0l1 1a2.1 2.1 0 0 1 0 3L8 20l-5 1z",
  down:"M6 9l6 6 6-6",
  moon:"M20.8 13A9 9 0 0 1 11 3.2 9 9 0 1 0 20.8 13Z",
  sun:"M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5",
  search: "M20 20l-4.7-4.7 M17 10.5a6.5 6.5 0 1 1-13 0 6.5 6.5 0 0 1 13 0",
  sliders:"M3 7h4m4 0h10M3 17h10m4 0h4M7 7a2 2 0 1 0 4 0 2 2 0 1 0-4 0M13 17a2 2 0 1 0 4 0 2 2 0 1 0-4 0",
  sync:"M21 4v6h-6M3 20v-6h6M20 9a8.5 8.5 0 0 0-15-2M4 15a8.5 8.5 0 0 0 15 2",
  send:"M21 3 3 10.5l7.6 2.9L13.5 21zM10.6 13.4 21 3",
  left:"M15 6l-6 6 6 6", right:"M9 6l6 6-6 6",
  check:"M4 12l5 5L20 6", bubble:"M4 18v3l5-4h10a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v9q0 2 1 3",
  spark:"M10 4c1.3 7 2 8 8 9-6 1-7 2-8 9-1-7-2-8-8-9 6-1 7-2 8-9ZM18 2v6m-3-3h6M20 16v4m-2-2h4",
  phone:"M7 2h10q2 0 2 2v16q0 2-2 2H7q-2 0-2-2V4q0-2 2-2M11 18h2",
  globe:"M22 12A10 10 0 1 1 2 12a10 10 0 0 1 20 0M2 12h20M12 2q-9 10 0 20 9-10 0-20",
  box:"M12 2 3 7v10l9 5 9-5V7zM3 7l9 5 9-5M12 12v10M7.5 4.5l9 5",
  gear:"M10 3h4l.6 2.1 2.3 1.3L19 6l2 3.5-1.6 1.6v2L21 15l-2 3.4-2.2-.5-2.1 1.2L14 21h-4l-.6-2-2.1-1.2-2.3.5L3 15l1.5-1.8v-2L3 9.5 5 6l2.2.5L9.4 5zM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
  info:"M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M12 11v5M12 7.5v.3"
};
function svg(path) {
  const ns = "http://www.w3.org/2000/svg";
  const s = document.createElementNS(ns, "svg"), p = document.createElementNS(ns, "path");
  s.setAttribute("viewBox","0 0 24 24");
  s.setAttribute("aria-hidden","true");
  p.setAttribute("d",path);
  s.append(p);
  return s;
}
function icon(key) {
  const node = document.createElement("i"), s = svg(icons[key]);
  s.setAttribute("stroke","currentColor");
  s.setAttribute("stroke-width","1.8");
  s.setAttribute("stroke-linecap","round");
  s.setAttribute("stroke-linejoin","round");
  s.setAttribute("fill","none");
  node.append(s);
  return node;
}
document.querySelectorAll("[data-icon]").forEach(el => el.replaceWith(icon(el.dataset.icon)));
applyTheme();
$("theme").onclick=()=>{
  theme = document.documentElement.dataset.theme==="dark" ? "light" : "dark";
  remember("theme",theme);
  applyTheme();
};
function el(tag, cls, text="") {
  const e = document.createElement(tag);
  e.className = cls;
  e.textContent = text;
  return e;
}
function stars(count) {
  const group = el("span","stars");
  group.setAttribute("aria-label",count+" out of 5 stars");
  for(let i=0;i<5;i++) {
    const star = svg("M12 1 15.25 8.05 23 9l-5.7 5.35L18.8 22 12 18.2 5.2 22l1.5-7.65L1 9l7.75-.95Z");
    if(i>=count) star.classList.add("off");
    group.append(star);
  }
  return group;
}
function author(r) { return r.author || "Google Play user"; }
function avatar(r) {
  const initials = author(r).trim().split(/\s+/).slice(0,2).map(w=>Array.from(w)[0]).join("");
  return el("span","avatar c"+r.color,initials.toUpperCase());
}
function age(stamp) {
  const min = Math.max(0,Math.floor((Date.now()-stamp)/60000));
  if(min<1) return "Just now";
  if(min<60) return min+"m ago";
  if(min<1440) return Math.floor(min/60)+"h ago";
  return new Date(stamp).toLocaleDateString(undefined,{month:"short",day:"numeric",year:"numeric"});
}
let state, current, filtered=[], tab="open", busy=false, saving=null, timer, noticeTimer;
const editable = r => ["manual","held"].includes(r.state);
function notify(text, error=false) {
  clearTimeout(noticeTimer);
  $("notice").hidden=false;
  $("notice").querySelector("span").textContent=text;
  if(!error) noticeTimer=setTimeout(()=>$("notice").hidden=true,4500);
}
async function api(action, body={}) {
  const response = await fetch("/api/"+action, {method:"POST",headers:{"Content-Type":"application/json"},
    body:JSON.stringify({package:state?.package,...body})});
  const result=await response.json();
  if(!response.ok) throw new Error(result.error || "Request failed.");
  return result;
}
function token(r) {return {id:r.id,rev:r.rev};}
function dirty() {return current && editable(current) && $("draft").value!==current.draft;}
function updateControls() {
  const count=Array.from($("draft").value).length;
  $("length").textContent=count+" / 350";
  $("length").classList.toggle("invalid",count>350);
  $("send").disabled=busy || !$("draft").value.trim() || count>350;
  $("generate").disabled=busy;
  $("draft").readOnly=busy;
  $("sync").disabled=$("package").disabled=busy || !state;
  $("add").disabled=busy;
  $("generate").querySelector("span").textContent=$("draft").value ? "Regenerate" : "Generate reply";
  $("source").replaceChildren();
  if(current && current.settings && !dirty()) $("source").append(icon("spark"),state.demo?"Sample draft":"AI draft");
  if(!current || !editable(current)) return;
  $("saved").classList.toggle("error",count>350);
  if(count>350) $("saved").textContent="Shorten to 350 characters";
  else if(dirty()) $("saved").textContent="Saving…";
  else if(current.draft) $("saved").replaceChildren(icon("check"),"Draft saved");
  else $("saved").textContent="Drafts save automatically";
}
async function flush() {
  clearTimeout(timer);
  if(saving) await saving;
  if(!dirty()) return;
  const draft=$("draft").value, r=current;
  if(Array.from(draft).length>350) throw new Error("Shorten the reply before leaving this review.");
  saving=api("save",{...token(r),draft}).then(updated=>Object.assign(r,updated));
  try {await saving;}
  catch(e) {
    $("saved").textContent="Unsaved changes";
    $("saved").classList.add("error");
    throw e;
  } finally {saving=null;}
  updateControls();
  if(dirty()) await flush();
}
$("draft").oninput=()=>{
  updateControls();
  clearTimeout(timer);
  timer=setTimeout(()=>flush().catch(e=>notify(e.message,true)),450);
};
window.addEventListener("beforeunload",event=>{
  if(dirty() || saving || ($("editDialog").open && $("editText").value!==current.reply)){
    event.preventDefault();event.returnValue=true;
  }
});
async function perform(fn) {
  if(busy) return;
  busy=true;
  updateControls();
  try { await flush(); await fn(); }
  catch(e) { notify(e.message,true); }
  finally { busy=false; updateControls(); if(dirty()) $("saved").textContent="Unsaved changes"; }
}
function choose(r, open=true) {
  current=r;
  document.querySelectorAll(".item").forEach((button,i)=>button.classList.toggle("selected",filtered[i]===r));
  $("reader").hidden=!r;
  $("empty").hidden=!!r;
  if(!r) {
    document.body.classList.remove("reading");
    $("emptyTitle").textContent=state.reviews.length?"No matching reviews":"Your inbox is empty";
    $("emptyText").textContent=state.reviews.length?"Try another filter or sync reviews.":"Sync reviews to load feedback from Google Play.";
    return;
  }
  if(open) document.body.classList.add("reading");
  const index=filtered.indexOf(r);
  $("position").textContent=(index+1)+" of "+filtered.length;
  $("prev").disabled=index===0;
  $("next").disabled=index===filtered.length-1;
  $("status").textContent=r.reply?"Replied":r.state==="held"?"Needs attention":editable(r)?"Needs reply":"Read only";
  $("status").classList.toggle("done",!!r.reply);
  const av=avatar(r); av.id="avatar"; $("avatar").replaceWith(av);
  $("name").textContent=author(r);
  $("stars").replaceChildren(stars(r.stars));
  $("date").textContent=new Date(r.updated).toLocaleString("en-US",{month:"short",day:"numeric",year:"numeric",hour:"numeric",minute:"2-digit"});
  $("review").textContent=r.text;
  $("meta").replaceChildren();
  let language=r.language;
  try {if(language) language=new Intl.DisplayNames(["en"],{type:"language"}).of(language.replaceAll("_","-"));} catch{}
  for(const [key,value] of [["phone",r.device],["box",r.version?"v"+r.version:""],["globe",language]]) {
    if(value){const item=el("span",""); item.append(icon(key),value); $("meta").append(item);}
  }
  $("meta").hidden=!$("meta").childElementCount;
  $("draft").value=r.draft;
  $("responseLabel").textContent=editable(r)?"Your reply":r.reply?"Published reply":"Reply unavailable";
  for(const id of ["composer","generate","actions"]) $(id).hidden=!editable(r);
  $("edit").hidden=r.state!=="answered" || !r.reply;
  $("sent").hidden=editable(r);
  $("sent").textContent=r.reply || "Google Play does not provide a usable review ID for this item.";
  updateControls();
  document.querySelector("article").scrollTop=0;
  if(open && matchMedia("(max-width:760px)").matches) window.scrollTo(0,0);
}
function render(stay) {
  const query=$("search").value.trim().toLowerCase(), rating=$("rating").value;
  $("count").textContent=state.reviews.filter(editable).length;
  document.querySelectorAll("[data-tab]").forEach(b=>b.setAttribute("aria-pressed",b.dataset.tab===tab));
  $("filter").classList.toggle("active",!!rating || $("sort").value==="old");
  filtered=state.reviews.filter(r=>(tab==="all" || (tab==="open"?editable(r):!!r.reply))
    && (!rating || String(r.stars)===rating)
    && [author(r),r.text,r.reply,r.draft].join(" ").toLowerCase().includes(query));
  if($("sort").value==="old") filtered.reverse();
  const list=$("list");
  list.replaceChildren();
  if(!filtered.length) list.append(el("p","noresults","No reviews here"));
  for(const r of filtered) {
    const button=el("button","item"), detail=el("span","summary"), row=el("span","row");
    row.append(el("strong","",author(r)),el("time","",age(r.updated)));
    detail.append(row,stars(r.stars),el("span","excerpt",r.text));
    button.append(avatar(r),detail);
    button.onclick=()=>perform(()=>choose(r));
    list.append(button);
  }
  choose(filtered.find(r=>r.id===stay) || filtered[0],false);
  list.querySelector(".selected")?.scrollIntoView({block:"nearest"});
}
async function load(action, params) {
  const data=await api(action,params);
  const switching=state?.package!==data.package;
  if(switching) {
    tab="open";
    $("search").value=$("rating").value="";
    $("sort").value="new";
    $("notice").hidden=true;
    document.body.classList.remove("reading");
    $("list").scrollTop=0;
  }
  state=data;
  state.reviews.forEach((r,i)=>r.color=i%6);
  const select=$("package");
  select.replaceChildren(...data.packages.map(name=>new Option(name,name)));
  if(!data.demo) select.add(new Option("+ Add app…",""));
  select.value=select.title=data.package;
  remember("package",data.package);
  $("appName").textContent=data.package;
  $("model").textContent=data.model;
  if(data.demo) {
    $("setup").replaceChildren(icon("info"),"Demo mode");
    $("setup").classList.add("demo");
  }
  $("connection").textContent=data.demo?"Sample reviews and replies only. Changes disappear on restart. Nothing is sent to Google Play.":"Google Play reviews are stored locally on this computer.";
  $("lastSync").textContent=data.demo?"Sample reviews":data.synced?"Synced "+new Date(data.synced).toLocaleTimeString([],{hour:"numeric",minute:"2-digit"}):"";
  render(switching ? undefined : current?.id);
}
$("package").onchange=()=>{
  const name=$("package").value;
  $("package").value=state.package;
  perform(()=>{
    if(name) return load("reviews",{package:name});
    $("addForm").reset();
    $("addError").hidden=true;
    $("addApp").showModal();
    $("newPackage").focus();
  });
};
$("cancelAdd").onclick=()=>$("addApp").close();
$("addForm").onsubmit=event=>{
  event.preventDefault();
  perform(async()=>{
    try {
      await load("add",{package:$("newPackage").value.trim()});
      $("addApp").close();
    } catch(e) {
      $("addError").textContent=e.message;
      $("addError").hidden=false;
    }
  });
};
document.querySelectorAll("[data-tab]").forEach(b=>b.onclick=()=>perform(()=>{tab=b.dataset.tab;render();}));
for(const id of ["search","rating","sort"]) $(id).oninput=()=>perform(()=>render());
$("prev").onclick=()=>move(-1);
$("next").onclick=()=>move(1);
function move(step){perform(()=>{
  choose(filtered[filtered.indexOf(current)+step]);
  document.querySelector(".selected")?.scrollIntoView({block:"nearest"});
});}
$("back").onclick=()=>perform(()=>document.body.classList.remove("reading"));
$("sync").onclick=()=>perform(async()=>{
  $("sync").replaceChildren(icon("sync"),"Syncing…");
  try {
    await load("sync");
    if(state.warning) notify(state.warning,true);
    else notify(state.demo?"Demo inbox refreshed. No Google account connected.":"Reviews synced.");
  }
  finally {$("sync").replaceChildren(icon("sync"),"Sync reviews");}
});
$("generate").onclick=()=>perform(async()=>{
  if(current.draft && !window.confirm("Replace your saved draft with a new suggestion?")) return;
  $("generate").querySelector("span").textContent="Generating…";
  const result=await api("generate",token(current));
  Object.assign(current,result);
  $("draft").value=result.draft;
});
function checkEdit() {
  const text=$("editText").value, count=Array.from(text).length;
  $("editLength").textContent=count+" / 350";
  $("editLength").classList.toggle("invalid",count>350);
  $("previewEdit").disabled=count>350 || !text.trim() || text.trim()===current.reply.trim();
}
function showEditStep(preview) {
  $("editTitle").textContent=preview?"Replace published reply?":"Edit reply";
  $("editTarget").textContent=state.demo ? "This demo won’t post to Google Play." :
    (preview?"This will replace your public reply to ":"Your public reply to ")+author(current)+" for "+state.package+".";
  $("editComposer").hidden=$("previewEdit").hidden=preview;
  $("editPreview").hidden=$("updateReply").hidden=!preview;
  $("editCancel").textContent=preview?"Keep editing":"Cancel";
  $("updateReply").textContent=state.demo?"Simulate update":"Update reply";
  $("editError").hidden=true;
  if(preview) {
    $("editPreview").textContent=$("editText").value;
    $("editCancel").focus();
  } else {
    checkEdit();
    $("editText").focus();
  }
}
$("edit").onclick=()=>perform(()=>{
  $("editText").value=current.reply;
  $("editDialog").showModal();
  showEditStep(false);
});
$("editText").oninput=checkEdit;
$("previewEdit").onclick=()=>showEditStep(true);
$("editCancel").onclick=()=>{
  if($("editComposer").hidden) showEditStep(false);
  else $("editDialog").close();
};
$("editDialog").oncancel=event=>{
  if(busy || $("editComposer").hidden) {
    event.preventDefault();
    if(!busy) showEditStep(false);
  }
};
$("updateReply").onclick=()=>perform(async()=>{
  $("updateReply").disabled=$("editCancel").disabled=true;
  $("updateReply").textContent="Updating…";
  try {
    const result=await api("update",{...token(current),draft:$("editPreview").textContent});
    Object.assign(current,result);
    $("editDialog").close();
    render(current.id);
    notify(state.demo?"Demo reply updated. Nothing was published.":"Reply updated on Google Play.");
  } catch(e) {
    showEditStep(false);
    $("editError").textContent=e.message;
    $("editError").hidden=false;
  } finally {
    $("updateReply").disabled=$("editCancel").disabled=false;
  }
});
$("send").onclick=()=>perform(()=>{
  $("question").textContent=state.demo?"Simulate sending this reply?":"Publish this reply?";
  $("target").textContent=state.demo?"This demo won’t post to Google Play.":"Your reply to "+author(current)+" will be public on Google Play for "+state.package+".";
  $("preview").textContent=current.draft;
  $("publish").querySelector("span").textContent=state.demo?"Simulate send":"Publish reply";
  $("confirm").showModal();
});
$("publish").onclick=()=>perform(async()=>{
  $("confirm").close();
  const next=filtered[filtered.indexOf(current)+1];
  const result=await api("send",{...token(current),draft:$("preview").textContent});
  Object.assign(current,result);
  render(next?.id);
  notify(state.demo?"Demo reply saved. Nothing was published.":"Reply published on Google Play.");
});
$("cancel").onclick=()=>$("confirm").close();
$("dismiss").onclick=()=>$("notice").hidden=true;
$("setup").onclick=()=>$("settings").showModal();
$("close").onclick=()=>$("settings").close();
perform(()=>load("reviews",{preferred:preference("package")}));
