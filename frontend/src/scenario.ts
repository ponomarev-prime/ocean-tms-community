import {t,brand} from './i18n/messages';
export type Step = Record<string,any>;
export function subtree(steps:Step[],id:string):Step[]{
  const ids=new Set([id]);let changed=true;
  while(changed){changed=false;for(const s of steps)if(ids.has(s['parent_id'])&&!ids.has(s['id'])){ids.add(s['id']);changed=true;}}
  return steps.filter(s=>ids.has(s['id']));
}
export function numberOf(steps:Step[],step:Step):string{
  const siblings=steps.filter(s=>(s['parent_id']||null)===(step['parent_id']||null)&&s['kind']===step['kind']);
  // Legacy action rows and explicit action rows share one number sequence.
  const actions=steps.filter(s=>(s['parent_id']||null)===(step['parent_id']||null)&&s['kind']!=='expected');
  const n=(step['kind']==='expected'?siblings:actions).findIndex(s=>s['id']===step['id'])+1;
  const parent=steps.find(s=>s['id']===step['parent_id']);return (parent?numberOf(steps,parent)+'.':'')+(step['kind']==='expected'?t('ui.4f87962e5428'):'')+n;
}
export function relocate(steps:Step[],id:string,targetId:string,inside=false):Step[]{
  const moving=steps.find(s=>s['id']===id),target=steps.find(s=>s['id']===targetId);
  if(!moving||!target)return steps;
  const block=subtree(steps,id),ids=new Set(block.map(s=>s['id']));
  if(ids.has(targetId)||(inside&&target['kind']==='expected'))return steps;
  const parent=inside?target['id']:target['parent_id'];
  if(moving['kind']==='expected'&&(!parent||steps.find(s=>s['id']===parent)?.['kind']==='expected'))return steps;
  const rest=steps.filter(s=>!ids.has(s['id']));
  const index=inside?Math.max(...subtree(rest,targetId).map(s=>rest.indexOf(s)))+1:rest.indexOf(target);
  moving['parent_id']=parent||null;rest.splice(index,0,...block);return rest;
}
export function moveSibling(steps:Step[],id:string,delta:number):Step[]{
  const step=steps.find(s=>s['id']===id);if(!step)return steps;
  const siblings=steps.filter(s=>(s['parent_id']||null)===(step['parent_id']||null));
  const index=siblings.indexOf(step),other=siblings[index+delta];if(!other)return steps;
  if(delta<0)return relocate(steps,id,other['id']);
  const block=subtree(steps,id),ids=new Set(block.map(s=>s['id']));const rest=steps.filter(s=>!ids.has(s['id']));
  const after=Math.max(...subtree(rest,other['id']).map(s=>rest.indexOf(s)))+1;rest.splice(after,0,...block);return rest;
}
export function changeDepth(steps:Step[],id:string,inward:boolean):Step[]{
  const step=steps.find(s=>s['id']===id);if(!step||step['kind']==='expected')return steps;
  if(inward){const siblings=steps.filter(s=>(s['parent_id']||null)===(step['parent_id']||null)&&s['kind']!=='expected');const previous=siblings[siblings.indexOf(step)-1];return previous?relocate(steps,id,previous['id'],true):steps;}
  const parent=steps.find(s=>s['id']===step['parent_id']);if(!parent)return steps;
  const block=subtree(steps,id),ids=new Set(block.map(s=>s['id']));const rest=steps.filter(s=>!ids.has(s['id']));
  const after=Math.max(...subtree(rest,parent['id']).map(s=>rest.indexOf(s)))+1;step['parent_id']=parent['parent_id']||null;rest.splice(after,0,...block);return rest;
}
