export function eyeFeatures(l){
 if(!l || l.length<478)return null;
 const ratio=(iris,a,b,c,d)=>{const w=Math.hypot(l[a].x-l[b].x,l[a].y-l[b].y);const h=Math.hypot(l[c].x-l[d].x,l[c].y-l[d].y);if(w<.008||h/w<.12)return null;return [(l[iris].x-(l[a].x+l[b].x)/2)/w,(l[iris].y-(l[c].y+l[d].y)/2)/w];};
 const a=ratio(468,33,133,159,145),b=ratio(473,362,263,386,374);if(!a||!b)return null;
 const width=Math.hypot(l[234].x-l[454].x,l[234].y-l[454].y);if(width<.1)return null;
 return [1,...a,...b,(l[1].x-.5)/width,(l[1].y-.5)/width,(l[33].y-l[263].y)/width,(l[1].x-(l[234].x+l[454].x)/2)/width,width];
}
function solve(a,b){a=a.map((r,i)=>[...r,b[i]]);const n=b.length;for(let k=0;k<n;k++){let best=k;for(let j=k+1;j<n;j++)if(Math.abs(a[j][k])>Math.abs(a[best][k]))best=j;[a[k],a[best]]=[a[best],a[k]];if(Math.abs(a[k][k])<1e-12)throw Error('校准点不足');const v=a[k][k];for(let i=k;i<=n;i++)a[k][i]/=v;for(let j=0;j<n;j++)if(j!==k){const f=a[j][k];for(let i=k;i<=n;i++)a[j][i]-=f*a[k][i];}}return a.map(r=>r[n]);}
export function fitGaze(rows){if(rows.length<54)throw Error('有效校准样本不足');const d=rows[0].f.length;const center=Array(d).fill(0),scale=Array(d).fill(1);for(let j=1;j<d;j++){center[j]=rows.reduce((s,r)=>s+r.f[j],0)/rows.length;scale[j]=Math.max(.001,Math.sqrt(rows.reduce((s,r)=>s+(r.f[j]-center[j])**2,0)/rows.length));}const z=rows.map(r=>r.f.map((v,j)=>j?(v-center[j])/scale[j]:1));const a=Array.from({length:d},(_,i)=>Array.from({length:d},(_,j)=>z.reduce((s,r)=>s+r[i]*r[j],0)+(i===j?(i===0?1e-6:10):0)));return {center,scale,x:solve(a,z[0].map((_,j)=>rows.reduce((s,r,i)=>s+z[i][j]*r.x,0))),y:solve(a,z[0].map((_,j)=>rows.reduce((s,r,i)=>s+z[i][j]*r.y,0)))};}
export function estimateGaze(model,f){const z=f.map((v,j)=>j?(v-model.center[j])/model.scale[j]:1);return {x:z.reduce((s,v,i)=>s+v*model.x[i],0),y:z.reduce((s,v,i)=>s+v*model.y[i],0)};}
export function gazeKey(keys,p){return keys.find(k=>p.x>=k.left&&p.x<=k.right&&p.y>=k.top&&p.y<=k.bottom)?.key||'';}
