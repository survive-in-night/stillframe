import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import ts from 'typescript';
const source=readFileSync(new URL('../app/mosaic.tsx',import.meta.url),'utf8').split('export function Mosaic')[0].replace(/^import[^\n]+\n/gm,'');
const javascript=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2022}}).outputText;
const {arrange}=await import('data:text/javascript;base64,'+Buffer.from(javascript).toString('base64'));
for(let count=1;count<=500;count++){
 const photos=Array.from({length:count},(_,i)=>({id:String(i),position:i,importance:(i%7)/6}));
 for(const mode of ['auto','soft','manual']){
  const config={mode,order:photos.map(p=>p.id).reverse(),pins:{'0':{size:'large',x:5,y:95,zoom:4}}};
  const groups=arrange(photos,config),ids=groups.flatMap(g=>g.rects.map(r=>r.id));
  assert.equal(ids.length,count);assert.equal(new Set(ids).size,count);
  for(const group of groups){
   assert.ok(Math.abs(group.rects.reduce((sum,r)=>sum+r.w*r.h,0)-10000)<1e-7);
   for(const r of group.rects){assert.ok(r.x>=0&&r.y>=0&&r.w>0&&r.h>0&&r.x+r.w<=100.000001&&r.y+r.h<=100.000001)}
   for(let a=0;a<group.rects.length;a++)for(let b=a+1;b<group.rects.length;b++){
    const p=group.rects[a],q=group.rects[b];assert.ok(Math.min(p.x+p.w,q.x+q.w)-Math.max(p.x,q.x)<1e-7||Math.min(p.y+p.h,q.y+q.h)-Math.max(p.y,q.y)<1e-7);
   }
  }
  if(mode==='manual')assert.deepEqual(ids,config.order);
 }
}
console.log('Mosaic: 1–500 photos, three modes, full area, no overlaps, stable manual order: OK');

const portraits=Array.from({length:6},(_,i)=>({id:'portrait'+i,position:i,width:2000,height:3000}));
for(const target of [2,.8])for(const group of arrange(portraits,{},target))for(const rect of group.rects){
 const ratio=group.aspect*rect.w/rect.h;assert.ok(Math.min(ratio/(2/3),(2/3)/ratio)>.8,'Portraits must retain at least 80% of the source area');
}
console.log('Portrait tiles retain >80% of source area on desktop and mobile: OK');

const canvas=readFileSync(new URL('../app/gallery-canvas.tsx',import.meta.url),'utf8');
const cropSource=canvas.slice(canvas.indexOf('export function tileCrop'),canvas.indexOf('type Props='));
const cropJs=ts.transpileModule(source+cropSource,{compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2022}}).outputText;
const {tileCrop}=await import('data:text/javascript;base64,'+Buffer.from(cropJs).toString('base64'));
const subjects=portraits.map(p=>({...p,state:'ready',auto_focus:{x:50,y:20},auto_subject_box:{left:25,top:5,right:75,bottom:50}}));
for(const mobile of [false,true]){
 const gallery={photos:subjects,layout_config:{}};
 for(const block of arrange(subjects,{},mobile?.8:2))for(const r of block.rects){
  const photo=subjects.find(p=>p.id===r.id),crop=tileCrop(gallery,photo,mobile),ratio=block.aspect*r.w/r.h;
  const width=Math.min(1,ratio/(2/3)),height=Math.min(1,(2/3)/ratio),x=(1-width)*crop.x/100,y=(1-height)*crop.y/100;
  assert.ok(x<=.25+1e-6&&x+width>=.75-1e-6&&y<=.05+1e-6&&y+height>=.5-1e-6,'Protected heads must stay inside automatic crop');
 }
 assert.deepEqual(tileCrop({...gallery,layout_config:{pins:{portrait0:{x:23,y:81,zoom:2}}}},subjects[0],mobile),{x:23,y:81,zoom:2});
}
console.log('Protected subjects stay visible; existing manual crops preserved: OK');

const legacy=portraits.map(p=>({...p,state:'ready',importance:.8,auto_focus:{x:52,y:70}}));
for(const b of arrange(legacy,{}))for(const r of b.rects)if(b.aspect*r.w/r.h>2/3+1e-6)assert.equal(tileCrop({photos:legacy,layout_config:{}},legacy.find(p=>p.id===r.id)).y,0,'Legacy portrait headroom must be preserved when vertically cropped');
console.log('Legacy portrait headroom protected without paid reanalysis: OK');

const scored=portraits.map((p,i)=>({...p,state:'ready',importance:i===0?.98:.15}));
const automatic=arrange(scored,{}),areas=automatic.flatMap(b=>b.rects.map(r=>r.w*r.h));
assert.ok(Math.max(...areas)/Math.min(...areas)>2,'Automatic layout must make the key frame visibly larger');
const focused=arrange(scored,{mode:'auto',pins:{portrait0:{x:15,y:30,zoom:1.2}}});
assert.deepEqual(focused.map(b=>b.rects),automatic.map(b=>b.rects),'Focus changes must not rearrange automatic tiles');
console.log('Automatic accents are visible and focus edits preserve arrangement: OK');

const fixedRatios=[1/3,2/3,3/4,1,4/3,3/2,16/9,3];
for(const width of [320,390,800,1280])for(const count of [1,2,3,5,6,7,13,93,500]){
 const photos=Array.from({length:count},(_,i)=>({id:'shape'+i,position:i,width:2000,height:3000,importance:(i%5)/4}));
 const pins=Object.fromEntries(photos.map((p,i)=>[p.id,{shape:'fixed',aspect_ratio:fixedRatios[i%fixedRatios.length]}]));
 for(const group of arrange(photos,{pins},width<500?.8:2,width))for(const r of group.rects){
  const pixelW=r.w/100*width,pixelH=r.h/100*(width/group.aspect),ratio=pins[r.id].aspect_ratio;
  assert.ok(Math.abs(pixelW-pixelH*ratio)<1e-5,'Exact image ratio must account for the 2px gaps');
  assert.ok(r.x>=-1e-7&&r.y>=-1e-7&&r.x+r.w<=100.000001&&r.y+r.h<=100.000001,'Tiles must stay inside their container');
 }
}
const {remapCrop}=await import('data:text/javascript;base64,'+Buffer.from(javascript).toString('base64'));
const before={x:40,y:60,zoom:2},after=remapCrop(before,2/3,1,16/9);
assert.equal(after.zoom,2);assert.ok(after.x>=0&&after.x<=100&&after.y>=0&&after.y<=100);
console.log('Exact formats at 320–1280px, 1–500 images, and crop remapping: OK');

for(const count of [200,2000]){
 const series=Array.from({length:count},(_,i)=>({id:String(i),position:i,width:1600,height:1200,capture:'2026:09:23 15:10:00',importance:0.6,
   scene:'ceremony',visual:i%4<2?'0000000000000000':'ffffffffffffffff'}));
 const result=arrange(series,{},2,1200).flatMap(b=>b.photos);
 assert.equal(new Set(result.map(p=>p.id)).size,count);
 assert.notEqual(result[0].visual,result[1].visual);
 const anchored=arrange(series,{mode:'soft',pins:{'1':{rank:1},'3':{rank:5}}}).flatMap(b=>b.photos);
 assert.equal(anchored[1].id,'1');assert.equal(anchored[5].id,'3');
}
console.log('200 and 2000 photos: local separation and anchors OK');
