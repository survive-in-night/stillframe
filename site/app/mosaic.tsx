import {labels,language} from './locale';
import {useLayoutEffect,useRef,useState} from 'react';
export type Rect={id:string;x:number;y:number;w:number;h:number};
type Tree={r:number;c:number;slot?:number;vertical?:boolean;a?:Tree;b?:Tree};
const solutions=new Map<string,Tree>();
export function photoAspect(photo:any,pin:any={}):number{
 const original=photo.width&&photo.height?photo.width/photo.height:2/3;
 if(pin.shape==='fixed')return Math.max(1/3,Math.min(3,Number(pin.aspect_ratio)||1));
 if(pin.shape==='original')return original;
 const box=photo.auto_subject_box;
 if(!box||!photo.tile_ratio)return original;
 return Math.min(original*100/Math.max(1,box.bottom-box.top),Math.max(original*(box.right-box.left)/100,photo.tile_ratio));
}
export function remapCrop(crop:{x:number;y:number;zoom:number},source:number,before:number,after:number){
 const oldX=Math.min(1,before/source)/crop.zoom,oldY=Math.min(1,source/before)/crop.zoom;
 const newX=Math.min(1,after/source)/crop.zoom,newY=Math.min(1,source/after)/crop.zoom;
 const position=(p:number,a:number,b:number)=>b>=1?50:Math.max(0,Math.min(100,((1-a)*p/100+a/2-b/2)/(1-b)*100));
 return {x:position(crop.x,oldX,newX),y:position(crop.y,oldY,newY),zoom:crop.zoom};
}
// Every slicing tree satisfies W = r*H+c. c accounts for the actual 2px gaps,
// so the image rectangle, not a padded outer rectangle, has the requested ratio.
function trees(ratios:number[],gap:number,start=0,end=ratios.length):Tree[]{
 if(end-start===1)return [{r:ratios[start],c:0,slot:start}];
 const result:Tree[]=[];
 for(let cut=start+1;cut<end;cut++)for(const a of trees(ratios,gap,start,cut))for(const b of trees(ratios,gap,cut,end)){
  result.push({r:a.r+b.r,c:a.c+b.c+gap,vertical:false,a,b});
  const r=1/(1/a.r+1/b.r);result.push({r,c:r*(a.c/a.r+b.c/b.r-gap),vertical:true,a,b});
 }return result;
}
function rectangles(tree:Tree,width:number,gap:number):{slot:number;x:number;y:number;w:number;h:number}[]{
 const out:any[]=[];
 function walk(n:Tree,x:number,y:number,w:number,h:number){
  if(n.slot!=null){out.push({slot:n.slot,x,y,w,h});return}
  const a=n.a!,b=n.b!;
  if(n.vertical){const ah=(w-a.c)/a.r;walk(a,x,y,w,ah);walk(b,x,y+ah+gap,w,h-ah-gap)}
  else{const aw=a.r*h+a.c;walk(a,x,y,aw,h);walk(b,x+aw+gap,y,w-aw-gap,h)}
 }walk(tree,0,0,width,(width-tree.c)/tree.r);return out;
}
export function arrange(photos:any[],config:any,targetAspect=2,width=0,maxAcross=Infinity):{photos:any[];rects:Rect[];aspect:number}[]{
 const pins=config.pins||{},mode=config.mode||'auto';let ordered=[...photos];
 if(mode==='manual'){
   const ranks=new Map((config.order||[]).map((id:string,i:number)=>[id,i]));
   ordered.sort((a,b)=>Number(ranks.get(a.id)??1e9)-Number(ranks.get(b.id)??1e9)||a.position-b.position);
 }else if(config.mixed_order?.length){
   const ranks=new Map<string,number>(config.mixed_order.map((id:string,i:number)=>[id,i]));
   ordered.sort((a,b)=>(ranks.get(a.id)??Infinity)-(ranks.get(b.id)??Infinity)||a.position-b.position);
 }else{
   ordered.sort((a,b)=>String(a.capture||'').localeCompare(String(b.capture||''))||a.position-b.position);
   const similar=(a:any,b:any)=>{
     if(!a?.visual||!b?.visual)return false;
     let distance=0;
     for(let i=0;i<16;i++){let bits=parseInt(a.visual[i],16)^parseInt(b.visual[i],16);while(bits){bits&=bits-1;distance++}}
     return distance<=8;
   };
   for(let i=1;i<ordered.length;i++){
     if(!similar(ordered[i-1],ordered[i]))continue;
     const end=Math.min(ordered.length,i+5);
     let next=-1;
     for(let j=i+1;j<end;j++){
       if(similar(ordered[i-1],ordered[j])||similar(ordered[i],ordered[j]))continue;
       if(next<0)next=j;
       if(ordered[j].scene===ordered[i].scene){next=j;break}
     }
     if(next>=0)ordered.splice(i,0,ordered.splice(next,1)[0]);
   }
   if(mode==='soft'){
     const anchored=ordered.filter(p=>pins[p.id]?.rank!=null).sort((a,b)=>pins[a.id].rank-pins[b.id].rank);
     ordered=ordered.filter(p=>pins[p.id]?.rank==null);
     for(const p of anchored)ordered.splice(Math.min(pins[p.id].rank,ordered.length),0,p);
   }
 }
 const actualWidth=width||1000,gap=width?2:0,groups=[];
 for(let start=0;start<ordered.length;){
  let end=Math.min(start+6,ordered.length);
  if(mode==='auto'&&!config.mixed_order?.length&&ordered[start].capture){
   const episode=String(ordered[start].capture).slice(0,15);
   for(let j=start+1;j<end;j++)if(String(ordered[j].capture||'').slice(0,15)!==episode){end=j;break}
  }
  const group=ordered.slice(start,end);start=end;
  const ranked=[...group].sort((a,b)=>(b.importance??-1)-(a.importance??-1)||a.position-b.position);
  const ratios=group.map(p=>photoAspect(p,pins[p.id]));
  const weights=group.map(p=>{const pin=mode==='auto'?{}:pins[p.id]||{};return pin.size==='large'?4:pin.size==='small'?1:pin.size==='medium'?2:pin.weight??(p.importance==null?1:1+3*Math.max(0,p.importance-Math.min(...ranked.map(q=>q.importance??0))))});
  const total=weights.reduce((s,n)=>s+n,0),key=JSON.stringify([ratios,weights,targetAspect,actualWidth,gap,maxAcross]);
  let best=solutions.get(key);
  if(!best){let score=Infinity;
   for(const tree of trees(ratios,gap)){
    const height=(actualWidth-tree.c)/tree.r;if(height<=0)continue;
    const rects=rectangles(tree,actualWidth,gap);if(rects.some(r=>r.w<=0||r.h<=0))continue;
    if(Number.isFinite(maxAcross)&&rects.some(top=>rects.filter(r=>r.y<=top.y&&r.y+r.h>top.y+0.000001).length>maxAcross))continue;
    const area=rects.reduce((s,r)=>s+r.w*r.h,0);
    let cost=.3*Math.log(actualWidth/height/targetAspect)**2;
    for(const r of rects){const desired=weights[r.slot]/total;cost+=desired*Math.log(r.w*r.h/area/desired)**2;cost+=.05*Math.max(0,(Math.min(actualWidth/4,80)-Math.min(r.w,r.h))/80)**2}
    if(cost<score){score=cost;best=tree}
   }
   if(!best)throw new Error(labels("Не удалось построить раскладку","Could not build layout"));
   solutions.set(key,best);if(solutions.size>512)solutions.delete(solutions.keys().next().value!);
  }
  const height=(actualWidth-best.c)/best.r;
  groups.push({photos:group,aspect:actualWidth/height,rects:rectangles(best,actualWidth,gap).map(r=>({id:group[r.slot].id,x:r.x/actualWidth*100,y:r.y/height*100,w:r.w/actualWidth*100,h:r.h/height*100}))});
 }return groups;
}
export function Mosaic({photos,config,render,mobile=false}:{mobile?:boolean;photos:any[];config:any;render:(p:any,index:number,aspect:number)=>React.ReactNode}){
 const ref=useRef<HTMLDivElement>(null),[width,W]=useState(0);
 useLayoutEffect(()=>{const node=ref.current!;const update=()=>{const width=node.getBoundingClientRect().width;if(width>0)W(width)};update();const observer=new ResizeObserver(update);observer.observe(node);return()=>observer.disconnect()},[]);
 return <div ref={ref} className="mosaic">{arrange(photos,config,mobile?.8:2,width,mobile?3:Infinity).map((group,i)=><div className="mosaic-band" key={i} style={{aspectRatio:group.aspect}}>{group.rects.map(rect=><div className="mosaic-tile" key={rect.id} style={{left:rect.x+'%',top:rect.y+'%',width:rect.w+'%',height:rect.h+'%'}}>{render(group.photos.find(p=>p.id===rect.id),photos.findIndex(p=>p.id===rect.id),group.aspect*rect.w/rect.h)}</div>)}</div>)}</div>;
}
