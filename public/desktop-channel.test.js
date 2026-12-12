import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import {it,expect} from 'vitest';
it('keeps supported full channel on internal history and preserves outside origins',()=>{
 const calls=[],location={href:'https://mindsoul.cn/dashboard/bci-tasks/eeg-text',origin:'https://mindsoul.cn',pathname:'/dashboard/bci-tasks/eeg-text'};
 const history={state:{},replaceState(...args){calls.push(args[2]);},pushState(...args){calls.push(args[2]);}};
 const sandbox={window:{},URL,history,location,document:{addEventListener(){}}};
 vm.runInNewContext(readFileSync(new URL('./desktop-channel.js',import.meta.url),'utf8'),sandbox);
 expect(calls[0]).toBe('https://mindsoul.cn/dashboard/bci-tasks/eeg-text?channel=full');history.pushState({},'', '/dashboard/bci-tasks/emotion-recognition?x=1');expect(calls[1]).toContain('x=1&channel=full');history.pushState({},'','https://other.example/dashboard');expect(calls[2]).toBe('https://other.example/dashboard');
});
