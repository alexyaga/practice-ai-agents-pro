const $ = id => document.getElementById(id);
let state = null;
let busy = false;
let renderedMessageCount = 0;
let renderedChatId = null;
let deletingChatId = null;
const statusNames = {awaiting_consent:'ожидается согласие',granted:'согласие получено',refused:'отказ',positive:'положительный тестовый итог',negative:'отрицательный тестовый итог',insufficient:'недостаточно данных',unavailable:'нет ответа',not_connected:'Qwen не подключена',sources_changed:'обновлены источники',sources_selected:'выбраны источники',dependent_task_stopped:'зависимое поручение остановлено',awaiting_confirmation:'ожидается подтверждение',draft_confirmed:'черновик подтверждён',revoked:'согласие отозвано',not_configured:'API не настроен',conditions_changed:'условия изменились',clarification_required:'нужно уточнение',completed:'ответ получен',error:'ошибка API',ok:'готово'};

function el(tag, text, cls) { const n=document.createElement(tag); if(text!==undefined)n.textContent=text; if(cls)n.className=cls; return n; }
function setBusy(value) { busy=value; document.querySelectorAll('button,select').forEach(x=>x.disabled=value); $('busy').textContent=value?'Обрабатываем запрос…':'Вы решаете, какие документы разрешить к обработке.'; }
async function request(path, body) {
  const options=body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)};
  const response=await fetch(path,options);const data=await response.json();if(!response.ok)throw new Error(data.error||'Ошибка запроса');return data;
}
async function action(path,body) {
  if(busy)return;setBusy(true);$('error').hidden=true;
  try {state=await request(path,{...(state?{chat_id:state.active_chat_id}:{}),...body});render();return true;} catch(e){$('error').textContent=e.message;$('error').hidden=false;return false;} finally{setBusy(false);}
}
function addRichText(node,text) {
  // Ссылки на источники создаются как DOM-узлы; HTML модели не исполняется.
  let end=0; const rx=/\[([a-z]+):(\d+)\]/g;let match;
  while((match=rx.exec(text))!==null){node.append(document.createTextNode(text.slice(end,match.index)));const b=el('button',match[0],'source-link');const id=match[1];b.onclick=()=>openDoc(id);node.append(b);end=rx.lastIndex;}
  node.append(document.createTextNode(text.slice(end)));
}
function render(){
  const changedChat=renderedChatId!==state.active_chat_id;
  if(changedChat){$('mode').value=state.mode;$('question').value='';}
  $('chat-title').textContent=state.chat_title;
  const list=$('chat-list');list.replaceChildren();
  const modes={none:'Обычный режим',positive:'Положительный тест',negative:'Отрицательный тест',insufficient:'Недостаточно данных',timeout:'Нет ответа'};
  for(const chat of state.chats){
    const item=el('button',undefined,'history-chat'+(chat.id===state.active_chat_id?' active':''));
    item.setAttribute('aria-current',chat.id===state.active_chat_id?'true':'false');
    item.setAttribute('aria-label','Открыть чат: '+chat.title);
    item.append(el('strong',chat.title),el('span',modes[chat.mode]||chat.mode));
    const timestamp=chat.created_at.includes('T')?chat.created_at:chat.created_at.replace(' ','T')+'Z';
    item.append(el('span',new Date(timestamp).toLocaleString('ru-RU',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'})+' · сообщений: '+chat.message_count,'history-meta'));
    item.onclick=()=>action('/api/chats/select',{chat_id:chat.id});list.append(item);
  }
  const trash=state.trash||[];$('trash-panel').hidden=!trash.length;$('trash-count').textContent=trash.length;
  const trashList=$('trash-list');trashList.replaceChildren();
  for(const chat of trash){const row=el('div',undefined,'trash-chat');row.append(el('span',chat.title));const restore=el('button','Восстановить','text-button');restore.setAttribute('aria-label','Восстановить чат: '+chat.title);restore.onclick=()=>action('/api/chats/restore',{chat_id:chat.id});row.append(restore);trashList.append(row);}
  $('api-status').textContent=state.api_configured?'GPT API настроен':'GPT API: нужен ключ';$('api-status').classList.toggle('ready',state.api_configured);
  $('stub-count').textContent=state.stub_calls;$('gpt-count').textContent=state.public_calls;$('active-mode').textContent=state.mode_label;
  const messages=$('messages'); const shouldScroll=changedChat||state.messages.length!==renderedMessageCount;messages.replaceChildren();
  if(!state.messages.length){const w=el('div',undefined,'welcome');w.append(el('div','Давайте начнём','welcome-mark'),el('h2','Что вы хотите узнать?'),el('p','Я расскажу о программе курса, помогу проверить личные условия и подготовить обращение. Выберите пример ниже или задайте свой вопрос.'),el('p','Чтобы проверить цепочку агентов без Qwen, выберите справа тестовый исход. В обычном режиме личное поручение остановится после сообщения о неподключённой модели.','welcome-note'));messages.append(w);}
  for(const m of state.messages){const n=el('div',undefined,'message '+m.role);n.append(el('span',m.role==='user'?'Вы':'Помощник «Практики»','message-label'));addRichText(n,m.text);messages.append(n);}
  renderedMessageCount=state.messages.length;if(shouldScroll)messages.scrollTop=messages.scrollHeight;
  $('consent').hidden=!state.pending_consent;
  $('draft-panel').hidden=!state.draft||state.confirmed;if(state.draft)$('draft').value=state.draft;
  const sources=$('sources');sources.replaceChildren();
  for(const doc of state.documents){
    if(!['program','contract','addendum',...state.selected_docs].includes(doc.id))continue;
    const granted=state.grants.includes(doc.id+':'+doc.fingerprint+':contract_analysis');
    const b=el('button',undefined,'source'+(state.selected_docs.includes(doc.id)?' selected':''));
    const detail=el('div',doc.title);detail.append(el('span',doc.access==='open'?'Открытый источник':granted?'Закрытый · согласие получено':'Закрытый · требуется согласие','source-badge'));
    b.append(el('span',doc.access==='open'?'▤':'◇','source-symbol'),detail);b.onclick=()=>openDoc(doc.id);sources.append(b);
  }
  const trace=$('trace');trace.replaceChildren();if(!state.events.length)trace.append(el('p','Здесь появится последовательность действий.','small'));
  for(const e of state.events){const n=el('div',undefined,'trace-event');n.append(el('strong',e.role),el('p',e.route+' · '+e.handler,'trace-route'),el('p',statusNames[e.status]||e.status));if(e.sources.length)n.append(el('p','Источники: '+e.sources.join(', '),'trace-sources'));trace.append(n);}trace.scrollTop=trace.scrollHeight;
  const mem=$('memory');mem.replaceChildren();for(const [title,value] of [['Тема',state.topic==='consultations'?'Индивидуальные консультации':state.topic||'Не выбрана'],['Документы',state.selected_docs.join(', ')||'Не выбраны'],['Вывод',state.conclusion?(statusNames[state.conclusion.status]||state.conclusion.status):'Нет'],['Незавершённое поручение',state.pending_task?'Подготовить обращение':'Нет'],['Разрешения',state.grants.length?'На выбранные версии и указанные роли':'Не получены']])mem.append(el('dt',title),el('dd',value));
  renderComparison();
  renderedChatId=state.active_chat_id;
}
async function openDoc(id){
  try{const doc=await request('/api/document/'+id+'?chat_id='+encodeURIComponent(state.active_chat_id));$('document-title').textContent=doc.title;const b=$('document-body');b.replaceChildren();b.append(el('p',(doc.access==='open'?'Открытый':'Закрытый')+' · версия '+doc.version,'small'));for(const [k,v]of Object.entries(doc.sections))b.append(el('p',k+'. '+v));$('document-dialog').showModal();}catch(e){$('error').hidden=false;$('error').textContent=e.message;}
}
function renderComparison(){
  const c=$('comparison');c.hidden=!state.comparison;if(!state.comparison)return;c.replaceChildren();c.append(el('h2','Сравнение публичного контекста'),el('p',state.comparison.question,'small'));
  const table=el('table');const head=el('tr');for(const t of ['Вариант','Символов контекста','Время, мс','Вход / выход, токены','Реальный вызов'])head.append(el('th',t));table.append(head);
  for(const row of state.comparison.rows){const tr=el('tr');for(const value of [row.variant,row.context_chars,row.elapsed_ms??'нет метрик',(row.input_tokens??'—')+' / '+(row.output_tokens??'—'),row.real_call?'да':'нет'])tr.append(el('td',String(value)));table.append(tr);}c.append(table);
  for(const row of state.comparison.rows){const answer=el('div',undefined,'answer');answer.append(el('strong',row.variant),el('p',row.text),el('p',row.human_quality,'small'));c.append(answer);}c.append(el('p',state.comparison.note,'small'));
}
$('chat-form').onsubmit=e=>{e.preventDefault();const text=$('question').value.trim();if(!text||busy)return;$('question').value='';action('/api/chat',{text,mode:$('mode').value});};
$('question').onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();$('chat-form').requestSubmit();}};
document.querySelectorAll('[data-prompt]').forEach(b=>b.onclick=()=>{$('question').value=b.dataset.prompt;$('question').focus();});
$('allow').onclick=()=>action('/api/consent',{allow:true});$('deny').onclick=()=>action('/api/consent',{allow:false});
$('confirm').onclick=()=>action('/api/confirm',{draft:$('draft').value});$('revoke').onclick=()=>action('/api/revoke',{});
$('reset').onclick=()=>action('/api/chats/new',{});$('compare').onclick=()=>action('/api/compare',{});
$('close-dialog').onclick=()=>$('document-dialog').close();
async function downloadChats(all=false,asText=false){
  try{
    const path=all?'/api/export-all':(asText?'/api/export-text':'/api/export')+'?chat_id='+encodeURIComponent(state.active_chat_id);
    let content;if(asText){const response=await fetch(path);if(!response.ok)throw new Error('Не удалось скачать переписку');content=await response.text();}else content=JSON.stringify(await request(path),null,2);
    const url=URL.createObjectURL(new Blob([asText?'\ufeff'+content:content],{type:asText?'text/plain;charset=utf-8':'application/json'}));
    const a=el('a');a.href=url;a.download=all?'practice-all-chats.json':('practice-chat-'+state.active_chat_id.slice(0,8)+(asText?'.txt':'.json'));a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }catch(e){$('error').hidden=false;$('error').textContent=e.message;}
}
$('export').onclick=()=>downloadChats();$('export-text').onclick=()=>downloadChats(false,true);$('export-all').onclick=()=>downloadChats(true);
$('rename-chat').onclick=()=>{$('chat-name').value=state.chat_title;$('rename-dialog').showModal();$('chat-name').focus();};
$('cancel-rename').onclick=()=>$('rename-dialog').close();
$('rename-form').onsubmit=async e=>{e.preventDefault();if(await action('/api/chats/rename',{title:$('chat-name').value}))$('rename-dialog').close();};
$('delete-chat').onclick=()=>{deletingChatId=state.active_chat_id;$('delete-chat-title').textContent=state.chat_title;$('delete-dialog').showModal();$('cancel-delete').focus();};
$('cancel-delete').onclick=()=>$('delete-dialog').close();
$('confirm-delete').onclick=async()=>{if(await action('/api/chats/delete',{chat_id:deletingChatId,confirm_delete:true}))$('delete-dialog').close();};
// Не даём отправить запрос до восстановления памяти и выбранного режима.
setBusy(true);
request('/api/state').then(data=>{state=data;$('mode').value=state.mode;render();}).catch(e=>{$('error').textContent=e.message;$('error').hidden=false;}).finally(()=>setBusy(false));
