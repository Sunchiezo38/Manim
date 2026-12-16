"""Local operator and OBS pages. All dynamic text uses textContent."""

OPERATOR_HTML = r'''<!doctype html><html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Витим · Live</title>
<style>
body{margin:0;background:#10151f;color:#eef3fc;font:16px system-ui}main{max-width:850px;margin:32px auto;padding:20px}
h1{margin:0;font-size:32px}.sub{color:#9daec7}.card{background:#1a2231;padding:22px;border-radius:18px;margin-top:18px}
.warning{background:#392b17;color:#f8d78d;padding:14px;border-radius:12px;line-height:1.5}.row{display:flex;gap:12px;flex-wrap:wrap;margin:16px 0}
label{display:flex;flex-direction:column;gap:7px;flex:1}input,select,button{font:inherit;border-radius:10px;border:1px solid #3a4962;padding:12px;background:#111a28;color:inherit}
button{cursor:pointer;background:#354c78}button:hover{background:#496494}button:disabled{opacity:.5;cursor:wait}.score{background:#f7b84b;color:#152033;font-weight:700}
#result{white-space:pre-wrap;line-height:1.5}small{color:#a8b6cb}a{color:#8ebeff}code{word-break:break-all}h2{font-size:19px;margin-top:0}
</style><main><h1>ВИТИМ <span style="color:#f7b84b">LIVE</span></h1>
<p class="sub">Прототип событийного ядра комментатора · оператор подтверждает события</p>
<div class="warning">Автоматическое распознавание видео пока не подключено. Исходные видео и звук площадки нужно отдельно задержать на величину буфера. Настройка задержки всего эфира OBS этого не заменяет.</div>
<section class="card"><h2 id="teams">Подключение…</h2><div id="state">Проверяю сервер</div>
<div class="row"><label>Команда<select id="team"><option value="home">Хозяева</option><option value="away">Гости</option></select></label>
<label>Игрок — только если установлен<input id="player" maxlength="120" placeholder="Фамилия или оставьте пустым"></label></div>
<div class="row"><button class="score" data-kind="score" data-points="1">+1 · штрафной</button><button class="score" data-kind="score" data-points="2">+2 · попадание</button><button class="score" data-kind="score" data-points="3">+3 · трёхочковый</button></div>
<div class="row"><button data-kind="rebound">Подбор</button><button data-kind="steal">Перехват</button><button data-kind="block">Блок-шот</button><button data-kind="foul">Фол</button><button data-kind="timeout">Тайм-аут</button><button data-kind="period_end">Конец четверти</button></div>
<small>Нажимайте после подтверждения события на входной картинке. Время события берётся по общим часам сервера; время реакции оператора входит в рассинхронизацию.</small>
<div class="row"><button id="cancel" disabled>Отменить последнюю реплику</button></div><div id="result">Нет событий.</div></section>
<section class="card"><h2>Подключение OBS</h2><p>Добавьте источник «Браузер», вставьте адрес ниже и включите «Управление аудио через OBS». Открывайте только один аудиоисточник.</p><code id="overlay"></code>
<p><small>В обычном браузере для звука может понадобиться кнопка «Включить звук» на странице источника. На этой панели аудио не воспроизводится.</small></p></section></main>
<script>
const token=new URLSearchParams(location.search).get('token')||'';
const el=id=>document.getElementById(id); let lastId=null,status=null,offset=0;
el('overlay').textContent=location.origin+'/overlay?token='+encodeURIComponent(token);
async function api(path,body){const response=await fetch(path+'?token='+encodeURIComponent(token),body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const data=await response.json();if(!response.ok)throw Error(data.error||response.status);return data;}
async function refresh(){try{const before=performance.now();status=await api('/api/status');offset=status.source_time-(before+performance.now())/2000;
el('teams').textContent=status.config.home+' — '+status.config.away;
el('team').options[0].textContent=status.config.home;el('team').options[1].textContent=status.config.away;
el('state').textContent=(status.tts_enabled?'Речь подключена':'Звук выключен: настройте TTS')+' · вход '+status.source_time.toFixed(1)+' с · буфер '+status.config.delay+' с · очередь '+status.synthesis_queue+' · ошибок речи '+status.tts_errors+(status.last_error?' · '+status.last_error:'');
}catch(error){el('state').textContent='Ошибка подключения: '+error.message;status=null;}}
document.querySelectorAll('[data-kind]').forEach(button=>button.onclick=async()=>{if(!status){el('result').textContent='Дождитесь соединения с сервером.';return;}button.disabled=true;
try{const event={id:crypto.randomUUID(),at:performance.now()/1000+offset,kind:button.dataset.kind,team:el('team').value,confirmed:true,source:'operator'};
if(button.dataset.points)event.points=Number(button.dataset.points);if(el('player').value.trim())event.player=el('player').value.trim();
const data=await api('/api/event',event);if(data.result==='accepted'){lastId=event.id;el('cancel').disabled=false;}
el('result').textContent=data.result+(data.text?'\n'+data.text:'')+(!data.tts_enabled?'\nАудио не создано: TTS не настроен.':'');
}catch(error){el('result').textContent='Ошибка: '+error.message;}finally{button.disabled=false;}});
el('cancel').onclick=async()=>{try{const data=await api('/api/cancel',{event_id:lastId});el('result').textContent=data.result==='cancelled'?'Реплика отменена до передачи аудиоисточнику.':'Реплика уже передана аудиоисточнику либо не найдена. Отменить её здесь нельзя.';el('cancel').disabled=true;}catch(error){el('result').textContent=error.message;}};
refresh();setInterval(refresh,1000);
</script></html>'''

