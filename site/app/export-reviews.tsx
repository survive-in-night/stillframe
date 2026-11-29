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
 useEffect(()=>{
   setPreview('');choose('');if(!row)return;
   const abort=new AbortController();let url='';
   fetch('/photo-api'+route+'/'+row.id+'/preview',{headers:{Authorization:'Bearer '+token},signal:abort.signal})
    .then(async r=>{if(!r.ok)throw Error(labels("Не удалось загрузить сравнение","Could not load comparison"));const blob=await r.blob();if(!abort.signal.aborted){url=URL.createObjectURL(blob);setPreview(url)}})
    .catch(e=>{if(!abort.signal.aborted)onError(e.message)});
   return()=>{abort.abort();if(url)URL.revokeObjectURL(url)};
 },[row?.id,gid,token]);
 if(!row)return null;
 async function decide(decision:string){setBusy(true);try{await api(route+'/'+row.id,{decision,target:candidate?.id,sha256:candidate?.sha256});setRows(await api(route))}catch(e:any){onError(e.message)}finally{setBusy(false)}}
 return <section><h3>{labels("Сравнить экспорты · ","Compare exports · ")}{rows.length}</h3>
 <div style={{display:'flex',gap:8}}>{[[candidate&&images[candidate.id],labels("В галерее","In gallery")],[preview,labels("Новый экспорт","New export")]].map(([url,title])=><figure key={title} style={{width:'48%',margin:0}}>{url&&<img src={url} alt={title} style={{width:'100%',height:180,objectFit:'contain'}}/>}<figcaption>{title}</figcaption></figure>)}</div>
 <p>{row.name}</p>{row.photos.length>1&&<select aria-label={labels("Кадр для замены","Photo to replace")} value={candidate?.id} onChange={e=>choose(e.target.value)}>{row.photos.map(p=><option value={p.id} key={p.id}>{p.name}</option>)}</select>}
 <button disabled={busy||!candidate||!preview} onClick={()=>decide('replace')}>{labels("Заменить","Replace")}</button> <button disabled={busy} onClick={()=>decide('add')}>{labels("Добавить отдельно","Add separately")}</button> <button disabled={busy} onClick={()=>decide('skip')}>{labels("Пропустить","Skip")}</button></section>
}
