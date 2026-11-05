import { describe, expect, it } from 'vitest';
import { contactMapNodes, contactUnmapped, contactIsReady } from './contact-quality.js';
describe('manufacturer contact quality map and freshness', () => {
  it('preserves unknown SDK positions rather than changing labels', () => {
    const channels = [{channel:'A1'}, {channel:'C3'}, {channel:'AF2'}, {channel:'FC2'}, {channel:'REF'}];
    expect(contactMapNodes(channels).map(x => x.channel)).toEqual(['A1','C3']);
    expect(contactUnmapped(channels).map(x => x.channel)).toEqual(['AF2','FC2']);
  });
  it('uses the Parrot channel set and ear locations rather than Boruien posterior A1/A2', () => {
    const labels=['FC5','FC1','FC2','FC6','CP5','CP1','CP2','CP6','PO3','PO4','A1','A2'];
    const channels=labels.map(channel=>({channel}));
    const nodes=contactMapNodes(channels,'neuracle_w3_parrot32');
    expect(nodes).toHaveLength(labels.length);
    expect(contactUnmapped(channels,'neuracle_w3_parrot32')).toEqual([]);
    expect(nodes.find(n=>n.channel==='A1').y).toBe(250);
    expect(contactMapNodes([{channel:'A1'}])[0].y).toBe(397);
  });
  it('matches current Boruien layout without changing other devices or inventing row mappings', () => {
    const nodes=contactMapNodes([], 'boruien_eeg32pro', true);
    expect(nodes).toHaveLength(32);
    expect(nodes.find(n=>n.channel==='AFZ').y).toBe(99);
    expect(nodes.find(n=>n.channel==='FCZ').y).toBe(198);
    expect(nodes.find(n=>n.channel==='A1').x).toBe(48);
    expect(nodes.find(n=>n.channel==='A2').x).toBe(392);
    expect(nodes.every(n=>n.level==='unknown')).toBe(true);
  });
  it('shows snapshot in active collection and expires acceptance before a new one', () => {
    expect(contactIsReady({passed:true},1000,20000,false)).toBe(false);
    expect(contactIsReady({passed:true},1000,20000,true)).toBe(true);
    expect(contactIsReady({passed:false},1000,2000,true)).toBe(false);
  });
});
