import {t,brand} from './i18n/messages';
import {Component,inject,ChangeDetectorRef} from '@angular/core';
import {CommonModule} from '@angular/common';
import {FormsModule} from '@angular/forms';
import {MAT_DIALOG_DATA,MatDialogModule,MatDialogRef} from '@angular/material/dialog';
import {MatButtonModule} from '@angular/material/button';
@Component({standalone:true,imports:[CommonModule,FormsModule,MatDialogModule,MatButtonModule],
styles:[`:host{display:block;background:#fff;color:#403149;font-family:Arial,sans-serif}h2{font-family:Arial,sans-serif!important;font-size:21px}p{font-size:13px}fieldset{border:1px solid #e4e0ee;border-radius:8px;margin:14px 0;padding:14px}label{display:grid;gap:5px;margin:10px 0;font-size:13px}input{padding:10px;border:1px solid #d9d2e7;border-radius:6px;min-width:0;font:inherit}legend{font-weight:600}small{color:#757085}`],
template:`<h2 mat-dialog-title>{{t('ui.468f5d1c79f6')}}</h2><mat-dialog-content>
<p role="alert" *ngIf="error">{{error}}</p><p>{{data.name}}</p><p>{{t('ui.db11658747de')}}</p>
<fieldset *ngFor="let id of ids"><legend>{{data.policy.component_names[id]}}</legend>
<small *ngIf="sources[id]==='project'">{{t('ui.c6e55f481fe7')}}</small>
<small *ngIf="sources[id]==='environment'">{{t('ui.0bd828b48816')}}</small>
<small *ngIf="sources[id]==='ci'">{{t('ui.842d10d33884',{p0:(data.suggestions[id].recorded_at | date:'dd.MM.yyyy HH:mm')})}}</small>
<small *ngIf="!sources[id]">{{t('ui.49983cd348c7')}}</small>
<label *ngFor="let field of data.policy.required_fields">{{data.fields[field]}} *
<input [attr.aria-label]="data.fields[field]+' '+data.policy.component_names[id]" [(ngModel)]="values[id][field]" maxlength="4096" required>
</label></fieldset><p *ngIf="!valid()">{{t('ui.905b2c837698')}}</p>
<small>{{t('ui.868a3534f9c9')}}</small>
</mat-dialog-content><mat-dialog-actions align="end"><button mat-stroked-button [disabled]="busy" (click)="ref.close(null)">{{t('ui.8fbe9b75cbdf')}}</button>
<button mat-flat-button [disabled]="busy||!valid()" (click)="submit()">{{t('ui.310894d31897')}}</button></mat-dialog-actions>`})
export class RunPassportDialog {
  readonly t=t;readonly brand=brand;
 data=inject(MAT_DIALOG_DATA);ref=inject(MatDialogRef<RunPassportDialog>);
 cd=inject(ChangeDetectorRef);busy=false;error='';
 async submit(){if(this.busy||!this.valid())return;this.busy=true;this.error='';this.ref.disableClose=true;
 try{const run=await this.data.submit(this.values);this.ref.close(run);}
 catch(e:any){this.error=e.status===0?t('ui.40174ef00bbf'):typeof e.error?.detail==='string'?e.error.detail:JSON.stringify(e.error||e.message);}
 finally{this.busy=false;this.ref.disableClose=false;this.cd.markForCheck();}}
 ids=Object.keys(this.data.policy.baseline);values:any=structuredClone(this.data.components||{});
 sources:Record<string,string>={};
 constructor(){
   for(const id of this.ids){
     const current=this.values[id]??={};
     if(Object.values(current).some(Boolean)){this.sources[id]='environment';continue;}
     const hint=this.data.suggestions?.[id];
     if(!hint || (this.data.selectedEnvironment && hint.source==='ci'))continue;
     for(const field of this.data.policy.required_fields){
       if(hint.values[field]){current[field]=hint.values[field];this.sources[id]=hint.source;}
     }
   }
 }
 valid(){return this.ids.every(id=>this.data.policy.required_fields.every((f:string)=>{const v=(this.values[id][f]||'').trim();return !!v&&(f!=='sha'||/^(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64})$/.test(v))&&(f!=='digest'||/^sha256:[a-fA-F0-9]{64}$/.test(v));}));}
}
