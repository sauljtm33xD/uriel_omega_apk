"use strict";
const $=id=>document.getElementById(id);
let session=null,mode="chat",busy=false,timer=null,taskId=null,pendingId=null,waiting=null;
async function api(path,data){
  const opt={credentials:"same-origin",headers:{}};
  if(data!==undefined){opt.method="POST";opt.headers["Content-Type"]="application/json";if(session)opt.headers["X-CSRF"]=session.csrf;opt.body=JSON.stringify(data);}
  const r=await fetch(path,opt),j=await r.json();
  if(!r.ok){if(r.status===401&&session)showLogin();throw Error(j.error||"Error local");}return j;
}
function showLogin(){api("/api/session").then(showApp).catch(()=>setTimeout(showLogin,1500));}
function showApp(s){session=s;$("dashboard").hidden=false;$("model-label").textContent=s.model;$("connection").lastChild.textContent=" Sesión local";$("goal").focus();poll();}
function setMode(m){if(busy)return;mode=m;$("chat-tab").classList.toggle("selected",m==="chat");$("action-tab").classList.toggle("selected",m==="action");$("tools-tab").classList.toggle("selected",m==="tools");const tools=m==="tools";$("tools-panel").hidden=!tools;$("messages").hidden=tools;$("composer").hidden=tools;$("tip").hidden=tools;$("goal").placeholder=m==="chat"?"Escribe un mensaje…":"Describe la acción…";$("tip").textContent=m==="chat"?"Modo conversación · sin herramientas":"Modo acciones · aprobación requerida";if(tools)loadTools();}
let toolsLoaded=false;
async function loadTools(){if(toolsLoaded)return;try{const r=await api("/api/tools");const list=$("tools-list");list.replaceChildren();for(const t of r.tools){const card=document.createElement("div");card.className="tool-card";const head=document.createElement("strong");head.textContent=t.name+(t.critical?" · crítica":"");const desc=document.createElement("p");desc.textContent=t.description+" — "+t.hint;const input=document.createElement("textarea");input.rows=2;input.value=t.example;input.maxLength=800;const btn=document.createElement("button");btn.className="primary";btn.textContent="Ejecutar";const out=document.createElement("pre");out.className="tool-out";btn.onclick=async()=>{btn.disabled=true;out.textContent="Ejecutando…";try{let res=await api("/api/tool",{name:t.name,text:input.value,confirmed:false});if(res.needs_confirmation){if(!confirm(res.error+"\n\n"+t.name+": "+input.value)){out.textContent="Cancelado por el usuario.";btn.disabled=false;return;}res=await api("/api/tool",{name:t.name,text:input.value,confirmed:true});}out.textContent=res.ok?JSON.stringify(res.result,null,2):("Error: "+res.error);}catch(e){out.textContent="Error: "+e.message;}btn.disabled=false;};card.append(head,desc,input,btn,out);list.append(card);}toolsLoaded=true;}catch(e){$("tools-error").textContent=e.message;}}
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
$("chat-tab").onclick=()=>setMode("chat");$("action-tab").onclick=()=>setMode("action");$("tools-tab").onclick=()=>setMode("tools");
document.querySelectorAll("[data-prompt]").forEach(b=>b.onclick=()=>{$("goal").value=b.dataset.prompt;$("goal").focus();});
$("list-action").onclick=()=>{setMode("action");$("goal").value="Lista los archivos del workspace";$("goal").focus();};
$("composer").addEventListener("submit",async e=>{e.preventDefault();if(busy||!session)return;const goal=$("goal").value.trim();if(!goal)return;busy=true;$("send").disabled=true;$("chat-error").textContent="";addMessage("Tú",goal,"user");$("goal").value="";waiting=addMessage("U.R.I.E.L.","Procesando…","agent pending");try{const r=await api("/api/send",{goal,mode,use_memory:$("use-memory").checked,remember:$("remember").checked});taskId=r.id;poll();}catch(e){if(waiting)waiting.remove();waiting=null;busy=false;$("send").disabled=false;$("chat-error").textContent=e.message;}});
async function approval(allowed){if(!pendingId)return;$("allow").disabled=true;$("deny").disabled=true;try{await api("/api/approval",{approval_id:pendingId,allowed});$("approval").hidden=true;poll();}catch(e){$("chat-error").textContent=e.message;$("allow").disabled=false;$("deny").disabled=false;}}
$("allow").onclick=()=>approval(true);$("deny").onclick=()=>approval(false);
$("settings-open").onclick=async()=>{$("settings").showModal();$("settings-error").textContent="";$("cfg-result").textContent="";$("cfg-host").value=session.host||"127.0.0.1";$("cfg-port").value=session.port;$("cfg-model").value=session.model;$("provider-info").textContent=session.provider+" · "+(session.host||"127.0.0.1")+":"+session.port;try{const r=await api("/api/models");$("models").replaceChildren(...[...new Set([session.model,...r.models])].map(m=>{const o=document.createElement("option");o.value=m;o.textContent=m;return o;}));$("models").value=session.model;}catch(e){$("settings-error").textContent=e.message;}};
$("settings-close").onclick=()=>$("settings").close();
$("cfg-test").onclick=async()=>{$("cfg-result").textContent="Probando…";try{const r=await api("/api/model-test",{host:$("cfg-host").value.trim(),port:parseInt($("cfg-port").value,10)});$("cfg-result").textContent=r.ok?("Conexión OK · modelos: "+(r.models.join(", ")||"ninguno")):("Sin conexión: "+r.error);if(r.ok&&r.models.length)$("models").replaceChildren(...r.models.map(m=>{const o=document.createElement("option");o.value=m;o.textContent=m;return o;}));}catch(e){$("cfg-result").textContent="Error: "+e.message;}};
$("cfg-save").onclick=async()=>{try{const r=await api("/api/model-config",{host:$("cfg-host").value.trim(),port:parseInt($("cfg-port").value,10),model:$("cfg-model").value.trim()});session.host=r.host;session.port=r.port;session.model=r.model;$("model-label").textContent=r.model;$("provider-info").textContent=r.provider+" · "+r.host+":"+r.port;$("cfg-result").textContent="Guardado: "+r.host+":"+r.port+" · "+r.model;}catch(e){$("cfg-result").textContent="Error: "+e.message;}};
$("models").addEventListener("change",()=>{$("cfg-model").value=$("models").value;});
$("models").onchange=async()=>{try{const r=await api("/api/model",{model:$("models").value});session.model=r.model;$("model-label").textContent=r.model;}catch(e){$("settings-error").textContent=e.message;$("models").value=session.model;}};
$("memory-open").onclick=async()=>{try{const r=await api("/api/memory");$("notes").hidden=false;$("notes").textContent=r.notes.length?r.notes.join("\n\n"):"No hay notas guardadas.";}catch(e){$("settings-error").textContent=e.message;}};
api("/api/session").then(showApp).catch(()=>setTimeout(()=>api("/api/session").then(showApp).catch(()=>showLogin()),1500));
