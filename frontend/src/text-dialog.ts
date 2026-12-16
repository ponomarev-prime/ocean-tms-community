import {t,brand} from './i18n/messages';
import {Component,inject} from '@angular/core';
import {CommonModule} from '@angular/common';
import {FormsModule} from '@angular/forms';
import {MAT_DIALOG_DATA,MatDialogModule,MatDialogRef} from '@angular/material/dialog';
import {MatButtonModule} from '@angular/material/button';

export interface TextDialogData {
  title:string; message?:string; label?:string; value?:string; placeholder?:string;
  confirm?:string; cancel?:string; required?:boolean; field?:boolean; url?:boolean; maxLength?:number;
}
@Component({standalone:true,imports:[CommonModule,FormsModule,MatDialogModule,MatButtonModule],
  template:`<div class="app-dialog-heading"><h2 mat-dialog-title>{{data.title}}</h2><button type="button" class="dialog-close" [attr.aria-label]="t('ui.c1f02f0702f1')" (click)="ref.close(null)">×</button></div>
  <mat-dialog-content><p class="dialog-message" *ngIf="data.message">{{data.message}}</p>
    <label class="dialog-field" *ngIf="data.field!==false">{{data.label || t('ui.f869293c6253')}}<span *ngIf="data.required"> *</span>
      <textarea [(ngModel)]="value" [attr.aria-label]="data.label || t('ui.f869293c6253')" [attr.aria-required]="!!data.required" [attr.maxlength]="data.maxLength || 4000" [placeholder]="data.placeholder || ''" rows="3"></textarea>
    </label><p class="dialog-validation" *ngIf="data.required && !value.trim()">{{t('ui.e5558bd3b6bb')}}</p>
    <p class="dialog-validation" *ngIf="data.url && value.trim() && !validUrl()">{{t('ui.c978cc10c755')}}</p>
  </mat-dialog-content><mat-dialog-actions align="end"><button mat-stroked-button type="button" (click)="ref.close(null)">{{data.cancel || t('ui.8fbe9b75cbdf')}}</button><button mat-flat-button type="button" [disabled]="!valid()" (click)="ref.close(value.trim())">{{data.confirm || t('ui.b4d30cae5289')}}</button></mat-dialog-actions>`})
export class TextDialog {
  readonly t=t;readonly brand=brand;
  data=inject<TextDialogData>(MAT_DIALOG_DATA);ref=inject(MatDialogRef<TextDialog>);
  value=this.data.value||'';
  validUrl(){try{return ['http:','https:'].includes(new URL(this.value.trim()).protocol);}catch{return false;}}
  valid(){return (!this.data.required||!!this.value.trim())&&(!this.data.url||this.validUrl());}
}
