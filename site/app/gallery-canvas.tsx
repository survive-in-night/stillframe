import {labels,language} from './locale';
import {Icon} from './icons';
import {useEffect,useRef} from 'react';
import {CoverFrame,coverCrop,type Crop} from './photo-tools';
import {Mosaic,arrange,photoAspect} from './mosaic';

export function tileCrop(g:any,p:any,mobile=false,targetAspect?:number):Crop {
 const pin=g.layout_config?.pins?.[p.id]||{};
 if(pin.x!=null||pin.y!=null||pin.zoom!=null)return {x:pin.x??50,y:pin.y??50,zoom:pin.zoom??1};
 const source=p.width&&p.height?p.width/p.height:2/3,target=targetAspect??photoAspect(p,pin);
 const visibleX=Math.min(1,target/source),visibleY=Math.min(1,source/target),box=p.auto_subject_box;
 const position=(focus:number,visible:number,left?:number,right?:number)=>{if(visible>=.999999)return 50;let start=Math.max(0,Math.min(1-visible,focus/100-visible/2));if(left!=null&&right!=null&&(right-left)/100<=visible){const low=Math.max(0,right/100-visible),high=Math.min(1-visible,left/100);if(low<=high)start=Math.max(low,Math.min(high,start))}return start/(1-visible)*100};
 return {x:position(p.auto_focus?.x??50,visibleX,box?.left,box?.right),y:!box&&source<1&&visibleY<1?0:position(p.auto_focus?.y??50,visibleY,box?.top,box?.bottom),zoom:1};
}
type Props={picking?:boolean;onPicking?:(value:boolean)=>void;gallery:any;images:any;api:any;signature:string;mobile?:boolean;editing?:boolean;active?:string;cropping?:boolean;reordering?:boolean;onSelect?:(id:string)=>void;onOpen?:(id:string)=>void;onCrop?:(crop:Crop)=>void;onReorder?:(from:string,to:string)=>void;onDownload?:()=>void;onOriginal?:(id:string)=>void;selected?:string[];onChoose?:(id:string)=>void};
export function GalleryCanvas({picking=false,onPicking,gallery:g,images,api,signature,mobile=false,editing=false,active='',cropping=false,reordering=false,onSelect,onOpen,onCrop,onReorder,onDownload,onOriginal,selected=[],onChoose}:Props){
 const drag=useRef(''),touch=useRef<any>(null),timer=useRef<ReturnType<typeof setTimeout>|null>(null),suppress=useRef(false);
 useEffect(()=>()=>{if(timer.current)clearTimeout(timer.current)},[]);
 function stop(){if(timer.current)clearTimeout(timer.current);timer.current=null;touch.current=null}
 const press=useRef<{x:number;y:number;timer:ReturnType<typeof setTimeout>}|null>(null), consumed=useRef(false);
 function cancelPress(){if(press.current)clearTimeout(press.current.timer);press.current=null}
 useEffect(()=>{
  const second=(e:PointerEvent)=>{if(!e.isPrimary)cancelPress()};
  window.addEventListener('pointerdown',second,true);
  return()=>{cancelPress();window.removeEventListener('pointerdown',second,true)};
 },[]);
 function tap(id:string){
  if(editing){onSelect?.(id);return}
  if(mobile&&picking){onChoose?.(id);if(selected.length===1&&selected[0]===id)onPicking?.(false)}
  else onOpen?.(id)
 }
 const count=g.photos.filter((p:any)=>p.state==="ready").length;
 const noun={one:labels("кадр","photo"),few:labels("кадра","photos"),many:labels("кадров","photos"),other:labels("кадра","photos"),zero:labels("кадров","photos"),two:labels("кадра","photos")}[new Intl.PluralRules(language).select(count)];
 const cover=<CoverFrame url={images['cover_'+g.cover]||images[g.cover]||''} sourceRatio={g.photos.find((p:any)=>p.id===g.cover)?.width/g.photos.find((p:any)=>p.id===g.cover)?.height||undefined} crop={coverCrop(g,mobile)} mobile={mobile} interactive={editing&&active==='cover'} onChange={onCrop}>
  <small>{labels("ЛИЧНАЯ ФОТОГАЛЕРЕЯ ","PRIVATE PHOTO GALLERY ")}{g.date&&' / '+new Date(g.date).toLocaleDateString(language)}</small><h1>{g.title}</h1>{(g.description||signature)&&<p>{g.description||signature}</p>}<div className="actions"><a className="button" href="#photographs" onClick={e=>{e.preventDefault();if(!editing)document.getElementById('photographs')?.scrollIntoView({behavior:'smooth'})}}>{labels("Смотреть фотографии ","View photos ")}<Icon name="down"/></a>{!!g.downloads&&<button className="secondary" disabled={!onDownload} onPointerDown={e=>e.stopPropagation()} onKeyDown={e=>e.stopPropagation()} onClick={e=>{e.stopPropagation();onDownload?.()}}><Icon name="download"/>{labels(" Скачать всё"," Download all")}</button>}</div>
 </CoverFrame>;
 return <div className={'gallery-canvas '+(mobile?'canvas-mobile':'canvas-desktop')}>
  <div className={'canvas-cover '+(active==='cover'?'is-selected':'')} onClick={()=>{if(editing)onSelect?.('cover')}} role={editing?'button':undefined} tabIndex={editing?0:undefined} aria-label={editing?labels("Редактировать обложку","Edit cover"):undefined} onKeyDown={e=>{if(editing&&(e.key==='Enter'||e.key===' ')){e.preventDefault();onSelect?.('cover')}}}>{cover}</div>
  <div className="collection-head" id="photographs"><h2>{labels("Фотографии","Photos")}</h2><small>· {count} {noun}</small>{mobile&&!editing&&<button className="plain" aria-pressed={picking} onClick={()=>onPicking?.(!picking)}>{picking?labels("Готово","Done"):labels("Выбрать","Select")}</button>}</div>
  <Mosaic mobile={mobile} photos={g.photos.filter((p:any)=>p.state==='ready')} config={g.layout_config||{}} render={(p,index,aspect)=><article data-photo-id={p.id} onPointerLeave={e=>{delete e.currentTarget.dataset.actionsDismissed}} className={editing&&active===p.id?'is-selected':''}
   draggable={editing&&reordering}
   onDragStart={e=>{drag.current=p.id;e.dataTransfer.setData('text/plain',p.id);e.dataTransfer.effectAllowed='move'}}
   onDragEnd={()=>{drag.current=''}}
   onDragOver={e=>{if(editing&&drag.current){e.preventDefault();e.dataTransfer.dropEffect='move'}}}
   onDrop={e=>{if(!editing||!drag.current)return;e.preventDefault();e.stopPropagation();onReorder?.(drag.current,p.id);drag.current=''}}
   onPointerDown={e=>{if(!editing||!reordering||e.pointerType!=='touch')return;stop();const target=e.currentTarget;touch.current={x:e.clientX,y:e.clientY,id:p.id,active:reordering};if(reordering){suppress.current=true;target.setPointerCapture(e.pointerId)}else timer.current=setTimeout(()=>{if(touch.current){touch.current.active=true;suppress.current=true;target.setPointerCapture(e.pointerId)}},450)}}
   onPointerMove={e=>{if(!touch.current)return;if(touch.current.active)e.preventDefault();else if(Math.hypot(e.clientX-touch.current.x,e.clientY-touch.current.y)>12)stop()}}
   onPointerUp={e=>{if(touch.current?.active){const target=document.elementFromPoint(e.clientX,e.clientY)?.closest<HTMLElement>('[data-photo-id]');if(target?.dataset.photoId)onReorder?.(touch.current.id,target.dataset.photoId);setTimeout(()=>{suppress.current=false},100)}stop()}}
   onPointerCancel={()=>{suppress.current=false;stop()}}>
    <div role="button" tabIndex={0} aria-label={(editing?labels("Редактировать ","Edit "):labels("Открыть ","Open "))+p.name} className="tile-hit" data-marked={mobile&&!editing&&selected.includes(p.id)||undefined}
      onPointerDown={e=>{
       if(!mobile||editing||e.pointerType!=='touch'||!e.isPrimary)return;
       consumed.current=false;cancelPress();if(picking)return;
       press.current={x:e.clientX,y:e.clientY,timer:setTimeout(()=>{
        consumed.current=true;onPicking?.(true);if(!selected.includes(p.id))onChoose?.(p.id);cancelPress()
       },450)}
      }}
      onPointerMove={e=>{if(press.current&&Math.hypot(e.clientX-press.current.x,e.clientY-press.current.y)>10)cancelPress()}}
      onPointerCancel={cancelPress} onPointerUp={cancelPress}
      onContextMenu={e=>{if(mobile&&!editing)e.preventDefault()}} aria-pressed={editing?active===p.id:undefined} onClick={()=>{if(consumed.current){consumed.current=false;return}if(!suppress.current)tap(p.id)}} onKeyDown={e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();tap(p.id)}}}>
     <CoverFrame className="tile-frame" photo={p} api={api} url={images[p.id]||''} crop={tileCrop(g,p,mobile,aspect)} interactive={editing&&active===p.id&&cropping} onChange={onCrop}/>
    </div>
    {!editing&&!mobile&&!!g.downloads&&onOriginal&&<button className="tile-choose tile-original" aria-label={labels("Скачать оригинал ","Download original ")+p.name} onClick={()=>onOriginal(p.id)}><Icon name="download"/></button>}
    {!editing&&!mobile&&<button className={'tile-choose '+(selected.includes(p.id)?'chosen':'')} aria-label={labels("Выбрать ","Select ")+p.name} aria-pressed={selected.includes(p.id)} onClick={e=>{const tile=e.currentTarget.closest("article");if(tile&&e.detail>0&&selected.includes(p.id))tile.dataset.actionsDismissed="";onChoose?.(p.id)}}><Icon name={selected.includes(p.id)?"check":"plus"}/></button>}
   </article>}/>
 </div>;
}
