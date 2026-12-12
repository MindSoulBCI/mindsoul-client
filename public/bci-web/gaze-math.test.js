import {it,expect} from 'vitest';
import {fitGaze,estimateGaze,gazeKey,eyeFeatures} from './gaze-math.js';
it('learns a gaze map on calibration data and predicts unseen positions',()=>{
 const rows=[];for(let i=0;i<100;i++){let a=(i%10)/9,b=Math.floor(i/10)/9;rows.push({f:[1,a,b],x:100+500*a,y:50+300*b});}
 const model=fitGaze(rows),p=estimateGaze(model,[1,.45,.65]);expect(Math.abs(p.x-325)).toBeLessThan(10);expect(Math.abs(p.y-245)).toBeLessThan(10);
});
it('only selects a key inside its bounds, never nearest out-of-key guesses',()=>{const keys=[{left:0,right:10,top:0,bottom:10,key:'A'}];expect(gazeKey(keys,{x:5,y:5})).toBe('A');expect(gazeKey(keys,{x:12,y:5})).toBe('');expect(eyeFeatures([])).toBeNull();});
