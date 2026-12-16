import {Assistant} from './assistant';
import {t,brand,initializePresentation} from './i18n/messages';
import {Component,ChangeDetectorRef,inject,HostListener,TemplateRef,ViewChild} from '@angular/core';
import {bootstrapApplication} from '@angular/platform-browser';
import {CommonModule} from '@angular/common';
import {FormsModule} from '@angular/forms';
import {HttpClient,provideHttpClient,withXsrfConfiguration} from '@angular/common/http';
import {firstValueFrom} from 'rxjs';
import {MatButtonModule} from '@angular/material/button';
import {MatInputModule} from '@angular/material/input';
import {MatFormFieldModule} from '@angular/material/form-field';
import {MatSelectModule} from '@angular/material/select';
import {MatCheckboxModule} from '@angular/material/checkbox';
import {MatProgressBarModule} from '@angular/material/progress-bar';
import {MatDialog,MatDialogModule,MatDialogRef} from '@angular/material/dialog';
import {TextDialog,TextDialogData} from './text-dialog';
import {VersionHistory} from './version-history';
import {ProjectCard} from './project-card';
import {RunPassportDialog} from './run-passport-dialog';
import {PendingRunStart} from './run-start';
import {RecoveryStore,RecoveryEntry} from './recovery';
import {subtree,numberOf,relocate,moveSibling,changeDepth} from './scenario';

