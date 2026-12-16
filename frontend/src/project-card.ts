import {t,brand} from './i18n/messages';
import {Component,Input,Output,EventEmitter,OnChanges,HostListener,inject,ChangeDetectorRef} from '@angular/core';
import {CommonModule} from '@angular/common';
import {FormsModule} from '@angular/forms';
import {HttpClient} from '@angular/common/http';
import {MatDialog} from '@angular/material/dialog';
import {firstValueFrom} from 'rxjs';
import {TextDialog} from './text-dialog';
type Row=Record<string,any>;

@Component({selector:'tms-project-card',standalone:true,imports:[CommonModule,FormsModule],templateUrl:'./project-card.html',styleUrls:['./project-card.css']})
export class ProjectCard implements OnChanges {
  readonly t=t;readonly brand=brand;
  @Input() project='';
  @Output() navigate=new EventEmitter<{view:string,folder?:string}>();
  @Output() renamed=new EventEmitter<string>();
  http=inject(HttpClient);cd=inject(ChangeDetectorRef);dialog=inject(MatDialog);
  data:Row|null=null;draft:Row|null=null;componentDraft:Row|null=null;baseline='';componentBaseline='';
  selected='';closed=new Set<string>();search='';error='';notice='';busy=false;loading=false;request=0;
  kinds:Row={documentation:t('ui.b123be6f8236'),requirements:t('ui.2de1635ea8ae'),tracker:t('ui.de4c6ffa4efa'),repository:t('ui.c42f84790750'),environment:t('ui.4a6b5ae0b0ef'),other:t('ui.001f75c6b3f4')};
  states:Row={not_checked:t('ui.7d690966a262'),queued:t('ui.b22a2454bd69'),ready:t('ui.32060a34f5be'),applied:t('ui.b73f31d20ac7'),failed:t('ui.bf22dfeeba8b')};
  get resources(){return this.draft?.['resources']||[];}
  ngOnChanges(){this.draft=null;this.componentDraft=null;this.data=null;this.selected='';this.closed.clear();void this.load();}
  async load(){const token=++this.request;this.loading=true;this.error='';try{const data=await firstValueFrom(this.http.get<Row>('/api/v1/projects/'+this.project+'/card/'));if(token!==this.request)return;this.data=data;if(!data['components'].some((c:Row)=>c['id']===this.selected))this.selected=data['components'][0]?.id||'';}catch(e:any){this.failure(e);}finally{if(token===this.request){this.loading=false;this.cd.markForCheck();}}}
  failure(e:any){this.error=e.status===409?t('ui.71abdfb163f3'):typeof e.error?.detail==='string'?e.error.detail:typeof e.error==='object'?JSON.stringify(e.error):e.message;}
  async save(action:()=>Promise<void>){this.busy=true;this.error='';this.notice='';try{await action();}catch(e){this.failure(e);}finally{this.busy=false;this.cd.markForCheck();}}
  dirty(){return !!(this.draft&&JSON.stringify(this.draft)!==this.baseline||this.componentDraft&&JSON.stringify(this.componentDraft)!==this.componentBaseline);}
  async canLeave(){if(this.busy)return false;if(!this.dirty())return true;const answer=await firstValueFrom(this.dialog.open(TextDialog,{width:'480px',data:{title:t('ui.35d1311de1eb'),message:t('ui.922d1ad733de'),field:false,confirm:t('ui.baff14214736'),cancel:t('ui.3a5acd0245fe')}}).afterClosed());return answer!==null&&answer!==undefined;}
  @HostListener('window:beforeunload',['$event']) beforeUnload(e:BeforeUnloadEvent){if(this.dirty()||this.busy){e.preventDefault();e.returnValue='';}}
  edit(){this.draft=structuredClone(this.data!['project']);this.draft!['run_policy']={components:[],required_fields:['ref'],defaults:{},...this.draft!['run_policy']};this.baseline=JSON.stringify(this.draft);}
  async cancel(){if(await this.canLeave()){this.draft=null;this.componentDraft=null;this.error='';this.cd.markForCheck();}}
  async refresh(){if(!await this.canLeave())return;this.draft=null;this.componentDraft=null;await this.load();}
  async saveProject(){const draft=this.draft;if(!draft)return;await this.save(async()=>{this.data=await firstValueFrom(this.http.put<Row>('/api/v1/projects/'+this.project+'/card/',draft));this.draft=null;this.renamed.emit(this.data!['project'].name);this.notice=t('ui.ece7ee86d485');});}
  passportFields:Row={ref:t('ui.a56007591c14'),sha:t('ui.0b028f2a1d2e'),digest:t('ui.6a9c23ec57ee'),evidence:t('ui.35ea59f487f2'),observed_at:t('ui.b7e50daf5ad8')};
  policyToggle(key:string,value:string,checked:boolean){const p=this.draft!['run_policy'];p[key]=checked?[...p[key],value]:p[key].filter((x:string)=>x!==value);if(key==='components'&&!checked)delete p.defaults[value];}
  setProjectVersion(id:string,field:string,value:string){const defaults=this.draft!['run_policy'].defaults;(defaults[id]??={})[field]=value;}
  addResource(){this.resources.push({kind:'documentation',title:'',url:''});}
  current(){return this.data?.['components'].find((c:Row)=>c['id']===this.selected);}
  trackComponent(_index:number,c:Row){return c['id'];}
  tree(){const rows:Row[]=[];const all:Row[]=this.data?.['components']||[];const query=this.search.trim().toLowerCase();const visible=new Set<string>();for(const c of all){if(!query||c['name'].toLowerCase().includes(query)||c['description'].toLowerCase().includes(query)){let row:Row|undefined=c;while(row&&!visible.has(row['id'])){visible.add(row['id']);row=all.find(p=>p['id']===row!['parent']);}}}const walk=(parent:string|null,depth:number)=>{for(const c of all.filter(c=>(c['parent']||null)===parent)){if(!visible.has(c['id']))continue;rows.push({...c,depth,children:all.some(x=>x['parent']===c['id'])});if(query||!this.closed.has(c['id']))walk(c['id'],depth+1);}};walk(null,0);return rows;}
  toggle(id:string){this.closed.has(id)?this.closed.delete(id):this.closed.add(id);}
  async select(id:string){if(!await this.canLeave())return;this.draft=null;this.componentDraft=null;this.selected=id;this.cd.markForCheck();}
  async editComponent(existing?:Row){if(!await this.canLeave())return;this.draft=null;this.componentDraft=existing?structuredClone(existing):{name:'',description:'',parent:this.selected||null,repository_url:'',evidence_url:'',services:[],code_paths:[],folders:[]};this.componentDraft!['services_text']=this.componentDraft!['services'].join('\n');this.componentDraft!['paths_text']=this.componentDraft!['code_paths'].join('\n');this.componentBaseline=JSON.stringify(this.componentDraft);this.cd.markForCheck();}
  lines(value:string){return value.split('\n').map(s=>s.trim()).filter(Boolean);}
  async saveComponent(){const d=this.componentDraft;if(!d)return;const payload={...d,project:this.project,services:this.lines(d['services_text']),code_paths:this.lines(d['paths_text'])};await this.save(async()=>{const result=await firstValueFrom(d['id']?this.http.patch<Row>('/api/v1/delivery-components/'+d['id']+'/',payload):this.http.post<Row>('/api/v1/delivery-components/',payload));this.componentDraft=null;this.selected=result['id'];this.closed.clear();await this.load();this.notice=t('ui.4cd4cf160b13');});}
  folderPath(id:string){let row=this.data?.['folders'].find((f:Row)=>f['id']===id);const names:string[]=[];const seen=new Set<string>();while(row&&!seen.has(row['id'])){seen.add(row['id']);names.unshift(row['name']);row=this.data?.['folders'].find((f:Row)=>f['id']===row['parent']);}return names.join(' / ');}
  linkedFolders(){return this.data?.['folders'].filter((f:Row)=>this.current()?.['folders'].includes(f['id']))||[];}
  folderToggle(id:string,checked:boolean){const list=this.componentDraft!['folders'];this.componentDraft!['folders']=checked?[...list,id]:list.filter((x:string)=>x!==id);}
  async open(view:string,folder?:string){if(await this.canLeave()){this.draft=null;this.componentDraft=null;this.navigate.emit({view,folder});}}
}
