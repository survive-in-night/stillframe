import {Icon} from './icons';
import {useEffect,useLayoutEffect,useRef,useState} from 'react';
import {GalleryCanvas,tileCrop} from './gallery-canvas';
import {coverCrop,type Crop} from './photo-tools';
import {arrange,photoAspect,remapCrop} from './mosaic';
import {GalleryAI} from './ai-settings';

export function presentation(g:any){
 const cfg=g.layout_config||{};
 const ids=new Set(g.photos.filter((p:any)=>p.state!=='deleting').map((p:any)=>p.id));
 return {title:g.title||'',description:g.description||'',date:g.date||'',cover:g.cover||null,cover_config:g.cover_config||{},layout_config:{style:'mosaic',mode:cfg.mode||'auto',pins:Object.fromEntries(Object.entries(cfg.pins||{}).filter(([id])=>ids.has(id))),order:(cfg.order||[]).filter((id:string)=>ids.has(id))}};
}
export function GalleryEditor({gallery,images,api,signature,onSave,onDelete,onDirty,onRefresh,onSettings,onOpen,onDownload}:{gallery:any;images:any;api:any;signature:string;onSave:(value:any)=>Promise<any>;onDelete:(ids:string[])=>Promise<any>;onDirty:(dirty:boolean)=>void;onRefresh:()=>Promise<any>;onSettings:()=>void;onOpen:(id:string)=>void;onDownload:()=>void}){
 const key='stillframe-draft:'+gallery.id;
 const [canvasPhotos,CP]=useState<any[]>(gallery.photos),[freeShape,FS]=useState('');const anchor=useRef<any>(null),inspector=useRef<HTMLElement>(null);
 function keepAnchor(){const node=document.querySelector('article.is-selected');if(node)anchor.current={top:node.getBoundingClientRect().top,scroll:inspector.current?.scrollTop}}
 useLayoutEffect(()=>{if(!anchor.current)return;const saved=anchor.current;anchor.current=null;const node=document.querySelector('article.is-selected');if(node)window.scrollBy({top:node.getBoundingClientRect().top-saved.top,behavior:'instant'});if(inspector.current)inspector.current.scrollTop=saved.scroll||0});
 const [base,SB]=useState(()=>presentation(gallery));
 const [draft,D]=useState<any>(()=>{try{return JSON.parse(sessionStorage.getItem(key)||'null')||presentation(gallery)}catch{return presentation(gallery)}});
 const [mobile,M]=useState(false),[active,A]=useState(''),[busy,B]=useState(false),[error,E]=useState(''),[reorder,RO]=useState(false);
 const dirty=JSON.stringify(base)!==JSON.stringify(draft),dirtyRef=useRef(dirty);dirtyRef.current=dirty;
 useEffect(()=>{onDirty(dirty);try{if(dirty)sessionStorage.setItem(key,JSON.stringify(draft));else sessionStorage.removeItem(key)}catch{}},[dirty,draft]);
 useEffect(()=>{const next=presentation(gallery);if(!dirtyRef.current){SB(next);D(next)}else{
  const ids=new Set(gallery.photos.filter((p:any)=>p.state!=='deleting').map((p:any)=>p.id));
  D((v:any)=>({...v,cover:ids.has(v.cover)?v.cover:gallery.cover||null,layout_config:{...v.layout_config,pins:Object.fromEntries(Object.entries(v.layout_config.pins||{}).filter(([id])=>ids.has(id))),order:(v.layout_config.order||[]).filter((id:string)=>ids.has(id))}}));
 }},[gallery]);
 useEffect(()=>{const before=(e:BeforeUnloadEvent)=>{if(dirtyRef.current){e.preventDefault();e.returnValue=''}};window.addEventListener('beforeunload',before);return()=>window.removeEventListener('beforeunload',before)},[]);
 useEffect(()=>{if(!dirty&&!active){CP(gallery.photos);return}const ids=new Set(gallery.photos.filter((p:any)=>p.state!=='deleting').map((p:any)=>p.id));CP(old=>old.every(p=>ids.has(p.id))?old:old.filter(p=>ids.has(p.id)))},[gallery,dirty,active]);
 const g={...gallery,...draft,photos:canvasPhotos};
 const photo=canvasPhotos.find((p:any)=>p.id===active),crop=active==='cover'?coverCrop(g,mobile):photo?tileCrop(g,photo,mobile):{x:50,y:50,zoom:1};
 useLayoutEffect(()=>{if(!active||window.innerWidth>680)return;const node=document.querySelector('article.is-selected'),panel=inspector.current;if(!node||!panel)return;const rect=node.getBoundingClientRect(),top=panel.getBoundingClientRect().top;if(rect.top>top-80)window.scrollBy({top:rect.top-Math.max(100,top-160),behavior:'instant'})},[active]);
 function change(patch:any){D((v:any)=>({...v,...patch}))}
 function layout(patch:any){D((v:any)=>({...v,layout_config:{...v.layout_config,...patch}}))}
 function pin(id:string,patch:any){if('size' in patch)keepAnchor();D((v:any)=>({...v,layout_config:{...v.layout_config,mode:v.layout_config.mode==='auto'&&('size' in patch||'rank' in patch||'weight' in patch)?'soft':v.layout_config.mode,pins:{...v.layout_config.pins,[id]:{...v.layout_config.pins?.[id],...patch}}}}))}
 function changeCrop(value:Crop){if(active==='cover')change({cover_config:{...draft.cover_config,[mobile?'mobile':'desktop']:value}});else if(photo)pin(photo.id,value)}
 function order(from:string,to:string){if(from===to)return;const ids=arrange(canvasPhotos.filter((p:any)=>p.state==='ready'),draft.layout_config).flatMap(b=>b.photos.map(p=>p.id));const i=ids.indexOf(from),j=ids.indexOf(to);if(i<0||j<0)return;ids.splice(i,1);ids.splice(j,0,from);layout({mode:'manual',order:ids,pins:Object.fromEntries(canvasPhotos.map((p:any)=>{const pin=draft.layout_config.pins?.[p.id]||{};const {rank,...rest}=pin;return [p.id,{weight:Math.max(1,Math.min(4,1+(p.importance||0)*3)),...rest}]}))});A(from)}
 const formats=[['square','Квадрат',1],['portrait23','2:3',2/3],['portrait34','3:4',3/4],['landscape32','3:2',3/2],['landscape43','4:3',4/3],['wide','16:9',16/9]] as const;
 const currentPin=draft.layout_config.pins?.[active]||{},shape=currentPin.shape||'auto',aspect=photo?photoAspect(photo,currentPin):1;
 const shapeValue=shape!=='fixed'?shape:freeShape===active?'free':formats.find(f=>Math.abs(f[2]-aspect)<.000001)?.[0]||'free';
 function setShape(shape:string,ratio?:number){if(!photo)return;keepAnchor();const previous=draft.layout_config.pins?.[active]||{},next={...previous,shape};delete next.aspect_ratio;if(shape==='fixed')next.aspect_ratio=Math.max(1/3,Math.min(3,ratio!));
  if(previous.x!=null||previous.y!=null||previous.zoom!=null)Object.assign(next,remapCrop(crop,photo.width&&photo.height?photo.width/photo.height:2/3,photoAspect(photo,previous),photoAspect(photo,next)));
  layout({pins:{...draft.layout_config.pins,[active]:next}});
 }
 function resetCrop(){const next={...currentPin};delete next.x;delete next.y;delete next.zoom;layout({pins:{...draft.layout_config.pins,[active]:next}})}
 async function save(){B(true);E('');try{const updated=await onSave(draft);keepAnchor();const next=presentation(updated);SB(next);D(next);CP(updated.photos);sessionStorage.removeItem(key)}catch(e:any){E(e.message)}finally{B(false)}}
 return <div className="editor-shell">
  <div className="editor-toolbar"><div className="viewport-tabs" role="group" aria-label="Предпросмотр"><button className={!mobile?'':'secondary'} onClick={()=>M(false)}>Компьютер</button><button className={mobile?'':'secondary'} onClick={()=>M(true)}>Телефон</button></div><div className="viewport-tabs" role="group" aria-label="Действие с фото"><button className={!reorder?'':'secondary'} onClick={()=>RO(false)}>Фокус</button><button className={reorder?'':'secondary'} onClick={()=>RO(true)}>Порядок</button></div><button className="secondary mobile-design-trigger" onClick={()=>A('settings')}>Оформление</button><span role="status">{dirty?'Есть несохранённые изменения':'Все изменения сохранены'}</span><button disabled={!dirty||busy} onClick={save}><Icon name="check"/>{busy?'Сохраняем…':'Сохранить'}</button><button className="secondary" disabled={!dirty||busy} onClick={()=>{keepAnchor();D(presentation(gallery));SB(presentation(gallery));CP(gallery.photos);E('')}}><Icon name="undo"/>Отменить</button></div>
  {error&&<p className="alert" role="alert">{error} Черновик сохранён — попробуйте ещё раз.</p>}
  <div inert={busy||undefined} className={'editor-stage '+(mobile?'preview-phone':'preview-desktop')}>
   <div className={'preview-scroll '+(reorder?'reorder-touch':'')}><GalleryCanvas gallery={g} images={images} api={api} signature={signature} mobile={mobile} editing active={active} cropping={!reorder} reordering={reorder} onSelect={id=>A(id)} onCrop={changeCrop} onReorder={order} onDownload={onDownload}/></div>
   <aside ref={inspector} className={'inspector '+(active?'inspector-open':'')} aria-label="Настройки оформления"><div className="inspector-heading"><h3>{active==='cover'?'Обложка':photo?'Выбранный кадр':'Оформление'}</h3>{active&&<button className="plain" aria-label="Закрыть настройки кадра" onClick={()=>{A('')}}>×</button>}</div>
    {active==='cover'?<><p>Перетаскивайте обложку прямо на предпросмотре.</p><label>Масштаб {crop.zoom.toFixed(2)}×<input aria-label="Масштаб обложки" type="range" min="1" max="4" step="0.01" value={crop.zoom} onChange={e=>changeCrop({...crop,zoom:Number(e.target.value)})}/></label><button className="secondary" onClick={()=>changeCrop({x:50,y:50,zoom:1})}>Сбросить кадрирование</button>{mobile&&<><p>{draft.cover_config.mobile?'Отдельное кадрирование телефона':'Наследуется от компьютера'}</p><button className="plain" onClick={()=>{const config={...draft.cover_config};delete config.mobile;change({cover_config:config})}}>Как на компьютере</button></>}</>:photo?<><label>Размер плитки<select aria-label="Размер плитки" value={draft.layout_config.pins?.[active]?.size||'auto'} onChange={e=>pin(active,{size:e.target.value})}><option value="auto">Авто</option><option value="small">Маленький</option><option value="medium">Средний</option><option value="large">Крупный</option></select></label><label className="shape-presets">Форма<select aria-label="Форма плитки" value={shapeValue} onChange={e=>{const value=e.target.value;FS(value==='free'?active:'');if(value==='auto'||value==='original')setShape(value);else setShape('fixed',value==='free'?Math.max(1/3,Math.min(3,aspect)):formats.find(f=>f[0]===value)![2])}}><option value="auto">Авто</option><option value="original">Исходные пропорции</option>{formats.map(([key,label])=><option key={key} value={key}>{label}</option>)}<option value="free">Свободная</option></select></label>{shapeValue==='free'&&<label>Пропорции {aspect.toFixed(2)}:1<input aria-label="Пропорции плитки" type="range" min={Math.log(1/3)} max={Math.log(3)} step="0.001" value={Math.log(aspect)} onChange={e=>setShape('fixed',Math.exp(Number(e.target.value)))}/></label>}<button className="secondary" onClick={()=>{FS('');setShape('auto')}}>Сбросить форму</button><label>Масштаб {crop.zoom.toFixed(2)}×<input aria-label="Масштаб плитки" type="range" min="1" max="4" step="0.01" value={crop.zoom} onChange={e=>changeCrop({...crop,zoom:Number(e.target.value)})}/></label><div className="inspector-actions"><button className="secondary" onClick={resetCrop}>Сбросить кадрирование</button><button className="secondary" onClick={()=>{change({cover:active});A('cover')}}>Сделать обложкой</button><button className="secondary" onClick={()=>onOpen(active)}>Открыть фотографию</button><button className="danger" onClick={()=>onDelete([active])}>Удалить фотографию</button></div></>:<p>Выберите обложку или фотографию. Перетаскивайте плитки, чтобы менять порядок.</p>}

    <hr/><label>Название<input aria-label="Название галереи" value={draft.title} onChange={e=>change({title:e.target.value})}/></label><label>Описание<textarea aria-label="Описание галереи" value={draft.description} onChange={e=>change({description:e.target.value})}/></label><label>Дата<input type="date" value={draft.date} onChange={e=>change({date:e.target.value})}/></label>
    <label>Управление мозаикой<select value={draft.layout_config.mode} onChange={e=>{const mode=e.target.value;if(mode==='auto'&&!confirm('Сбросить ручные размеры, порядок и кадрирование?'))return;layout({mode,...(mode==='auto'?{pins:{},order:[]}:mode==='manual'?{order:arrange(canvasPhotos,draft.layout_config).flatMap(b=>b.photos.map(p=>p.id))}:{})})}}><option value="auto">Автоматически</option><option value="soft">С якорями</option><option value="manual">Вручную</option></select></label>
    <GalleryAI key={gallery.id} api={api} gallery={gallery} onRefresh={onRefresh} onSettings={onSettings}/>
   </aside>
  </div>
 </div>;
}
