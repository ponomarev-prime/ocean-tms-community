export interface RecoveryEntry {id:string; project:string; kind:string; title:string; data:any; updated:string}

// Each document has its own key. Saving one draft must not erase another tab's draft.
export class RecoveryStore {
  constructor(private storage:Storage, private user:string){}
  private prefix(){return 'atlas-recovery-v1:'+encodeURIComponent(this.user)+':';}
  get(id:string):RecoveryEntry|null {const raw=this.storage.getItem(this.prefix()+id);if(!raw)return null;try{return JSON.parse(raw);}catch{return null;}}
  put(entry:Omit<RecoveryEntry,'updated'>):RecoveryEntry {
    const previous=this.get(entry.id);
    if(previous && JSON.stringify({...previous,updated:undefined})===JSON.stringify(entry))return previous;
    const saved={...entry,updated:new Date().toISOString()};
    this.storage.setItem(this.prefix()+entry.id,JSON.stringify(saved));return saved;
  }
  remove(id:string){this.storage.removeItem(this.prefix()+id);}
  entries():RecoveryEntry[]{const entries:RecoveryEntry[]=[];for(let i=0;i<this.storage.length;i++){const key=this.storage.key(i);if(!key?.startsWith(this.prefix()))continue;const entry=this.get(key.slice(this.prefix().length));if(entry)entries.push(entry);}return entries.sort((a,b)=>b.updated.localeCompare(a.updated));}
}
