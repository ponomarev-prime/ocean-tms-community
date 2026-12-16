import {t,brand} from './i18n/messages';
// Only pending starts live here. Scope prevents accidental replay by another user/project.
type Row=Record<string,any>;
function canonical(value:any):string {
  if(Array.isArray(value))return '['+value.map(canonical).join(',')+']';
  if(value!==null&&typeof value==='object')return '{'+Object.keys(value).sort().map(k=>JSON.stringify(k)+':'+canonical(value[k])).join(',')+'}';
  return JSON.stringify(value);
}
export class PendingRunStart {
  slot:string; pending:{key:string,body:Row}|null;
  constructor(private storage:Storage,user:string,project:string,path:string,intent:Row,private makeKey:()=>string){
    this.slot='atlas-run-start:'+user+':'+project+':'+path+':'+canonical(intent);
    try{this.pending=JSON.parse(storage.getItem(this.slot)||'null');
      if(this.pending&&(!this.pending.key||!this.pending.body))throw new Error();
    }catch{throw new Error(t('ui.4af8d9b64bcc'));}
  }
  async send(body:Row,post:(body:Row)=>Promise<Row>):Promise<Row>{
    if(this.pending){
      // Retry uses the original policy revision, even if settings changed after creation.
      const retry={...body,passport_revision:this.pending.body['passport_revision']};
      if(canonical(retry)!==canonical(this.pending.body))throw new Error(t('ui.309be8568cf4'));
    }else{
      const pending={key:this.makeKey(),body:structuredClone(body)};
      try{this.storage.setItem(this.slot,JSON.stringify(pending));}
      catch{throw new Error(t('ui.8c447b9608bb'));}
      this.pending=pending;
    }
    try{
      const result=await post({...this.pending.body,idempotency_key:this.pending.key});
      this.clear();return result;
    }catch(e:any){
      // These responses reject the transaction. Network/5xx are ambiguous and keep the receipt.
      if([400,403,404,409].includes(e.status))this.clear();
      throw e;
    }
  }
  clear(){try{this.storage.removeItem(this.slot);this.pending=null;}catch{/* Keep replay safe if storage failed after success. */}}
}
