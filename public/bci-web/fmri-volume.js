// NPY C-order [T,30,64,64]. Display voxel indices; no inferred world coordinates or measured anatomy.
export function parseFmriNpy(buffer) {
 const b=new Uint8Array(buffer),dv=new DataView(buffer);
 if(b.length<12||b[0]!==147||String.fromCharCode(...b.slice(1,6))!=='NUMPY')throw new Error('不是有效的 NumPy 文件');
 const major=b[6];if(![1,2,3].includes(major))throw new Error('不支持的 NumPy 版本');
 const offset=major===1?10:12;const length=major===1?dv.getUint16(8,true):dv.getUint32(8,true);
 if(offset+length>b.length)throw new Error('NumPy 文件头不完整');
 const header=new TextDecoder().decode(b.slice(offset,offset+length));
 const dtype=header.match(/['"]descr['"]\s*:\s*['"]([^'"]+)['"]/)?.[1];
 if(!['<f4','<f8','|f4','|f8'].includes(dtype))throw new Error('预览只支持 little-endian float32/float64');
 if(!/['"]fortran_order['"]\s*:\s*False/.test(header))throw new Error('预览需要 C-order 数组');
 const shape=header.match(/['"]shape['"]\s*:\s*\(([^)]*)\)/)?.[1].split(',').map(s=>s.trim()).filter(Boolean).map(Number);
 if(!shape||shape.length!==4||shape.some(n=>!Number.isSafeInteger(n)||n<1)||shape[1]!==30||shape[2]!==64||shape[3]!==64)throw new Error('结果维度应为 [T,30,64,64]');
 const count=shape.reduce((a,b)=>a*b,1),bytes=dtype.endsWith('4')?4:8,start=offset+length;
 if(!Number.isSafeInteger(count)||count*bytes>128*1024*1024||start+count*bytes!==b.length)throw new Error('结果数组大小无效或数据不完整');
 const values=bytes===4?new Float32Array(buffer.slice(start)):new Float64Array(buffer.slice(start));
 return {shape,values};
}
export function drawFmriSlices(canvases,volume,time,z) {
 if(!volume)return;
 const {values,shape}=volume;time=Math.max(0,Math.min(shape[0]-1,Math.floor(time)));z=Math.max(0,Math.min(29,Math.floor(z)));
 const at=(x,y,k)=>values[((time*30+k)*64+y)*64+x];
 const sample=[];for(let i=time*122880;i<(time+1)*122880;i+=17)if(Number.isFinite(values[i]))sample.push(values[i]);
 sample.sort((a,b)=>a-b);let lo=sample[Math.floor(sample.length*.02)]??0,hi=sample[Math.floor(sample.length*.98)]??1;if(hi<=lo)hi=lo+1;
 const planes=[{w:64,h:64,f:(x,y)=>at(x,63-y,z)},{w:64,h:30,f:(x,y)=>at(x,32,29-y)},{w:64,h:30,f:(x,y)=>at(32,x,29-y)}];
 planes.forEach((p,i)=>{const c=canvases[i];if(!c)return;c.width=p.w;c.height=p.h;const ctx=c.getContext('2d'),img=ctx.createImageData(p.w,p.h);
 for(let y=0;y<p.h;y++)for(let x=0;x<p.w;x++){const v=p.f(x,y);const g=Number.isFinite(v)?Math.round(Math.max(0,Math.min(1,(v-lo)/(hi-lo)))*255):0;const pos=(y*p.w+x)*4;img.data[pos]=g;img.data[pos+1]=g;img.data[pos+2]=g;img.data[pos+3]=255;}ctx.putImageData(img,0,0);});
}
