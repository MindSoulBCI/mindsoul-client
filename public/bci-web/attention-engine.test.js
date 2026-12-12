import {test} from 'vitest';import {strict as assert} from 'node:assert';import {focusFeatures,focusScore,robustMean} from './attention-engine.js';
test('no data rejects',()=>{assert.equal(focusFeatures(null).ok,false)});
test('missing electrode names rejects',()=>{const b={samplingRate:250,channels:[Array(1000).fill(1),Array(1000).fill(1)],labels:['CH01','CH02']};assert.equal(focusFeatures(b).ok,false)});
test('calibration scores',()=>{assert.equal(focusScore(0.5,0,1),50);assert.equal(focusScore(0,1,0),null);assert.equal(focusScore(5,0,1),100)});
test('mean',()=>{assert.equal(robustMean(Array(20).fill(1)),1)});
test('frequency effect observable',()=>{const rate=250, sine=f=>Array.from({length:1000},(_,i)=>Math.sin(2*Math.PI*f*i/rate));let b={samplingRate:rate,labels:['F3','F4'],channels:[sine(10),sine(10)]};const a=focusFeatures(b);assert.equal(a.ok,true);b.channels=[sine(20),sine(20)];const c=focusFeatures(b);assert.ok(c.raw>a.raw)});
