"use strict";
const $=id=>document.getElementById(id);
let session=null,mode="chat",busy=false,timer=null,taskId=null,pendingId=null,waiting=null;
async function api(path,data){
  const opt={credentials:"same-origin",headers:{}};
  if(data!==undefined){opt.method="POST";opt.headers["Content-Type"]="application/json";if(session)opt.headers["X-CSRF"]=session.csrf;opt.body=JSON.stringify(data);}
  const r=await fetch(path,opt),j=await r.json();
  if(!r.ok){if(r.status===401&&session)showLogin();throw Error(j.error||"Error local");}return j;
}
function showLogin(){session=null;clearTimeout(timer);busy=false;taskId=null;pendingId=null;waiting=null;$("approval").hidden=true;$("send").disabled=false;$("login").hidden=false;$("dashboard").hidden=true;$("logout").hidden=true;$("connection").lastChild.textContent=" Local";$("password").value="";$("messages").querySelectorAll(".message").forEach(x=>x.remove());$("welcome").hidden=false;if($("settings").open)$("settings").close();}
function showApp(s){session=s;$("login").hidden=true;$("dashboard").hidden=false;$("logout").hidden=false;$("model-label").textContent=s.model;$("connection").lastChild.textContent=" Sesión local";$("login-error").textContent="";$("goal").focus();poll();}
function setMode(m){if(busy)return;mode=m;$("chat-tab").classList.toggle("selected",m==="chat");$("action-tab").classList.toggle("selected",m==="action");$("goal").placeholder=m==="chat"?"Escribe un mensaje…":"Describe la acción…";$("tip").textContent=m==="chat"?"Modo conversación · sin herramientas":"Modo acciones · aprobación requerida";}
function addMessage(who,text,kind){$("welcome").hidden=true;const div=document.createElement("div");div.className="message "+kind;const name=document.createElement("b");name.textContent=who;const content=document.createElement("span");content.textContent=text;div.append(name,content);$("messages").append(div);$("messages").scrollTop=$("messages").scrollHeight;return div;}
function finish(result){if(waiting)waiting.remove();waiting=null;addMessage("U.R.I.E.L.",result.answer,"agent");busy=false;taskId=null;pendingId=null;$("approval").hidden=true;$("send").disabled=false;$("goal").focus();}
async function poll(){
  clearTimeout(timer);if(!session)return;
  try{
    const j=(await api("/api/task")).task;
    if(j&&j.status==="approval"){taskId=j.id;busy=true;$("send").disabled=true;const p=j.pending;if(p&&pendingId!==p.id){pendingId=p.id;$("approval-detail").textContent=JSON.stringify(p.action,null,2);$("approval").hidden=false;$("allow").disabled=false;$("deny").disabled=false;}}
    else if(j&&j.status==="running"){taskId=j.id;busy=true;$("send").disabled=true;$("approval").hidden=true;pendingId=null;}
    else if(j&&j.status==="done"&&taskId===j.id){finish(j.result);}
  }catch(e){$("chat-error").textContent=e.message;}
  if(session)timer=setTimeout(poll,busy?900:3000);
}
$("login-form").addEventListener("submit",async e=>{e.preventDefault();const b=e.submitter;b.disabled=true;try{const s=await api("/api/login",{user:$("user").value,password:$("password").value});$("password").value="";showApp(s);}catch(e){$("login-error").textContent=e.message;}finally{b.disabled=false;}});
$("logout").onclick=async()=>{try{await api("/api/logout",{});}catch(e){}showLogin();};
$("chat-tab").onclick=()=>setMode("chat");$("action-tab").onclick=()=>setMode("action");
document.querySelectorAll("[data-prompt]").forEach(b=>b.onclick=()=>{$("goal").value=b.dataset.prompt;$("goal").focus();});
$("list-action").onclick=()=>{setMode("action");$("goal").value="Lista los archivos del workspace";$("goal").focus();};
$("composer").addEventListener("submit",async e=>{e.preventDefault();if(busy||!session)return;const goal=$("goal").value.trim();if(!goal)return;busy=true;$("send").disabled=true;$("chat-error").textContent="";addMessage("Tú",goal,"user");$("goal").value="";waiting=addMessage("U.R.I.E.L.","Procesando…","agent pending");try{const r=await api("/api/send",{goal,mode,use_memory:$("use-memory").checked,remember:$("remember").checked});taskId=r.id;poll();}catch(e){if(waiting)waiting.remove();waiting=null;busy=false;$("send").disabled=false;$("chat-error").textContent=e.message;}});
async function approval(allowed){if(!pendingId)return;$("allow").disabled=true;$("deny").disabled=true;try{await api("/api/approval",{approval_id:pendingId,allowed});$("approval").hidden=true;poll();}catch(e){$("chat-error").textContent=e.message;$("allow").disabled=false;$("deny").disabled=false;}}
$("allow").onclick=()=>approval(true);$("deny").onclick=()=>approval(false);
$("settings-open").onclick=async()=>{$("settings").showModal();$("settings-error").textContent="";$("provider-info").textContent=session.provider+" · 127.0.0.1:"+session.port;try{const r=await api("/api/models");$("models").replaceChildren(...[...new Set([session.model,...r.models])].map(m=>{const o=document.createElement("option");o.value=m;o.textContent=m;return o;}));$("models").value=session.model;}catch(e){$("settings-error").textContent=e.message;}};
$("settings-close").onclick=()=>$("settings").close();
$("models").onchange=async()=>{try{const r=await api("/api/model",{model:$("models").value});session.model=r.model;$("model-label").textContent=r.model;}catch(e){$("settings-error").textContent=e.message;$("models").value=session.model;}};
$("memory-open").onclick=async()=>{try{const r=await api("/api/memory");$("notes").hidden=false;$("notes").textContent=r.notes.length?r.notes.join("\n\n"):"No hay notas guardadas.";}catch(e){$("settings-error").textContent=e.message;}};
api("/api/session").then(showApp).catch(()=>showLogin());
