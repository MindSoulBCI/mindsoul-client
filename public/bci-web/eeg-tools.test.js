import { describe, expect, it } from 'vitest';
import { biquad, displayBuffer, markerCsv, sampleCsv } from './eeg-tools.js';

describe('EEG display filters and exports', () => {
  it('keeps display filtering separate from raw data', () => {
    const raw = [0, 1, 0, -1, 0];
    const buffer = { samplingRate: 100, channels: [raw], labels: ['C3'] };
    const shown = displayBuffer(buffer, '8-30', 0);
    expect(shown.channels[0]).not.toEqual(raw);
    expect(buffer.channels[0]).toEqual(raw);
  });
  it('bypasses unsupported notch frequency', () => {
    const raw = [1, 2, 3];
    expect(biquad(raw, 100, 50, 'notch', 30)).toEqual(raw);
  });
  it('exports samples and marker timing metadata', () => {
    expect(sampleCsv([[1,2]], ['C3'], 2, 4)).toContain('4.500000');
    expect(markerCsv([{file:'live',time:1.2,label:'眨眼',wallTime:7,seq:2,persisted:true,timeBasis:'software_wall_clock'}])).toContain('recording_written');
  });
});
