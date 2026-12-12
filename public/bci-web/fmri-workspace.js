import {inspectModelFile} from './model-workspace.js';
import {FMRI_DEFAULT_BASE,serviceBase,serviceUrl,jsonRequest,submitFmri,artifactLinks,artifactBytes,validateFmriInput} from './fmri-api.js';
import {parseFmriNpy,drawFmriSlices} from './fmri-volume.js';
const KEY='bci.fmri.job.v2';
const phases={queued:'排队中',preprocessing:'预处理中',predicting:'预测中',completed:'已完成',failed:'失败'};
export const FmriWorkspace={
 data(){return{base:FMRI_DEFAULT_BASE,file:null,metadata:null,fileBusy:false,error:'',notice:'',healthy:null,healthBusy:false,
  uploading:false,polling:false,job:null,rawResult:null,links:[],downloading:'',volume:null,previewBusy:false,timeIndex:0,zIndex:15,
  disposed:false,fileVersion:0,requestVersion:0,pollTimer:null,pollWake:null,controller:null,submissionUnknown:false};},
 computed:{
  statusText(){return this.uploading?'提交中':this.submissionUnknown?'提交待确认':this.job?phases[this.job.status]||'状态待确认':'未开始';},
  taskOpen(){return Boolean(this.job&&!['completed','failed'].includes(this.job.status));},
  fileLocked(){return this.uploading||this.polling||this.taskOpen||this.previewBusy||!!this.downloading;},
  inputError(){if(!this.file)return '';try{validateFmriInput(this.file,this.metadata);return '';}catch(e){return e.message;}},
  canSubmit(){return Boolean(this.file&&!this.inputError&&!this.fileBusy&&!this.fileLocked&&!this.submissionUnknown&&!this.job);},
  npyLink(){return this.links.find(l=>l.key==='volume_npy');},
 },
 mounted(){try{this.base=localStorage.getItem('bci.fmri.base')||FMRI_DEFAULT_BASE;const saved=JSON.parse(localStorage.getItem(KEY)||'null');
  if(saved&&typeof saved.id==='string'&&typeof saved.status_url==='string'&&typeof saved.base==='string'){serviceUrl(saved.base,saved.status_url);this.job=saved;this.base=saved.base;this.notice='已有任务，可继续查询';}}
  catch{try{localStorage.removeItem(KEY);}catch{}}},
 beforeUnmount(){this.disposed=true;this.fileVersion++;this.pauseQuery();},
 watch:{timeIndex(){this.renderVolume();},zIndex(){this.renderVolume();}},
 methods:{
  persist(){try{if(this.job)localStorage.setItem(KEY,JSON.stringify(this.job));else localStorage.removeItem(KEY);}catch{}},
  async health(){if(this.healthBusy)return;this.error='';this.healthBusy=true;this.healthy=null;
   try{const base=serviceBase(this.base);await jsonRequest(base,'/health');this.healthy=true;try{localStorage.setItem('bci.fmri.base',base);}catch{}}
   catch(e){this.healthy=false;this.error='连接检测失败：'+e.message;}finally{this.healthBusy=false;}},
  async chooseFile(file){if(!file||this.fileLocked)return;const v=++this.fileVersion;this.fileBusy=true;this.error='';this.file=null;this.metadata=null;
   try{if(!/\.edf$/i.test(file.name))throw new Error('fMRI 接口只接受 EDF 文件');const m=await inspectModelFile(file);if(v!==this.fileVersion)return;this.file=file;this.metadata=m;}
   catch(e){if(v===this.fileVersion)this.error=e.message;}finally{if(v===this.fileVersion)this.fileBusy=false;}},
  newTask(){if(this.uploading||this.polling||this.previewBusy||this.downloading)return;this.fileVersion++;this.fileBusy=false;this.job=null;this.file=null;this.metadata=null;this.rawResult=null;this.links=[];this.volume=null;this.error='';this.notice='';this.submissionUnknown=false;this.persist();if(this.$refs.fileInput)this.$refs.fileInput.value='';},
  async submit(){if(!this.canSubmit)return;this.error='';this.notice='';this.uploading=true;this.controller=new AbortController();
   let base;
   try{base=serviceBase(this.base);validateFmriInput(this.file,this.metadata);}catch(e){this.error=e.message;this.uploading=false;return;}
   try{const policy=typeof window!=='undefined'&&window.__TAURI__?.core?.invoke?await window.__TAURI__.core.invoke('prepare_model_usage',{taskType:'EEG_FMRI'}):{usageMode:'test'};
    const inputUsage={requestId:'fmri-'+crypto.randomUUID(),taskType:'EEG_FMRI',usageMode:policy.usageMode,channelCount:this.metadata.channels,samplingRateHz:this.metadata.rate,validSamples:Math.round(this.metadata.duration*this.metadata.rate),sourceType:'uploaded_eeg'};
    const r=await submitFmri(base,this.file,this.metadata,{signal:this.controller.signal});
    this.job={id:r.job_id,status:r.status||'queued',status_url:r.status_url,base,submittedAt:Date.now(),model_id:r.model_id,inputUsage};this.persist();
   }catch(e){this.submissionUnknown=true;this.error=e.name==='AbortError'?'提交已中止，服务端任务状态待确认':e.message+'；提交状态待确认';}
   finally{this.uploading=false;this.controller=null;}
   if(this.job&&!this.disposed)await this.poll();},
  pauseQuery(){this.requestVersion++;this.controller?.abort();if(this.pollWake)this.pollWake();this.notice=this.job?'已停止查询':'';},
  waitPoll(){return new Promise(resolve=>{const done=()=>{clearTimeout(this.pollTimer);this.pollWake=null;resolve();};this.pollWake=done;this.pollTimer=setTimeout(done,2000);});},
  async poll(){if(this.disposed||!this.job||this.polling||this.uploading||this.downloading||this.previewBusy)return;this.polling=true;this.error='';this.notice='';const version=++this.requestVersion;const end=Date.now()+30*60*1000;
   try{while(version===this.requestVersion){if(Date.now()>end){this.notice='查询已超时，可稍后继续查询';break;}
    this.controller=new AbortController();const r=await jsonRequest(this.job.base,this.job.status_url,{signal:this.controller.signal});
    if(version!==this.requestVersion)break;
    if(typeof r.status!=='string'||!phases[r.status])throw new Error('服务返回了未识别的任务状态');
    this.job.status=r.status;this.rawResult=r;this.persist();
    if(r.status==='completed'){
     if(typeof window!=='undefined'&&window.__TAURI__?.core?.invoke&&!this.job.usageSettled){
      try{if(r.usage_record_id){const b=r.brain_token_billing;if(!(b?.billingEnabled===true&&(b.applied===true||b.idempotent===true||b.mode==='no_billable_usage')))throw Error('Token 结算未确认');}else{if(!this.job.inputUsage)throw Error('缺少计量元数据');Object.assign(this.rawResult,await window.__TAURI__.core.invoke('report_model_usage',{usage:this.job.inputUsage}));}this.job.usageSettled=true;this.persist();}catch(error){this.rawResult=null;throw error;}
     }
     this.links=artifactLinks(this.job.base,r);if(!this.links.length)this.notice='任务已完成，但返回结果中没有可识别的下载地址';break;}
    if(r.status==='failed'){this.error=typeof r.error==='string'?r.error:typeof r.detail==='string'?r.detail:r.error?.message||'服务端任务失败';break;}
    await this.waitPoll();
   }}catch(e){if(version===this.requestVersion)this.error=e.message+'；可继续查询同一任务';}
   finally{this.controller=null;this.polling=false;}},
  exportJob(){if(!this.rawResult)return;const href=URL.createObjectURL(new Blob([JSON.stringify({job:this.job,result:this.rawResult},null,2)],{type:'application/json'}));const a=document.createElement('a');a.href=href;a.download='fmri-job.json';document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(href),60000);},
  async readArtifact(link){const controller=new AbortController();this.controller=controller;const timer=setTimeout(()=>controller.abort(),120000);
   try{return await artifactBytes(this.job.base,link.url,{signal:controller.signal});}finally{clearTimeout(timer);if(this.controller===controller)this.controller=null;}},
  async preview(){if(!this.npyLink||this.previewBusy||this.downloading||this.polling)return;this.previewBusy=true;this.error='';
   try{this.volume=Vue.markRaw(parseFmriNpy(await this.readArtifact(this.npyLink)));this.timeIndex=0;await Vue.nextTick();this.renderVolume();}
   catch(e){this.error='预览失败：'+(e.name==='AbortError'?'下载已中止或超时':e.message);}
   finally{this.previewBusy=false;}},
  renderVolume(){if(this.volume)drawFmriSlices([this.$refs.axial,this.$refs.coronal,this.$refs.sagittal],this.volume,Number(this.timeIndex),Number(this.zIndex));},
  async download(link){if(this.downloading||this.previewBusy||this.polling)return;this.downloading=link.key;this.error='';
   try{const buffer=await this.readArtifact(link);const rawName=new URL(link.url).pathname.split('/').pop()||'';
    const suffix=rawName.match(/\.(nii\.gz|nii|npy|npz|json|csv|txt)$/i)?.[0]||({volume_4d_nifti:'.nii.gz',volume_npy:'.npy'}[link.key]||'.bin');
    const name='fmri-'+this.job.id.replace(/[^a-zA-Z0-9_-]/g,'').slice(0,24)+'-'+link.key+suffix;
    const href=URL.createObjectURL(new Blob([buffer]));const a=document.createElement('a');a.href=href;a.download=name;document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(href),60000);this.notice='下载已请求：'+name;
   }catch(e){this.error='下载失败：'+(e.name==='AbortError'?'操作已中止或超时':e.message);}finally{this.downloading='';}},
 },
 template:`<article class="card model-workspace fmri-workspace">
 <div class="page-heading"><div><p class="eyebrow">EEG TO FMRI</p><h2>EEG 转 fMRI</h2></div><span class="model-status">探索性预测</span></div>
 <div class="model-layout"><div class="model-input-column">
 <div class="model-section-head"><h3>输入数据</h3><span class="model-small-tag">32 通道 · ≥42 s</span></div>
 <input ref="fileInput" class="model-file-input" type="file" accept=".edf" aria-label="fMRI 输入 EDF" :disabled="fileLocked||!!job" @change="chooseFile($event.target.files[0]);$event.target.value=''" />
 <button class="model-dropzone" :disabled="fileLocked||!!job" :aria-busy="fileBusy" @click="$refs.fileInput.click()" @dragover.prevent @drop.prevent="!fileLocked&&!job&&chooseFile($event.dataTransfer.files[0])"><span class="model-upload-icon" aria-hidden="true">↑</span><strong>{{fileBusy?'正在读取文件…':metadata?metadata.name:'选择 EEG 文件'}}</strong><span>EDF</span></button>
 <div v-if="metadata" class="model-file-details"><dl><div><dt>通道数</dt><dd>{{metadata.channels}} / 32</dd></div><div><dt>采样率</dt><dd>{{metadata.rate?metadata.rate+' Hz':'多采样率'}}</dd></div><div><dt>时长</dt><dd>{{metadata.duration.toFixed(1)}} s</dd></div><div><dt>文件大小</dt><dd>{{(metadata.size/1048576).toFixed(2)}} MB</dd></div></dl><details><summary>通道列表</summary><p>{{metadata.labels.join(' · ')}}</p></details></div>
 <p v-if="inputError" class="model-error">{{inputError}}</p>
 <div class="model-service-row"><span>模型服务</span><span class="model-status">{{healthy===true?'可访问':healthy===false?'连接失败':'未检测'}}</span></div>
 <details class="model-settings"><summary>服务设置</summary><label>服务地址<input v-model="base" type="url" :disabled="fileLocked||!!job||healthBusy" @input="healthy=null" /></label><button class="ghost-btn" :disabled="healthBusy||fileLocked" @click="health">{{healthBusy?'检测中…':'检测连接'}}</button><dl><div><dt>输入</dt><dd>32 通道 EDF</dd></div><div><dt>最短时长</dt><dd>42 s</dd></div><div><dt>预处理</dt><dd>200 Hz · 平均参考</dd></div><div><dt>陷波</dt><dd>60 Hz</dd></div><div><dt>滤波</dt><dd>0.5–70 Hz</dd></div><div><dt>输出</dt><dd>64 × 64 × 30 × T</dd></div></dl></details>
 <div class="model-actions"><button class="primary-btn" :disabled="!canSubmit" @click="submit">{{uploading?'提交中…':'开始转换'}}</button><div class="button-row"><button v-if="job" class="secondary-btn" :disabled="uploading||polling||previewBusy||!!downloading" @click="poll">{{polling?'查询中…':'继续查询'}}</button><button v-if="polling||uploading" class="ghost-btn" @click="pauseQuery">{{uploading?'中止上传':'停止查询'}}</button><button v-if="job||file||submissionUnknown" class="ghost-btn" :disabled="uploading||polling||previewBusy||!!downloading" @click="newTask">新建任务</button></div></div>
 </div><div class="model-output-column"><div class="model-section-head"><h3>预测结果</h3><span class="model-small-tag" role="status">{{statusText}}</span></div>
 <div v-if="!volume" class="model-empty-result"><span class="model-result-symbol" aria-hidden="true">fMRI</span><strong>{{job?.status==='completed'?'结果已就绪':'暂无结果'}}</strong><button v-if="npyLink" class="secondary-btn" :disabled="previewBusy||!!downloading||polling" @click="preview">{{previewBusy?'正在读取…':'加载切片预览'}}</button></div>
 <div v-else class="fmri-preview"><div class="fmri-slices"><figure><canvas ref="axial" aria-label="预测体积横断切片"></canvas><figcaption>横断 · Z={{zIndex}}</figcaption></figure><figure><canvas ref="coronal" aria-label="预测体积冠状切片"></canvas><figcaption>冠状 · Y=32</figcaption></figure><figure><canvas ref="sagittal" aria-label="预测体积矢状切片"></canvas><figcaption>矢状 · X=32</figcaption></figure></div><label>时间帧 {{Number(timeIndex)+1}} / {{volume.shape[0]}}<input type="range" min="0" :max="volume.shape[0]-1" step="1" v-model.number="timeIndex" /></label><label>横断切片 {{zIndex}}<input type="range" min="0" max="29" step="1" v-model.number="zIndex" /></label><span class="model-small-tag">预测体积 · 体素坐标</span></div>
 <dl v-if="job" class="fmri-job-meta"><div><dt>任务编号</dt><dd>{{job.id}}</dd></div><div v-if="job.model_id"><dt>模型</dt><dd>{{job.model_id}}</dd></div></dl>
 <div v-if="rawResult" class="fmri-artifacts"><button class="ghost-btn" @click="exportJob">任务信息</button><button v-for="link in links" :key="link.key" class="secondary-btn" :disabled="!!downloading||previewBusy||polling" @click="download(link)">{{downloading===link.key?'下载中…':link.label}}</button></div>
 <p v-if="error" class="model-error" role="alert">{{error}}</p><p v-if="notice" class="fmri-notice" role="status">{{notice}}</p>
 </div></div></article>`,
};
