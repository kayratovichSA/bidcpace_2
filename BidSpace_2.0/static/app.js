const $=s=>document.querySelector(s);
let user=null,lots=[],category='Все',registerMode=false,currentLot=null,config={},socket,panelMode='',pendingRefresh=false;
const roles={buyer:'Покупатель',seller:'Продавец',expert:'Эксперт',admin:'Администратор'};
const statuses={pending:'На проверке',approved:'Опубликован',rejected:'Отклонён'};
const money=n=>new Intl.NumberFormat('ru-RU').format(n)+' ₸';
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const dt=n=>new Date(n*1000).toLocaleString('ru-RU');
function visual(l){return l.image.startsWith('https://')?`<img src="${esc(l.image)}" alt="${esc(l.title)}" referrerpolicy="no-referrer" onerror="this.replaceWith(document.createTextNode('📦'))">`:esc(l.image);}
function remaining(l){if(l.status!=='approved')return statuses[l.status];const n=l.ends-Math.floor(Date.now()/1000);return n<=0?'Завершён':n<60?n+' сек':n<3600?Math.floor(n/60)+' мин '+n%60+' сек':Math.floor(n/3600)+' ч '+Math.floor(n%3600/60)+' мин';}
async function api(path,method='GET',data){const r=await fetch('/api'+path,{method,headers:data?{'Content-Type':'application/json'}:{},body:data?JSON.stringify(data):undefined});const value=await r.json();if(!r.ok)throw Error(typeof value.detail==='string'?value.detail:'Проверьте поля формы');return value;}
let toastTimer;function toast(t){$('#toast').textContent=t;$('#toast').style.display='block';clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('#toast').style.display='none',3500);}
function account(){
 $('#account').innerHTML=user?`<div class="account-person"><b>${esc(user.name)}</b><small>${roles[user.role]}</small></div><button id="logout" class="plain">Выйти</button>`:'<button id="signin" class="dark">Войти / Регистрация</button>';
 $('#dashboard-btn').hidden=!user;$('#sell').hidden=!!user&&user.role!=='seller';$('#review-btn').hidden=!user||!['expert','admin'].includes(user.role);$('#admin-btn').hidden=!user||user.role!=='admin';
 if(user)$('#logout').onclick=async()=>{await api('/logout','POST');user=null;account();if($('#panel').open)$('#panel').close();if($('#detail').open)$('#detail').close();toast('Вы вышли');};
 else $('#signin').onclick=()=>$('#auth').showModal();
}
function render(){
 const visible=lots.filter(l=>(category==='Все'||l.category===category)&&l.title.toLowerCase().includes($('#search').value.toLowerCase())&&($('#closed').checked||l.ends>Date.now()/1000));
 $('#count').textContent=visible.length;$('#cards').innerHTML=visible.map(l=>`<button class="card" data-id="${l.id}"><div class="visual">${visual(l)}<span class="badge" data-timer="${l.id}">${remaining(l)}</span></div><div class="card-body"><span class="category">${esc(l.category)} · ✓ Проверен</span><h3>${esc(l.title)}</h3><div class="price-row"><div><small>Текущая цена</small><strong>${money(l.price)}</strong></div><span class="arrow">↗</span></div><div class="card-meta"><span>${l.bid_count} ставок</span><span>${esc(l.seller)}</span></div></div></button>`).join('')||'<p class="empty">Лотов пока нет. Попробуйте изменить фильтры.</p>';
 document.querySelectorAll('.card').forEach(b=>b.onclick=()=>openLot(Number(b.dataset.id)));
}
async function refresh(){lots=await api('/lots');render();}
function bidHistory(l){return l.bids.map(b=>`<li><span>${esc(b.name)}<small>${dt(b.created)}</small></span><strong>${money(b.amount)}</strong></li>`).join('')||'<li>Ставок пока нет</li>';}
async function openLot(id,live=false){
 try{
  const l=await api('/lots/'+id);currentLot=id;
  if(live&&$('#detail').open&&$('#bid-form input')&&!l.closed){
    $('#detail-price').textContent=money(l.price);$('#detail-time').textContent=remaining(l);$('#history').innerHTML=bidHistory(l);$('#bid-form input').min=l.price+1;return;
  }
  const action=l.status!=='approved'?`<p class="result">${statuses[l.status]}${l.review_note?' · '+esc(l.review_note):''}</p>`:l.closed?`<p class="result">${l.winner?'🏆 Победитель: '+esc(l.winner):'Торги завершились без ставок'}</p>`:user&&user.id===l.seller_id?'<p class="seller">Это ваш лот. Следите за ставками.</p>':user&&['expert','admin'].includes(user.role)?'<p class="seller">Проверяющие не участвуют в торгах.</p>':`<form id="bid-form"><label>Ваша ставка, ₸<input name="amount" type="number" min="${l.price+1}" max="100000000" step="1" value="${Math.min(l.price+1000,100000000)}" required></label><p class="form-error"></p><button class="dark">${user?'Сделать ставку':'Войти для ставки'}</button></form>`;
  $('#lot-content').innerHTML=`<p class="eyebrow">${esc(l.category)} · ${statuses[l.status]}</p><h2>${esc(l.title)}</h2><div class="visual detail-image">${visual(l)}</div><p class="seller">Продавец: ${esc(l.seller)}</p><p class="description">${esc(l.description)}</p><p class="ending">${l.status==='approved'?'Окончание: '+dt(l.ends)+' · ':''}<b id="detail-time">${remaining(l)}</b></p><div class="big-price" id="detail-price">${money(l.price)}</div>${action}<h3>История ставок</h3><ul class="history" id="history">${bidHistory(l)}</ul>`;
  if(!$('#detail').open)$('#detail').showModal();
  if($('#bid-form'))$('#bid-form').onsubmit=async e=>{e.preventDefault();if(!user){$('#detail').close();$('#auth').showModal();return;}await submit(e.target,async()=>{await api('/lots/'+id+'/bids','POST',{amount:Number(new FormData(e.target).get('amount'))});await refresh();await openLot(id);toast('Ставка принята');});};
 }catch(e){toast(e.message);}
}
async function submit(form,action){const button=form.querySelector('button[type="submit"],button.dark');button.disabled=true;form.querySelector('.form-error').textContent='';try{await action();}catch(e){form.querySelector('.form-error').textContent=e.message;}finally{button.disabled=false;}}
document.querySelectorAll('.close').forEach(b=>b.onclick=()=>b.closest('dialog').close());
$('#toggle-auth').onclick=()=>{registerMode=!registerMode;$('#name-label').hidden=!registerMode;$('#role-label').hidden=!registerMode;$('#name-label input').required=registerMode;$('#auth-title').textContent=registerMode?'Создать аккаунт':'Войти в аккаунт';$('#toggle-auth').textContent=registerMode?'Уже есть аккаунт? Войти':'Нет аккаунта? Зарегистрироваться';$('#auth-form .form-error').textContent='';};
$('#auth-form').onsubmit=e=>{e.preventDefault();submit(e.target,async()=>{user=await api(registerMode?'/register':'/login','POST',Object.fromEntries(new FormData(e.target)));account();$('#auth').close();e.target.reset();toast('Добро пожаловать, '+user.name);});};
document.querySelectorAll('[data-demo]').forEach(b=>b.onclick=async()=>{try{user=await api('/login','POST',{email:b.dataset.demo+'@demo.local',password:'Demo12345!'});account();$('#auth').close();toast('Демо: '+roles[user.role]);}catch(e){toast(e.message);}});
$('#sell').onclick=()=>{if(!user){toast('Войдите как продавец');$('#auth').showModal();}else $('#create').showModal();};
$('#create-form').onsubmit=e=>{e.preventDefault();submit(e.target,async()=>{const d=Object.fromEntries(new FormData(e.target));d.start_price=Number(d.start_price);d.hours=Number(d.hours);if(config.demo&&d.demo_minutes)d.demo_minutes=Number(d.demo_minutes);else delete d.demo_minutes;d.image=d.image||'📦';await api('/lots','POST',d);$('#create').close();e.target.reset();toast('Лот отправлен на проверку');await openPanel('dashboard');});};
$('#search').oninput=render;$('#closed').onchange=render;document.querySelectorAll('[data-cat]').forEach(b=>b.onclick=()=>{category=b.dataset.cat;document.querySelectorAll('[data-cat]').forEach(x=>x.classList.toggle('selected',x===b));render();});
function row(l){return `<div class="panel-row"><div><b>${esc(l.title)}</b><small>${l.closed?'Завершён':statuses[l.status]} · ${money(l.price)}${l.review_note?' · '+esc(l.review_note):''}</small></div><button class="plain" data-view="${l.id}">Открыть ↗</button></div>`;}
async function openPanel(mode){
 try{
  panelMode=mode;
  if(mode==='dashboard'){
   const d=await api('/dashboard');$('#panel-content').innerHTML=`<h2>Мой кабинет</h2><p class="seller">${esc(user.name)} · ${roles[user.role]}</p><h3>Мои лоты</h3>${d.lots.map(row).join('')||'<p class="seller">Нет созданных лотов.</p>'}<h3>Мои ставки</h3>${d.bids.map(b=>`<div class="panel-row"><div><b>${esc(b.title)}</b><small>${money(b.amount)} · ${dt(b.created)}${b.won?' · 🏆 Победа':''}</small></div><button class="plain" data-view="${b.lot_id}">Открыть ↗</button></div>`).join('')||'<p class="seller">Вы ещё не делали ставок.</p>'}`;
  }else if(mode==='review'){
   const d=await api('/moderation');$('#panel-content').innerHTML=`<h2>Проверка лотов</h2><p class="seller">Опубликованы будут только одобренные лоты.</p>${d.map(l=>`<div class="review-card"><b>${esc(l.title)}</b><p>${esc(l.description)}</p><small>${esc(l.seller)} · ${money(l.start_price)} · ${esc(l.category)}</small><input id="note-${l.id}" placeholder="Комментарий / причина отказа" maxlength="500"><div class="review-actions"><button class="dark" data-review="${l.id}" data-approved="true">Одобрить</button><button class="plain" data-review="${l.id}" data-approved="false">Отклонить</button></div></div>`).join('')||'<p class="seller">Нет лотов на проверке.</p>'}`;
   document.querySelectorAll('[data-review]').forEach(b=>b.onclick=async()=>{try{await api('/lots/'+b.dataset.review+'/review','POST',{approve:b.dataset.approved==='true',note:$('#note-'+b.dataset.review).value});toast('Решение сохранено');await refresh();await openPanel('review');}catch(e){toast(e.message);}});
  }else{
   const d=await api('/admin');$('#panel-content').innerHTML=`<h2>Админ-панель</h2><div class="stats">${Object.entries(d.stats).map(([k,v])=>`<div><strong>${v}</strong><small>${{users:'Пользователи',lots:'Лоты',bids:'Ставки'}[k]}</small></div>`).join('')}</div><h3>Пользователи</h3>${d.users.map(u=>`<div class="panel-row"><div><b>${esc(u.name)}</b><small>${esc(u.email)}</small></div><span>${roles[u.role]}</span></div>`).join('')}<h3>Журнал действий</h3>${d.audit.map(a=>`<div class="panel-row"><div><b>${esc(a.name)} · ${esc({created:'Создал',approved:'Одобрил',rejected:'Отклонил',bid:'Сделал ставку'}[a.action]||a.action)}</b><small>Лот #${a.lot_id} · ${dt(a.created)}</small></div></div>`).join('')||'<p class="seller">Действий пока нет.</p>'}`;
  }
  document.querySelectorAll('[data-view]').forEach(b=>b.onclick=()=>{$('#panel').close();openLot(Number(b.dataset.view));});
  if(!$('#panel').open)$('#panel').showModal();
 }catch(e){toast(e.message);}
}
$('#dashboard-btn').onclick=()=>openPanel('dashboard');$('#review-btn').onclick=()=>openPanel('review');$('#admin-btn').onclick=()=>openPanel('admin');
function connectLive(){
 socket=new WebSocket((location.protocol==='https:'?'wss:':'ws:')+'//'+location.host+'/ws/auctions');
 socket.onopen=()=>{$('#live').textContent='● Live · WebSocket';$('#live').classList.add('online');};
 socket.onmessage=async e=>{const event=JSON.parse(e.data);if(event.type==='lots_changed'){try{await refresh();if($('#detail').open&&currentLot===event.lot_id)await openLot(currentLot,true);}catch{}}};
 socket.onclose=()=>{$('#live').textContent='● Обновление по таймеру';$('#live').classList.remove('online');setTimeout(connectLive,4000);};
}
async function start(){try{config=await api('/config');$('#demo-accounts').hidden=!config.demo;$('#demo-duration').hidden=!config.demo;try{user=await api('/me');}catch{}account();await refresh();connectLive();}catch{$('#cards').innerHTML='<p class="empty">Не удалось загрузить лоты. Проверьте сервер.</p>';}}
start();
setInterval(async()=>{for(const l of lots){const tag=$('[data-timer="'+l.id+'"]');if(tag)tag.textContent=remaining(l);if(!l.closed&&l.ends<=Date.now()/1000&&!pendingRefresh){pendingRefresh=true;try{await refresh();if($('#detail').open&&currentLot)await openLot(currentLot,true);}catch{}finally{pendingRefresh=false;}}}if($('#detail').open&&currentLot){const lot=lots.find(l=>l.id===currentLot);if(lot&&$('#detail-time'))$('#detail-time').textContent=remaining(lot);}},1000);
setInterval(async()=>{try{await refresh();if($('#detail').open&&currentLot)await openLot(currentLot,true);}catch{}},15000);
