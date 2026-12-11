'use strict';
document.addEventListener('DOMContentLoaded',()=>{
  const columns=document.querySelector('.tf-columns');
  if(!columns)return;
  const tabs=document.createElement('nav');
  tabs.className='lounge-tabs';tabs.setAttribute('aria-label','Tipskategorier');
  const categories=[['all','Alle'],['safe','Safe Bets'],['high','High Risk'],['watch','Objekter']];
  tabs.innerHTML=categories.map(([id,label])=>`<button type="button" data-category="${id}" aria-pressed="${id==='all'}">${label}</button>`).join('');
  columns.before(tabs);
  tabs.addEventListener('click',event=>{
    const button=event.target.closest('button[data-category]');if(!button)return;
    const selected=button.dataset.category;columns.dataset.filter=selected;
    for(const item of tabs.querySelectorAll('button'))item.setAttribute('aria-pressed',String(item===button));
    for(const [id] of categories.slice(1))document.getElementById('tf-'+id+'-list').closest('section').hidden=selected!=='all'&&selected!==id;
  });
  const links=Array.from(document.querySelectorAll('.lounge-nav a'));
  const highlight=()=>{
    const current=location.hash||'#toppen';
    for(const link of links){
      const active=link.hash===current;link.classList.toggle('active',active);
      if(active)link.setAttribute('aria-current','location');else link.removeAttribute('aria-current');
    }
  };
  window.addEventListener('hashchange',highlight);highlight();
  for(const link of links)link.addEventListener('click',()=>{
    for(const item of document.querySelectorAll('.lounge-nav a'))item.classList.toggle('active',item===link);
    if(link.hash==='#historikk'){const history=document.getElementById('historikk');if(history)history.open=true;}
  });
  if(location.hash==='#historikk'){
    const observer=new MutationObserver(()=>{const log=document.getElementById('historikk');if(log){log.open=true;log.scrollIntoView();observer.disconnect();}});
    observer.observe(document.getElementById('tf-root'),{childList:true,subtree:true});
    const log=document.getElementById('historikk');if(log){log.open=true;observer.disconnect();}
  }
});
