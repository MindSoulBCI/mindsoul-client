export function evaluateDisplayTiming(intervals, refresh) {
  if (!Array.isArray(intervals)||intervals.length<59||intervals.some(v=>!Number.isFinite(v)||v<=0))
    return {message:'等待稳定的显示刷新数据',stats:null};
  const fps=1000*intervals.length/intervals.reduce((a,b)=>a+b,0);
  const late=intervals.filter(dt=>dt>1500/refresh).length/intervals.length;
  const maximum=Math.max(...intervals);
  const stats={measuredFps:fps,lateFrameFraction:late,maxFrameIntervalMs:maximum,expectedRefreshHz:refresh};
  const bad=late>.02||maximum>3000/refresh||refresh<50||refresh>240||Math.abs(fps-refresh)>refresh*.12;
  return {stats,message:bad?`显示时序未通过：实测 ${fps.toFixed(1)} Hz / 设置 ${refresh} Hz，迟帧 ${(late*100).toFixed(1)}%，最长间隔 ${maximum.toFixed(1)} ms。请保持窗口前台，关闭录屏和高负载程序后重开被试屏。`:''};
}
