import { extremaPoints } from './raw-display.js';
import { finiteMedian } from './display-layout.js';
const DEFAULT_LABELS = [
  'FP2', 'AFZ', 'F4', 'F8', 'FCZ', 'FC4', 'FT8', 'CZ',
  'T7', 'C3', 'FT7', 'FC3', 'F7', 'F3', 'FZ', 'FP1',
  'O2', 'A2', 'P8', 'P4', 'TP8', 'CP4', 'T8', 'C4',
  'CP3', 'TP7', 'PZ', 'P3', 'P7', 'A1', 'OZ', 'O1',
];

export function createWaveformBuffer(capacity = 2000) {
  return { capacity, values: [], channels: [], labels: [...DEFAULT_LABELS], samplingRate: 0, totalSamples: 0 };
}

function normalizeChannel(channel) {
  if (!Array.isArray(channel) && !ArrayBuffer.isView(channel)) return [];
  return Array.from(channel)
    .filter((value) => typeof value === 'number' || typeof value === 'string')
    .map(Number)
    .filter(Number.isFinite);
}

export function normalizeEegMatrix(payload) {
  if (!payload || typeof payload !== 'object' || !Array.isArray(payload.data)) return [];
  return payload.data.map(normalizeChannel).filter((channel) => channel.length > 0);
}

export function normalizeEegSamples(payload) {
  return normalizeEegMatrix(payload)[0] || [];
}

export function appendWaveformSamples(buffer, samples) {
  if (!buffer || !Array.isArray(buffer.values) || !Array.isArray(samples)) return;
  buffer.values.push(...normalizeChannel(samples));
  if (buffer.values.length > buffer.capacity) buffer.values.splice(0, buffer.values.length - buffer.capacity);
}

export function appendWaveformFrame(buffer, payload) {
  if (!buffer) return;
  const matrix = normalizeEegMatrix(payload);
  if (!matrix.length) return;
  const rate = Number(payload.samplingRate);
  if (Number.isFinite(rate) && rate > 0) buffer.samplingRate = rate;
  buffer.labels = matrix.map((_, index) =>
    payload.channelLabels?.[index] || DEFAULT_LABELS[index] || `CH${index + 1}`);
  matrix.forEach((samples, index) => {
    if (!buffer.channels[index]) buffer.channels[index] = [];
    buffer.channels[index].push(...samples);
    if (buffer.channels[index].length > buffer.capacity) {
      buffer.channels[index].splice(0, buffer.channels[index].length - buffer.capacity);
    }
  });
  buffer.channels.length = matrix.length;
  buffer.values = buffer.channels[0] || [];
  buffer.totalSamples += matrix[0]?.length || 0;
}

function setupCanvas(canvas) {
  const rect = canvas.getBoundingClientRect();
  if (!rect.width || !rect.height) return null;
  const ratio = Math.min(window.devicePixelRatio || 1, 2);
  const width = Math.max(1, Math.floor(rect.width));
  const height = Math.max(1, Math.floor(rect.height));
  if (canvas.width !== Math.floor(width * ratio) || canvas.height !== Math.floor(height * ratio)) {
    canvas.width = Math.floor(width * ratio);
    canvas.height = Math.floor(height * ratio);
  }
  const context = canvas.getContext('2d');
  if (!context) return null;
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  return { context, width, height };
}

function drawEmpty(context, width, height) {
  context.fillStyle = '#fbfdfe';
  context.fillRect(0, 0, width, height);
  context.fillStyle = '#758b99';
  context.font = '13px "SFMono-Regular", Consolas, monospace';
  context.textAlign = 'center';
  context.fillText('等待脑电数据', width / 2, height / 2);
}

