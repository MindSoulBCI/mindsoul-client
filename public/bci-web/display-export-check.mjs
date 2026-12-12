import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import {sampleCsv,markerCsv} from './eeg-tools.js';
const source=fs.readFileSync(new URL('./app.js',import.meta.url),'utf8');
function method(name,next){const a=source.indexOf('    async '+name+'('),b=source.indexOf('    async '+next+'(',a);return vm.runInNewContext('({'+source.slice(a,b).trim()+'})',{sampleCsv,markerCsv,markRaw:v=>v,createWaveformBuffer:()=>({channels:[]}),Date})[name];}
const start=method('startStream','stopStream');
const exportSamples=method('exportEegSamples','exportRecordingBundle');
test('display filtering is configured before every device starts streaming',async()=>{for(const isHuiren of [false,true]){const calls=[];const c={hasBridge:true,pyConnected:true,eegDataMode:'live',isHuiren,stopImpedanceMonitor(){},renderWave(){},async updateDisplayFiltering(){calls.push('filter')},async requestProtocol(){calls.push('start');this.pyStreaming=true;return {kind:'response'}}};assert.equal(await start.call(c),true);assert.deepEqual(calls,['filter','start']);}});
test('live export routes to the original BDF bundle, never the display buffer',async()=>{let bundles=0;await exportSamples.call({eegDataMode:'live',async exportRecordingBundle(){bundles++},async saveEegFiles(){throw Error('Display preview must not be exported as original EEG')}});assert.equal(bundles,1);});
test('offline segment export uses raw samples despite active display bandpass and notch',async()=>{const channels=[[1,50,-4,90]],c={eegDataMode:'offline',offlineChannels:channels,offlineLabels:['C3'],offlineSamplingRate:1000,offlineFileName:'original.bdf',eegDisplayFilter:'0.5-40',eegNotch:50,visibleMarkers:[],async saveEegFiles(files){this.saved=files}};await exportSamples.call(c);assert.equal(c.saved[0].contents,sampleCsv(channels,['C3'],1000,0));assert.equal(JSON.parse(c.saved[2].contents).data,'raw_unfiltered');});
