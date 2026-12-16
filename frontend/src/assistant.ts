import {Component, Input, OnChanges, OnDestroy, ViewChild, ElementRef, ChangeDetectorRef, inject} from '@angular/core';
import {CommonModule} from '@angular/common';
import {FormsModule} from '@angular/forms';
import {HttpClient} from '@angular/common/http';
import {firstValueFrom} from 'rxjs';
import {t} from './i18n/messages';

type Role = 'author'|'reviewer'|'chat';
type Target = {model:string, effort:string, destination:string};
type Preview = Target & {payload:string, ticket:string, role:Role, text:string};

@Component({
  selector:'tms-assistant', standalone:true, imports:[CommonModule,FormsModule],
  templateUrl:'./assistant.html', styleUrls:['./assistant.css']
})
export class Assistant implements OnChanges, OnDestroy {
  @Input({required:true}) project='';
  @ViewChild('approval') approval?:ElementRef<HTMLDialogElement>;
  private http=inject(HttpClient);
  private change=inject(ChangeDetectorRef);
  private generation=0;
  readonly t=t;
  routes:Partial<Record<Role,Target>>={};
  mode:'cases'|'chat'='cases';
  turns:{question:string,answer:string}[]=[];
  question='';
  includeLast=false;
  get chatText(){
    if(!this.includeLast || !this.turns.length)return this.question;
    const last=this.turns[this.turns.length-1];
    return this.t('assistant.previous')+'\n'+last.question+'\n'+last.answer+'\n\n'+this.t('assistant.next')+'\n'+this.question;
  }
  clearChat(){this.turns=[];this.question='';this.includeLast=false;}
  example='todo';
  source=''; draft=''; comments=''; error='';
  busy=false;
  preview?:Preview;
  get url(){return '/api/v1/projects/'+this.project+'/assistant/';}

  ngOnChanges(){
    this.generation++;
    this.cancel();
    this.source=this.draft=this.comments=this.error='';
    this.clearChat();
    this.routes={};
    void this.run(async current=>{
      const routes=await firstValueFrom(this.http.get<Partial<Record<Role,Target>>>(this.url));
      if(current())this.routes=routes;
    });
  }
  ngOnDestroy(){this.generation++;}
  private async run(request:(current:()=>boolean)=>Promise<void>){
    const id=this.generation;
    const current=()=>this.generation===id;
    this.busy=true;this.error='';
    try{await request(current);}
    catch(e:any){
      if(current()){
        this.cancel();
        this.error=typeof e.error?.detail==='string'?e.error.detail:t('assistant.failure');
      }
    }finally{
      if(current()){this.busy=false;this.change.markForCheck();}
    }
  }
  sample(){
    this.source=this.example==='todo'?t('assistant.sampleSource'):t('assistant.outlineSource');
    this.draft=this.example==='todo'?t('assistant.sampleDraft'):t('assistant.outlineDraft');
    this.comments='';
  }
  cancel(){this.approval?.nativeElement.close();this.preview=undefined;}
  prepare(role:Role){
    if(this.busy||!this.routes[role])return;
    const text=role==='chat'?this.chatText:role==='author'?this.source:this.draft;
    if(!text.trim())return;
    void this.run(async current=>{
      const result=await firstValueFrom(this.http.post<Preview>(this.url,{role,text}));
      if(!current())return;
      this.preview={...result,role,text};
      this.change.detectChanges();
      this.approval?.nativeElement.showModal();
    });
  }
  send(){
    if(!this.preview||this.busy)return;
    const {role,text,ticket}=this.preview;
    this.cancel();
    void this.run(async current=>{
      const result=await firstValueFrom(this.http.post<{answer:string}>(this.url,{role,text,ticket}));
      if(!current())return;
      if(role==='chat'){
        this.turns.push({question:this.question,answer:result.answer});
        this.question='';this.includeLast=false;
      }else if(role==='author'){this.draft=result.answer;this.comments='';}
      else this.comments=result.answer;
    });
  }
}
