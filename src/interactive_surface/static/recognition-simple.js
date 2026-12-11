'use strict';
const $=id=>document.getElementById(id), copy=v=>JSON.parse(JSON.stringify(v));
let token='',catalog=null,profile=null,draft=null,mode='colour',sample=null,live=false,timer=null,seq=0,busy=false,baseWidths=[],scale=1,tx=0,ty=0,gesture=null;
const previewId = Array.from(crypto.getRandomValues(new Uint8Array(18)), byte=>byte.toString(16).padStart(2,'0')).join('');
const fingers=new Map(), notice=t=>$('notice').textContent=t;
async function api(path='',data){let opts={headers:{'X-Control-Token':token}};if(data!==undefined)opts={method:'POST',headers:{...opts.headers,'Content-Type':'application/json'},body:JSON.stringify(data)};let r=await fetch('/api/recognition-v2'+path,opts),v=await r.json();if(!r.ok)throw Error(typeof v.detail==='string'?v.detail:'Ошибка запроса');return v}
const safe=f=>async(...args)=>{try{await f(...args)}catch(e){notice(e.message)}};
async function refresh(){catalog=await api();const list=Object.values(catalog.profiles).filter(p=>!p.archived && (p.mode==='colour'||p.mode==='hybrid'));$('profile').replaceChildren(new Option('Выберите настройку',''),...list.map(p=>new Option(p.name,p.id)));$('profile').value=profile?.id||'';$('status').textContent=!catalog.verified?'Сначала завершите настройку камеры и рабочей зоны.':'Камера должна быть включена.';}
function select(id) {
    stop();
    notice('');
    profile = catalog.profiles[id] || null;
    draft = profile ? copy(profile.draft) : null;
    mode = profile?.mode || 'colour';
    sample = profile?.samples.at(-1) || null;
    baseWidths = draft ? colourConfig().positive.map(range=>range[1]) : [];
    $('width').value=1;
    $('profile').value=id||'';
    $('work').hidden=!profile;
    $('tuning').hidden=mode==='shape'||mode==='hand';
    $('capture').hidden=mode==='hand';
    $('applied').textContent=profile?.stale?'Установка изменилась. Проверьте и сохраните настройку.':'';
    for (const kind of ['colour']) {
        const selected = !!profile && (kind===mode || (kind==='colour' && mode==='hybrid'));
        $(kind).setAttribute('aria-pressed',String(selected));
    }
    gallery();
    $('image').removeAttribute('src');
    draw([]);
    $('result').textContent='Проверка с камеры';
    if (profile?.applied || mode==='hand') $('live').click();
    else if (sample) showSample(sample);
    else $('instruction').textContent='Сделайте снимок, когда пластинка целиком в кадре.';
}
async function create(m){if(!catalog.verified)throw Error('Сначала завершите настройку рабочей зоны и камеры.');if(m==='hand'&&!catalog.runtime.hand_ready)throw Error('Модель распознавания руки не установлена. Пластинку можно настроить отдельно.');const p=await api('/edit',{action:'create',name:m==='hand'?'Рука':m==='shape'?'Пластинка · форма':'Пластинка · цвет',mode:m});await refresh();select(p.id);notice('Настройка создана.');}
function colourConfig() {
    return draft.conditions[draft.map_condition] || draft;
}
function stop(){live=false;clearTimeout(timer);seq++}
function gallery(){const s=profile?.samples.filter(id=>catalog.samples[id]?.annotations.length)||[];$('samples').replaceChildren(...s.map((id,i)=>{const b=document.createElement('button');b.textContent='Снимок '+(i+1);b.onclick=()=>showSample(id);return b}))}
function showSample(id){stop();sample=id;$('image').src='/api/recognition-v2/frame/'+encodeURIComponent(id)+'?token='+encodeURIComponent(token);draw([]);resetZoom();$('instruction').textContent='Коснитесь цвета пластинки или обведите её рамкой.'}
function draw(items,box){const svg=$('overlay');svg.replaceChildren();for(const [pts,cls] of [...items.map(x=>[x,'']),...(box?[[box,'selection']]:[])]){if(!pts||pts.length<3)continue;const n=document.createElementNS('http://www.w3.org/2000/svg','polygon');n.setAttribute('points',pts.map(p=>p.map(x=>x*1000).join(',')).join(' '));n.setAttribute('class',cls);svg.append(n)}}
async function inspect(version) {
    if (version!==seq || !profile || !draft || (!live&&!sample)) return;
    if (busy) {
        timer=setTimeout(()=>safe(inspect)(version),100);
        return;
    }
    busy=true;
    try {
        const result = await api('/inspect',{
            id:live?null:sample, profile_id:profile.id, mode, draft,
            preview:live?previewId:null
        });
        if (version!==seq) return;
        if (result.image) {
            const image = new Image();
            image.src='data:image/jpeg;base64,'+result.image;
            await image.decode();
            if (version!==seq) return;
            $('image').src=image.src;
        }
        const contours = mode==='hand'
            ? (result.candidates||[]).filter(candidate=>!candidate.reason).map(candidate=>candidate.points)
            : result.game_contours||[];
        draw(contours);
        const holding=['held','partially_occluded'].includes(result.tracking);
        $('result').textContent = result.message || (holding
            ? 'Временно держу последнее положение'
            : contours.length ? 'Объект отслеживается' : 'Объект не найден');
    } finally {
        busy=false;
        if (live && version===seq) timer=setTimeout(()=>safe(inspect)(version),65);
    }
}
function schedule(){clearTimeout(timer);const v=++seq;timer=setTimeout(()=>safe(inspect)(v),100)}
$('profile').onchange=e=>select(e.target.value);for(const m of ['colour'])$(m).onclick=safe(()=>create(m));
$('capture').onclick=safe(async()=>{
    stop();
    const version=seq;
    const frame=await api('/capture',{
        profile_id:profile.id,condition:'',temporary:true,confirm_light:true
    });
    if (version!==seq) return;
    showSample(frame.id);
    notice('');
});
$('live').onclick=()=>{if(!profile)return;live=true;resetZoom();$('instruction').textContent='Двигайте предмет перед камерой и смотрите на результат.';schedule()};
$('apply').onclick=safe(async()=>{
    if (!profile) return;
    if (mode!=='hand' && !colourConfig().positive.length)
        throw Error('Сначала сделайте снимок и выделите пластинку.');
    if (mode==='hand' && !catalog.runtime.hand_ready) throw Error('Модель руки не установлена.');
    $('apply').disabled=true;
    try {
        const saved=await api('/edit',{
            id:profile.id, revision:profile.revision, name:profile.name,
            mode, draft, action:'apply-and-use'
        });
        profile=saved;
        await refresh();
        $('applied').textContent='Настройка сохранена и включена.';
    } finally {
        $('apply').disabled=false;
    }
});
$('width').oninput=e=>{if(!draft)return;colourConfig().positive.forEach((r,i)=>r[1]=Math.min(90,Math.max(1,baseWidths[i]*Number(e.target.value))));schedule()};
const view=$('view'),layer=$('layer');function renderZoom(){tx=Math.min(0,Math.max(view.clientWidth*(1-scale),tx));ty=Math.min(0,Math.max(view.clientHeight*(1-scale),ty));layer.style.transform=`translate(${tx}px,${ty}px) scale(${scale})`;$('reset').textContent=Math.round(scale*100)+'%'}function resetZoom(){scale=1;tx=ty=0;renderZoom()}function zoom(k,x,y){const n=Math.max(1,Math.min(8,scale*k));tx=x-(x-tx)*n/scale;ty=y-(y-ty)*n/scale;scale=n;renderZoom()}function pos(e){const r=view.getBoundingClientRect();return [e.clientX-r.left,e.clientY-r.top]}function norm(p){return [Math.max(0,Math.min(1,(p[0]-tx)/(view.clientWidth*scale))),Math.max(0,Math.min(1,(p[1]-ty)/(layer.clientHeight*scale)))]}function box(a,b){return [[Math.min(a[0],b[0]),Math.min(a[1],b[1])],[Math.max(a[0],b[0]),Math.min(a[1],b[1])],[Math.max(a[0],b[0]),Math.max(a[1],b[1])],[Math.min(a[0],b[0]),Math.max(a[1],b[1])]]}function pinch(){const [a,b]=fingers.values();return {mid:[(a[0]+b[0])/2,(a[1]+b[1])/2],dist:Math.hypot(a[0]-b[0],a[1]-b[1])}}
view.onpointerdown=e=>{if(e.button===2)return;view.setPointerCapture(e.pointerId);const p=pos(e);fingers.set(e.pointerId,p);gesture=fingers.size===1?{start:p,pan:e.button===1}: {pin:pinch()}};
view.onpointermove=e=>{if(!fingers.has(e.pointerId)||!gesture)return;const old=fingers.get(e.pointerId),p=pos(e);fingers.set(e.pointerId,p);if(fingers.size===2&&gesture.pin){const q=pinch();if(gesture.pin.dist>5)zoom(q.dist/gesture.pin.dist,...gesture.pin.mid);tx+=q.mid[0]-gesture.pin.mid[0];ty+=q.mid[1]-gesture.pin.mid[1];renderZoom();gesture.pin=q}else if(gesture.pan){tx+=p[0]-old[0];ty+=p[1]-old[1];renderZoom()}else if(gesture.start&&!live&&sample)draw([],box(norm(gesture.start),norm(p)))};
view.onpointerup=safe(async e=>{
    const point=pos(e);
    fingers.delete(e.pointerId);
    if (!gesture || gesture.pan || gesture.pin) {
        if (!fingers.size) gesture=null;
        return;
    }
    const start=gesture.start;
    gesture=null;
    if (live || !sample) return;
    const pipette=Math.hypot(point[0]-start[0],point[1]-start[1])<8;
    const picked=norm(point);
    const points=pipette ? box([Math.max(0,picked[0]-.008),Math.max(0,picked[1]-.008)],[Math.min(1,picked[0]+.008),Math.min(1,picked[1]+.008)]) : box(norm(start),norm(point));
    const version=++seq;
    try {
        const learned=await api('/learn-plate',{
            id:sample,profile_id:profile.id,points,draft,pipette
        });
        if (version!==seq) return;
        draft=learned;
        baseWidths=colourConfig().positive.map(range=>range[1]);
        $('width').value=1;
        notice('');
        $('live').click();
    } catch (error) {
        if (version!==seq) return;
        draw([]);
        throw error;
    }
});
view.onpointercancel=()=>{fingers.clear();gesture=null;draw([])};view.onwheel=e=>{e.preventDefault();zoom(Math.exp(-e.deltaY*.002),...pos(e))};$('plus').onclick=()=>zoom(1.35,view.clientWidth/2,view.clientHeight/2);$('minus').onclick=()=>zoom(1/1.35,view.clientWidth/2,view.clientHeight/2);$('reset').onclick=resetZoom;
safe(async()=>{const p=new URLSearchParams(location.search).get('token');if(p){sessionStorage.setItem('surfaceKey',p);history.replaceState(null,'',location.pathname)}token=sessionStorage.getItem('surfaceKey')||'';const s=await fetch('/api/session',{headers:{'X-Control-Token':token}}).then(r=>r.json());if(!s.authorized)throw Error('Откройте пульт через QR-код оператора.');token=s.token||token;sessionStorage.setItem('surfaceKey',token);await refresh();const active=catalog.active.game.find(id=>catalog.profiles[id]);if(active && ['colour','hybrid'].includes(catalog.profiles[active].mode))select(active);else if(catalog.verified)await create('colour');else select(null);if(catalog.verified){try{await api('/light',{mode:'light',colour:'#000000'});$('black').setAttribute('aria-pressed','true')}catch(e){notice(e.message)}}})();

for (const [id,colour] of [['black','#000000'],['white','#ffffff']]) {
    $(id).onclick=safe(async()=>{
        await api('/light',{mode:'light',colour});
        document.querySelectorAll('#black,#white').forEach(button=>button.setAttribute('aria-pressed',String(button.id===id)));
    });
}
window.addEventListener('pagehide',()=>{
    if(token)fetch('/api/recognition-v2/light',{method:'POST',keepalive:true,headers:{'X-Control-Token':token,'Content-Type':'application/json'},body:'{"mode":"restore"}'}).catch(()=>{});
});
