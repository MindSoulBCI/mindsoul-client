function ascii(view, offset, length) {
  return new TextDecoder('latin1').decode(view.slice(offset, offset + length)).trim();
}

function numberField(view, offset, length, fallback = 0) {
  const value = Number(ascii(view, offset, length));
  return Number.isFinite(value) ? value : fallback;
}

export function parseDelimitedEeg(text) {
  const lines = text.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
  if (lines.length < 2) throw new Error('CSV 文件没有足够的数据行');
  const delimiter = lines[0].includes('\t') ? '\t' : lines[0].includes(';') ? ';' : ',';
  const rows = lines.map((line) => line.split(delimiter).map((value) => value.trim()));
  const header = rows[0].some((value) => !Number.isFinite(Number(value)));
  const source = header ? rows.slice(1) : rows;
  const width = Math.min(...source.map((row) => row.length));
  if (width < 2) throw new Error('CSV 至少需要时间列和一个 EEG 通道');
  const labels = (header ? rows[0] : Array.from({ length: width }, (_, i) => `CH${i + 1}`)).slice(1, 33);
  const channels = labels.map((_, channel) =>
    source.map((row) => Number(row[channel + 1])).filter(Number.isFinite));
  const time = source.slice(0, Math.min(200, source.length)).map((row) => Number(row[0])).filter(Number.isFinite);
  let samplingRate = 100;
  if (time.length > 2) {
    const deltas = time.slice(1).map((value, index) => value - time[index]).filter((value) => value > 0);
    const average = deltas.reduce((sum, value) => sum + value, 0) / Math.max(1, deltas.length);
    if (average > 0) samplingRate = Math.round(1 / average);
  }
  return { channels, labels, samplingRate, duration: channels[0].length / samplingRate };
}

export function parseEdfBdf(buffer, extension = '') {
  const bytes = new Uint8Array(buffer);
  if (bytes.length < 256) throw new Error('EDF/BDF 文件头不完整');
  const headerBytes = numberField(bytes, 184, 8, 256);
  const records = numberField(bytes, 236, 8, 0);
  const recordDuration = numberField(bytes, 244, 8, 1);
  const signalCount = numberField(bytes, 252, 4, 0);
  if (!signalCount || headerBytes < 256 + signalCount * 256) throw new Error('EDF/BDF 文件头无效');

  let cursor = 256;
  const readFields = (width) => {
    const result = Array.from({ length: signalCount }, (_, index) => ascii(bytes, cursor + index * width, width));
    cursor += width * signalCount;
    return result;
  };
  const labelsAll = readFields(16);
  readFields(80);
  const dimensions = readFields(8);
  const physicalMin = readFields(8).map(Number);
  const physicalMax = readFields(8).map(Number);
  const digitalMin = readFields(8).map(Number);
  const digitalMax = readFields(8).map(Number);
  readFields(80);
  const samplesPerRecord = readFields(8).map(Number);
  const reserved = readFields(32);
  const isBdf = extension.toLowerCase() === '.bdf' || bytes[0] === 0xff || reserved.some((value) => value.includes('24BIT'));
  const bytesPerSample = isBdf ? 3 : 2;
  const eegIndices = labelsAll
    .map((label, index) => ({ label, index }))
    .filter(({ label }) => !label.toLowerCase().includes('annotation'))
    .slice(0, 32);
  if (!eegIndices.length) throw new Error('没有找到 EEG 通道');

  const maxRecordsBySize = Math.floor((bytes.length - headerBytes) /
    Math.max(1, samplesPerRecord.reduce((sum, value) => sum + value, 0) * bytesPerSample));
  const recordCount = records > 0 ? Math.min(records, maxRecordsBySize) : maxRecordsBySize;
  const maxSeconds = 300;
  const recordsToRead = Math.min(recordCount, Math.max(1, Math.floor(maxSeconds / recordDuration)));
  const channels = eegIndices.map(() => []);
  let dataOffset = headerBytes;

  for (let record = 0; record < recordsToRead; record += 1) {
    for (let signal = 0; signal < signalCount; signal += 1) {
      const outputIndex = eegIndices.findIndex((item) => item.index === signal);
      const count = samplesPerRecord[signal] || 0;
      for (let sample = 0; sample < count; sample += 1) {
        if (dataOffset + bytesPerSample > bytes.length) break;
        let digital;
        if (isBdf) {
          digital = bytes[dataOffset] | (bytes[dataOffset + 1] << 8) | (bytes[dataOffset + 2] << 16);
          if (digital & 0x800000) digital |= 0xff000000;
        } else {
          digital = bytes[dataOffset] | (bytes[dataOffset + 1] << 8);
          if (digital & 0x8000) digital -= 0x10000;
        }
        if (outputIndex >= 0) {
          const span = digitalMax[signal] - digitalMin[signal];
          let value = span
            ? (digital - digitalMin[signal]) * (physicalMax[signal] - physicalMin[signal]) / span + physicalMin[signal]
            : digital;
          const dimension = (dimensions[signal] || '').toLowerCase();
          if (dimension === 'v') value *= 1e6;
          else if (dimension === 'mv') value *= 1e3;
          channels[outputIndex].push(value);
        }
        dataOffset += bytesPerSample;
      }
    }
  }
  const firstIndex = eegIndices[0].index;
  const samplingRate = Math.round((samplesPerRecord[firstIndex] || 100) / recordDuration);
  return {
    channels,
    labels: eegIndices.map(({ label }, index) => label || `CH${index + 1}`),
    samplingRate,
    duration: channels[0].length / samplingRate,
  };
}

export async function parseOfflineEegFile(file) {
  const extension = file.name.slice(file.name.lastIndexOf('.')).toLowerCase();
  if (extension === '.csv' || extension === '.tsv' || extension === '.txt') {
    return parseDelimitedEeg(await file.text());
  }
  if (extension === '.edf' || extension === '.bdf') {
    return parseEdfBdf(await file.arrayBuffer(), extension);
  }
  throw new Error('暂不支持该格式，请选择 BDF、EDF、CSV 或 TSV');
}
