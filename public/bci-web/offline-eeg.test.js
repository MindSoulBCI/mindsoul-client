import { describe, expect, it } from 'vitest';
import { parseDelimitedEeg } from './offline-eeg.js';

describe('offline EEG parser', () => {
  it('reads labelled CSV and infers the sampling rate', () => {
    const parsed = parseDelimitedEeg('time,C3,C4\n0,1,2\n0.01,3,4\n0.02,5,6');
    expect(parsed.labels).toEqual(['C3', 'C4']);
    expect(parsed.channels).toEqual([[1, 3, 5], [2, 4, 6]]);
    expect(parsed.samplingRate).toBe(100);
  });
});