export function renderWaveform(canvas, buffer, options = {}) {
  if (!canvas || typeof canvas.getContext !== 'function') return;
  const surface = setupCanvas(canvas);
  if (!surface) return;
  const { context, width, height } = surface;
  const channels = buffer?.channels?.length ? buffer.channels : buffer?.values?.length ? [buffer.values] : [];
  if (!channels.length) return drawEmpty(context, width, height);

  const selected = options.channelIndices?.length
    ? options.channelIndices.filter((index) => channels[index])
    : channels.map((_, index) => index);
  const sensitivity = Math.max(10, Number(options.sensitivity) || 100);
  const samplingRate = Math.max(1, Number(buffer.samplingRate) || 100);
  const windowSeconds = Math.max(1, Number(options.windowSeconds) || 5);
  const pointCount = Math.max(2, Math.floor(samplingRate * windowSeconds));
  const left = 58;
  const right = 16;
  const top = 24;
  const bottom = 34;
  const plotWidth = Math.max(1, width - left - right);
  const plotHeight = Math.max(1, height - top - bottom);
  const laneHeight = plotHeight / Math.max(1, selected.length);
  const focusedChannel = Number.isInteger(options.focusedChannel) ? options.focusedChannel : null;
  const hasFocus = focusedChannel !== null && selected.includes(focusedChannel);

  context.fillStyle = '#fbfdfe';
  context.fillRect(0, 0, width, height);
  context.lineWidth = 1;
  context.strokeStyle = 'rgba(57, 90, 108, 0.12)';
  for (let second = 0; second <= windowSeconds; second += 1) {
    const x = left + (second / windowSeconds) * plotWidth;
    context.beginPath();
    context.moveTo(x, top);
    context.lineTo(x, top + plotHeight);
    context.stroke();
    context.fillStyle = '#718693';
    context.font = '10px "SFMono-Regular", Consolas, monospace';
    context.textAlign = 'center';
    context.fillText(`${options.sweep ? second : second - windowSeconds} s`, x, height - 12);
  }

  selected.forEach((channelIndex, laneIndex) => {
    const centerY = top + laneHeight * (laneIndex + 0.5);
    context.strokeStyle = 'rgba(57, 90, 108, 0.10)';
    context.beginPath();
    context.moveTo(left, centerY);
    context.lineTo(left + plotWidth, centerY);
    context.stroke();
    const isFocused = !hasFocus || channelIndex === focusedChannel;
    if (hasFocus && isFocused) {
      context.fillStyle = 'rgba(15, 124, 108, 0.08)';
      context.fillRect(0, top + laneHeight * laneIndex, width, laneHeight);
    }
    context.globalAlpha = isFocused ? 1 : 0.18;
    context.fillStyle = isFocused ? '#173d49' : '#8799a3';
    context.font = '11px "SFMono-Regular", Consolas, monospace';
    context.textAlign = 'right';
    context.fillText(buffer.labels?.[channelIndex] || `CH${channelIndex + 1}`, left - 10, centerY + 4);
    context.globalAlpha = 1;
  });
  // Render every comparison first, then all current traces above it.
  for (const layer of ['previous', 'current']) selected.forEach((channelIndex, laneIndex) => {
    const samples = channels[channelIndex].slice(-pointCount);
    const centerY = top + laneHeight * (laneIndex + 0.5);
    const isFocused = !hasFocus || channelIndex === focusedChannel;
    const pixelsPerUv = laneHeight * 0.42 / sensitivity;
    const drawTrace = (values, offset, colour, alpha, rolling=false) => {
      if (!values?.length) return;
      const baseline = options.centerSignal ? finiteMedian(values) : 0;
      const centered = values.map(v=>v-baseline);
      context.strokeStyle=colour; context.globalAlpha=(isFocused?1:0.18)*alpha;
      context.lineWidth=channelIndex===focusedChannel?0.9:0.65;
      context.lineJoin='round'; context.lineCap='round';
      context.save(); context.beginPath(); const clipStart=layer==='previous'?Math.max(0,Math.min(1,Number(options.sweep?.cursor||0)/pointCount)):0;
      context.rect(left+clipStart*plotWidth,top,(1-clipStart)*plotWidth,plotHeight); context.clip(); context.beginPath();
      let penDown=false;
      extremaPoints(centered,Math.max(1,Math.floor(plotWidth))).forEach(({value,index})=>{
        if(!Number.isFinite(value)){penDown=false;return;}
        const fraction=rolling ? (pointCount-values.length+index)/Math.max(pointCount-1,1) : (offset+index)/pointCount;
        const x=left+fraction*plotWidth, y=centerY-value*pixelsPerUv;
        if(!penDown)context.moveTo(x,y);else context.lineTo(x,y);penDown=true;
      });
      context.stroke();context.restore();
      return centered.some(v=>Math.abs(v)>sensitivity);
    };
    if(layer==='previous' && options.sweep && options.comparePrevious){
      context.setLineDash([]);
      drawTrace(options.sweep.previous?.[channelIndex],options.sweep.previousOffset||0,'#8195a3',0.65);
      context.setLineDash([]);
    }
    if(layer==='previous') return;
    drawTrace(samples,options.sweep?.offset||0,channelIndex===focusedChannel?'#e17732':laneIndex%2===0?'#078b78':'#3678b9',1,!options.sweep);
    context.globalAlpha = 1;
  });

  if (options.sweep && options.sweep.cursor < pointCount) {
    const x=left+(options.sweep.cursor/pointCount)*plotWidth;
    context.fillStyle='#fbfdfe';context.fillRect(x,top,Math.min(7,left+plotWidth-x),plotHeight);
    context.strokeStyle='#d78b28';context.lineWidth=1.5;context.beginPath();context.moveTo(x,top);context.lineTo(x,top+plotHeight);context.stroke();
  }

  const windowEnd = Number(options.windowEndSeconds);
  const windowStart = Number(options.windowStartSeconds);
  if (Number.isFinite(windowStart) && Number.isFinite(windowEnd) && windowEnd > windowStart) {
    (options.markers || []).forEach((marker) => {
      if (marker.time < windowStart || marker.time > windowEnd) return;
      const x = left + ((marker.time - windowStart) / (windowEnd - windowStart)) * plotWidth;
      context.strokeStyle = marker.color || '#d14f42';
      context.lineWidth = 1.5;
      context.setLineDash([4, 3]);
      context.beginPath();
      context.moveTo(x, top);
      context.lineTo(x, top + plotHeight);
      context.stroke();
      context.setLineDash([]);
      context.fillStyle = marker.color || '#d14f42';
      context.font = '10px "SFMono-Regular", Consolas, monospace';
      context.textAlign = 'left';
      context.fillText(marker.label, Math.min(x + 4, width - 80), top + 11);
    });
  }

  context.fillStyle = '#718693';
  context.font = '10px "SFMono-Regular", Consolas, monospace';
  context.textAlign = 'left';
  context.fillText(`±${sensitivity} µV`, 8, 13);
  context.textAlign = 'right';
  context.fillText(`${samplingRate} Hz · ${selected.length}/${channels.length} 通道`, width - 12, 13);
}

export function hitTestWaveformChannel(canvas, channelIndices, clientY) {
  if (!canvas || !channelIndices?.length) return null;
  const rect = canvas.getBoundingClientRect();
  const top = 24;
  const bottom = 34;
  const localY = clientY - rect.top;
  const plotHeight = rect.height - top - bottom;
  if (localY < top || localY > top + plotHeight) return null;
  const lane = Math.min(channelIndices.length - 1, Math.floor((localY - top) / (plotHeight / channelIndices.length)));
  return channelIndices[lane] ?? null;
}

export { DEFAULT_LABELS };
