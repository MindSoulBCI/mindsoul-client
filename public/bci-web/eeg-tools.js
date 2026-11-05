// Display-only causal biquads. Raw samples and recordings are never modified.
export function biquad(samples, rate, frequency, type, q = Math.SQRT1_2) {
  if (!(rate > 0 && frequency > 0 && frequency < rate / 2)) return Array.from(samples);
  const omega = 2 * Math.PI * frequency / rate;
  const c = Math.cos(omega), alpha = Math.sin(omega) / (2 * q), a0 = 1 + alpha;
  const b = type === 'lowpass' ? [(1-c)/2, 1-c, (1-c)/2]
    : type === 'highpass' ? [(1+c)/2, -(1+c), (1+c)/2] : [1, -2*c, 1];
  const a1 = -2*c/a0, a2 = (1-alpha)/a0;
  let x1=0, x2=0, y1=0, y2=0;
  return Array.from(samples, x => {
    if(!Number.isFinite(x)){x1=x2=y1=y2=0;return NaN;}
    const y = b[0]/a0*x + b[1]/a0*x1 + b[2]/a0*x2 - a1*y1 - a2*y2;
    x2=x1; x1=x; y2=y1; y1=y; return y;
  });
}
export function displayBuffer(buffer, band='raw', notch=0) {
  if (band === 'raw' && !Number(notch)) return buffer;
  const rate = buffer.samplingRate;
  const channels = buffer.channels.map(samples => {
    let values = Array.from(samples);
    if (band !== 'raw') {
      const [lo, hi] = band.split('-').map(Number);
      values = biquad(values, rate, lo, 'highpass');
      values = biquad(values, rate, Math.min(hi, rate*0.45), 'lowpass');
    }
    if (Number(notch)) values = biquad(values, rate, Number(notch), 'notch', 30);
    return values;
  });
  return {...buffer, channels, values:channels[0] || []};
}
export function csvText(rows) {
  return '\uFEFF' + rows.map(row => row.map(v => '"'+String(v ?? '').replaceAll('"','""')+'"').join(',')).join('\r\n');
}
export function markerCsv(markers) {
  return csvText([['source','time_seconds','label','wall_time_ms','seq','recording_written','recording_time_basis'], ...markers.map(m=>[m.file,m.time,m.label,m.wallTime,m.seq,m.persisted ? 'yes' : 'no',m.timeBasis || 'offline_sample_clock'])]);
}
export function sampleCsv(channels, labels, rate, offset=0) {
  const count = Math.min(...channels.map(c=>c.length));
  const rows = [['time_seconds', ...labels]];
  for (let i=0;i<count;i++) rows.push([(offset+i/rate).toFixed(6),...channels.map(c=>c[i])]);
  return csvText(rows);
}
