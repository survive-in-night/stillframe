import {useEffect,useState} from 'react'
import {labels} from './locale'
import {paused,setPaused,clearPending,pendingCount} from './upload-queue'

export function QueueSettings({resume,cleared}:{resume:()=>void,cleared:()=>void}){
  const [stopped,stop]=useState(paused)
  const [count,total]=useState<number|null>(null)
  const [confirm,ask]=useState(false)
  const [error,report]=useState('')
  useEffect(()=>{
    let open=true
    const refresh=async()=>{
      try{const n=await pendingCount();if(open){total(n);stop(paused())}}
      catch(e){if(open)report(String(e))}
    }
    void refresh()
    const timer=setInterval(refresh,1500)
    return ()=>{open=false;clearInterval(timer)}
  },[])
  return <details className="settings-card"><summary style={{cursor:'pointer',fontSize:'1.2rem'}}>{labels("Загрузки","Uploads")}</summary>
    <p aria-live="polite">{stopped?labels("На паузе","Paused"):labels("Приём включён","Enabled")} · {labels("В очереди на этом устройстве","Queued on this device")}: {count??'…'}</p>
    <div className="actions"><button onClick={()=>{setPaused(!stopped);stop(!stopped);if(stopped)resume()}}>
      {stopped?labels("Продолжить загрузку","Resume uploads"):labels("Приостановить","Pause uploads")}</button>
      <button className="plain" disabled={!count} onClick={()=>ask(true)}>{labels("Очистить очередь","Clear queue")}</button></div>
    {confirm&&<div><p>{labels("Убрать ожидающие файлы и поставить отправку на паузу? Уже отправленные фотографии останутся в галерее.","Remove waiting files and pause uploads? Photos already sent will stay in the gallery.")}</p>
      <button onClick={async()=>{try{await clearPending();stop(true);total(0);cleared();ask(false)}catch(e){report(String(e))}}}>{labels("Да, очистить","Clear queue")}</button>
      <button className="plain" onClick={()=>ask(false)}>{labels("Отмена","Cancel")}</button></div>}
    {error&&<p role="alert">{error}</p>}
  </details>
}