OVERLAY_HTML = r'''<!doctype html><html lang="ru"><meta charset="utf-8"><title>Витим · OBS audio</title>
<style>body{margin:0;background:transparent;color:white;font:24px system-ui}#caption{display:inline-block;background:#10151fe8;padding:12px;border-radius:10px;margin:12px;max-width:850px}button{font:inherit;padding:10px}#error{background:#702b2b;padding:10px;display:none}</style>
<div id="error"></div><button id="enable">Включить звук</button><div id="caption">Источник аудио готов. Ожидание подтверждённых событий.</div>
<script>
const token=new URLSearchParams(location.search).get('token')||'';
const consumer=crypto.randomUUID().replaceAll('-','');
let busy=false,stopped=false,context=null,source=null,epoch=0;const caption=document.getElementById('caption'),error=document.getElementById('error'),enable=document.getElementById('enable');
function stopSource(){epoch++;if(source){const previous=source;source=null;try{previous.stop();}catch(e){}previous.disconnect();}busy=false;}
function fail(message){stopSource();caption.textContent='Аудиоисточник остановлен.';error.textContent=message;error.style.display='block';stopped=true;enable.style.display='inline-block';}
try{const AudioContext=window.AudioContext||window.webkitAudioContext;if(!AudioContext)throw Error('Web Audio недоступен');context=new AudioContext();
context.onstatechange=()=>{if(context.state!=='running'){stopSource();enable.style.display='inline-block';caption.textContent='Звук приостановлен. Нажмите «Включить звук».';}};
if(context.state==='running')enable.style.display='none';else caption.textContent='Нажмите «Включить звук». Очередь пока не воспроизводится.';
}catch(e){fail('Web Audio недоступен: '+e.message);enable.disabled=true;}
enable.onclick=async()=>{if(!context)return;enable.disabled=true;try{await context.resume();if(context.state!=='running')throw Error('Браузер не разрешил звук');error.style.display='none';stopped=false;enable.style.display='none';caption.textContent='Звук включён. Ожидание подтверждённых событий.';}catch(e){fail('Не удалось включить звук: '+e.message);}finally{enable.disabled=false;}};
async function poll(){if(busy||stopped||!context||context.state!=='running')return;busy=true;const start=performance.now(),attempt=epoch;
try{const response=await fetch('/api/next?token='+encodeURIComponent(token)+'&consumer='+consumer);const data=await response.json();if(attempt!==epoch)return;if(!response.ok)throw Error(data.error||response.status);if(!data.clip){busy=false;return;}
if(data.now+(performance.now()-start)/1000>data.deadline){busy=false;return;}
const sound=await fetch(data.clip.url+'?token='+encodeURIComponent(token)+'&consumer='+consumer);if(!sound.ok)throw Error('Аудиофайл недоступен');const samples=await sound.arrayBuffer();const buffer=await context.decodeAudioData(samples);if(attempt!==epoch)return;
if(data.now+(performance.now()-start)/1000>data.deadline){busy=false;return;}
if(context.state!=='running')throw Error('Браузер приостановил звук');
const next=context.createBufferSource();next.buffer=buffer;next.connect(context.destination);source=next;
next.onended=()=>{next.disconnect();if(source===next){source=null;busy=false;}};
caption.textContent=data.clip.text;next.start();enable.style.display='none';
}catch(e){if(attempt===epoch)fail('Звук остановлен: '+e.message+' · включите его снова или проверьте единственный источник OBS.');}}
setInterval(poll,100);poll();
</script></html>'''
