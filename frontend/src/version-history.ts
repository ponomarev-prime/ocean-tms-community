import {t,brand} from './i18n/messages';
import {Component,Input,Output,EventEmitter,OnChanges,inject,ChangeDetectorRef} from '@angular/core';
import {CommonModule} from '@angular/common';
import {FormsModule} from '@angular/forms';
import {HttpClient} from '@angular/common/http';
import {MatDialog} from '@angular/material/dialog';
import {firstValueFrom} from 'rxjs';
import {TextDialog} from './text-dialog';
type Row=Record<string,any>;
@Component({selector:'tms-version-history',standalone:true,imports:[CommonModule,FormsModule],template:`
<section class="version-history" *ngIf="data">
  <div class="version-summary" [attr.aria-label]="t('ui.a9d821fc8715')">
    <span>{{t('ui.017daed2e922')}} <button *ngIf="data.latest_approved_id;else none" (click)="openVersion.emit(data.latest_approved_id)">{{t('ui.aa7c5ba4306f',{p0:(number(data.latest_approved_id))})}}</button><ng-template #none>{{t('ui.b8dbb45818c4')}}</ng-template></span>
    <span *ngIf="data.unfinished_version_id">{{t('ui.8a8f249dc573')}} <button (click)="openVersion.emit(data.unfinished_version_id)">{{t('ui.cc6d4ea1e502',{p0:(number(data.unfinished_version_id)),p1:(state(row(data.unfinished_version_id)?.state))})}}</button></span>
  </div>
  <div *ngIf="expanded" class="versions-detail">
    <h2>{{t('ui.1a8aba92d369')}}</h2><p class="muted">{{t('ui.61c05be8fff3')}}</p>
    <p role="alert" *ngIf="error" class="version-error">{{error}}</p>
    <div class="versions-table"><table><thead><tr><th>{{t('ui.c39948923340')}}</th><th>{{t('ui.ca285db3dd75')}}</th><th>{{t('ui.92c334ee665d')}}</th><th>{{t('ui.0a39fbc65169')}}</th><th>{{t('ui.cad123465b9e')}}</th></tr></thead><tbody>
      <tr *ngFor="let v of data.versions" [attr.data-version-id]="v.id" [class.current]="v.id===versionId">
        <td><button (click)="openVersion.emit(v.id)" [attr.aria-label]="t('ui.5f823ea238fd')+v.number">{{t('ui.aa7c5ba4306f',{p0:(v.number)})}}</button><span *ngIf="v.id===versionId"> {{t('ui.0b7f8b387b02')}}</span></td>
        <td>{{state(v.state)}}</td><td>{{v.author?.username}}<small *ngIf="v.reviewer">{{v.reviewer.username}}</small></td><td>{{v.created_at | date:'dd.MM.yyyy HH:mm'}}</td>
        <td><button *ngIf="v.can_restore" [disabled]="busy" (click)="restore(v)" [attr.aria-label]="t('ui.163be2ff49e7')+v.number+t('ui.1b97322e98ba')">{{t('ui.bf09efdfe480')}}</button>
          <details *ngIf="v.events.length"><summary>{{t('ui.57da0b70b16b')}}</summary><p *ngFor="let e of v.events">{{e.created_at | date:'dd.MM HH:mm'}} · {{e.actor?.username}} · {{eventName(e.action)}}<br>{{e.comment}}</p></details></td>
      </tr></tbody></table></div>
    <div class="compare-controls"><label>{{t('ui.9b74dd674e13')}} <select [attr.aria-label]="t('ui.a1979619b4db')" [(ngModel)]="other" (ngModelChange)="compare()"><option *ngFor="let v of data.versions" [value]="v.id">{{t('ui.abbecc9ea8ca',{p0:(v.number),p1:(state(v.state))})}}</option></select></label><button (click)="load()" [disabled]="busy">{{t('ui.68ddc9e7afe4')}}</button></div>
    <section class="version-comparison" *ngIf="diff" [attr.aria-label]="t('ui.00ddbd54b1f9')">
      <h3>{{t('ui.28c9d789b551',{p0:(diff.before.number),p1:(diff.after.number)})}}</h3><p *ngIf="diff.identical">{{t('ui.5cc6d8038325')}}</p>
      <article *ngFor="let f of diff.fields" class="difference"><h4>{{fieldName(f.field)}}</h4><div class="difference-pair"><div><small>{{t('ui.4fae346e6c26')}}</small><pre>{{display(f.before)}}</pre></div><div><small>{{t('ui.d3ae3e198693')}}</small><pre>{{display(f.after)}}</pre></div></div></article>
      <article *ngFor="let s of diff.steps.added" class="difference"><h4>{{t('ui.55f947f758c7',{p0:(s.kind==='expected'?t('ui.d4ccdf574e7e'):t('ui.7b5a510cc0d3'))})}}</h4><p>{{s.action}}</p><small>{{s.id}}</small></article>
      <article *ngFor="let s of diff.steps.removed" class="difference"><h4>{{t('ui.03c45b762490',{p0:(s.kind==='expected'?t('ui.d4ccdf574e7e'):t('ui.7b5a510cc0d3'))})}}</h4><p>{{s.action}}</p><small>{{s.id}}</small></article>
      <article *ngFor="let s of diff.steps.changed" class="difference"><h4>{{t('ui.e48284ba6b21',{p0:(s.id)})}}</h4><div *ngFor="let f of s.fields"><strong>{{fieldName(f.field)}}</strong><div class="difference-pair"><div><small>{{t('ui.4fae346e6c26')}}</small><pre>{{display(f.before)}}</pre></div><div><small>{{t('ui.d3ae3e198693')}}</small><pre>{{display(f.after)}}</pre></div></div></div></article>
      <p *ngFor="let s of diff.steps.moved">{{t('ui.2396006a4b89',{p0:(s.id),p1:(s.before_index+1),p2:(s.after_index+1),p3:(s.before_parent_id||t('ui.81d6cd8e8300')),p4:(s.after_parent_id||t('ui.81d6cd8e8300'))})}}</p>
    </section>
  </div>
</section><p *ngIf="!data&&error" role="alert">{{error}}</p>`,styles:[`
:host{display:block}.version-summary{display:flex;flex-wrap:wrap;gap:16px;padding:10px 24px;border-bottom:1px solid #eee7f5;font-size:12px;color:#766787}button{font:inherit;border:1px solid #e6dcef;background:white;color:#7047bd;border-radius:6px;padding:6px 9px;cursor:pointer}button:disabled{opacity:.5;cursor:default}.versions-detail{padding:20px 24px}h2{font-size:18px}h3{font-size:15px}h4{font-size:13px;margin:0 0 8px}.muted,small{color:#7b6d87;font-size:11px}.versions-table{overflow:auto}table{width:100%;border-collapse:collapse;font-size:12px}td,th{text-align:left;padding:10px;border-bottom:1px solid #eee7f5}td small{display:block}.current{background:#f5effe}.compare-controls{display:flex;gap:12px;flex-wrap:wrap;align-items:center;margin:20px 0}select{padding:8px;margin-left:8px;border:1px solid #e6dcef;border-radius:6px}.difference{padding:12px 0;border-bottom:1px solid #eee7f5}.difference-pair{display:grid;grid-template-columns:1fr 1fr;gap:14px}.difference-pair>div{min-width:0;background:#faf8fd;padding:10px}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit;font-size:12px;margin:8px 0}.version-error{color:#ad3252;background:#fff1f4;padding:10px}@media(max-width:760px){.versions-detail{padding:12px}.difference-pair{grid-template-columns:1fr}.version-summary{padding:10px 12px}}
`]})
export class VersionHistory implements OnChanges {
  readonly t=t;readonly brand=brand;
  @Input() versionId='';@Input() expanded=false;@Output() openVersion=new EventEmitter<string>();
  http=inject(HttpClient);cd=inject(ChangeDetectorRef);dialogs=inject(MatDialog);
  data:Row|null=null;diff:Row|null=null;other='';error='';busy=false;ticket=0;compareTicket=0;
  ngOnChanges(changes:Row){if(changes['versionId']&&this.versionId)void this.load();}
  row(id:string){return this.data?.['versions'].find((v:Row)=>v['id']===id);}
  number(id:string){return this.row(id)?.['number'];}
  state(value:string){return ({draft:t('ui.65fd24f1cb37'),review:t('ui.b8cbb84551f0'),approved:t('ui.60a9d567161e'),catalog:t('ui.d0ef3540b088')} as Row)[value]||value;}
  eventName(value:string){return ({'version.submit':t('ui.c5ee06898cd3'),'version.approve':t('ui.7ee26c8d0446'),'version.reject':t('ui.d3ce92efa15d'),'version.restore':t('ui.e81f5d5cc846')} as Row)[value]||value;}
  fieldName(value:string){const key=value.replace('payload.','');return ({title:t('ui.0918b4ba9268'),description:t('ui.b3680f2cba5f'),goal:t('ui.1d6ae78731cd'),origin:t('ui.b3684f6e2e33'),preconditions:t('ui.0e5fab0ddbc5'),data:t('ui.63c106ebeeee'),setup:t('ui.5ea5c68f20d4'),cleanup:t('ui.b0f05e6f3d99'),instructions:t('ui.3cef8d61e0ad'),notes:t('ui.12d873efee4b'),links:t('ui.662fb36fbad5'),tags:t('ui.a2800083983f'),priority:t('ui.0e5ac36d3f46'),type:t('ui.d4a6795c199f'),components:t('ui.1e8466ebebaf'),attachments:t('ui.6d356a0d7273'),template_snapshot:t('ui.fff8b34d92da'),action:t('ui.42a2c238cab3'),expected:t('ui.2c2f44a8b41d'),required:t('ui.f9e06efc25f3'),parent_id:t('ui.0fe0d1109065'),kind:t('ui.ebd22ff9a345')} as Row)[key]||key;}
  display(value:any):string{return value===null||value===undefined?t('ui.011e1ca54824'):typeof value==='object'?JSON.stringify(value,null,2):String(value);}
  async load(){const ticket=++this.ticket;this.compareTicket++;this.data=null;this.diff=null;this.error='';try{const data=await firstValueFrom(this.http.get<Row>('/api/v1/versions/'+this.versionId+'/history/'));if(ticket!==this.ticket)return;this.data=data;const versions=data['versions'];const index=versions.findIndex((v:Row)=>v['id']===this.versionId);this.other=versions[index+1]?.id||versions.find((v:Row)=>v['id']!==this.versionId)?.id||this.versionId;await this.compare();}catch(e:any){if(ticket===this.ticket)this.error=e.error?.detail||t('ui.ba3aef863acf');}finally{this.cd.markForCheck();}}
  async compare(){const ticket=++this.compareTicket;const id=this.versionId;this.diff=null;try{const diff=await firstValueFrom(this.http.get<Row>('/api/v1/versions/'+id+'/compare/?other='+this.other));if(ticket===this.compareTicket&&id===this.versionId)this.diff=diff;}catch(e:any){if(ticket===this.compareTicket)this.error=e.error?.detail||t('ui.f953044ef5ba');}finally{this.cd.markForCheck();}}
  async restore(v:Row){if(!this.data||this.busy)return;const accepted=await firstValueFrom(this.dialogs.open(TextDialog,{data:{title:t('ui.163be2ff49e7')+v['number']+'?',message:t('ui.0f0c7b10db4b'),field:false,confirm:t('ui.d7a8cd7e5e5f')}}).afterClosed());if(accepted===null||accepted===undefined)return;this.busy=true;this.error='';try{const result=await firstValueFrom(this.http.post<Row>('/api/v1/versions/'+v['id']+'/restore/',{revision:v['revision'],latest_version_id:this.data['latest_version_id'],latest_revision:this.data['latest_revision']}));this.openVersion.emit(result['id']);}catch(e:any){this.error=e.error?.detail||t('ui.4cbb5f18a38e');}finally{this.busy=false;this.cd.markForCheck();}}
}
