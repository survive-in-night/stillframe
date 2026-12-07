import {labels,language} from './locale';
import {useEffect,useState} from 'react';
type Candidate={id:string,name:string,sha256:string};
type Review={id:string,name:string,photos:Candidate[]};
export function ExportReviews({gid,api,token,images,onError}:any){
 const [rows,setRows]=useState<Review[]>([]),[chosen,choose]=useState(''),[preview,setPreview]=useState(''),[busy,setBusy]=useState(false);
 const route='/admin/galleries/'+gid+'/comparisons';
 useEffect(()=>{
   let active=true;
   async function refresh(){try{const list=await api(route);if(active)setRows(list)}catch(e:any){if(active)onError(e.message)}}
   void refresh();const timer=setInterval(refresh,5000);
   return()=>{active=false;clearInterval(timer)};
 },[gid,token]);
 const row=rows[0],candidate=row?.photos.find(p=>p.id===chosen)||row?.photos[0];
 const [oldPreview,setOld]=useState(''),[failure,fail]=useState(false),[attempt,retry]=useState(0);
 useEffect(()=>{choose('')},[row?.id]);
 useEffect(()=>{
   setPreview('');setOld('');fail(false);
   if(!row)return;
   const controller=new AbortController();
   const urls:string[]=[];
   async function load(url:string,authenticated:boolean,show:(s:string)=>void){
     const response=await fetch(url,{headers:authenticated?{Authorization:'Bearer '+token}:{},signal:controller.signal,cache:'no-store'});
     if(!response.ok)throw Error('preview');
     const blob=await response.blob();
     if(controller.signal.aborted)return;
     const src=URL.createObjectURL(blob);urls.push(src);
     const image=new Image();image.src=src;await image.decode();
     if(!controller.signal.aborted)show(src);
   }
   const failed=()=>{if(!controller.signal.aborted)fail(true)};
   load('/photo-api'+route+'/'+row.id+'/preview',true,setPreview).catch(failed);
   if(candidate)api('/tickets',{kind:'preview',id:candidate.id}).then((t:any)=>load(t.url,false,setOld)).catch(failed);
   return ()=>{controller.abort();urls.forEach(url=>URL.revokeObjectURL(url))};
 },[row?.id,candidate?.id,gid,token,attempt]);
 if(!row)return null;
 async function decide(decision:string){setBusy(true);try{await api(route+'/'+row.id,{decision,target:candidate?.id,sha256:candidate?.sha256});setRows(await api(route))}catch(e:any){onError(e.message)}finally{setBusy(false)}}
 return <section><h3>{labels("Сравнить экспорты · ","Compare exports · ")}{rows.length}</h3>
 <div style={{display:'flex',gap:8}}>{[[oldPreview,labels("В галерее","In gallery"),candidate?.name ?? ""],[preview,labels("Новый экспорт","New export"),row.name]].map(([url,title,name])=><figure key={title} style={{width:'48%',margin:0}}>{url&&<img src={url} alt={title} style={{width:'100%',height:180,objectFit:'contain'}}/>}<figcaption>{title}<div style={{overflowWrap:'anywhere'}}>{name}</div></figcaption></figure>)}</div>
 {failure&&<button onClick={()=>retry(v=>v+1)}>{labels("Повторить загрузку превью","Retry previews")}</button>}{row.photos.length>1&&<select aria-label={labels("Кадр для замены","Photo to replace")} value={candidate?.id} onChange={e=>choose(e.target.value)}>{row.photos.map(p=><option value={p.id} key={p.id}>{p.name}</option>)}</select>}
 <button disabled={busy||!candidate||!oldPreview||!preview} onClick={()=>decide('replace')}>{labels("Заменить","Replace")}</button> <button disabled={busy} onClick={()=>decide('add')}>{labels("Добавить отдельно","Add separately")}</button> <button disabled={busy} onClick={()=>decide('skip')}>{labels("Пропустить","Skip")}</button></section>
}

