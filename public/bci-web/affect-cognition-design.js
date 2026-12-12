import {hashSeed} from './research-design.js';
import {seededRandom} from './robot-paradigm-engine.js';
export const TIMING=Object.freeze({baseline:180,digit:2,blank:.5,countdown:3,effort:15,rest:30,fixation:20,affectRating:20,midRest:120});
export const VIDEO_MANIFEST=Object.freeze([
 ['VID_508','positive','男孩近景笑声与表情',44.3],['VID_517','positive','小女孩与迷你马互动',44.9],['VID_522','positive','坐在楼梯上的孩子打瞌睡',36.7],['VID_712','positive','狗打开门离开动物医院',62],
 ['VID_1004','neutral','地面结冰与踩冰活动',35.5],['VID_1005','neutral','电风扇持续转动',30.6],['VID_1007','neutral','城市街道骑行视角',30.6],['VID_1013','neutral','电脑电源检修',35.7],
 ['VID_119','negative','低照度惊悚人物画面',32.4],['VID_121','negative','室内女性与黑暗环境',59.9],['VID_122','negative','厨房等室内环境惊悚画面',23.5],['VID_108','negative','树林、人物与武器画面',33.7],['VID_1002','practice','天空云层',20.5],
].map(([id,assigned_valence,description,duration_s])=>Object.freeze({id,assigned_valence,description,duration_s})));
export const EMOTION_V1=Object.freeze(['VID_712','VID_1013','VID_122','VID_1005','VID_522','VID_121','VID_517','VID_119','VID_1007','VID_108','VID_1004','VID_508']);
const PERMUTATIONS=[[0,1,2],[0,2,1],[1,0,2],[1,2,0],[2,0,1],[2,1,0]];
export function subjectVersion(subject){const m=String(subject).match(/(\d+)$/);if(!m||Number(m[1])<1)throw Error('被试编号需以正整数结尾，例如 S001');return (Number(m[1])-1)%6+1;}
function shuffle(items,random){const a=[...items];for(let i=a.length-1;i>0;i--){const j=Math.floor(random()*(i+1));[a[i],a[j]]=[a[j],a[i]];}return a;}
export function blockOrder(version){if(!Number.isInteger(version)||version<1||version>6)throw Error('版本需为 V1–V6');const base=PERMUTATIONS[version-1];return Array.from({length:3},(_,round)=>Array.from({length:3},(_,i)=>base[(i+round)%3])).flat();}
export function validateNbackBlock(row,count){
 if(!row||![0,1,2].includes(row.n)||!Array.isArray(row.digits)||row.digits.length!==count+row.n||!row.digits.every(x=>Number.isInteger(x)&&x>=1&&x<=9)||(row.n===0&&(!Number.isInteger(row.target)||row.target<1||row.target>9)))throw Error('N-back 序列的条件、长度、数字或目标无效');
 const trials=row.digits.map((digit,i)=>{const scored=i>=row.n;const match=scored&&digit===(row.n?row.digits[i-row.n]:row.target);return {digit,scored,expected:scored?(match?'f':'j'):null,target:row.target??null,trial:i+1};});
 if(trials.filter(x=>x.expected==='f').length!==count/2)throw Error('每个区块的匹配/非匹配必须各占一半');return trials;
}
export function nbackPlan(subject,practice=false,version=subjectVersion(subject),seed=20261124,override=null){
 if(!Number.isSafeInteger(Number(seed)))throw Error('随机种子需为整数');
 const random=seededRandom(hashSeed('V'+version,practice?'practice':'formal',Number(seed)));const count=practice?20:40;
 const defaultOrder=practice?[0,1,2]:blockOrder(version);const external=override?.[practice?'practice':'formal'];const order=external?.map?.(row=>row.n)??defaultOrder;
 if(external&&(!Array.isArray(external)||external.length!==defaultOrder.length))throw Error('导入区块数量不符合练习3块/正式9块');
 for(let i=0;i<order.length;i+=3)if(new Set(order.slice(i,i+3)).size!==3||order.slice(i,i+3).some(n=>![0,1,2].includes(n)))throw Error('每轮必须各含一个0/1/2-back区块');
 return order.map((n,index)=>{let row;if(external){row=external[index];}
  else{const target=5,digits=Array.from({length:n},()=>1+Math.floor(random()*9));for(const match of shuffle([...Array(count/2).fill(true),...Array(count/2).fill(false)],random)){const ref=n?digits[digits.length-n]:target;const choices=Array.from({length:9},(_,i)=>i+1).filter(x=>x!==ref);digits.push(match?ref:choices[Math.floor(random()*choices.length)]);}row={n,target,digits};}
  return {block:index+1,round:practice?0:Math.floor(index/3)+1,n,target:row.target??null,trials:validateNbackBlock(row,count),sequence_source:external?'imported_materials':'builtin_generated_fixed',version:'V'+version};
 });
}
export function emotionOrder(version,practice=false,orders=null){if(practice)return ['VID_1002'];const order=orders?.['V'+version]??(version===1?EMOTION_V1:null);if(!order)throw Error('缺少 V'+version+' 原始视频顺序，请导入材料配置或选择文档已给出的 V1');const required=VIDEO_MANIFEST.filter(x=>x.assigned_valence!=='practice').map(x=>x.id);if(!Array.isArray(order)||order.length!==12||new Set(order).size!==12||order.some(id=>!required.includes(id)))throw Error('视频顺序必须恰好包含全部12段正式刺激');return [...order];}
export function videoId(name){const match=String(name).match(/(?:^|[^A-Za-z0-9])VID_0*(\d+)(?=[^0-9]|$)/i);return match?'VID_'+Number(match[1]):null;}
export function validRating(v){return Number.isInteger(v)&&v>=1&&v<=9;}
export function responseResult(trial,key,rt){return {response:key??null,rt_ms:key?rt:null,correct:trial.scored?(key?key===trial.expected:false):null,omission:trial.scored&&!key,scored:trial.scored};}
export function parseMaterials(text){const v=JSON.parse(text);if(!v||v.schema!=='mindsoul-affect-cognition-v1')throw Error('材料配置 schema 不匹配');if(v.emotion_orders)for(let i=1;i<=6;i++)if(v.emotion_orders['V'+i])emotionOrder(i,false,v.emotion_orders);if(v.nback_versions)for(let i=1;i<=6;i++)if(v.nback_versions['V'+i])for(const practice of [true,false])nbackPlan('S001',practice,i,20261124,v.nback_versions['V'+i]);return v;}
