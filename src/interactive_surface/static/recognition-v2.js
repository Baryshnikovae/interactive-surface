'use strict';

const $ = id => document.getElementById(id);
const modes = {colour:'Цвет',shape:'Форма',hybrid:'Цвет + форма',hand:'Кисть'};
const kinds = {positive:'Пластинка',negative:'Исключение',false:'Ложный объект',hand:'Кисть',miss:'Пропуск',background:'Пустая стена'};
const limitNames = {
    min_length:'Длина от (% ширины стены)',max_length:'Длина до (% ширины стены)',
    min_width:'Ширина от (% ширины стены)',max_width:'Ширина до (% ширины стены)',
    min_area:'Площадь от (% площади стены)',max_area:'Площадь до (% площади стены)',
    min_ratio:'Отношение сторон от',max_ratio:'Отношение сторон до',shape_quality:'Качество формы (%)'
};
const model = {catalog:null,id:null,sample:null,tab:'profiles',mode:'hybrid',draft:null,dirty:false,
               live:false,result:null,selected:null,points:[],scale:1,x:0,y:0};
let token = '';
let timer, requestVersion=0, inflight=false;
const copy = v => JSON.parse(JSON.stringify(v));
const current = () => model.catalog?.profiles[model.id];
const sample = () => model.catalog?.samples[model.sample];
const notice = message => $('notice').textContent=message;
const button = (label, action) => {
    const el=document.createElement('button'); el.textContent=label;el.onclick=action;return el;
};
const run = fn => async (...args) => {
    try { await fn(...args); }
    catch (error) { notice(error.message); }
};
async function api(path='',data) {
    const options={headers:{'X-Control-Token':token}};
    if(data!==undefined) Object.assign(options,{method:'POST',headers:{...options.headers,'Content-Type':'application/json'},body:JSON.stringify(data)});
    const response=await fetch('/api/recognition-v2'+path,options);
    const payload=await response.json();
    if(!response.ok) throw new Error(typeof payload.detail==='string'?payload.detail:'Ошибка запроса');
    return payload;
}
function frameURL(id) {
    return '/api/recognition-v2/frame/'+encodeURIComponent(id)+'?token='+encodeURIComponent(token);
}
async function reload() {
    model.catalog=await api();
    renderProfiles();
    renderGallery();
}
function selectProfile(id) {
    if(model.dirty&&!confirm('Переключить профиль без сохранения черновика?')) return;
    model.id=id;sessionStorage.setItem('v2Profile',id||'');
    model.dirty=false;model.selected=null;model.result=null;
    const profile=current();
    const local=JSON.parse(sessionStorage.getItem('v2Draft:'+id)||'null');
    const recover=profile&&local?.revision===profile.revision;
    model.mode=recover?local.mode:profile?.mode||'hybrid';model.draft=profile?copy(recover?local.draft:profile.draft):null;
    $('name').value=recover?local.name:profile?.name||'';
    model.dirty=!!recover;
    const remembered=sessionStorage.getItem('v2Frame:'+id);
    setSample(profile?.samples.includes(remembered)?remembered:profile?.samples.at(-1)||null);
    renderProfiles();renderSettings();
}
function renderProfiles() {
    const {profiles,active,verified,runtime}=model.catalog;
    const entries=Object.values(profiles).filter(p=>$('archived').checked||!p.archived);
    $('profiles-list').replaceChildren(...entries.map(p=>{
        const el=button(p.name+' · '+modes[p.mode]+(p.stale?' · проверить установку':p.archived?' · архив':''),()=>selectProfile(p.id));
        el.className='entry';el.setAttribute('aria-current',p.id===model.id);return el;
    }));
    $('modes').replaceChildren(...Object.entries(modes).map(([id,title])=>{
        const el=button(title,()=>{model.mode=id;changed();renderProfiles();});
        el.setAttribute('aria-current',id===model.mode);return el;
    }));
    const p=current();
    $('revision').textContent=p?('Черновик '+p.revision+' · '+(p.applied?'применено '+p.applied.revision:'ещё не применён')+
        (p.stale?' · нужно проверить на новой установке':'')+(model.dirty?' · есть изменения':''))
        :'Выберите или создайте профиль.';
    if(!verified) $('revision').textContent+=' Сначала откалибруйте установку.';
    if(model.mode==='hand'&&!runtime.hand_ready) $('revision').textContent+=' Локальная модель кисти недоступна.';
    for(const id of ['duplicate','archive']) $(id).disabled=!p;
    const old=Object.fromEntries([...$('routing').querySelectorAll('select')].map(e=>[e.id,e.value]));
    $('routing').replaceChildren();
    for(const target of ['game','menu']){
        for(const hand of [false,true]){
            const control=document.createElement('select');control.id=target+(hand?'Hand':'Plate');
            control.add(new Option('—', ''));
            for(const profile of entries){
                if(profile.applied&&!profile.archived&&(profile.applied.mode==='hand')===hand) control.add(new Option(profile.name,profile.id));
            }
            control.value=old[control.id]??active[target].find(id=>(profiles[id]?.applied.mode==='hand')===hand)??'';
            const label=document.createElement('label');
            label.append((target==='game'?'Игра':'Меню')+(hand?' · кисть':' · пластинка'),control);
            $('routing').append(label);
        }
    }
}
async function edit(action='save') {
    const name=$('name').value.trim();
    const before=current();
    const id=action==='create'?null:model.id;
    const data={id,revision:before?.revision,name,mode:model.mode,action};
    if(model.draft&&action!=='create') data.draft=model.draft;
    const updated=await api('/edit',data);
    model.dirty=false;sessionStorage.removeItem('v2Draft:'+model.id);
    await reload();
    selectProfile(updated.id);
    notice(action==='apply'?'Ревизия применена. Выберите её для игры или меню.':'Изменения сохранены');
}
function setTab(tab) {
    if(tab!=='profiles'&&!current()) return notice('Сначала создайте профиль');
    if(tab==='profiles'&&model.catalog?.preview) run(async()=>{await api('/light',{mode:'restore'});model.catalog.preview=false;})();
    model.tab=tab;model.live=false;model.points=[];
    requestVersion++;
    document.querySelectorAll('[data-tab]').forEach(el=>el.setAttribute('aria-current',el.dataset.tab===tab));
    document.querySelectorAll('[data-panel]').forEach(el=>el.hidden=el.dataset.panel!==tab);
    $('editor').hidden=tab==='profiles';
    if(tab==='verify') schedule();
}
function setSample(id){
    model.sample=id;model.live=false;model.selected=null;model.result=null;model.points=[];
    requestVersion++;
    if(id) sessionStorage.setItem('v2Frame:'+model.id,id);
    $('image').src=id?frameURL(id):'';
    $('mask').hidden=true;
    resetZoom();renderGallery();draw();
}
function renderGallery(){
    const profile=current();
    if(!profile) { $('gallery').replaceChildren();return; }
    $('gallery').replaceChildren(...profile.samples.map(id=>{
        const entry=model.catalog.samples[id];
        const label=entry.context.condition||'Без метки';
        const el=button(label,()=>{setSample(id);schedule();});
        const pic=document.createElement('img');pic.alt='';pic.loading='lazy';pic.src=frameURL(id);
        el.prepend(pic);el.className='thumb';el.title=[entry.context.signature.camera,...entry.annotations.map(a=>kinds[a.kind])].join(' · ');
        el.setAttribute('aria-current',id===model.sample);return el;
    }));
    const entries=Object.values(model.catalog.samples);
    const used=entries.reduce((a,b)=>a+b.bytes,0);
    $('quota').textContent=entries.length+' / '+model.catalog.quota.frames+' кадров · '+(used/1048576).toFixed(1)+' / '+(model.catalog.quota.bytes/1048576)+' МБ';
}
function tuning(){
    const root=model.draft;
    return ($("condition-preview").checked&&root.map_condition&&root.conditions[root.map_condition])||root;
}
function renderSettings(){
    if(!model.draft) return;
    const draft=tuning();
    $('aspect').value=draft.aspect;$('map-condition').value=model.draft.map_condition;
    $('hand-activation').value=draft.hand_activation;$('colour-width').value=1;
    const fields=Object.entries(draft.limits).map(([key,value])=>{
        const label=document.createElement('label');label.textContent=limitNames[key];
        const input=document.createElement('input');input.type='number'; input.step='.1'; input.min=0;
        const factor=key.includes('ratio')?1:100;
        input.value=+(value*factor).toFixed(3);
        input.onchange=()=>{draft.limits[key]=Number(input.value)/factor;changed();};
        label.append(input);return label;
    });
    $('limits').replaceChildren(...fields);
    $('ranges').replaceChildren(...[["positive","Цвета цели"],["negative","Исключённые цвета"]].map(([key,title])=>{
        const wrap=document.createElement('div');wrap.className='ranges';
        const header=document.createElement('h3');header.textContent=title;
        const table=document.createElement('table');
        const row=table.insertRow();
        for(const text of ['H','±H','S мин','V мин','S макс','V макс',''])row.insertCell().textContent=text;
        draft[key].forEach((range,index)=>{
            const r=table.insertRow();
            range.forEach((value,i)=>{
                const input=document.createElement('input');input.type='number';input.step='.1';input.value=+value.toFixed(2);
                input.setAttribute('aria-label',row.cells[i].textContent);
                input.onchange=()=>{range[i]=Number(input.value);changed();};r.insertCell().append(input);
            });
            r.insertCell().append(button('Удалить',()=>{draft[key].splice(index,1);renderSettings();changed();}));
        });
        wrap.append(header,table,button('Добавить диапазон',()=>{draft[key].push([0,8,50,45,255,255]);renderSettings();changed();}));
        return wrap;
    }));
    $('zones').replaceChildren(...draft.zones.map((_,i)=>button('Удалить зону '+(i+1),()=>{
        draft.zones.splice(i,1);renderSettings();changed();
    })));
}
function cacheDraft(){
    if(!current())return;
    sessionStorage.setItem('v2Draft:'+model.id,JSON.stringify({revision:current().revision,draft:model.draft,
        mode:model.mode,name:$('name').value}));
}
function changed(){ model.dirty=true;cacheDraft();schedule(); }
$('condition-preview').onchange=renderSettings;
function schedule(){
    requestVersion++;
    clearTimeout(timer);
    if(model.tab!=='profiles') timer=setTimeout(()=>run(inspect)(),150);
}
async function inspect(){
    if(!model.draft||(!model.live&&!model.sample)||model.tab==='profiles')return;
    if(inflight){timer=setTimeout(()=>run(inspect)(),100);return;}
    const v=requestVersion;inflight=true;
    try {
        const result=await api('/inspect',{id:model.live?null:model.sample,profile_id:model.id,mode:model.mode,
                                              draft:model.draft,masks:!!$('mask-mode').value});
        if(v!==requestVersion)return;
        model.result=result;model.selected=null;
        if(result.image) $('image').src='data:image/jpeg;base64,'+result.image;
        const mask=result.masks?.[$('mask-mode').value];
        $('mask').hidden=!mask;if(mask)$('mask').src='data:image/png;base64,'+mask;
        const conflicts=result.examples?.filter(e=>e.kind==='positive'&&e.blocked>.1).length||0;
        $('report').textContent=result.message||('Кадр '+result.frame_id+' · '+result.ms+' мс · '+result.candidates.length+' кандидатов'+
            (conflicts?' · исключение затрагивает цель: '+conflicts:''));
        draw();
    } finally {
        inflight=false;
        if(model.live&&v===requestVersion)timer=setTimeout(()=>run(inspect)(),200);
    }
}
function draw(){
    const svg=$('overlay');svg.replaceChildren();
    const wire=(points,cls)=>{
        if(!points?.length)return;
        const node=document.createElementNS('http://www.w3.org/2000/svg',points.length>2?'polygon':'polyline');
        node.setAttribute('points',points.map(([x,y])=>[x*1000,y*1000].join(',')).join(' '));
        node.setAttribute('class','wire '+cls);svg.append(node);
    };
    (model.result?.candidates||[]).forEach(item=>{
        if(!item.reason||$('rejected').checked||item===model.selected)wire(item.points,item===model.selected?'selected':item.reason?'rejected':'');
    });
    if($('game-overlay').checked) (model.result?.game_contours||[]).forEach(points=>wire(points,'game'));
    if(!model.live) sample()?.annotations.forEach(a=>wire(a.points,a.kind==='negative'||a.kind==='false'?'negative':''));
    wire(model.points,'selected');
}
function project(points,matrix){
    return points.map(([x,y])=>{
        const w=matrix[2][0]*x+matrix[2][1]*y+matrix[2][2];
        return [0,1].map(i=>Math.max(0,Math.min(1,(matrix[i][0]*x+matrix[i][1]*y+matrix[i][2])/w)));
    });
}
const view=$('view'), layer=$('layer'), fingers=new Map();
let gesture=null;
function resetZoom(){ model.scale=1;model.x=0;model.y=0;renderZoom(); }
function renderZoom(){
    model.x=Math.max(view.clientWidth*(1-model.scale),Math.min(0,model.x));
    model.y=Math.max(view.clientHeight*(1-model.scale),Math.min(0,model.y));
    layer.style.transform='translate('+model.x+'px,'+model.y+'px) scale('+model.scale+')';
    $('zoom').textContent=Math.round(model.scale*100)+'%';
}
function zoom(scale,where){
    const value=Math.min(8,Math.max(1,scale));
    const [x,y]=where||[view.clientWidth/2,view.clientHeight/2];
    model.x=x-(x-model.x)*value/model.scale;model.y=y-(y-model.y)*value/model.scale;
    model.scale=value;renderZoom();
}
function relative(e){const r=view.getBoundingClientRect();return [e.clientX-r.left,e.clientY-r.top];}
function normalized([x,y]) {
    const clamp=n=>Math.min(1,Math.max(0,n));
    return [clamp((x-model.x)/(view.clientWidth*model.scale)),clamp((y-model.y)/(view.clientHeight*model.scale))];
}
function box(a,b){return [a,[b[0],a[1]],b,[a[0],b[1]]];}
function pinch(){
    const [a,b]=fingers.values();
    return {mid:[(a[0]+b[0])/2,(a[1]+b[1])/2],dist:Math.hypot(a[0]-b[0],a[1]-b[1])};
}
function inside([x,y],points){
    let inside=false;
    for(let i=0,j=points.length-1;i<points.length;j=i++){
        const [ax,ay]=points[i], [bx,by]=points[j];
        if((ay>y)!==(by>y)&&x<(bx-ax)*(y-ay)/(by-ay)+ax)inside=!inside;
    }
    return inside;
}
async function annotate(points,kind){
    const entry=sample();
    if(!entry||model.live)throw new Error('Сначала добавьте кадр в галерею');
    model.catalog.samples[entry.id]=await api('/annotate',{id:entry.id,annotations:[...entry.annotations,{kind,points}]});
    renderGallery();draw();
}
view.addEventListener('pointerdown',e=>{
    if(e.button===2)return;
    const p=relative(e);fingers.set(e.pointerId,p);view.setPointerCapture(e.pointerId);
    if(fingers.size===1)gesture={p,pan:e.button===1||$('tool').value==='pan',start:p};
    else if(fingers.size===2)gesture={pin:pinch()};
});
view.addEventListener('pointermove',e=>{
    if(!fingers.has(e.pointerId)||!gesture)return;
    const old=fingers.get(e.pointerId),p=relative(e);fingers.set(e.pointerId,p);
    if(fingers.size===2&&gesture.pin){
        const next=pinch();
        if(gesture.pin.dist>5) zoom(model.scale*next.dist/gesture.pin.dist,gesture.pin.mid);
        model.x+=next.mid[0]-gesture.pin.mid[0];model.y+=next.mid[1]-gesture.pin.mid[1];
        renderZoom();gesture.pin=next;
    }else if(gesture.pan&&!gesture.pin){
        model.x+=p[0]-old[0];model.y+=p[1]-old[1];renderZoom();
    }else if(gesture.start&&model.tab==='examples'&&$('tool').value==='box'){
        model.points=box(normalized(gesture.start),normalized(p));draw();
    }
});
view.addEventListener('pointerup',run(async e=>{
    const p=relative(e);fingers.delete(e.pointerId);
    if(!gesture||gesture.pan||gesture.pin){if(!fingers.size)gesture=null;return;}
    const start=gesture.start;gesture=null;
    const pos=normalized(p);
    const hit=model.result?.candidates.find(c=>inside(pos,c.points));
    if(model.tab==='verify'){
        model.selected=hit||null;
        $('candidate').textContent=hit?(hit.reason||'Цель обнаружена')+(hit.length?' · длина '+(hit.length*100).toFixed(1)+'%':''):'Выберите контур на кадре';
        draw();return;
    }
    const kind=$('kind').value, tool=$('tool').value;
    if(tool==='corners'){
        model.points.push(pos);draw();if(model.points.length<4)return;
        if(!inside(model.points.reduce((a,p)=>[a[0]+p[0]/4,a[1]+p[1]/4],[0,0]),model.points)){
            model.points=[];draw();throw new Error('Обведите углы по порядку');
        }
    }else if(tool==='pipette'){
        const [x,y]=pos;
        model.points=box([Math.max(0,x-.012),Math.max(0,y-.016)],[Math.min(1,x+.012),Math.min(1,y+.016)]);
    }else if(Math.hypot(p[0]-start[0],p[1]-start[1])>5){
        model.points=box(normalized(start),pos);
    }else if(hit){
        const xs=hit.points.map(a=>a[0]),ys=hit.points.map(a=>a[1]);
        model.points=hit.points.length===4?hit.points:box([Math.min(...xs),Math.min(...ys)],[Math.max(...xs),Math.max(...ys)]);
    }else{
        model.points=[];draw();return notice('Протяните рамку вокруг объекта или выберите «Пипетка»');
    }
    const points=model.points;model.points=[];await annotate(points,kind);
}));
view.addEventListener('pointercancel',e=>{fingers.delete(e.pointerId);gesture=null;model.points=[];draw();});
view.addEventListener('wheel',e=>{e.preventDefault();zoom(model.scale*Math.exp(-e.deltaY*.002),relative(e));},{passive:false});
$('image').onload=()=>{const {naturalWidth:w,naturalHeight:h}=$('image');if(w&&h)view.style.aspectRatio=w+'/'+h;renderZoom();};
$('plus').onclick=()=>zoom(model.scale*1.35);$('minus').onclick=()=>zoom(model.scale/1.35);$('zoom').onclick=resetZoom;
document.querySelectorAll('[data-tab]').forEach(el=>el.onclick=()=>setTab(el.dataset.tab));
$('new-profile').onclick=()=>{selectProfile(null);$('name').focus();notice('Введите название и сохраните черновик');};
$('save').onclick=$('save-verify').onclick=run(()=>edit(model.id?'save':'create'));
$('apply').onclick=$('apply-verify').onclick=run(()=>edit('apply'));
$('duplicate').onclick=run(()=>edit('duplicate'));$('archive').onclick=run(()=>edit('archive'));$('revert').onclick=run(()=>edit('revert'));
$('archived').onchange=renderProfiles;
$('route-save').onclick=run(async()=>{
    for(const target of ['game','menu'])await api('/activate',{target,ids:[$(target+'Plate').value,$(target+'Hand').value].filter(Boolean)});
    await reload();notice('Источники игры и меню сохранены');
});
$('light-show').onclick=run(async()=>{
    const light=$('light').value,c=light==='custom'?$('rgb').value:light;
    await api('/light',light==='scene'?{mode:'scene'}:{mode:'light',colour:c});
    if(!$('condition').value)$('condition').value=c;
    model.catalog.preview=true;$('confirm-light').checked=false;
    notice('Убедитесь, что свет появился на стене, и подтвердите перед снимком');
});
$('light-restore').onclick=run(async()=>{await api('/light',{mode:'restore'});model.catalog.preview=false;});
document.querySelectorAll('nav a').forEach(a=>a.addEventListener('click',run(async event=>{
    if(!model.catalog?.preview)return;
    event.preventDefault();await api('/light',{mode:'restore'});location.href=a.href;
})));
window.addEventListener('pagehide',()=>{
    if(model.catalog?.preview)fetch('/api/recognition-v2/light',{method:'POST',keepalive:true,
        headers:{'X-Control-Token':token,'Content-Type':'application/json'},body:'{"mode":"restore"}'}).catch(()=>{});
});
async function capture(empty){
    const data=await api('/capture',{profile_id:model.id,condition:$('condition').value,empty,confirm_light:$('confirm-light').checked});
    await reload();setSample(data.id);schedule();
}
$('capture').onclick=run(()=>capture(false));$('empty').onclick=run(()=>capture(true));
$('delete').onclick=run(async()=>{if(model.sample&&confirm('Убрать кадр из профиля?')){
    await api('/delete-frame',{id:model.sample,profile_id:model.id});await reload();setSample(current().samples.at(-1)||null);
}});
$('undo').onclick=run(async()=>{
    if(model.points.length){model.points.pop();draw();return;}
    const entry=sample();if(!entry||model.live)return;
    model.catalog.samples[entry.id]=await api('/annotate',{id:entry.id,annotations:entry.annotations.slice(0,-1)});
    draw();renderGallery();
});
$('miss').onclick=run(()=>annotate([],'miss'));
$('suggest').onclick=run(async()=>{
    model.draft=await api('/suggest',{id:model.id,condition:$('current-condition').checked?$('condition').value:''});
    renderSettings();changed();notice('Проверьте рассчитанные допуски на кадре');
});
$('frozen').onclick=()=>{setSample(model.sample);schedule();};
$('live').onclick=()=>{model.live=true;model.result=null;resetZoom();schedule();};
$('run').onclick=schedule;$('mask-mode').onchange=schedule;$('rejected').onchange=$('game-overlay').onchange=draw;
$('exclude-colour').onclick=run(async()=>{
    if(!model.selected||!sample()||model.live)throw new Error('Выберите контур на сохранённом снимке');
    await annotate(model.selected.points,'negative');
    tuning().negative=(await api('/suggest',{id:model.id})).negative;
    renderSettings();changed();
});
$('exclude-zone').onclick=run(async()=>{
    if(!model.selected||!sample()||model.live)throw new Error('Выберите контур на сохранённом снимке');
    tuning().zones.push(project(model.selected.points,sample().context.matrix));
    renderSettings();changed();
});
$('mark-false').onclick=run(async()=>{
    if(!model.selected)throw new Error('Сначала выберите контур');
    const candidate=model.selected;
    await annotate(candidate.points,'false');
    notice(candidate.length?'Для этого объекта: длина '+(candidate.length*100).toFixed(1)+'%, ширина '+(candidate.width*100).toFixed(1)+'%, пропорция '+candidate.ratio.toFixed(2)+'. Сравните с допусками цели.':'Ложный объект сохранён');
});
let widths=null;
$('colour-width').onpointerdown=()=>{widths=model.draft?tuning().positive.map(r=>r[1]):null;};
$('colour-width').oninput=e=>{
    if(!model.draft)return;
    widths??=tuning().positive.map(r=>r[1]);
    tuning().positive.forEach((r,i)=>r[1]=Math.max(1,Math.min(90,widths[i]*Number(e.target.value))));
    changed();
};
$('colour-width').onchange=()=>{widths=null;renderSettings();};
for(const [id,key] of [['aspect','aspect'],['map-condition','map_condition'],['hand-activation','hand_activation']]){
    $(id).onchange=e=>{
        if(id==='map-condition') {
            model.draft.map_condition=e.target.value.trim();
            renderSettings();
        } else tuning()[key]=id==='aspect'?Number(e.target.value):e.target.value;
        changed();
    };
}
$('name').oninput=()=>{model.dirty=true;cacheDraft();};
run(async()=>{
    const param=new URLSearchParams(location.search).get('token');
    if(param){sessionStorage.setItem('surfaceKey',param);history.replaceState(null,'',location.pathname);}
    token=sessionStorage.getItem('surfaceKey')||'';
    const session=await fetch('/api/session',{headers:{'X-Control-Token':token}}).then(r=>r.json());
    if(!session.authorized)throw new Error('Подключите пульт через QR-код оператора');
    token=session.token||token;sessionStorage.setItem('surfaceKey',token);
    await reload();setTab('profiles');const previous=sessionStorage.getItem('v2Profile');
    selectProfile(model.catalog.profiles[previous]?previous:Object.values(model.catalog.profiles).find(p=>!p.archived)?.id||null);
})()
