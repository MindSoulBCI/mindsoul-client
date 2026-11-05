export const MODEL_SERVICES = Object.freeze({
  text: { title: '文字识别', eyebrow: 'EEG TO TEXT', endpoint: 'http://182.150.59.12:8502/model-api/text/predict-32ch', action: '开始识别', result: '识别结果', contractReady: false },
});
const decode = bytes => new TextDecoder('latin1').decode(bytes).trim();
// Inspect only metadata. Never truncate, resample, reorder or send the original EEG.
export async function inspectModelFile(file) {
  const ext = file.name.split('.').pop().toLowerCase();
  if (!['edf','bdf'].includes(ext)) throw new Error('请选择 EDF 或 BDF 文件');
  if (file.size < 256) throw new Error('文件头不完整');
  const header = new Uint8Array(await file.slice(0,256).arrayBuffer());
  const field = (at, n) => decode(header.slice(at,at+n));
  const ns = Number(field(252,4)); const headerSize = Number(field(184,8));
  const records = Number(field(236,8)); const seconds = Number(field(244,8));
  if (!Number.isInteger(ns) || ns < 1 || ns > 1024 || headerSize !== 256+ns*256 || headerSize > file.size || !(seconds > 0) || !Number.isInteger(records) || records < -1)
    throw new Error('EDF/BDF 文件头无效');
  const bytes = new Uint8Array(await file.slice(256,headerSize).arrayBuffer());
  const labels = Array.from({length:ns}, (_,i) => decode(bytes.slice(i*16,i*16+16)));
  const indices = labels.map((_,i)=>i).filter(i=>!/annotations/i.test(labels[i]));
  const samples = labels.map((_,i)=>Number(decode(bytes.slice(ns*216+i*8,ns*216+i*8+8))));
  if (samples.some(n=>!Number.isInteger(n)||n<1)) throw new Error('采样点数无效');
  const rates = indices.map(i=>samples[i]/seconds);
  const bdf = ext === 'bdf' || header[0] === 255;
  const recordBytes = samples.reduce((a,b)=>a+b,0)*(bdf?3:2);
  const availableRecords = Math.floor((file.size-headerSize)/recordBytes);
  if (availableRecords < 1 || (records >= 0 && availableRecords < records)) throw new Error('EEG 数据不完整');
  return { format:bdf?'bdf':'edf', name:file.name, size:file.size, channels:indices.length, labels:indices.map(i=>labels[i]),
    rate:rates.every(v=>v===rates[0])?rates[0]:null, duration:(records < 0?availableRecords:records)*seconds };
}
export const ModelWorkspace = {
  props: { kind: { type:String, required:true } },
  data() { return { file:null, metadata:null, busy:false, error:'', loadVersion:0, dragOver:false }; },
  computed: {
    service() { return MODEL_SERVICES[this.kind]; },
    inputStatus() { return this.busy ? '读取中' : this.metadata ? this.metadata.channels === 32 ? '已选择' : '通道不匹配' : '未选择'; },
  },
  beforeUnmount() { this.loadVersion++; },
  methods: {
    async chooseFile(file) {
      if (!file) return;
      const version=++this.loadVersion;
      this.file=null;this.metadata=null;this.error='';this.busy=true;
      try {
        const metadata=await inspectModelFile(file);
        if(version!==this.loadVersion)return;
        this.file=file;this.metadata=metadata;
      } catch(error) { if(version===this.loadVersion)this.error=error.message; }
      finally { if(version===this.loadVersion)this.busy=false; }
    },
    clearFile() { this.loadVersion++;this.file=null;this.metadata=null;this.error='';this.busy=false;this.$refs.fileInput.value=''; },
    dropped(event) { this.dragOver=false; if(event.dataTransfer.files.length!==1){this.error='每次请选择一个文件';return;} this.chooseFile(event.dataTransfer.files[0]); },
    size(value) { return value >= 1048576 ? (value/1048576).toFixed(1)+' MB' : (value/1024).toFixed(1)+' KB'; },
  },
  template: `<article class="card model-workspace">
    <div class="page-heading"><div><p class="eyebrow">{{ service.eyebrow }}</p><h2>{{ service.title }}</h2></div><span class="model-status">模型待配置</span></div>
    <div class="model-layout"><div class="model-input-column">
      <div class="model-section-head"><h3>输入数据</h3><span class="model-small-tag">32 通道</span></div>
      <input ref="fileInput" class="model-file-input" type="file" accept=".edf,.bdf" :aria-label="service.title + '输入文件'" @change="chooseFile($event.target.files[0]); $event.target.value=''" />
      <button class="model-dropzone" :class="{dragover:dragOver}" :aria-busy="busy" @click="$refs.fileInput.click()" @dragover.prevent="dragOver=true" @dragleave.prevent="dragOver=false" @drop.prevent="dropped">
        <span class="model-upload-icon" aria-hidden="true">↑</span><strong>{{ busy ? '正在读取文件…' : metadata ? metadata.name : '选择 EEG 文件' }}</strong><span>EDF / BDF</span>
      </button>
      <div v-if="metadata" class="model-file-details"><dl><div><dt>通道数</dt><dd :class="{'model-invalid':metadata.channels!==32}">{{ metadata.channels }} / 32</dd></div><div><dt>采样率</dt><dd>{{ metadata.rate ? metadata.rate + ' Hz' : '多采样率' }}</dd></div><div><dt>时长</dt><dd>{{ metadata.duration.toFixed(1) }} s</dd></div><div><dt>文件大小</dt><dd>{{ size(metadata.size) }}</dd></div></dl><details><summary>通道列表</summary><p>{{ metadata.labels.join(' · ') }}</p></details><button class="ghost-btn" @click="clearFile">移除文件</button></div>
      <p v-if="error" class="model-error" role="alert">{{ error }}</p>
      <div class="model-service-row"><span>模型服务</span><span class="model-status">待配置</span></div>
      <details class="model-settings"><summary>服务设置</summary><label>接口地址<input :value="service.endpoint" readonly :placeholder="kind==='fmri'?'未配置':''" /></label><dl><div><dt>请求协议</dt><dd>待确认</dd></div><div><dt>输入规范</dt><dd>待确认</dd></div></dl></details>
      <div class="model-actions"><button class="primary-btn" disabled>{{ service.action }}</button></div>
    </div><div class="model-output-column"><div class="model-section-head"><h3>{{ service.result }}</h3><span class="model-small-tag">未运行</span></div>
      <div class="model-empty-result"><span class="model-result-symbol" aria-hidden="true">{{ kind==='text'?'Aa':'fMRI' }}</span><strong>暂无结果</strong></div>
      <div class="model-run-state" role="status"><div><span>输入文件</span><strong>{{ inputStatus }}</strong></div><div><span>模型状态</span><strong>待配置</strong></div><div><span>运行状态</span><strong>未开始</strong></div></div>
    </div></div>
  </article>`,
};
