// Fixed timebase; every plotted ordinate remains an acquired sample.
export const LIVE_WINDOW_SECONDS = 10;
export const LIVE_HISTORY_SECONDS = 60;
export function sweepBounds(buffer) {
  const rate = Math.max(1, Number(buffer?.samplingRate) || 1);
  const end = Math.max(0, Number(buffer?.endSample ?? buffer?.totalSamples) || 0);
  const start = Math.max(0, end - (buffer?.channels?.[0]?.length || 0));
  const count = Math.round(rate * LIVE_WINDOW_SECONDS);
  return {rate, count, start, end, latest:Math.max(0, Math.floor(Math.max(0,end-1)/count)), earliest:Math.floor(start/count)};
}
export function sweepWindow(buffer, requestedPage = null) {
  const b = sweepBounds(buffer);
  const page = requestedPage == null ? b.latest : Math.max(b.earliest, Math.min(b.latest, Math.trunc(requestedPage)));
  const extract = p => {
    const from = Math.max(b.start,p*b.count), to = Math.min(b.end,(p+1)*b.count);
    const offset = Math.max(0,from-p*b.count);
    return {offset, channels:(buffer?.channels || []).map(row => to>from ? row.slice(from-b.start,to-b.start) : [])};
  };
  const current = extract(page), previous = page>0 ? extract(page-1) : {offset:0,channels:[]};
  return {page, earliest:b.earliest, latest:b.latest, startSeconds:page*10, endSeconds:(page+1)*10,
    count:b.count, cursor:Math.max(0,Math.min(b.count,b.end-page*b.count)),
    offset:current.offset, channels:current.channels, previous:previous.channels, previousOffset:previous.offset,
    samplingRate:b.rate, labels:[...(buffer?.labels || [])]};
}
export function snapshotSweep(frame) {
  return {...frame,labels:[...frame.labels],channels:frame.channels.map(row=>row.slice()),previous:frame.previous.map(row=>row.slice())};
}