type Row=Record<string,any>;
@Component({selector:'tms-root',standalone:true,imports:[CommonModule,FormsModule,MatButtonModule,MatInputModule,MatFormFieldModule,MatSelectModule,MatCheckboxModule,MatProgressBarModule,MatDialogModule,VersionHistory,ProjectCard,Assistant],templateUrl:'./app.html'})
class App {
  readonly t=t;readonly brand=brand;
  @ViewChild(ProjectCard) projectCard?:ProjectCard;
  renameProject(name:string){const p=this.projects.find(p=>p['id']===this.project);if(p)p['name']=name;this.projectName=name;}
  async projectNavigate(target:{view:string,folder?:string}){this.filterComponent=target.folder||'';if(target.view==='library'){this.libraryMode='components';this.filterTask='';this.search='';this.filterState='';this.filterTag='';this.filterAutomation='';this.versionsOffset=0;}await this.go(target.view);}
  projectTemplate:Row|null=null;defaultCaseTemplate:Row={modules:[],revision:0};templateDraft:Row[]=[];templateBaseline='';templateOwner=false;templateSelected='description';templateLoading=false;
  comments:Row[]=[];commentsNext:number|null=null;commentText='';commentVersion='';
  templateDirty(){return JSON.stringify(this.templateDraft)!==this.templateBaseline;}
  async loadTemplate(){const project=this.project;this.templateLoading=true;try{const r=await this.get('projects/'+project+'/case-template/');if(project!==this.project)return;this.projectTemplate=r.template;this.defaultCaseTemplate=r.defaults;this.templateOwner=r.can_edit;this.templateDraft=structuredClone(r.template.modules);this.templateBaseline=JSON.stringify(this.templateDraft);}finally{this.templateLoading=false;}}
  templateConfig(){return this.templateDraft.map(m=>({id:m['id'],enabled:m['enabled'],required:m['required']}));}
  moveModule(index:number,delta:number){const target=index+delta;if(target<0||target>=this.templateDraft.length)return;[this.templateDraft[index],this.templateDraft[target]]=[this.templateDraft[target],this.templateDraft[index]];}
  toggleModule(m:Row){if(!m['enabled'])m['required']=false;}
  selectedModule(){return this.templateDraft.find(m=>m['id']===this.templateSelected)||this.templateDraft[0];}
  enabledModules(){return this.templateDraft.filter(m=>m['enabled']);}
  async saveTemplate(){await this.perform(async()=>{const r=await firstValueFrom(this.http.put<any>('/api/v1/projects/'+this.project+'/case-template/',{revision:this.projectTemplate?.['revision'],modules:this.templateConfig()}));this.projectTemplate=r.template;this.templateDraft=structuredClone(r.template.modules);this.templateBaseline=JSON.stringify(this.templateDraft);this.notice=t('ui.2d007581465f');});}
  async refreshTemplate(){if(this.templateDirty()){const ok=await this.ask({title:t('ui.d7ed7790c6f0'),message:t('ui.ec1f356cea1f'),field:false,confirm:t('ui.9053d64435f1'),cancel:t('ui.ae2d6ab22996')});if(ok===null)return;}await this.perform(()=>this.loadTemplate());}
  async resetTemplate(){const ok=await this.ask({title:t('ui.0688192e8277'),message:t('ui.976d3740980b'),field:false,confirm:t('ui.8da1c7efb2cf')});if(ok!==null)this.templateDraft=structuredClone(this.defaultCaseTemplate['modules']);}
  caseTemplate(){return this.draft['template_snapshot']?.modules?.length?this.draft['template_snapshot']:this.defaultCaseTemplate;}
  caseModules(){return (this.caseTemplate()['modules']||[]).filter((m:Row)=>m['enabled']);}
  visibleCaseModules(){return this.caseModules().filter((m:Row)=>this.caseEditing||m['required']||m['kind']==='steps'||m['kind']==='comments'||this.moduleHasContent(m));}
  executionKind(v:Row){return v['execution_kind']||(v['state']==='catalog'?'auto':v['automation_state']&&v['automation_state']!=='manual'?'linked':'manual');}
  executionLabel(v:Row){return ({auto:t('ui.eca7c7216380'),linked:t('ui.2492ec78ae76'),manual:t('ui.2a3fe0963579')} as Row)[this.executionKind(v)];}
  automationInfo(){return this.draft['automation_info']||this.draft['payload']?.automation||{};}
  discoveryLabel(){return ({collection:t('ui.3cdbd59470a5'),static:t('ui.07106855ee9c')} as Row)[this.automationInfo()['discovery']]||t('ui.1117c0696780');}
  sourceLink(value:any){return typeof value==='string'&&/^https?:\/\//i.test(value)?value:null;}
  librarySummary(v:Row){return this.executionKind(v)==='auto'?(v['automation_info']?.path||v['payload']?.automation?.path||t('ui.aca808fc2929')):this.scenarioSummary(v['payload']?.steps||[]);}
  hiddenModules(){return (this.caseTemplate()['modules']||[]).filter((m:Row)=>!m['enabled']&&((m['fields']||[]).some((f:Row)=>this.draft['payload'][f['key']])||(m['kind']==='links'&&this.draft['payload'].links?.length)));}
  moduleHasContent(m:Row){return m['kind']==='links'?!!this.draft['payload'].links?.length:m['kind']!=='text'||(m['fields']||[]).some((f:Row)=>this.draft['payload'][f['key']]?.trim());}
  async adoptTemplate(){await this.perform(async()=>{const r=await this.get('projects/'+this.project+'/case-template/');this.projectTemplate=r.template;this.draft['template_snapshot']=structuredClone(r.template);this.draft['template_revision']=r.template.revision;this.draft['adopt_template']=true;this.notice=t('ui.8de4a2347e6b');});}
  async loadComments(more=false){if(!this.draft['id'])return;const id=this.draft['id'];const r=await this.get('versions/'+id+'/comments/'+(more?'?offset='+this.commentsNext:''));if(this.draft['id']!==id)return;this.comments=more?[...this.comments,...r.results]:r.results;this.commentsNext=r.next_offset;}
  commentKey(id:string){return 'atlas-comment:'+this.user?.['id']+':'+id;}
  persistComment(){if(!this.commentVersion)return;try{if(this.commentText)localStorage.setItem(this.commentKey(this.commentVersion),this.commentText);else localStorage.removeItem(this.commentKey(this.commentVersion));}catch{this.recoveryError=t('ui.0d8666e06788');}}
  async initComments(){this.persistComment();this.commentVersion=this.draft['id']||'';this.comments=[];this.commentsNext=null;this.commentText='';if(!this.commentVersion)return;try{this.commentText=localStorage.getItem(this.commentKey(this.commentVersion))||'';}catch{}await this.loadComments();}
  async postComment(){const id=this.draft['id'];const text=this.commentText;await this.perform(async()=>{await this.post('versions/'+id+'/comments/',{text});if(this.draft['id']!==id)return;this.commentText='';this.persistComment();await this.loadComments();this.notice=t('ui.9ad87ef46177');});}

  buildId=document.querySelector('meta[name="tms-build"]')?.getAttribute('content')||'legacy';availableBuild='';updatingApp=false;versionTimer:any;
  async checkAppVersion(){try{const response=await fetch('/build.json',{cache:'no-store'});if(!response.ok)return;const build=await response.json();if(/^[a-f0-9]{12}$/.test(build.id))this.availableBuild=build.id===this.buildId?'':build.id;}catch{/* Offline editing must remain available. */}this.cd.markForCheck();}
  @HostListener('window:focus') @HostListener('document:visibilitychange') checkVisibleVersion(){if(document.visibilityState==='visible')void this.checkAppVersion();}
  async updateApp(){if(this.updatingApp||this.busy)return;this.updatingApp=true;try{this.persistWorkspace();await this.flushSteps();this.persistWorkspace();if(this.recoveryError){this.error=this.recoveryError;return;}const target=new URL(location.href);target.searchParams.set('app',this.availableBuild||this.buildId);location.assign(target.href);}finally{this.updatingApp=false;}}
  ngOnDestroy(){clearInterval(this.versionTimer);clearTimeout(this.excelTimer);}
  recoveryEntries:RecoveryEntry[]=[];recoveryError='';caseRecoveryId='';caseProject='';caseSaveState='';restoringWorkspace=false;runFormOpen=false;
  recoveryStore(){return new RecoveryStore(localStorage,String(this.user?.['id']||this.user?.['username']));}
  async leaveRunLocally(){if(this.saveTimer)clearTimeout(this.saveTimer);await this.saveChain;this.persistExecution();if(this.recoveryError){this.error=this.recoveryError;return;}this.pending.clear();this.stepDecisions={};this.execution=null;this.currentRun=null;this.view='runs';await this.perform(()=>this.loadView());this.notice=t('ui.bd43a16412ab');}
  refreshRecovery(){if(!this.user)return;try{this.recoveryEntries=this.recoveryStore().entries().filter(e=>this.projects.some(p=>p['id']===e.project));}catch{this.recoveryError=t('ui.dfcf5cd489c7');}}
  saveRecovery(entry:Omit<RecoveryEntry,'updated'>){try{const saved=this.recoveryStore().put(entry);this.recoveryError='';this.refreshRecovery();return saved;}catch{this.recoveryError=t('ui.b74952dc1888');return null;}}
  removeRecovery(id:string){try{this.recoveryStore().remove(id);this.refreshRecovery();}catch{this.recoveryError=t('ui.db6474df7be6');}}
  recoveryActive(entry:RecoveryEntry){return entry.kind==='case'&&this.caseEditing&&this.caseRecoveryId===entry.id||entry.kind==='execution'&&this.execution?.['id']===entry.data.execution||entry.project===this.project&&(entry.kind==='suite'&&this.view==='suites'&&this.suiteEditor||entry.kind==='run-form'&&(this.view==='runs'&&this.runFormOpen||this.view==='suites'&&this.suiteLaunch));}
  downloadRecovery(entry:RecoveryEntry){const url=URL.createObjectURL(new Blob([JSON.stringify(entry,null,2)],{type:'application/json;charset=utf-8'}));const a=document.createElement('a');a.href=url;a.download='ocean-local-copy.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
  async discardRecovery(entry:RecoveryEntry){if(this.busy||this.recoveryActive(entry))return;const before=JSON.stringify(this.recoveryStore().get(entry.id));const answer=await this.ask({title:t('ui.9bf6f0d12a7c'),message:'«'+entry.title+t('ui.da971b62a37f'),field:false,confirm:t('ui.7cb8107bfe72'),cancel:t('ui.97b65905439a')});if(answer===null)return;if(before!==JSON.stringify(this.recoveryStore().get(entry.id))){this.notice=t('ui.bba222f34042');this.refreshRecovery();return;}this.removeRecovery(entry.id);this.notice=t('ui.c8b7e10a36ed');this.cd.markForCheck();}
  persistCase(){if(!this.user||!this.editor||!this.caseEditing||JSON.stringify(this.draft)===this.caseBaseline)return true;this.caseRecoveryId ||= 'case:'+(this.draft['id']||this.uuid());const saved=this.saveRecovery({id:this.caseRecoveryId,project:this.caseProject||this.project,kind:'case',title:this.draft['title']||t('ui.da5707fe2033'),data:{draft:this.draft,baseline:this.caseBaseline}});if(saved)this.caseSaveState=t('ui.e6f6aa12e27d');return !!saved;}
  persistExecution(){if(!this.user||!this.execution||!this.currentRun||!this.runEditable())return;const ex=this.execution;const pending:Row={};for(const item of this.pending.values())if(item.ex['id']===ex['id'])pending[item.step['id']]=structuredClone(ex['results'][item.step['id']]);for(const sid of Object.keys(this.stepDecisions))pending[sid]=structuredClone(ex['results'][sid]||{status:'NOT_RUN',actual:''});const id='execution:'+ex['id'];if(!Object.keys(pending).length){this.removeRecovery(id);return;}this.saveRecovery({id,project:this.currentRun['project'],kind:'execution',title:this.currentRun['name']+' / '+ex['snapshot'].title,data:{run:ex['run'],execution:ex['id'],revision:ex['revision'],reset_generation:ex['reset_generation']||0,pending,decisions:this.stepDecisions}});}
  persistRunForm(){if(!this.user||!(this.view==='runs'||this.view==='suites'&&this.suiteLaunch)||(this.view==='runs'&&this.currentRun)||!this.project)return;const empty={name:'',suite:'',release:'',assignee:'',environment:'',parameters:'[{}]'};if(JSON.stringify(this.runDraft)===JSON.stringify(empty))return;this.saveRecovery({id:'run-form:'+this.project,project:this.project,kind:'run-form',title:this.runDraft['name']||t('ui.678a28acde15'),data:this.runDraft});}
  persistWorkspace(){if(!this.user||!this.ready||this.restoringWorkspace||this.projectLoading)return;this.persistComment();this.persistCase();this.persistRunForm();this.persistSuiteForm();this.persistExecution();if(this.caseEditing)this.rememberLocation();}
  @HostListener('document:input') @HostListener('document:change') @HostListener('document:click') @HostListener('document:keyup') captureWorkspace(){queueMicrotask(()=>{this.persistWorkspace();this.cd.markForCheck();});}
  @HostListener('window:pagehide') checkpoint(){this.persistWorkspace();}
  navigationPending=false;queuedRoute='';
  @HostListener('window:hashchange') async routeChanged(){
    if(!this.ready||!this.user)return;
    if(this.restoringWorkspace){this.queuedRoute=location.hash;return;}
    const target=location.hash;this.restoringWorkspace=true;this.navigationPending=false;this.caseRequest++;this.listRequest++;
    try{if(!await this.canLeaveCase()||!await this.flushSteps())return;this.caseEditing=false;await this.perform(()=>this.resumeWorkspace(target));}
    finally{
      this.restoringWorkspace=false;this.navigationPending=false;
      const next=this.queuedRoute;this.queuedRoute='';
      // Back/Forward may happen while an earlier route is still fetching. Never
      // replace the newer history entry with that earlier route's stale state.
      if((next&&next!==target)||location.hash!==target)void this.routeChanged();else this.rememberLocation();
      this.cd.markForCheck();
    }
  }
  rememberLocation(){
    if(!this.user||!this.ready||this.restoringWorkspace||this.projectLoading)return;
    const p=new URLSearchParams({project:this.project,view:this.view});
    if(this.view==='dashboard')p.set('scope',this.dashboardScope);
    if(this.view==='library'){
      p.set('mode',this.libraryMode);p.set('size',String(this.pageSize));p.set('offset',String(this.versionsOffset));p.set('show_auto',this.showAutoTests?'1':'0');
      for(const [key,value] of Object.entries({component:this.filterComponent,task:this.filterTask,search:this.search,state:this.filterState,tag:this.filterTag,automation:this.filterAutomation}))if(value)p.set(key,value);
      if(this.editor){if(this.draft['id'])p.set('case',this.draft['id']);if(this.caseEditing&&this.caseRecoveryId)p.set('draft',this.caseRecoveryId);}
    }
    if(this.view==='runs'&&this.currentRun){p.set('run',this.currentRun['id']);if(this.execution)p.set('execution',this.execution['id']);}
    const url=location.pathname+location.search+'#'+p.toString();
    if(location.hash!=='#'+p.toString()){if(this.navigationPending)history.pushState(null,'',url);else history.replaceState(null,'',url);}
    this.navigationPending=false;
  }
  async resumeWorkspace(route=location.hash){
    this.refreshRecovery();const p=new URLSearchParams(route.slice(1));if(!p.get('project')||!this.projects.some(v=>v['id']===p.get('project')))return;
    const wasRestoring=this.restoringWorkspace;this.restoringWorkspace=true;
    try{
      if(this.project!==p.get('project'))this.resetExplorer();this.project=p.get('project')!;
      this.dashboardScope=p.get('scope')==='all'?'all':'project';this.view=['library','runs','dashboard','projects','suites','analytics','integrations','team','profile','templates','automation','campaigns','components','project-card','assistant'].includes(p.get('view')||'')?p.get('view')!:'dashboard';
      if(this.view==='library'){
        this.libraryMode=['all','tasks','components'].includes(p.get('mode')||'')?p.get('mode')!:'components';
        this.pageSize=[25,50,100].includes(Number(p.get('size')))?Number(p.get('size')):50;
        const offset=Number(p.get('offset'));this.versionsOffset=Number.isSafeInteger(offset)&&offset>0?offset:0;
        this.filterComponent=p.get('component')||'';this.filterTask=p.get('task')||'';this.search=p.get('search')||'';this.filterState=p.get('state')||'';this.filterTag=p.get('tag')||'';this.filterAutomation=p.get('automation')||'';
        if(p.has('show_auto')){this.showAutoTests=p.get('show_auto')!=='0';this.saveLibraryPreference();}
      }
      await this.loadProject();
      if(this.filterComponent){let c=this.components.find(c=>c['id']===this.filterComponent);let n=0;while(c?.['parent']&&n++<100){this.expanded.add(c['parent']);c=this.components.find(v=>v['id']===c!['parent']);}}
      if(p.has('draft')){const local=this.recoveryStore().get(p.get('draft')!);if(local&&local.project===this.project){await this.restoreRecovery(local);return;}}
      if(this.view==='library'&&p.has('case'))await this.openCase({id:p.get('case')});
      else if(this.view==='library'&&p.has('case_id')){const matches=await this.rows('versions/'+this.q()+'&case='+encodeURIComponent(p.get('case_id')!)+'&latest=1&archived=1');if(!matches.length)throw Error(t('ui.0840024dc815'));await this.openCase(matches[0]);}
      else if(this.view==='library')this.panelScroll(this.listScroll);
      if(this.view==='runs'&&p.has('run')){const run=await this.get('runs/'+p.get('run')+'/');if(run.project!==this.project)throw Error(t('ui.4d797e197eea'));await this.openRunData(run,p.get('execution')||'');}
    }finally{this.restoringWorkspace=wasRestoring;}
  }
  async restoreRecovery(entry:RecoveryEntry){if(!await this.canLeaveCase()||!await this.flushSteps())return;await this.perform(async()=>{this.caseEditing=false;this.project=entry.project;this.resetExplorer();this.view=entry.kind==='suite'?'suites':entry.kind==='case'?'library':'runs';await this.loadProject();if(entry.kind==='case'){const draft=structuredClone(entry.data.draft);if(draft.id){const current=await this.get('versions/'+draft.id+'/');if(current.state!=='draft'){this.error=t('ui.879921f3827f');return;}if(current.revision!==draft.revision)this.error=t('ui.6cc3ce61a517');}this.editor=draft;this.draft=draft;this.caseBaseline=entry.data.baseline;this.caseProject=entry.project;this.caseRecoveryId=entry.id;this.caseEditing=true;this.caseTab='scenario';this.expandSteps(draft.payload.steps,true);this.caseSaveState=t('ui.07e9f2c8f770');}else if(entry.kind==='suite'){this.suiteDraft=structuredClone(entry.data.draft);this.suiteMode=entry.data.mode;this.suiteEditor=true;this.planningTab='suites';this.suitePickerSearch='';await this.previewSuiteDraft();}else if(entry.kind==='run-form'){this.runDraft=structuredClone(entry.data);this.runFormOpen=true;}else{await this.openRunData(await this.get('runs/'+entry.data.run+'/'),entry.data.execution);}});this.rememberLocation();}
  restoreExecution(){if(!this.execution)return;const ex=this.execution;const saved=this.recoveryStore().get('execution:'+ex['id']);if(!saved)return;if((saved.data.reset_generation||0)!==(ex['reset_generation']||0)){this.removeRecovery(saved.id);this.notice=t('ui.39437216a16a');return;}if(!this.runEditable()){this.error=t('ui.301d4045af90');return;}const data=saved.data;const decisions=data.decisions||{};let changed=false;for(const [sid,value] of Object.entries(data.pending) as [string,Row][]){const step=ex['snapshot'].steps.find((s:Row)=>s['id']===sid);if(!step)continue;const server=ex['results'][sid]||{status:'NOT_RUN',actual:''};const same=server.status===value.status&&server.actual===value.actual&&JSON.stringify(server.links||[])===JSON.stringify(value.links||[]);if(!same){ex['results'][sid]=value;this.pending.set(ex['id']+':'+sid,{ex,step});changed=true;}if(decisions[sid])this.stepDecisions[sid]=decisions[sid];this.noteSteps.add(sid);this.openSteps.add(sid);}if(changed&&data.revision!==ex['revision']){ex['revision']=data.revision;this.error=t('ui.ff243cc329ae');}this.saveState=changed?t('ui.275501f06111'):Object.keys(this.stepDecisions).length?t('ui.efdc70d7bf95'):t('ui.53e372b0ec24');this.persistExecution();}
  http=inject(HttpClient);cd=inject(ChangeDetectorRef);dialogs=inject(MatDialog);
  finishingRun=false;completionReasons:Row={};
  async ask(data:TextDialogData):Promise<string|null>{return (await firstValueFrom(this.dialogs.open(TextDialog,{data,width:'540px',maxWidth:'calc(100vw - 32px)',panelClass:'tms-dialog',autoFocus:'first-tabbable',restoreFocus:true}).afterClosed()))??null;}
  async previewQaDraft(kind:string){if(!this.execution||!await this.flushSteps())return;await this.perform(async()=>{const draft=await this.get('executions/'+this.execution!['id']+'/qa-draft/?kind='+kind);await this.ask({title:kind==='defect'?t('ui.207aa68d080a'):t('ui.a3993d153324'),message:t('ui.f0c4f5e77ee7'),label:t('ui.000e138481f4'),value:draft.text,maxLength:200000,confirm:t('ui.ef05d57959cf'),cancel:t('ui.a7a4033657e8')});});}

  user:Row|null=null;ready=false;busy=false;error='';notice='';
  username=this.readReviewTarget()?.['username']||'';password='';email='';resetPassword='';
  projects:Row[]=[];project='';view='dashboard';projectName='';
  dashboardScope='project';dashboardLoading=false;dashboardReady=false;dashboardRequest=0;
  async changeDashboardScope(scope:string){this.dashboardScope=scope;await this.perform(()=>this.loadDashboard());}
  async loadDashboard(){const ticket=++this.dashboardRequest;this.dashboardLoading=true;this.dashboardReady=false;const scope=this.view==='projects'?'all':this.dashboardScope;try{const data=await this.get('dashboard/'+(scope==='project'&&this.project?'?project='+this.project:''));if(ticket===this.dashboardRequest){this.dashboard=data;this.dashboardReady=true;}}finally{if(ticket===this.dashboardRequest)this.dashboardLoading=false;}}
  async openProjectDashboard(id:string){const p=this.projects.find(p=>p['id']===id);if(!p)return;await this.enterProject(p);}
  dashboardPercent(p:Row,status:string){return 100*(p['results']?.[status]||0)/(p['result_count']||1);}
  dashboard:Row={projects:[],runs:[],results:{}};catalog:Row={components:[],tasks:[],total:0};libraryMode='components';filterTask='';order='title';treeSearch='';expanded=new Set<string>();openSteps=new Set<string>();folderForm=false;folderName='';folderParent='';
  runsNext:string|null=null;executionsNext:string|null=null;executionsCount=0;
  executionSearch='';executionFilter='';
  executionsFilteredCount=0;executionsLoading=false;executionListError='';executionListRequest=0;executionSearchTimer:any;executionSummary:Row={total:0,statuses:{},unchecked:0};executionSummaryRequest=0;nextExecutionLoading=false;
  runnerPicker:MatDialogRef<any>|null=null;runnerPickerBusy=false;runnerPickerError='';runnerPickerScroll=new Map<string,number>();runnerPickerPositioned=false;executionNavigationRequest=0;
  markedExecutionSteps(ex:Row){return (ex['snapshot']?.steps||[]).filter((step:Row)=>(ex['results']?.[step['id']]?.status||'NOT_RUN')!=='NOT_RUN').length;}
  rememberRunnerPickerScroll(value:number){if(this.currentRun&&this.runnerPickerPositioned)this.runnerPickerScroll.set(this.currentRun['id'],value);}
  openRunnerPicker(template:TemplateRef<any>){
    if(this.runnerPicker||!this.currentRun)return;
    const runId=this.currentRun['id'],previous=this.runnerPickerScroll.get(runId);this.runnerPickerError='';this.runnerPickerPositioned=false;
    const ref=this.dialogs.open(template,{width:'1120px',maxWidth:'96vw',maxHeight:'92dvh',panelClass:'runner-picker-dialog',autoFocus:false,restoreFocus:true,ariaLabel:t('ui.3766bcb63064')});
    this.runnerPicker=ref;
    ref.afterOpened().subscribe(()=>requestAnimationFrame(()=>{
      if(this.runnerPicker!==ref)return;
      document.getElementById('runner-picker-search')?.focus({preventScroll:true});
      requestAnimationFrame(()=>{
        if(this.runnerPicker!==ref)return;
        const list=document.getElementById('runner-picker-list');if(!list)return;
        if(previous!==undefined)list.scrollTop=previous;
        else{const selected=list.querySelector<HTMLElement>('[aria-current="true"]');if(selected){const row=selected.getBoundingClientRect(),viewport=list.getBoundingClientRect();list.scrollTop+=row.top-viewport.top-(list.clientHeight-row.height)/2;}}
        this.runnerPickerScroll.set(runId,list.scrollTop);this.runnerPickerPositioned=true;this.cd.markForCheck();
      });
    }));
    ref.afterClosed().subscribe((selected)=>{if(this.runnerPicker===ref)this.runnerPicker=null;this.cd.markForCheck();if(selected)this.revealExecution(true);});
  }
  async chooseRunnerExecution(ex:Row){
    if(this.runnerPickerBusy||this.executionsLoading||!this.runnerPicker)return;
    const ref=this.runnerPicker;this.runnerPickerBusy=true;this.runnerPickerError='';ref.disableClose=true;
    try{if(await this.openExecution(ex)){this.runnerPickerPositioned=false;this.runnerPickerScroll.delete(this.currentRun!['id']);ref.close(true);}else this.runnerPickerError=this.error||t('ui.ccb9bf4a85ab');}
    finally{this.runnerPickerBusy=false;ref.disableClose=false;this.cd.markForCheck();}
  }
  revealExecution(focus=false){
    const id=this.execution?.['id'];this.cd.markForCheck();
    requestAnimationFrame(()=>{
      if(this.execution?.['id']!==id)return;
      const list=document.querySelector<HTMLElement>('.execution-nav-list');
      const row=list?.querySelector<HTMLElement>('[aria-current="true"]');
      if(list&&row){const a=row.getBoundingClientRect(),b=list.getBoundingClientRect();if(a.top<b.top||a.bottom>b.bottom)list.scrollTop+=a.top-b.top-(list.clientHeight-a.height)/2;}
      if(focus){const heading=document.getElementById('runner-current-heading');if(heading){heading.focus({preventScroll:true});const r=heading.getBoundingClientRect();if(r.top<0||r.bottom>window.innerHeight)heading.scrollIntoView({block:'start',behavior:'instant'});}}
    });
  }
  hasUncheckedSteps(ex:Row){return (ex['snapshot']?.steps||[]).some((step:Row)=>(ex['results']?.[step['id']]?.status||'NOT_RUN')==='NOT_RUN');}
  visibleExecutions(){return this.executions;}
  selectedExecutionHidden(){return !!this.execution&&!this.visibleExecutions().some(ex=>ex['id']===this.execution!['id']);}
  changeExecutionSearch(){clearTimeout(this.executionSearchTimer);this.executionListRequest++;this.executionsLoading=true;this.executionSearchTimer=setTimeout(()=>void this.refreshExecutionList(),200);}
  async changeExecutionFilter(){clearTimeout(this.executionSearchTimer);await this.refreshExecutionList();}
  async refreshExecutionList(){
    if(!this.currentRun)return;
    const runId=this.currentRun['id'],request=++this.executionListRequest;
    const query=new URLSearchParams({run:runId,limit:'100',search:this.executionSearch.trim(),status:this.executionFilter});
    this.executionsLoading=true;this.executionListError='';this.cd.markForCheck();
    try{const data=await this.get('executions/?'+query);if(request!==this.executionListRequest||this.currentRun?.['id']!==runId)return;this.executions=data.results;this.executionsNext=data.next;this.executionsFilteredCount=data.count;this.revealExecution();}
    catch(e:any){if(request===this.executionListRequest&&this.currentRun?.['id']===runId)this.executionListError=e.error?.detail||t('ui.9a40a46fe8c9');}
    finally{if(request===this.executionListRequest){this.executionsLoading=false;this.cd.markForCheck();}}
  }
  async refreshExecutionSummary(){
    if(!this.currentRun)return;const runId=this.currentRun['id'],request=++this.executionSummaryRequest;
    try{const data=await this.get('executions/summary/?run='+runId);if(request!==this.executionSummaryRequest||this.currentRun?.['id']!==runId)return;this.executionSummary=data;this.executionsCount=data.total;}
    catch{if(request===this.executionSummaryRequest&&this.currentRun?.['id']===runId)this.executionListError=t('ui.df74c9c20471');}
    finally{this.cd.markForCheck();}
  }
  async openNextUnchecked(){
    if(!this.execution||this.nextExecutionLoading||!await this.flushSteps())return;
    this.nextExecutionLoading=true;const current=this.execution,runId=this.currentRun?.['id'];
    try{await this.perform(async()=>{const next=await this.get('executions/'+current['id']+'/next-unchecked/');if(this.currentRun?.['id']!==runId||this.execution?.['id']!==current['id'])return;if(next.execution)await this.openExecution(next.execution);else this.notice=t('ui.bccd33d46480');});}
    finally{this.nextExecutionLoading=false;this.cd.markForCheck();}
  }
  components:Row[]=[];versions:Row[]=[];runs:Row[]=[];suites:Row[]=[];members:Row[]=[];releases:Row[]=[];environments:Row[]=[];shared:Row[]=[];
  notifications:Row[]=[];credentials:Row[]=[];connections:Row[]=[];imports:Row[]=[];users:Row[]=[];
  stats:Row={};matrix:Row[]=[];matrixOffset=0;matrixCount=0;statsFilters:Row={};search='';filterComponent='';filterState='';versionsOffset=0;versionsCount=0;
  editor:Row|null=null;attachments:Row[]=[];history:Row[]=[];
  trackId(_index:number,item:Row){return item['id'];}
  exampleProject(){return this.projects.find(p=>p['key']==='PLAY');}
  async openExamples(){const p=this.exampleProject();if(p){await this.enterProject(p);await this.go('library');}}
  ownRevision(){return this.draft['author']===this.user?.['id']||(this.draft['contributors']||[]).includes(this.user?.['id']);}
  pendingReview:Row|null=this.readReviewTarget();
  readReviewTarget(){try{return JSON.parse(sessionStorage.getItem('tms-review-return')||'null');}catch{return null;}}
  caseRole(){return this.user?.['admin']?'owner':this.members.find(m=>m['user_id']===this.user?.['id'])?.['role'];}
  canReview(){return !this.ownRevision()&&['owner','editor'].includes(this.caseRole());}
  reviewCandidates(){return this.members.filter(m=>['owner','editor'].includes(m['role'])&&m['user_id']!==this.draft['author']&&!(this.draft['contributors']||[]).includes(m['user_id']));}
  reviewerNames(){return this.reviewCandidates().map(m=>m['user__username']).join(', ');}
  async switchForReview(){
    const target={project:this.project,version:this.draft['id'],key:this.draft['key'],username:this.reviewCandidates()[0]?.['user__username']||''};
    await this.signOut();if(this.user)return;
    this.pendingReview=target;sessionStorage.setItem('tms-review-return',JSON.stringify(target));this.username=target.username;this.password='';this.notice='';
  }
  cancelReviewReturn(){sessionStorage.removeItem('tms-review-return');this.pendingReview=null;this.username='';}
  async resumeReview(){
    const target=this.pendingReview;if(!target)return;
    if(!this.projects.some(p=>p['id']===target['project'])){this.notice=t('ui.cb3cb1089720')+target['key']+t('ui.07c4102b957f');return;}
    this.project=target['project'];this.resetExplorer();this.view='library';await this.loadProject();await this.openCase({id:target['version']});
    if(this.editor?.['id']===target['version']){this.pendingReview=null;sessionStorage.removeItem('tms-review-return');}
  }


  projectLoading=false;listScroll=0;caseRequest=0;listRequest=0;versionsLoading=false;dragStep='';stepDecisions:Row={};noteSteps=new Set<string>();
  panelScroll(top:number){requestAnimationFrame(()=>{const panel=document.querySelector('.explorer-content');if(panel)panel.scrollTop=top;});}
  scenarioNumber(step:Row,steps:Row[]){return numberOf(steps,step);}
  plural(n:number,one:string,two:string,many:string){return n+' '+(n%100>=11&&n%100<=14?many:n%10===1?one:n%10>=2&&n%10<=4?two:many);}
  scenarioSummary(steps:Row[]){const checks=steps.filter(s=>s['kind']==='expected').length;return this.plural(steps.length-checks,t('ui.7b5a510cc0d3'),t('ui.4fa5f41732b5'),t('ui.45bca79036fe'))+(checks?' · '+this.plural(checks,t('ui.dbdd1f31e722'),t('ui.0a3e4cc7789b'),t('ui.e384616c513b')):'');}
  focusScenario(id:string){this.activeStep=id;requestAnimationFrame(()=>document.querySelector<HTMLTextAreaElement>('[data-edit-step="'+id+'"]')?.focus({preventScroll:true}));}
  insertScenario(anchor:Row|null=null,relation='after'){
    const steps=this.draft['payload'].steps;let parent=null,kind='action',index=steps.length;
    if(anchor){if(relation==='child'||relation==='expected'){if(anchor['kind']==='expected')return;parent=anchor['id'];kind=relation==='expected'?'expected':'action';}else{parent=anchor['parent_id']||null;kind=anchor['kind']==='expected'?'expected':'action';}index=Math.max(...subtree(steps,anchor['id']).map(s=>steps.indexOf(s)))+1;this.openSteps.add(anchor['id']);}
    const step={id:this.uuid(),parent_id:parent,kind,action:'',expected:'',required:true};steps.splice(index,0,step);this.openSteps.add(step.id);this.focusScenario(step.id);
  }
  nestStep(step:Row,inward:boolean){this.draft['payload'].steps=changeDepth(this.draft['payload'].steps,step['id'],inward);if(step['parent_id'])this.openSteps.add(step['parent_id']);this.focusScenario(step['id']);}
  moveScenario(step:Row,delta:number){this.draft['payload'].steps=moveSibling(this.draft['payload'].steps,step['id'],delta);this.focusScenario(step['id']);}
  scenarioKey(event:KeyboardEvent,step:Row){if(event.key==='Enter'&&!event.shiftKey){event.preventDefault();this.insertScenario(step,event.ctrlKey||event.altKey?'expected':'after');}else if(event.key==='Tab'){event.preventDefault();this.nestStep(step,!event.shiftKey);}else if(event.altKey&&['ArrowUp','ArrowDown'].includes(event.key)){event.preventDefault();this.moveScenario(step,event.key==='ArrowUp'?-1:1);}}
  startStepDrag(event:DragEvent,step:Row){this.dragStep=step['id'];event.dataTransfer?.setData('text/plain',step['id']);if(event.dataTransfer)event.dataTransfer.effectAllowed='move';}
  dropStep(event:DragEvent,target:Row,inside=false){event.preventDefault();event.stopPropagation();if(!this.dragStep)return;this.draft['payload'].steps=relocate(this.draft['payload'].steps,this.dragStep,target['id'],inside);if(inside)this.openSteps.add(target['id']);this.dragStep='';}
  splitExpected(step:Row){const expected=step['expected'];if(!expected)return;this.insertScenario(step,'expected');const created=this.draft['payload'].steps.find((s:Row)=>s['id']===this.activeStep);created.action=expected;step['kind']='action';step['expected']='';}
  startingRun=false;
  async createManualRun(data:Row,path='runs/'):Promise<Row|null>{
    if(this.startingRun)return null;this.startingRun=true;
    const project=this.project;
    try{
      const pending=new PendingRunStart(sessionStorage,String(this.user?.['id']),project,path,data,()=>this.uuid());
      const send=(body:Row)=>pending.send(body,b=>this.post(path,b));
      // Reopening a start after an unknown response recovers the original request first.
      if(pending.pending){return await send(pending.pending.body);}
      const rules=await this.get('projects/'+project+'/run-policy/');
      const policy=rules.policy;
      if(Object.keys(policy.baseline).length){
        return (await firstValueFrom(this.dialogs.open(RunPassportDialog,{panelClass:'tms-dialog',width:'620px',maxWidth:'96vw',maxHeight:'92vh',data:{...rules,name:data['name'],components:data['environment']?.components||data['environment']?.properties?.components||{},selectedEnvironment:!!data['environment']?.id,submit:async(values:Row)=>{if(this.project!==project)throw new Error(t('ui.64e789b556c7'));return await send({...data,project,passport_revision:policy.revision,environment:{...data['environment'],components:values}});}}}).afterClosed()))||null;
      }
      return await send({...data,project,passport_revision:policy.revision});
    }finally{this.startingRun=false;this.cd.markForCheck();}
  }
  async runThisCase(){if(this.draft['state']!=='approved'||!await this.flushSteps())return;await this.perform(async()=>{const run=await this.createManualRun({project:this.project,name:this.draft['key']+t('ui.df354f316ee1'),selection:{case_ids:[this.draft['case']]}});if(!run)return;this.view='runs';this.editor=null;await this.openRunData(run);});}
  runEditable(){return !this.resettingRun&&!this.environmentChanging&&this.currentRun?.['kind']==='manual'&&this.currentRun?.['state']==='running';}
  completedSteps(){return this.execution?.['snapshot'].steps.filter((s:Row)=>this.result(s)['status']!=='NOT_RUN').length||0;}
  cancelDecision(step:Row){delete this.stepDecisions[step['id']];if(this.error.startsWith(t('ui.7e49beaf50d5')))this.error='';this.persistExecution();}
  toggleNote(id:string){this.noteSteps.has(id)?this.noteSteps.delete(id):this.noteSteps.add(id);this.openSteps.add(id);}
  contextFields=[{key:'goal',label:t('ui.1d6ae78731cd')},{key:'preconditions',label:t('ui.0e5fab0ddbc5')},{key:'data',label:t('ui.63c106ebeeee')},{key:'setup',label:t('ui.5ea5c68f20d4')},{key:'instructions',label:t('ui.3cef8d61e0ad')}];
  setCaseComponent(id:string,event:Event){const ids=this.draft['components'];this.draft['components']=(event.target as HTMLInputElement).checked?[...ids,id]:ids.filter((v:string)=>v!==id);}
  caseEditing=false;caseTab='scenario';caseBaseline='';treeReady='';treeWidth=Math.max(230,Math.min(520,Number(localStorage.getItem('tms-tree-width'))||300));resizing=false;resizeStart=0;resizeWidth=0;
  beginResize(event:PointerEvent){if(event.button!==0)return;event.preventDefault();this.resizing=true;this.resizeStart=event.clientX;this.resizeWidth=this.treeWidth;(event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);}
  @HostListener('document:pointermove',['$event']) resizeTree(event:PointerEvent){if(!this.resizing)return;this.setTreeWidth(this.resizeWidth+event.clientX-this.resizeStart);}
  @HostListener('document:pointerup') endResize(){if(this.resizing){this.resizing=false;localStorage.setItem('tms-tree-width',String(this.treeWidth));}}
  setTreeWidth(value:number){this.treeWidth=Math.round(Math.max(230,Math.min(520,Math.max(230,(window.innerWidth-260)*.55),value)));}
  resizeKey(event:KeyboardEvent){if(!['ArrowLeft','ArrowRight','Home'].includes(event.key))return;event.preventDefault();this.setTreeWidth(event.key==='Home'?300:this.treeWidth+(event.key==='ArrowRight'?20:-20));localStorage.setItem('tms-tree-width',String(this.treeWidth));}
  expandTree(all:boolean){this.expanded=all?new Set(this.components.map(c=>c['id'])):new Set();}
  async canLeaveCase(){if(this.view==='project-card'&&this.projectCard&&!await this.projectCard.canLeave())return false;if(this.view==='automation'&&this.automationDirty()){const answer=await this.ask({title:t('ui.d4d904307767'),message:t('ui.89048445329e'),field:false,confirm:t('ui.baff14214736'),cancel:t('ui.3a5acd0245fe')});if(answer===null)return false;this.sourceDraft=structuredClone(this.automationSource);}if(this.view==='templates'&&this.templateDirty()){const answer=await this.ask({title:t('ui.a475a8d6e4c6'),message:t('ui.af572c986663'),field:false,confirm:t('ui.baff14214736'),cancel:t('ui.3a5acd0245fe')});if(answer===null)return false;this.templateDraft=structuredClone(this.projectTemplate?.['modules']||[]);this.templateBaseline=JSON.stringify(this.templateDraft);} if(!this.caseEditing||JSON.stringify(this.draft)===this.caseBaseline)return true;if(this.persistCase())return true;this.error=this.recoveryError;return false;}
  async closeCase(){if(!await this.canLeaveCase())return;this.caseRequest++;this.editor=null;this.caseEditing=false;this.navigationPending=true;this.rememberLocation();this.panelScroll(this.listScroll);}
  startCaseEdit(){this.caseProject=this.project;this.caseRecoveryId='case:'+this.draft['id'];this.caseSaveState=t('ui.84e31b7f8208');this.caseBaseline=JSON.stringify(this.draft);this.caseEditing=true;this.caseTab='scenario';this.expandSteps(this.draft['payload'].steps,true);}
  async cancelCaseEdit(){if(JSON.stringify(this.draft)!==this.caseBaseline){const answer=await this.ask({title:t('ui.49304da1928d'),message:t('ui.25448c49f60f'),field:false,confirm:t('ui.2188850a4143'),cancel:t('ui.ef3b0ed3ecec')});if(answer===null)return;}if(this.caseRecoveryId)this.removeRecovery(this.caseRecoveryId);if(!this.draft['id'])this.editor=null;else{this.draft=JSON.parse(this.caseBaseline);this.editor=this.draft;}this.caseEditing=false;this.caseSaveState='';this.rememberLocation();}
  textRows(value:string,columns=65){return Math.max(2,(value||'').split('\n').reduce((n,line)=>n+Math.max(1,Math.ceil(line.length/columns)),0));}
  typeName(value:string){return ({api:t('ui.6760396590dd'),ui:t('ui.7c32699ff595'),e2e:t('ui.2a3646e6793d')} as Row)[value]||t('ui.2a3fe0963579');}
  priorityName(value:string){return ({critical:t('ui.487b18e886d2'),high:t('ui.e24b10ae3b50'),normal:t('ui.7c0ef1469bce')} as Row)[value]||t('ui.7c0ef1469bce');}
  proseBlocks(value:string){return (value||'').split(/\n\s*\n/).filter(Boolean).map(text=>({kind:/^#{1,6}\s/.test(text)?'heading':'paragraph',text:text.replace(/^#{1,6}\s/,'')}));}
  proseParts(value:string):{text:string,url?:string}[]{const parts:{text:string,url?:string}[]=[];let start=0;for(const match of value.matchAll(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g)){parts.push({text:value.slice(start,match.index)},{text:match[1],url:match[2]});start=match.index!+match[0].length;}parts.push({text:value.slice(start)});return parts;}
  currentRun:Row|null=null;executions:Row[]=[];execution:Row|null=null;activeStep='';saveState='';saveTimer:any; pending=new Map<string,{ex:Row,step:Row}>(); saveChain:Promise<any>=Promise.resolve();
  draft:Row={};runDraft:Row={name:'',suite:'',release:'',assignee:'',environment:'',parameters:'[{}]'};
  componentDraft:Row={name:'',parent:''};suiteDraft:Row={name:'',search:'',component:'',type:''};
  credentialDraft:Row={name:t('ui.66e197576eff'),base_url:'https://gitlab.example.com',token:''};connectionDraft:Row={credential:'',remote_project:''};
  automationSource:Row={};sourceDraft:Row={};sourceCanEdit=false;sourceCredential='';
  sourcesById(id:string):Row{return this.sources.find(s=>s['id']===id)||{};}
  async launchFrozen(revision:Row){if(!this.selectedSuite)return;await this.perform(async()=>{const run=await this.createManualRun({project:this.project,name:this.selectedSuite!['name']+t('ui.7538668e9f49')+revision['number'],suite:this.selectedSuite!['id'],suite_revision:revision['id']});if(!run)return;this.view='runs';await this.openRunData(run);});}
  sources:Row[]=[];catalogSnapshots:Row[]=[];catalogPreview:Row|null=null;catalogSelected=new Set<string>();
  sourceEditor:Row|null=null;catalogSource='';
  resultMatch:Row|null=null;
  async matchCatalogResults(apply=false){await this.perform(async()=>{const source=this.sources.find(s=>s['id']===this.catalogSource);if(!source)return;this.resultMatch=await this.post('sources/'+source['id']+'/match-results/',{revision:source['revision'],apply});if(apply)this.notice=t('ui.e59fcc3cb1f0')+this.resultMatch!['matched']+t('ui.5d356875d4f6');});}
  pageSize=50;selectedLibrary=new Set<string>();filterTag='';filterAutomation='';showAutoTests=true;
  libraryPreferenceKey(){return 'atlas-library-show-auto:'+this.user?.['id'];}
  loadLibraryPreference(){try{this.showAutoTests=localStorage.getItem(this.libraryPreferenceKey())!=='0';}catch{this.showAutoTests=true;}}
  saveLibraryPreference(){try{localStorage.setItem(this.libraryPreferenceKey(),this.showAutoTests?'1':'0');}catch{this.notice=t('ui.24806a23f401');}}
  async toggleAutoTests(){if(this.busy||this.restoringWorkspace||!await this.canLeaveCase())return;this.showAutoTests=!this.showAutoTests;this.saveLibraryPreference();this.filterAutomation='';if(!this.showAutoTests&&this.editor&&this.executionKind(this.draft)==='auto'){this.caseRequest++;this.editor=null;this.caseEditing=false;}if(this.selectedLibrary.size)this.notice=t('ui.44c20fff2f19');this.selectedLibrary.clear();this.versionsOffset=0;this.navigationPending=true;await this.perform(async()=>{await Promise.all([this.loadCatalog(),this.loadVersions()]);});}
  async loadSources(){this.sources=await this.rows('sources/'+this.q());this.catalogSource=this.sources.some(s=>s['id']===this.catalogSource)?this.catalogSource:(this.sources[0]?.['id']||'');await this.refreshCatalogSnapshots();}
  async refreshCatalogSnapshots(){if(!this.catalogSource){this.catalogSnapshots=[];return;}this.catalogSnapshots=await this.rows('catalog-snapshots/'+this.q()+'&source='+this.catalogSource+'&limit=20');if(this.catalogPreview){this.catalogPreview=this.catalogSnapshots.find(s=>s['id']===this.catalogPreview?.['id'])||null;}this.cd.markForCheck();}
  editSource(source?:Row){this.sourceEditor=source?structuredClone(source):{name:'',repository_url:'',branch:'dev',directory:'Atlas',component_manifest:'components.json',parent:null,credential:null,import_docstrings:true};}
  async persistSource(){if(!this.sourceEditor)return;await this.perform(async()=>{const d=this.sourceEditor!;if(d['id'])await this.patch('sources/'+d['id']+'/',d);else await this.post('sources/',{...d,project:this.project});this.sourceEditor=null;await this.loadSources();this.notice=t('ui.2ec37649c660');});}
  async scanCatalog(){await this.perform(async()=>{const source=this.sources.find(s=>s['id']===this.catalogSource);if(!source)return;await this.post('sources/'+source['id']+'/scan/',{revision:source['revision']});await this.refreshCatalogSnapshots();this.notice=t('ui.2ecb5fd9b657');});}
  inspectCatalog(snapshot:Row){this.catalogPreview=snapshot;this.catalogSelected=new Set((snapshot['changes']||[]).map((c:Row)=>c['automation_id']));}
  toggleCatalog(id:string){this.catalogSelected.has(id)?this.catalogSelected.delete(id):this.catalogSelected.add(id);}
  canImportTests(preview:Row){return preview['state']==='preview'||preview['state']==='applied'&&preview['applied_mode']==='structure';}
  async acceptCatalog(mode:'tests'|'structure'='tests'){if(!this.catalogPreview)return;await this.perform(async()=>{this.catalogPreview=await this.post('catalog-snapshots/'+this.catalogPreview!['id']+'/apply/',{mode,...(mode==='tests'?{selected:[...this.catalogSelected]}:{})});await this.loadCatalog();await this.loadSources();this.notice=mode==='structure'?t('ui.057f2b9aa833'):t('ui.1dc6c3e3a3c1');});}
  async uploadCatalog(event:Event){const file=(event.target as HTMLInputElement).files?.[0];if(!file)return;await this.perform(async()=>{if(file.size>16*1024*1024)throw Error(t('ui.4b95c42bc5f8'));const source=this.sources.find(s=>s['id']===this.catalogSource);if(!source)return;const catalog=JSON.parse(await file.text());const preview=await this.post('sources/'+source['id']+'/preview/',{revision:source['revision'],catalog});await this.refreshCatalogSnapshots();this.inspectCatalog(preview);});}
  changeKind(value:string){return ({new:t('ui.f9a506077fa0'),changed:t('ui.4a215c69782c'),missing:t('ui.0b0b062e4191'),unchanged:t('ui.4274a06c5d5b')} as Row)[value]||value;}
  toggleLibrary(id:string){this.selectedLibrary.has(id)?this.selectedLibrary.delete(id):this.selectedLibrary.add(id);}
  selectLibraryPage(){for(const v of this.versions)this.selectedLibrary.add(v['case']);}
  async selectLibraryAll(){await this.perform(async()=>{const r=await this.get('versions/selection/'+this.libraryQuery());this.selectedLibrary=new Set(r.case_ids);});}
  libraryQuery(){return this.q()+'&latest=1&subtree=1&ordering='+this.order+'&search='+encodeURIComponent(this.search)+(this.filterComponent?'&component='+this.filterComponent:'')+(this.filterState?'&state='+this.filterState:'')+(this.filterTask?'&task='+encodeURIComponent(this.filterTask):'')+(this.filterTag?'&tag='+encodeURIComponent(this.filterTag):'')+(this.filterAutomation?'&automation='+this.filterAutomation:'')+(!this.showAutoTests?'&hide_auto=1':'');}
  async suiteFromSelection(){const name=await this.ask({title:t('ui.aaa47558529c'),label:t('ui.0918b4ba9268'),required:true});if(!name)return;await this.perform(async()=>{const suite=await this.post('suites/',{project:this.project,name,selection:{case_ids:[...this.selectedLibrary]}});this.notice=t('ui.b55aafc29f22')+suite.name;this.selectedLibrary.clear();});}
  async runSelection(){await this.perform(async()=>{const run=await this.createManualRun({project:this.project,name:t('ui.30d67430c28a'),selection:{case_ids:[...this.selectedLibrary]}});if(!run)return;this.view='runs';await this.openRunData(run);});}
  frozenSuites:Row[]=[];
  campaigns:Row[]=[];deliveryComponents:Row[]=[];campaignDraft:Row={name:'',baseline:{},required_fields:['ref']};
  deliveryName='';campaignVersions:Row={};campaignRunId='';campaignSuite='';campaignRunName='';environmentEditor:Row|null=null;environmentChanging=false;
  async loadCampaigns(){[this.campaigns,this.deliveryComponents]=await Promise.all([this.rows('campaigns/'+this.q()),this.rows('delivery-components/'+this.q())]);}
  async addDeliveryComponent(){await this.perform(async()=>{await this.post('delivery-components/',{project:this.project,name:this.deliveryName});this.deliveryName='';await this.loadCampaigns();});}
  baselineValue(id:string):Row{return this.campaignDraft['baseline'][id]??={ref:''};}
  actualValue(id:string):Row{return this.campaignVersions[id]??={ref:'',sha:'',digest:''};}
  campaignComponentRows():Row[]{const c=this.campaigns.find(c=>c['id']===this.campaignRunId);return c?this.deliveryComponents.filter(d=>Object.keys(c['baseline']).includes(d['id'])):[];}
  async saveCampaign(){await this.perform(async()=>{const baseline=Object.fromEntries(Object.entries(this.campaignDraft['baseline']).filter(([k,v])=>(v as Row)['ref']?.trim()));await this.post('campaigns/',{project:this.project,...this.campaignDraft,baseline});this.campaignDraft={name:'',baseline:{},required_fields:['ref']};await this.loadCampaigns();this.notice=t('ui.3a4a82ca9a3e');});}
  async startCampaignRun(){await this.perform(async()=>{const data:Row={project:this.project,name:this.campaignRunName||t('ui.9fa9a349ef8f'),campaign:this.campaignRunId,environment:{components:this.campaignVersions}};if(this.campaignSuite)data['suite']=this.campaignSuite;const run=await this.createManualRun(data);if(!run)return;this.view='runs';await this.openRunData(run);});}
  async editEnvironment(){if(!this.currentRun||!await this.flushSteps())return;await this.loadCampaigns();const r=this.currentRun;this.environmentEditor={revision:r['environment_revision'],environment:structuredClone(r['environment']),reason:'',mode:'retry'};this.environmentEditor['environment'].components??={};this.cd.markForCheck();}
  editEnvironmentValue(id:string):Row{return this.environmentEditor!['environment'].components[id]??={ref:'',sha:'',digest:''};}
  async saveEnvironment(){if(!this.currentRun||!this.environmentEditor||this.environmentChanging)return;this.environmentChanging=true;try{await this.perform(async()=>{if(!await this.flushSteps())return;const selected=this.execution;const r=await this.post('runs/'+this.currentRun!['id']+'/environment/',this.environmentEditor);const next=r.new_attempts?.find((a:Row)=>a['case']===selected?.['case'])?.id||selected?.['id']||'';this.environmentEditor=null;await this.openRunData(r,next);this.notice=t('ui.65faf7ca9ce2');});}finally{this.environmentChanging=false;this.persistExecution();this.cd.markForCheck();}}
  async freezeSuite(){if(!this.selectedSuite)return;await this.perform(async()=>{const r=await this.post('suites/'+this.selectedSuite!['id']+'/freeze/',{});this.notice=t('ui.11178dad74ab')+r.number+' ('+r.versions.length+t('ui.22b5dadad630');await this.loadSuiteRevisions();});}
  async loadSuiteRevisions(){if(this.selectedSuite)this.frozenSuites=await this.get('suites/'+this.selectedSuite['id']+'/revisions/');}
  automationDirty(){return ['repository_url','branch','directory'].some(k=>this.sourceDraft[k]!==this.automationSource[k]);}
  async loadAutomation(){this.automationSource={};this.sourceDraft={};this.sourceCanEdit=false;this.sourceCredential='';const p=this.project;const [r,credentials]=await Promise.all([this.get('projects/'+p+'/automation-source/'),this.rows('credentials/')]);if(this.project!==p)return;this.automationSource=r.source;this.sourceDraft=structuredClone(r.source);this.sourceCanEdit=r.can_edit;this.credentials=credentials;await this.loadSources();}
  async saveAutomation(){await this.perform(async()=>{const p=this.project;const r=await firstValueFrom(this.http.put<any>('/api/v1/projects/'+p+'/automation-source/',this.sourceDraft));if(this.project!==p)return;this.automationSource=r.source;this.sourceDraft=structuredClone(r.source);this.notice=t('ui.fb5a64c1c76c');});}
  async checkAutomation(){await this.perform(async()=>{const p=this.project;const r=await this.post('projects/'+p+'/automation-source/check/',{revision:this.automationSource['revision'],credential:this.sourceCredential});if(this.project!==p)return;this.automationSource=r.source;this.sourceDraft=structuredClone(r.source);});}
  newProject:Row={name:'',key:''};newUser:Row={username:'',email:'',password:''};memberDraft:Row={username:'',role:'editor'};
  bindingDraft:Row={automation_id:'',version:'',step_ids:''};bindings:Row[]=[];
  exports:Row[]=[];operations:Row={};
  excelOpen=false;excelProject='';excelScope='latest';excelEstimate:Row|null=null;excelJobs:Row[]=[];excelError='';excelLoading=false;excelCreating=false;excelRequest=0;excelTimer:any;
  async openExcel(){this.excelOpen=true;this.excelProject=this.project;this.excelScope='latest';this.excelJobs=[];await this.previewExcel();}
  closeExcel(){this.excelOpen=false;this.excelRequest++;clearTimeout(this.excelTimer);}
  async previewExcel(){const ticket=++this.excelRequest;clearTimeout(this.excelTimer);this.excelEstimate=null;this.excelError='';this.excelLoading=true;this.excelJobs=[];const project=this.excelProject;try{const preview=await this.get('exports/preview/?project='+project+'&scope='+this.excelScope);if(ticket===this.excelRequest)this.excelEstimate=preview;}catch(e:any){if(ticket===this.excelRequest)this.excelError=e.error?.detail||t('ui.c3a08d895545');}finally{if(ticket===this.excelRequest){this.excelLoading=false;await this.refreshExcelJobs();this.cd.markForCheck();}}}
  async refreshExcelJobs(){clearTimeout(this.excelTimer);const project=this.excelProject;const ticket=this.excelRequest;if(!this.excelOpen||!project)return;try{const jobs=await this.rows('exports/?project='+project+'&limit=20');if(ticket===this.excelRequest&&this.excelOpen){this.excelJobs=jobs.filter((j:Row)=>j['format']==='xlsx');this.cd.markForCheck();}}catch{if(ticket===this.excelRequest)this.excelError=t('ui.ebec502dcd0f');}finally{if(ticket===this.excelRequest&&this.excelOpen&&this.excelJobs.some(j=>['queued','running'].includes(j['state'])))this.excelTimer=setTimeout(()=>void this.refreshExcelJobs(),4000);}}
  async createExcel(){if(this.excelCreating||!this.excelEstimate?.['runs'])return;this.excelCreating=true;this.excelError='';const project=this.excelProject;const options=this.excelScope==='latest'?{run:this.excelEstimate['latest_id']}:{scope:'all'};try{await this.post('exports/',{project,format:'xlsx',options});if(this.excelOpen&&this.excelProject===project)await this.refreshExcelJobs();this.notice=t('ui.2fe619c3c55c');}catch(e:any){this.excelError=e.error?.detail||t('ui.98569472eed2');}finally{this.excelCreating=false;this.cd.markForCheck();}}
  excelStatus(state:string){return ({queued:t('ui.b22a2454bd69'),running:t('ui.8a77595be50a'),completed:t('ui.894892855360'),error:t('ui.51de84ae8557')} as Row)[state]||state;}
  plans:Row[]=[];savedFilters:Row[]=[];planName='';filterName='';passwordDraft:Row={current:'',password:''};migrationData:any=null;migrationReport:any=null;
  sharedName='';sharedSelection='';referenceName='';referenceDescription='';
  nav=[['project-card',t('ui.2a3506021ece'),'▧'],['library',t('ui.42085ca3a58d'),'▤'],['runs',t('ui.badb0e8031a4'),'▷'],['suites',t('ui.fb3d19f6486d'),'▦'],['campaigns',t('ui.a7b41cca80df'),'▦'],['analytics',t('ui.4602c9bfeac5'),'◴'],['automation',t('ui.b9131e7a3fa4'),'⌘'],['integrations',t('ui.74fc14c76699'),'⇄'],['templates',t('ui.8c0f4c6dfae1'),'▤'],['team',t('ui.8b372c12c268'),'♙'],['profile',t('ui.67534b30ea8c'),'○']];
  labels:Row={draft:t('ui.65fd24f1cb37'),review:t('ui.b8cbb84551f0'),approved:t('ui.60a9d567161e'),running:t('ui.59a28f1b11df'),paused:t('ui.44cf2e74153a'),completed:t('ui.44e2df8d3e17'),incomplete:t('ui.38ce4f739fbd'),NOT_RUN:t('ui.620f30e76aac'),PASSED:t('ui.f835ce7192b6'),FAILED:t('ui.996aa8ede33e'),BLOCKED:t('ui.78157ae0c597'),SKIPPED:t('ui.6662621fbab6'),ERROR:t('ui.bf22dfeeba8b'),XFAIL:t('ui.434f2518f524'),XPASS:t('ui.0f511ec07d65'),queued:t('ui.b22a2454bd69'),error:t('ui.bf22dfeeba8b'),manual:t('ui.2a3fe0963579'),auto:t('ui.eca7c7216380')};
  statuses=['NOT_RUN','PASSED','FAILED','BLOCKED','SKIPPED'];
  async ngOnInit(){await this.perform(async()=>{const s=await this.get('session/');this.user=s.user;this.loadLibraryPreference();if(this.user){await this.loadProjects();if(this.pendingReview)await this.resumeReview();else await this.resumeWorkspace();}});this.ready=true;this.cd.detectChanges();void this.checkAppVersion();this.versionTimer=setInterval(()=>{if(document.visibilityState==='visible')void this.checkAppVersion();},60000);}
  async get(path:string){return firstValueFrom(this.http.get<any>('/api/v1/'+path));}
  async post(path:string,data:any){return firstValueFrom(this.http.post<any>('/api/v1/'+path,data));}
  async patch(path:string,data:any){return firstValueFrom(this.http.patch<any>('/api/v1/'+path,data));}
  async rows(path:string){const r=await this.get(path);return Array.isArray(r)?r:r.results;}
  q(){return '?project='+encodeURIComponent(this.project);}
  async perform(fn:()=>Promise<any>){this.error='';this.busy=true;this.cd.markForCheck();try{await fn();}catch(e:any){const value=e.error?.detail||e.error||e.message;this.error=typeof value==='string'?value:JSON.stringify(value);if(e.status===409)this.error=t('ui.2c0b81cc4fd9');}finally{this.busy=false;this.rememberLocation();this.cd.markForCheck();}}
  async signIn(){await this.perform(async()=>{const s=await this.post('session/',{username:this.username,password:this.password});this.password='';this.user=s.user;this.loadLibraryPreference();await this.loadProjects();if(this.pendingReview)await this.resumeReview();else await this.resumeWorkspace();});}
  async signOut(){if(!await this.canLeaveCase())return;this.caseEditing=false;if(!await this.flushSteps())return;await this.perform(async()=>{await firstValueFrom(this.http.delete('/api/v1/session/'));this.persistComment();this.commentVersion='';this.commentText='';this.comments=[];this.user=null;this.editor=null;this.currentRun=null;});}
  async recover(){await this.perform(async()=>{await this.post('password-reset/',{email:this.email});this.notice=t('ui.d09a5108cd7f');});}
  resetMode(){return new URLSearchParams(location.search).has('reset');}
  async finishReset(){await this.perform(async()=>{const p=new URLSearchParams(location.search);await this.post('password-reset/',{uid:p.get('reset'),token:p.get('token'),password:this.resetPassword});history.replaceState(null,'','/');this.notice=t('ui.f656b90e13b2');this.resetPassword='';});}
  async loadProjects(){this.projects=await this.rows('projects/?limit=1000');const saved=localStorage.getItem('tms-project');this.project=this.projects.find(p=>p.id===saved)?.id||this.projects[0]?.id||'';if(this.project)await this.loadProject();else await this.loadView();}
  async loadProject(){this.statsFilters={};this.matrixOffset=0;this.stats={};this.matrix=[];this.matrixCount=0;this.projectLoading=true;this.dashboardReady=false;this.dashboardLoading=false;this.dashboardRequest++;try{this.caseEditing=false;this.suiteEditor=false;this.suiteLaunch=false;this.referenceKind='';this.suiteRequest++;this.runDraft=structuredClone(this.recoveryStore().get('run-form:'+this.project)?.data||{name:'',suite:'',release:'',assignee:'',environment:'',parameters:'[{}]'});this.runFormOpen=!!this.recoveryStore().get('run-form:'+this.project);localStorage.setItem('tms-project',this.project);this.projectName=this.projects.find(p=>p.id===this.project)?.name||'';this.editor=null;this.currentRun=null;this.execution=null;const q=this.q();[this.components,this.suites,this.releases,this.environments,this.members,this.shared]=await Promise.all([this.rows('components/'+q+'&limit=1000'),this.rows('suites/'+q+'&limit=1000'),this.rows('releases/'+q),this.rows('environments/'+q),this.rows('projects/'+this.project+'/members/'),this.rows('shared-steps/'+q)]);await this.loadTemplate();await this.loadView();}finally{this.projectLoading=false;}}
  async selectProject(){const targetView=this.view==='dashboard'||this.view==='projects'?'dashboard':'library';if(!await this.canLeaveCase()){this.project=localStorage.getItem('tms-project')||this.project;return;}this.caseEditing=false;if(!await this.flushSteps()){this.project=localStorage.getItem('tms-project')||this.project;return;}this.resetExplorer();this.dashboardScope='project';this.view=targetView;this.navigationPending=true;await this.perform(()=>this.loadProject());}
  resetExplorer(){this.selectedLibrary.clear();this.filterTag='';this.filterAutomation='';this.caseRequest++;this.listRequest++;this.treeReady='';this.versionsOffset=0;this.filterComponent='';this.filterTask='';this.search='';this.filterState='';this.treeSearch='';this.expanded.clear();this.folderForm=false;this.libraryMode='components';}
  async enterProject(p:Row){if(!await this.canLeaveCase())return;this.caseEditing=false;if(!await this.flushSteps())return;this.project=p['id'];this.resetExplorer();this.dashboardScope='project';this.view='dashboard';this.navigationPending=true;await this.perform(()=>this.loadProject());}
  async dashboardRun(run:Row){if(!await this.flushSteps())return;await this.perform(async()=>{this.project=run['project'];this.resetExplorer();this.view='runs';await this.loadProject();await this.openRunData(await this.get('runs/'+run['id']+'/'));});}
  async go(view:string){if(!await this.canLeaveCase())return;this.caseEditing=false;if(!await this.flushSteps())return;this.caseRequest++;this.listRequest++;this.view=view;this.editor=null;this.execution=null;this.currentRun=null;this.notice='';this.navigationPending=true;await this.perform(()=>this.loadView());}
  async loadView(){
    this.notifications=await this.rows('notifications/?limit=20');
    if(this.view==='dashboard'||this.view==='projects'){await this.loadDashboard();return;}
    if(this.view==='profile'){this.credentials=await this.rows('credentials/');this.exports=await this.rows('exports/'+this.q());if(this.user?.['admin'])this.operations=await this.get('operations/');return;}
    if(!this.project)return;
    if(this.view==='templates')await this.loadTemplate();
    if(this.view==='automation')await this.loadAutomation();if(this.view==='campaigns')await this.loadCampaigns();
    if(this.view==='library'){await this.loadCatalog();await this.loadVersions();}
    if(this.view==='suites'){this.plans=await this.rows('plans/'+this.q());this.savedFilters=await this.rows('filters/'+this.q());await this.loadPlanning();}
    if(this.view==='runs'){const r=await this.get('runs/'+this.q()+'&limit=100');this.runs=r.results;this.runsNext=r.next;}
    if(this.view==='analytics')this.matrixOffset=0;
    if(this.view==='analytics')this.stats=await this.get('analytics/'+this.q()+Object.entries(this.statsFilters).filter(([k,v])=>v).map(([k,v])=>'&'+k+'='+encodeURIComponent(v)).join(''));
    if(this.view==='analytics')await this.loadMatrix();
    if(this.view==='integrations'){[this.credentials,this.connections,this.imports,this.bindings]=await Promise.all([this.rows('credentials/'),this.rows('connections/'+this.q()),this.rows('imports/'+this.q()),this.rows('bindings/'+this.q())]);await this.loadVersions();}
    if(this.view==='team'&&this.user?.['admin'])this.users=await this.get('users/');
  }
  async loadVersions(){const ticket=++this.listRequest;this.versionsLoading=true;try{const r=await this.get('versions/'+this.libraryQuery()+'&limit='+this.pageSize+'&offset='+this.versionsOffset);if(ticket!==this.listRequest)return;this.versions=r.results;this.versionsCount=r.count;}finally{if(ticket===this.listRequest)this.versionsLoading=false;this.cd.markForCheck();}}
  async loadCatalog(){const project=this.project,showAuto=this.showAutoTests;const catalog=await this.get('catalog/'+this.q()+(!showAuto?'&hide_auto=1':''));if(project!==this.project||showAuto!==this.showAutoTests)return;this.catalog=catalog;this.components=catalog['components'];if(this.treeReady!==this.project){this.expanded=new Set(this.components.filter(c=>['Backend',t('ui.e0f5aa8b1694'),t('ui.e54ca940d0e3')].includes(c['name'])).map(c=>c['id']));this.treeReady=this.project;}}
  folderTooltip(c:Row){return this.componentPath(c)+(c['source_id']?t('ui.b78f3885ffea')+c['source_path']+(c['local_override']?t('ui.524fc1ce1e9b'):''):'');}
  async mode(value:string){if(!await this.canLeaveCase())return;this.editor=null;this.caseEditing=false;this.libraryMode=value;this.filterComponent='';this.filterTask='';this.versionsOffset=0;this.folderForm=false;this.filter();}
  treeRows():Row[]{const rows:Row[]=[];const matching=new Set<string>();if(this.treeSearch){for(const c of this.components){if(c['name'].toLocaleLowerCase().includes(this.treeSearch.toLocaleLowerCase())){let node:Row|undefined=c;while(node){matching.add(node['id']);node=this.components.find(x=>x['id']===node!['parent']);}}}}const walk=(parent:string|null,depth:number)=>{for(const c of this.components.filter(c=>(c['parent']||null)===parent)){if(this.treeSearch&&!matching.has(c['id']))continue;rows.push({...c,depth,hasChildren:this.components.some(x=>x['parent']===c['id'])});if(this.expanded.has(c['id'])||this.treeSearch)walk(c['id'],depth+1);}};walk(null,0);return rows;}
  toggleFolder(c:Row){this.expanded.has(c['id'])?this.expanded.delete(c['id']):this.expanded.add(c['id']);}
  async chooseFolder(id:string){if(!await this.canLeaveCase())return;this.caseRequest++;this.panelScroll(0);this.editor=null;this.caseEditing=false;this.filterComponent=id;this.filterTask='';this.filter();}
  async chooseTask(url:string){if(!await this.canLeaveCase())return;this.caseRequest++;this.panelScroll(0);this.editor=null;this.caseEditing=false;this.filterTask=url;this.filterComponent='';this.filter();}
  componentsById(id:string):Row{return this.components.find(c=>c['id']===id)||{name:'',parent:null};}
  uuid(){const bytes=crypto.getRandomValues(new Uint8Array(16));bytes[6]=(bytes[6]&15)|64;bytes[8]=(bytes[8]&63)|128;const hex=Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join('');return hex.slice(0,8)+'-'+hex.slice(8,12)+'-'+hex.slice(12,16)+'-'+hex.slice(16,20)+'-'+hex.slice(20);}
  selectedFolder(){return this.components.find(c=>c['id']===this.filterComponent);}
  selectedTaskTitle(){return this.filterTask==='unlinked'?t('ui.f4375d89eb3e'):this.catalog['tasks']?.find((t:Row)=>t['url']===this.filterTask)?.title||'';}
  folderTrail():Row[]{const result:Row[]=[];let c=this.selectedFolder();while(c){result.unshift(c);c=this.components.find(x=>x['id']===c!['parent']);}return result;}
  async showFolderForm(sibling=false){if(!await this.canLeaveCase())return;this.editor=null;this.caseEditing=false;this.folderParent=sibling?(this.selectedFolder()?.['parent']||''):(this.selectedFolder()?.['id']||'');this.folderName='';this.folderForm=true;}
  async saveFolder(){if(!this.folderName.trim())return;await this.perform(async()=>{const c=await this.post('components/',{project:this.project,name:this.folderName.trim(),parent:this.folderParent||null});if(this.folderParent)this.expanded.add(this.folderParent);await this.loadCatalog();this.filterComponent=c.id;this.folderForm=false;this.versionsOffset=0;await this.loadVersions();this.notice=t('ui.f1f3329cf261');});}
  async renameFolder(){const c=this.selectedFolder();if(!c)return;const name=await this.ask({title:t('ui.088ddd19f7d5'),label:t('ui.67736ff50bc7'),value:c['name'],required:true,maxLength:180});if(!name?.trim())return;await this.perform(async()=>{await this.patch('components/'+c['id']+'/',{name:name.trim()});await this.loadCatalog();});}
  coverage(value:string){return ({manual:t('ui.2a3fe0963579'),automated:t('ui.0e9f6d4116a8'),partial:t('ui.b7211aba59a6'),stale:t('ui.88624aa58b04')} as Row)[value]||t('ui.2a3fe0963579');}
  projectTitle(id:string){return this.projects.find(p=>p['id']===id)?.['name']||'';}
  resultStates=['PASSED','FAILED','ERROR','BLOCKED','SKIPPED','XFAIL','XPASS','NOT_RUN'];
  resultPercent(row:Row,status:string){return row['total']?100*(row['results'][status]||0)/row['total']:0;}
  donut(){let position=0;const colors:Row={PASSED:'#73b985',FAILED:'#ed7b90',ERROR:'#ffb443',BLOCKED:'#dca63f',SKIPPED:'#a7a7a7',XFAIL:'#baa1d8',XPASS:'#c37acd',NOT_RUN:'#e5e7eb'};const parts=[];for(const s of this.resultStates){const start=position;position+=100*(this.dashboard['results'][s]||0)/(this.dashboard['result_count']||1);parts.push(colors[s]+' '+start+'% '+position+'%');}return this.dashboard['result_count']?'conic-gradient('+parts.join(',')+')':'#e5e7eb';}
  toggleStep(id:string){this.openSteps.has(id)?this.openSteps.delete(id):this.openSteps.add(id);this.activeStep=id;}
  stepDepth(step:Row,steps:Row[]):number{let depth=0;let parent=step['parent_id'];while(parent&&depth<30){depth++;parent=steps.find(s=>s['id']===parent)?.['parent_id'];}return depth;}
  visibleSteps(steps:Row[]):Row[]{return steps.filter(s=>{let parent=s['parent_id'];let limit=0;while(parent&&limit++<500){if(!this.openSteps.has(parent))return false;parent=steps.find(x=>x['id']===parent)?.['parent_id'];}return true;});}
  expandSteps(steps:Row[],all:boolean){this.openSteps=all?new Set(steps.map(s=>s['id'])):new Set();}
  stepFiles(id:string){return this.attachments.filter(a=>a['step_id']===id);}
  stepDuration(id:string){const raw=this.execution?.['raw']?.steps?.find((s:Row)=>s['step_id']===id);return raw?.stop&&raw?.start?((raw.stop-raw.start)*1000).toFixed(0)+t('ui.3d28ff50f586'):'';}
  statusIcon(status:string){return ({PASSED:'✓',FAILED:'×',ERROR:'!',BLOCKED:'!',SKIPPED:'−',NOT_RUN:'○',XFAIL:'−',XPASS:'!'} as Row)[status]||'○';}
  filter(){if(this.selectedLibrary.size)this.notice=t('ui.44c20fff2f19');this.selectedLibrary.clear();this.versionsOffset=0;this.navigationPending=true;this.perform(()=>this.loadVersions());}
  paginate(n:number){const offset=this.versionsOffset+n;if(this.versionsLoading||offset<0||offset>=this.versionsCount)return;this.versionsOffset=offset;this.navigationPending=true;this.perform(()=>this.loadVersions());}
  changePageSize(){this.versionsOffset=0;this.navigationPending=true;this.perform(()=>this.loadVersions());}
  pageRange(){return this.versionsCount?(this.versionsOffset+1)+' - '+Math.min(this.versionsOffset+this.pageSize,this.versionsCount)+t('ui.e029cc4b39ce')+this.versionsCount:t('ui.f3b299bf3372');}
  componentPath(c:Row):string{let names=[c['name']],parent=c['parent'],depth=0;while(parent&&depth++<50){const p=this.components.find(x=>x['id']===parent);if(!p)break;names.unshift(p['name']);parent=p['parent'];}return names.join(' / ');}
  async createComponent(){await this.perform(async()=>{await this.post('components/',{project:this.project,...this.componentDraft,parent:this.componentDraft['parent']||null});this.componentDraft={name:'',parent:''};await this.loadProject();});}
  async moveComponent(c:Row){await this.perform(async()=>{await this.patch('components/'+c['id']+'/',{parent:c['parent']||null});this.notice=t('ui.dd82283500be');});}
  async newCase(){if(!await this.canLeaveCase())return;this.caseRequest++;this.caseProject=this.project;this.caseRecoveryId='case:'+this.uuid();this.caseSaveState=t('ui.ac45786e7e97');this.caseEditing=true;this.caseTab='scenario';this.editor=null;this.attachments=[];this.history=[];this.openSteps.clear();const task=this.catalog['tasks']?.find((t:Row)=>t['url']===this.filterTask);this.draft={project:this.project,template_snapshot:structuredClone(this.projectTemplate),template_revision:this.projectTemplate?.['revision'],title:'',components:this.selectedFolder()?[this.filterComponent]:[],payload:{type:'api',priority:'normal',goal:'',preconditions:'',data:'',setup:'',cleanup:'',instructions:'',links:task?[{provider:task.provider,external_id:task.external_id,url:task.url,title:task.title}]:[],steps:[]}};this.addStep();this.editor=this.draft;this.caseBaseline=JSON.stringify(this.draft);await this.initComments();}
  async openCase(v:Row){if(!await this.canLeaveCase())return;const ticket=++this.caseRequest;if(!this.editor&&!this.restoringWorkspace)this.listScroll=document.querySelector('.explorer-content')?.scrollTop||0;await this.perform(async()=>{const [version,attachments,history]=await Promise.all([this.get('versions/'+v['id']+'/'),this.rows('attachments/'+this.q()+'&version='+v['id']),this.rows('audit/'+this.q()+'&target='+v['id'])]);if(ticket!==this.caseRequest)return;this.caseEditing=false;this.caseProject=this.project;this.caseRecoveryId='case:'+version.id;this.caseSaveState=t('ui.53e372b0ec24');this.caseTab='scenario';this.editor=structuredClone(version);this.draft=this.editor!;this.caseBaseline=JSON.stringify(this.draft);this.openSteps=new Set<string>(this.draft['payload'].steps.map((s:Row)=>s['id']));this.attachments=attachments;this.history=history;await this.initComments();if(!this.restoringWorkspace)this.navigationPending=true;this.panelScroll(0);});}
  addStep(){this.insertScenario();}
  moveStep(index:number,delta:number){this.moveScenario(this.draft['payload'].steps[index],delta);}
  removeStep(index:number){const s=this.draft['payload'].steps[index];if(this.draft['payload'].steps.some((x:Row)=>x['parent_id']===s.id)){this.error=t('ui.6d29cee862de');return;}this.draft['payload'].steps.splice(index,1);}
  addLink(){this.draft['payload'].links??=[];this.draft['payload'].links.push({provider:'jira',instance:'',external_id:'',url:'',title:''});}
  async saveCase(another=false){this.persistCase();const recoveryId=this.caseRecoveryId;await this.perform(async()=>{const saved=this.draft['id']?await this.patch('versions/'+this.draft['id']+'/',this.draft):await this.post('versions/',this.draft);this.editor=saved;this.draft=saved;this.caseBaseline=JSON.stringify(saved);this.caseEditing=false;if(recoveryId)this.removeRecovery(recoveryId);this.caseRecoveryId='case:'+saved.id;this.caseSaveState=t('ui.483bf3b87b8f');this.notice=t('ui.483bf3b87b8f');await this.initComments();await this.loadCatalog();await this.loadVersions();if(another)this.newCase();});}
  async transition(action:string){await this.perform(async()=>{let comment='';if(action==='reject'){comment=(await this.ask({title:t('ui.cb8b2a9651d1'),label:t('ui.3a4173c18ac5'),required:true,confirm:t('ui.261cc0250edb')}))||'';if(!comment)return;}const v=await this.post('versions/'+this.draft['id']+'/transition/',{action,comment});this.editor=v;this.draft=v;this.notice=t('ui.6b5ea5c0de63');await this.initComments();await this.loadVersions();});}
  editable(){return !!this.editor&&(!this.editor['state']||this.editor['state']==='draft');}
  includeShared(){const s=this.shared.find(s=>s['id']===this.sharedSelection);if(!s)return;const mapping:Row={};for(const step of s['steps'])mapping[step.id]=this.uuid();for(const step of s['steps'])this.draft['payload'].steps.push({...step,id:mapping[step.id],parent_id:step.parent_id?mapping[step.parent_id]:null,shared_source:s['id']});}
  async saveShared(){await this.perform(async()=>{await this.post('shared-steps/',{project:this.project,name:this.sharedName,steps:this.draft['payload'].steps});this.shared=await this.rows('shared-steps/'+this.q());this.notice=t('ui.89939420260d');});}
  planningTab='suites';suiteSearch='';selectedSuite:Row|null=null;suitePreview:Row={count:0,results:[],offset:0,limit:50};suitePreviewLoading=false;suitePreviewReady=false;suiteRequest=0;
  suiteEditor=false;suiteMode='dynamic';suitePickerSearch='';suiteLaunch=false;referenceKind='';
  canPlan(){return ['owner','editor'].includes(this.caseRole());}
  filteredSuites(){const q=this.suiteSearch.trim().toLocaleLowerCase();return this.suites.filter(s=>s['name'].toLocaleLowerCase().includes(q));}
  suiteIsStatic(s:Row){return Array.isArray(s['selection']?.case_ids);}
  selectionLabels(selection:Row){const labels=[];if(Array.isArray(selection['case_ids']))labels.push(t('ui.ef8269e3cfd3')+selection['case_ids'].length);if(selection['component'])labels.push(this.componentPath(this.componentsById(selection['component']))+t('ui.b6b379249194'));if(selection['type'])labels.push(this.typeName(selection['type']));if(selection['search'])labels.push(t('ui.ee563c8dc965')+selection['search']);if(selection['external_id'])labels.push(t('ui.3066217f5442')+selection['external_id']);if(selection['priority'])labels.push(t('ui.76d0cf10c184')+this.priorityName(selection['priority']));return labels.length?labels:[t('ui.ae6c268de0d0')];}
  async loadPlanning(){[this.suites,this.plans,this.savedFilters]=await Promise.all([this.rows('suites/'+this.q()+'&limit=1000'),this.rows('plans/'+this.q()),this.rows('filters/'+this.q())]);const selected=this.suites.find(s=>s['id']===this.selectedSuite?.['id'])||this.suites[0];this.suiteEditor=false;this.suiteLaunch=false;if(selected)await this.selectSuite(selected);else this.selectedSuite=null;}
  async selectSuite(suite:Row,offset=0){this.selectedSuite=suite;this.suiteLaunch=false;this.suitePreviewReady=false;this.suitePreviewLoading=true;const ticket=++this.suiteRequest,project=this.project;await this.perform(async()=>{const preview=await this.get('suites/'+suite['id']+'/preview/?include_pending=1&offset='+offset);if(ticket===this.suiteRequest&&project===this.project){this.suitePreview=preview;this.suitePreviewReady=true;await this.loadSuiteRevisions();}});if(ticket===this.suiteRequest)this.suitePreviewLoading=false;this.cd.markForCheck();}
  suiteSelection():Row {if(this.suiteMode==='static')return {case_ids:[...(this.suiteDraft['case_ids']||[])]};return Object.fromEntries(['search','component','type','external_id'].filter(k=>this.suiteDraft[k]?.trim()).map(k=>[k,this.suiteDraft[k].trim()]));}
  persistSuiteForm(){if(this.view!=='suites'||!this.suiteEditor)return;if(!this.suiteDraft['name']&&!this.suiteDraft['description']&&!Object.keys(this.suiteSelection()).length)return;this.saveRecovery({id:'suite-form:'+this.project,project:this.project,kind:'suite',title:this.suiteDraft['name']||t('ui.e73087a7e79c'),data:{draft:this.suiteDraft,mode:this.suiteMode}});}
  async newSuite(){const local=this.recoveryStore().get('suite-form:'+this.project);this.suiteDraft=structuredClone(local?.data.draft||{name:'',description:'',search:'',component:'',type:'',external_id:'',case_ids:[]});this.suiteMode=local?.data.mode||'dynamic';this.suitePickerSearch='';this.suiteEditor=true;this.suiteLaunch=false;this.planningTab='suites';await this.previewSuiteDraft();}
  async previewSuiteDraft(offset=0){this.persistSuiteForm();this.suitePreviewLoading=true;this.suitePreviewReady=false;const ticket=++this.suiteRequest,project=this.project;const selection=this.suiteMode==='static'?(this.suitePickerSearch.trim()?{search:this.suitePickerSearch.trim()}:{}):this.suiteSelection();await this.perform(async()=>{const preview=await this.post('suites/preview/?offset='+offset,{project,selection});if(ticket===this.suiteRequest&&project===this.project){this.suitePreview=preview;this.suitePreviewReady=true;await this.loadSuiteRevisions();}});if(ticket===this.suiteRequest)this.suitePreviewLoading=false;this.cd.markForCheck();}
  suiteDraftChanged(){this.suitePreviewReady=false;this.persistSuiteForm();}
  async changeSuiteMode(mode:string){this.suiteMode=mode;await this.previewSuiteDraft();}
  toggleSuiteCase(id:string,checked:boolean){const selected=new Set<string>(this.suiteDraft['case_ids']||[]);checked?selected.add(id):selected.delete(id);this.suiteDraft['case_ids']=[...selected];this.persistSuiteForm();}
  async closeSuiteEditor(){this.persistSuiteForm();this.suiteEditor=false;if(this.selectedSuite)await this.selectSuite(this.selectedSuite);}
  async createSuite(){if(!this.suiteDraft['name']?.trim()||(this.suiteMode==='static'&&!this.suiteDraft['case_ids']?.length))return;this.persistSuiteForm();await this.perform(async()=>{const suite=await this.post('suites/',{project:this.project,name:this.suiteDraft['name'].trim(),description:this.suiteDraft['description']||'',selection:this.suiteSelection()});this.removeRecovery('suite-form:'+this.project);this.suiteEditor=false;this.suites=await this.rows('suites/'+this.q()+'&limit=1000');await this.selectSuite(suite);this.notice=t('ui.b108ee960288');});}
  suiteReadyForRun(){return this.suitePreviewReady&&this.suitePreview['ready_count']>0&&!this.suitePreview['blocked_count'];}
  prepareSuiteRun(){if(!this.selectedSuite||!this.suiteReadyForRun())return;this.runDraft={name:this.selectedSuite['name']+t('ui.df354f316ee1'),suite:this.selectedSuite['id'],release:'',assignee:'',environment:'',parameters:'[{}]'};this.suiteLaunch=true;this.persistRunForm();}
  async openSuiteCase(version:Row){this.suiteEditor=false;this.view='library';await this.perform(async()=>{await this.loadView();await this.openCase(version);});}
  beginReference(kind:string){this.referenceKind=kind;this.referenceName='';this.referenceDescription='';}
  async createReference(type:string){if(!this.referenceName.trim())return;await this.perform(async()=>{await this.post(type+'/',{project:this.project,name:this.referenceName.trim(),description:this.referenceDescription,properties:{}});if(type==='releases')this.releases=await this.rows('releases/'+this.q());else this.environments=await this.rows('environments/'+this.q());this.referenceKind='';this.notice=type==='releases'?t('ui.64f38c3cbb7b'):t('ui.f7461e34d0b8');});}


  async createRun(){this.persistRunForm();await this.perform(async()=>{const data:Row={project:this.project,...this.runDraft,parameters:JSON.parse(this.runDraft['parameters']||'[{}]')};if(!data['suite'])delete data['suite'];if(!data['release'])delete data['release'];if(!data['assignee'])delete data['assignee'];data['environment']=this.environments.find(e=>e['id']===data['environment'])||{};const run=await this.createManualRun(data);if(!run)return;this.removeRecovery('run-form:'+this.project);this.runDraft={name:'',suite:'',release:'',assignee:'',environment:'',parameters:'[{}]'};this.runFormOpen=false;this.suiteLaunch=false;this.view='runs';await this.openRunData(run);});}
  async openRunData(run:Row,selectedExecution=''){
    clearTimeout(this.executionSearchTimer);this.executionListRequest++;
    if(this.currentRun?.['id']!==run['id']){this.executionSearch='';this.executionFilter='';}
    this.currentRun=run;this.execution=null;this.executions=[];this.executionsCount=0;this.executionsFilteredCount=0;this.executionsNext=null;this.executionSummary={total:0,statuses:{},unchecked:0};
    await Promise.all([this.refreshExecutionList(),this.refreshExecutionSummary()]);
    if(this.currentRun?.['id']!==run['id'])return;
    if(selectedExecution){const selected=await this.get('executions/'+selectedExecution+'/');if(selected.run!==run['id'])throw Error(t('ui.04bddb093094'));await this.openExecution(selected);}
    else if(this.executions[0])await this.openExecution(this.executions.find(e=>this.recoveryStore().get('execution:'+e.id))||this.executions.find(e=>e.status!=='PASSED')||this.executions[0]);
    this.rememberLocation();requestAnimationFrame(()=>window.scrollTo({top:0,behavior:'instant'}));
  }
  async loadMore(kind:string){
    if(kind==='executions'){
      if(this.executionsLoading||!this.executionsNext)return;
      const request=this.executionListRequest,runId=this.currentRun?.['id'],url=new URL(this.executionsNext,location.origin);this.executionsLoading=true;this.executionListError='';
      try{const data=await this.get(url.pathname.replace('/api/v1/','')+url.search);if(request!==this.executionListRequest||runId!==this.currentRun?.['id'])return;const existing=new Set(this.executions.map(ex=>ex['id']));this.executions.push(...data.results.filter((ex:Row)=>!existing.has(ex['id'])));this.executionsNext=data.next;this.executionsFilteredCount=data.count;}
      catch(e:any){if(request===this.executionListRequest&&runId===this.currentRun?.['id'])this.executionListError=e.error?.detail||t('ui.64cb0771cccd');}
      finally{if(request===this.executionListRequest){this.executionsLoading=false;this.cd.markForCheck();}}return;
    }
    await this.perform(async()=>{if(!this.runsNext)return;const url=new URL(this.runsNext,location.origin);const data=await this.get(url.pathname.replace('/api/v1/','')+url.search);this.runs.push(...data.results);this.runsNext=data.next;});
  }
  openRun(run:Row){this.perform(()=>this.openRunData(run));}
  async openExecution(ex:Row):Promise<boolean>{
    if(this.resettingRun)return false;
    const request=++this.executionNavigationRequest,runId=this.currentRun?.['id'];
    if(!await this.flushSteps()||request!==this.executionNavigationRequest)return false;
    let opened=false;
    await this.perform(async()=>{
      const [selected,attachments,history]=await Promise.all([this.get('executions/'+ex['id']+'/'),this.rows('attachments/'+this.q()+'&execution='+ex['id']),this.rows('audit/'+this.q()+'&target='+ex['id'])]);
      if(this.currentRun?.['id']!==runId||request!==this.executionNavigationRequest)return;
      if(selected.run!==runId)throw Error(t('ui.04bddb093094'));
      this.stepDecisions={};this.noteSteps.clear();this.execution=selected;this.attachments=attachments;this.history=history;
      this.activeStep=selected['snapshot'].steps?.[0]?.id||'';this.openSteps=new Set<string>((selected['snapshot'].steps||[]).map((s:Row)=>s['id']));
      this.saveState=t('ui.53e372b0ec24');this.restoreExecution();opened=!this.error;
    });
    if(opened&&!this.runnerPicker)this.revealExecution(!this.restoringWorkspace);
    return opened;
  }
  result(step:Row):Row{if(!this.execution)return {};return this.execution['results'][step['id']]??={status:'NOT_RUN',actual:''};}
  async saveStep(step:Row, ex=this.execution){
    if(!ex)return;const key=ex['id']+':'+step['id'];this.pending.set(key,{ex,step});
    const task=async()=>{this.saveState=t('ui.04e5a0ba0154');const current={...ex!['results'][step['id']]};
      try{const updated=await this.patch('executions/'+ex!['id']+'/step/',{revision:ex!['revision'],step_id:step['id'],...current});
        ex!['revision']=updated.revision;ex!['status']=updated.status;ex!['mixed_versions']=updated.mixed_versions;
        if(JSON.stringify(ex!['results'][step['id']])===JSON.stringify(current)){ex!['results'][step['id']]=updated.results[step['id']];this.pending.delete(key);}
        const i=this.executions.findIndex(x=>x['id']===ex!['id']);if(i>=0)this.executions[i]=ex!;if(this.currentRun?.['id']===ex!['run']){void this.refreshExecutionSummary();if(this.executionFilter)void this.refreshExecutionList();}
        this.saveState=this.pending.size?t('ui.382dd64dc0b2'):t('ui.4121ecf7e71f')+new Date().toLocaleTimeString('ru-RU');
      }catch(e:any){this.saveState=t('ui.c5805f8b9d79');this.error=e.status===409?t('ui.5fd699b28ef3'):JSON.stringify(e.error?.detail||e.error||t('ui.80df7b5c5857'));}this.persistExecution();this.cd.markForCheck();};
    this.saveChain=this.saveChain.then(task);await this.saveChain;
  }
  async flushSteps(){
    if(this.resettingRun)return false;
    if(this.saveTimer)clearTimeout(this.saveTimer);await this.saveChain;
    // Selecting a negative verdict is an intention, not a NOT_RUN observation.
    // It must be resolved before a transition can close or replace this execution.
    for(const sid of Object.keys(this.stepDecisions)){
      const step=this.execution?.['snapshot'].steps.find((s:Row)=>s['id']===sid);
      if(step&&this.result(step)['actual']?.trim())this.acceptStepDecision(step);
    }
    for(const {ex,step} of [...this.pending.values()]){
      if(ex===this.execution&&this.stepDecisions[step['id']])continue;
      await this.saveStep(step,ex);
    }
    if(Object.keys(this.stepDecisions).length){this.saveState=t('ui.8d68933a5c53');this.error=t('ui.f30e16767bf9');this.persistExecution();this.cd.markForCheck();return false;}
    return this.pending.size===0;
  }
  acceptStepDecision(step:Row){const sid=step['id'];if(this.execution&&this.stepDecisions[sid]&&this.result(step)['actual']?.trim()){this.result(step)['status']=this.stepDecisions[sid];delete this.stepDecisions[sid];if(this.error.startsWith(t('ui.7e49beaf50d5')))this.error='';this.pending.set(this.execution['id']+':'+sid,{ex:this.execution,step});}}
  observationChanged(step:Row,value:string){this.result(step)['actual']=value;this.autosave(step);}
  autosave(step:Row){if(!this.execution)return;this.acceptStepDecision(step);if(this.stepDecisions[step['id']]){this.persistExecution();return;}this.pending.set(this.execution['id']+':'+step['id'],{ex:this.execution,step});this.persistExecution();if(this.saveTimer)clearTimeout(this.saveTimer);this.saveState=t('ui.b2e9429ac3ce');this.saveTimer=setTimeout(()=>this.flushSteps(),700);}
  async setStatus(step:Row,status:string){if(!this.runEditable())return;this.activeStep=step['id'];if(['FAILED','BLOCKED','SKIPPED'].includes(status)&&!this.result(step)['actual']?.trim()){this.stepDecisions[step['id']]=status;this.openSteps.add(step['id']);this.saveState=t('ui.75e7d14af5b1');this.persistExecution();return;}delete this.stepDecisions[step['id']];this.result(step)['status']=status;this.autosave(step);await this.flushSteps();}
  @HostListener('window:beforeunload',['$event']) beforeUnload(event:BeforeUnloadEvent){this.persistWorkspace();if((this.view==='templates'&&this.templateDirty())||this.recoveryError&&(this.pending.size||(this.editor&&this.caseEditing&&JSON.stringify(this.draft)!==this.caseBaseline))){event.preventDefault();event.returnValue='';}}
  @HostListener('document:keydown',['$event']) shortcut(event:KeyboardEvent){if(this.dialogs.openDialogs.length||!event.altKey||!this.execution||this.currentRun?.['kind']!=='manual'||this.currentRun?.['state']!=='running')return;const step=this.execution['snapshot'].steps.find((s:Row)=>s['id']===this.activeStep);if(!step)return;if(event.key==='1'){event.preventDefault();this.setStatus(step,'PASSED');}if(event.key==='2'){event.preventDefault();this.setStatus(step,'FAILED');}}
  resettingRun=false;
  canResetRun(){return this.currentRun?.['kind']==='manual'&&(this.caseRole()==='owner'||(this.caseRole()==='editor'&&this.currentRun['author']===this.user?.['id']));}
  async resetRun(){
    if(!this.currentRun||this.resettingRun||this.finishingRun)return;
    const runId=this.currentRun['id'],selected=this.execution?.['id']||'';
    this.persistExecution();this.resettingRun=true;
    clearTimeout(this.saveTimer);
    try{
      await this.saveChain;
      let preview:Row|null=null;
      await this.perform(async()=>{preview=await this.get('runs/'+runId+'/reset/');});
      if(!preview)return;
      const info=preview as Row;
      const answer=await this.ask({title:t('ui.e1b88d55fa27'),message:'«'+this.currentRun['name']+t('ui.e8e9af85bf5d')+info['attempts']+t('ui.c119786c3a60')+info['marked_steps']+t('ui.4f3ccdec7ca4'),field:false,confirm:t('ui.9b842f5e74e0'),cancel:t('ui.8fbe9b75cbdf')});
      if(answer===null)return;
      await this.perform(async()=>{
        let updated:Row;
        try{updated=await this.post('runs/'+runId+'/reset/',{token:info['token'],confirm:true});}
        catch(e:any){if(e.status===409)throw new Error(e.error?.detail||t('ui.0503f8a3d1ed'));throw e;}
        this.pending.clear();this.stepDecisions={};this.noteSteps.clear();
        for(const entry of this.recoveryStore().entries())if(entry.kind==='execution'&&entry.data.run===runId)this.removeRecovery(entry.id);
        delete this.completionReasons[runId];this.execution=null;this.error='';
        this.executionSearch='';this.executionFilter='';this.resettingRun=false;
        await this.openRunData(updated,selected);
        this.notice=t('ui.b2a4acfbc1d2');
      });
    }finally{this.resettingRun=false;this.cd.markForCheck();}
  }
  async runTransition(state:string){
    if(this.finishingRun||this.resettingRun||!this.currentRun)return;this.finishingRun=true;const runId=this.currentRun['id'];
    try{
      if(!await this.flushSteps())return;
      let reason='';
      if(state==='completed'){
        let summary:Row|null=null;await this.perform(async()=>{summary=await this.get('runs/'+runId+'/completion/');});if(!summary)return;
        const info=summary as Row;
        const message=info['incomplete']?t('ui.690019f39f7c')+info['missing_required_steps']+t('ui.839271bd830f')+info['incomplete_cases']+t('ui.be5aa8d74dda'):t('ui.e49b3e52f8dd');
        const entered=await this.ask({title:t('ui.bbe1b7df9a65'),message,label:t('ui.4c93949dc519'),value:this.completionReasons[runId]||'',placeholder:t('ui.0ef872ff68fc'),required:!!info['incomplete'],field:!!info['incomplete'],confirm:info['incomplete']?t('ui.d2edfd45d840'):t('ui.3ff43d5df25b'),cancel:t('ui.b117dbf1687f')});
        if(entered===null)return;reason=entered;this.completionReasons[runId]=reason;
      }
      await this.perform(async()=>{const updated=await this.post('runs/'+runId+'/transition/',{state,reason});if(this.currentRun?.['id']===runId)this.currentRun=updated;this.notice=state==='completed'?t('ui.8da132c0fc71'):state==='paused'?t('ui.2b6580ce3524'):t('ui.5ae33555bf52');delete this.completionReasons[runId];});
    }finally{this.finishingRun=false;this.cd.markForCheck();}
  }
  async retry(){if(!await this.flushSteps())return;await this.perform(async()=>{const ex=await this.post('executions/'+this.execution!['id']+'/retry/',{});await Promise.all([this.refreshExecutionList(),this.refreshExecutionSummary()]);await this.openExecution(ex);});}
  async upload(event:Event,target:string){const input=event.target as HTMLInputElement;if(!input.files?.length)return;const data=new FormData();data.append('file',input.files[0]);data.append('project',this.project);if(target==='version')data.append('version',this.draft['id']);else{data.append('execution',this.execution!['id']);data.append('step_id',this.activeStep);}await this.perform(async()=>{await this.post('attachments/',data);this.attachments=await this.rows('attachments/'+this.q()+'&'+target+'='+(target==='version'?this.draft['id']:this.execution!['id']));});input.value='';}
  async saveCredential(){await this.perform(async()=>{await this.post('credentials/',this.credentialDraft);this.credentialDraft['token']='';this.credentials=await this.rows('credentials/');this.notice=t('ui.adda756ffc1a');});}
  async checkCredential(c:Row){await this.perform(async()=>{await this.post('credentials/'+c['id']+'/check/',{});this.credentials=await this.rows('credentials/');});}
  async revokeCredential(c:Row){await this.perform(async()=>{await firstValueFrom(this.http.delete('/api/v1/credentials/'+c['id']+'/'));this.credentials=await this.rows('credentials/');});}
  async connect(){await this.perform(async()=>{const r=await this.post('connections/',{...this.connectionDraft,project:this.project});this.notice=t('ui.decfc446d44b')+r.webhook_secret;this.connections=await this.rows('connections/'+this.q());});}
  async importFile(event:Event){const input=event.target as HTMLInputElement;if(!input.files?.length)return;const data=new FormData();data.append('project',this.project);data.append('file',input.files[0]);await this.perform(async()=>{await this.post('imports/',data);this.imports=await this.rows('imports/'+this.q());});input.value='';}
  autoObservation():string {
    const raw=this.execution?.['raw'] || {};
    return String(raw.raw?.reason || (raw.phases || []).filter((p:Row)=>p.error).map((p:Row)=>p.phase+': '+p.error).join('\n') || raw.error || '');
  }
  async importRetry(job:Row){await this.perform(async()=>{await this.post('imports/'+job['id']+'/retry/',{});this.imports=await this.rows('imports/'+this.q());});}
  async saveBinding(){await this.perform(async()=>{await this.post('bindings/',{...this.bindingDraft,project:this.project,step_ids:this.bindingDraft['step_ids'].split(',').map((s:string)=>s.trim()).filter(Boolean)});this.bindings=await this.rows('bindings/'+this.q());});}
  async addProject(){await this.perform(async()=>{await this.post('projects/',this.newProject);this.newProject={name:'',key:''};await this.loadProjects();});}
  async addUser(){await this.perform(async()=>{await this.post('users/',this.newUser);this.newUser={username:'',email:'',password:''};this.users=await this.get('users/');});}
  async addMember(){await this.perform(async()=>{this.members=await this.post('projects/'+this.project+'/members/',this.memberDraft);});}
  async markRead(n:Row){await this.perform(async()=>{await this.post('notifications/'+n['id']+'/read/',{});this.notifications=await this.rows('notifications/?limit=20');});}
  async savePlan(){await this.perform(async()=>{const configuration={...this.runDraft,parameters:JSON.parse(this.runDraft['parameters']||'[{}]'),environment:this.environments.find(e=>e['id']===this.runDraft['environment'])||{}};await this.post('plans/',{project:this.project,name:this.planName,configuration});this.notice=t('ui.9f8c5d478c36');});}
  async executePlan(plan:Row){await this.perform(async()=>{const run=await this.createManualRun({...plan['configuration'],name:plan['name']},'plans/'+plan['id']+'/execute/');if(!run)return;this.view='runs';await this.openRunData(run);});}
  async saveFilter(){await this.perform(async()=>{await this.post('filters/',{project:this.project,name:this.filterName,selection:{search:this.search,component:this.filterComponent,state:this.filterState,mode:this.libraryMode,task:this.filterTask}});this.notice=t('ui.9851eb6921e3');});}
  async saveView(){const name=await this.ask({title:t('ui.5dfc31cefd82'),label:t('ui.7fe48113d888'),required:true,maxLength:180});if(!name?.trim())return;this.filterName=name.trim();await this.saveFilter();}
  applyFilter(f:Row){this.search=f['selection'].search||'';this.filterComponent=f['selection'].component||'';this.filterState=f['selection'].state||'';this.filterTask=f['selection'].task||'';this.libraryMode=f['selection'].mode||'components';this.versionsOffset=0;this.go('library');}
  async changePassword(){await this.perform(async()=>{await this.post('password/',this.passwordDraft);this.passwordDraft={current:'',password:''};this.notice=t('ui.bdd881c6253e');});}
  async rotateCredential(c:Row){await this.perform(async()=>{if(!this.credentialDraft['token']){this.error=t('ui.0a67c354ebc8');return;}await this.patch('credentials/'+c['id']+'/',{token:this.credentialDraft['token']});this.credentialDraft['token']='';this.credentials=await this.rows('credentials/');});}
  shareRef:MatDialogRef<any>|null=null;shareMode='export';shareProject='';shareCaseIds:string[]=[];shareVersionIds:string[]=[];shareStructure=true;shareTemplate=true;shareTemplateOnly=false;shareBusy=false;shareError='';shareFile:File|null=null;sharePreview:Row|null=null;shareSelected=new Set<number>();shareResult:Row|null=null;
  openSharing(tpl:TemplateRef<any>,mode:string,version=''){
    this.shareMode=mode;this.shareProject=this.project;this.shareCaseIds=[...this.selectedLibrary];this.shareVersionIds=version?[version]:[];this.shareTemplateOnly=mode==='template';this.shareStructure=mode==='export';this.shareTemplate=true;this.shareError='';this.shareFile=null;this.sharePreview=null;this.shareResult=null;this.shareSelected.clear();
    this.shareRef=this.dialogs.open(tpl,{width:'760px',maxWidth:'96vw',maxHeight:'92vh',ariaLabel:mode==='import'?t('ui.492cf68a2fab'):t('ui.888a49462410')});
  }
  async sharingTask(fn:()=>Promise<void>){if(this.shareBusy)return;this.shareBusy=true;this.shareError='';if(this.shareRef)this.shareRef.disableClose=true;try{await fn();}catch(e:any){let err=e.error||e.message;if(err instanceof Blob){try{err=JSON.parse(await err.text());}catch{err=t('ui.bca6c7705c1c');}}this.shareError=typeof err==='string'?err:JSON.stringify(err);}finally{this.shareBusy=false;if(this.shareRef)this.shareRef.disableClose=false;this.cd.markForCheck();}}
  async shareLibraryAll(tpl:TemplateRef<any>){await this.perform(async()=>{const selected=await this.get('versions/selection/'+this.libraryQuery());if(!selected.case_ids.length)throw new Error(t('ui.fe660d2b0d87'));if(selected.case_ids.length>200)throw new Error(t('ui.7c98bc8525a1'));this.openSharing(tpl,'export');this.shareCaseIds=selected.case_ids;});}
  async downloadShare(){await this.sharingTask(async()=>{
    const body:Row={project:this.shareProject,structure:this.shareStructure,include_template:this.shareTemplate,template_only:this.shareTemplateOnly};
    if(this.shareVersionIds.length)body['version_ids']=this.shareVersionIds;else body['case_ids']=this.shareCaseIds;
    const r=await firstValueFrom(this.http.post('/api/v1/sharing/export/',body,{observe:'response',responseType:'blob'}));
    const url=URL.createObjectURL(r.body!);const a=document.createElement('a');a.href=url;a.download=r.headers.get('Content-Disposition')?.match(/filename="([^"\r\n]+)"/)?.[1]||'atlas-share.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  });}
  shareUploadBody(){const form=new FormData();form.append('project',this.shareProject);form.append('file',this.shareFile!);return form;}
  async readShareFile(event:Event){const input=event.target as HTMLInputElement;const file=input.files?.[0];if(!file)return;this.shareFile=file;this.sharePreview=null;this.shareResult=null;this.shareSelected.clear();await this.sharingTask(async()=>{this.sharePreview=await this.post('sharing/import/',this.shareUploadBody());for(const row of this.sharePreview!['rows'])if(row.kind==='atlas.case')this.shareSelected.add(row.index);});input.value='';}
  toggleShare(index:number){this.shareSelected.has(index)?this.shareSelected.delete(index):this.shareSelected.add(index);}
  async applyShare(){await this.sharingTask(async()=>{const form=this.shareUploadBody();form.append('apply','true');form.append('digest',this.sharePreview!['digest']);form.append('selected',JSON.stringify([...this.shareSelected]));form.append('structure',String(this.shareStructure));this.shareResult=await this.post('sharing/import/',form);if(this.project===this.shareProject){this.components=await this.rows('components/'+this.q()+'&limit=1000');this.treeReady='';await this.loadCatalog();await this.loadVersions();if(this.view==='dashboard')await this.loadDashboard();}});}
  async useSharedTemplate(index:number){if(!this.templateOwner)return;const candidate=this.sharePreview?.['templates'].find((t:Row)=>t['index']===index);if(!candidate)return;
    if(this.templateDirty()){const ok=await this.ask({title:t('ui.b2e59b5dcdd8'),message:t('ui.3d267afe52a0'),field:false,confirm:t('ui.c20163fda193')});if(ok===null)return;}
    this.templateDraft=candidate.modules.map((m:Row)=>({...structuredClone(this.defaultCaseTemplate['modules'].find((d:Row)=>d['id']===m['id'])),...m}));this.shareRef?.close();this.view='templates';this.navigationPending=true;this.rememberLocation();this.notice=t('ui.65532cdf1b7d');
  }
  async migrationFile(event:Event){const input=event.target as HTMLInputElement;if(!input.files?.length)return;await this.perform(async()=>{this.migrationData=JSON.parse(await input.files![0].text());this.migrationReport=await this.post('case-import/',{project:this.project,items:this.migrationData.items,dry_run:true});});}
  async applyMigration(){await this.perform(async()=>{this.migrationReport=await this.post('case-import/',{project:this.project,items:this.migrationData.items,dry_run:false});this.migrationData=null;});}
  async archiveCase(){await this.perform(async()=>{await this.post('versions/'+this.draft['id']+'/archive/',{});this.editor=null;await this.loadVersions();});}
  async addDefect(step:Row){const url=await this.ask({title:t('ui.2de6a657d880'),label:t('ui.d8f8a8c18546'),placeholder:'https://tracker.example/issue/123',required:true,url:true});if(!url)return;const result=this.result(step);result['links']??=[];result['links'].push({url,provider:'external'});this.autosave(step);await this.flushSteps();}
  get reportCsrf(){return document.cookie.match(/(?:^|;\s*)csrftoken=([^;]*)/)?.[1] || '';}
  async queueExport(format:string,run=false){await this.perform(async()=>{const job=await this.post('exports/',{project:this.project,format,options:run?{run:this.currentRun!['id']}:{}});this.notice=t('ui.4f915c096f51');});}
  async loadMatrix(){const r=await this.get('analytics/'+this.q()+'&matrix=1&offset='+this.matrixOffset+Object.entries(this.statsFilters).filter(([k,v])=>v).map(([k,v])=>'&'+k+'='+encodeURIComponent(v)).join(''));this.matrix=r.results;this.matrixCount=r.count;}
  async matrixPage(delta:number){this.matrixOffset=Math.max(0,this.matrixOffset+delta);await this.perform(()=>this.loadMatrix());}
  label(value:string){return value==='catalog'?t('ui.dd760bd789eb'):this.labels[value]||value;}
  count(status:string){return this.executionSummary['statuses']?.[status]||0;}
  exportUrl(format:string,run=false){return '/api/v1/export/'+this.q()+'&format='+format+(run?'&run='+this.currentRun!['id']:'');}
}
initializePresentation();
bootstrapApplication(App,{providers:[provideHttpClient(withXsrfConfiguration({cookieName:'csrftoken',headerName:'X-CSRFToken'}))]}).catch(console.error);
