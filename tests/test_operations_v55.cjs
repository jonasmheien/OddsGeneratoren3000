'use strict';
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const visible=require('../site/visible-selection-v40.js');
const source=fs.readFileSync('site/three-fields-v26.js','utf8')
  .replace('  let parent;','  let parent=globalThis.__parent;')
  .replace("  document.addEventListener('DOMContentLoaded',()=>{",
    "  globalThis.__load=load;\n  document.addEventListener('DOMContentLoaded',()=>{");
const instant='2026-11-19T10:00:00Z';
class Clock extends Date {
  constructor(...args){super(...(args.length?args:[instant]));}
  static now(){return +new Date(instant);}
}
async function render(reason,{day='2026-11-19',tips=false,missing=false,outlook=null}={}){
  const nodes=new Map(),columns={hidden:false};
  const node=id=>{
    if(!nodes.has(id))nodes.set(id,{textContent:'',hidden:false,innerHTML:'',querySelectorAll:()=>[],querySelector:()=>null});
    return nodes.get(id);
  };
  const pick={matchId:'same',home:'Home',away:'Away',market:'H',label:'Hjemmeseier',price:1.7,kickoff:'2026-11-19T20:00:00Z',
    publicationKey:'2026-11-19|home|away'};
  const edition={editionDate:'2026-11-19',generatedAt:instant,finalSelection:{version:40},
    safeBets:tips?[pick]:[],highRisk:[],interestingObjects:[]};
  const values={today:missing?null:edition,tomorrow:null,'update-status-v51':null,'model-outlook':outlook,
    'operations-v55':{schemaVersion:55,targetDate:day,reason}};
  const sandbox={Date:Clock,Intl,Number,Math,Array,Set,Object,String,
    document:{getElementById:node,addEventListener(){}},
    __parent:{querySelector:()=>columns},
    window:{OddsVisibleV40:visible},
    fetch:async url=>{
      const value=values[/data\/([^.?]+)/.exec(url)[1]];
      return typeof value==='number'?{ok:false,status:value}:{ok:true,json:async()=>value};
    }};
  vm.createContext(sandbox);vm.runInContext(source,sandbox);await sandbox.__load();
  return {text:node('tf-status').textContent,hidden:node('tf-status').hidden,columns:columns.hidden,
    cards:node('tf-safe-list').innerHTML,watch:node('tf-watch-list').innerHTML,
    count:()=>node('tf-watch-count').textContent,high:node('tf-high-count').textContent,
    next:async value=>{values['model-outlook']=value;await sandbox.__load();}};
}
(async()=>{
  assert.equal((await render('source_error')).text,'Datakilden er midlertidig utilgjengelig.');
  assert.equal((await render('coverage_limited')).text,'Ingen odds for dagens kamper.');
  assert.equal((await render('waiting_for_odds')).text,'Venter på odds.');
  assert.equal((await render('quota_limited')).text,'Avventer tilgjengelig oddskvote.');
  assert.equal((await render('source_error',{day:'2026-11-18'})).text,'Ingen kommende tips.');
  assert.equal((await render('ready',{tips:true})).hidden,true);
  const failed=await render('source_error',{tips:true});
  assert.equal(failed.columns,false);
  assert.match(failed.cards,/Home.*Away/);
  assert.equal((await render('source_error',{missing:true})).text,'Tipsene kunne ikke lastes.');
  const forecast=i=>({matchId:'m'+i,home:'Club '+i,away:'Away',market:'O25',label:'Over 2,5 mål',
    modelOnly:true,probability:.67,kickoff:'2026-11-20T08:00:00Z'});
  const duplicate={...forecast(9),matchId:'another-feed',publicationKey:'2026-11-19|home|away',kickoff:'2026-11-19T20:00:00Z'};
  const picks=[duplicate,null,{...forecast(8),price:2},{...forecast(8),probability:1.3},
    {...forecast(8),kickoff:instant},{...forecast(8),kickoff:'2026-11-20T10:01:00Z'},
    ...Array.from({length:7},(_,i)=>forecast(i))];
  const outlook={generatedAt:instant,expiresAt:'2026-11-20T10:00:00Z',picks};
  const mixed=await render('ready',{tips:true,outlook});
  assert.equal(mixed.count(),'5');
  assert.equal(mixed.high,'0');
  assert.match(mixed.cards,/Hjemmeseier/);
  assert.match(mixed.watch,/Modellanslag 67 % · uten odds/);
  assert.doesNotMatch(mixed.watch,/Club [56789]/);
  assert.equal((mixed.watch.match(/tf-card/g)||[]).length,5);
  const only=await render('source_error',{missing:true,outlook:{...outlook,picks:[forecast(0)]}});
  assert.equal(only.count(),'1');
  assert.equal(only.columns,false);
  assert.match(only.text,/Datakilden er midlertidig utilgjengelig/);
  await only.next(503);
  assert.equal(only.count(),'1');
  await only.next({...outlook,picks:[]});
  assert.equal(only.count(),'0');
  await only.next(outlook);
  await only.next(404);
  assert.equal(only.count(),'0');
  assert.equal((await render('ready',{outlook:{...outlook,expiresAt:instant}})).count(),'0');
  assert.equal((await render('ready',{outlook:{...outlook,generatedAt:'2026-11-19T10:01:00Z'}})).count(),'0');
  console.log('PASS: source status, 24-hour forecasts, category limits, coexisting prices and recovery');
})().catch(error=>{console.error(error);process.exitCode=1;});
