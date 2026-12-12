import {test} from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import fs from 'node:fs';
const read=name=>fs.readFileSync(new URL(name,import.meta.url),'utf8');
const session=read('desktop-auth-session.js'), lifecycle=read('desktop-auth-lifecycle.js');
function setup(){
 class Storage{constructor(){this.data=new Map()}getItem(k){return this.data.has(k)?this.data.get(k):null}setItem(k,v){this.data.set(k,String(v))}removeItem(k){this.data.delete(k)}}
 const localStorage=new Storage(),sessionStorage=new Storage(),calls=[];let reloads=0,resolve;
 const current={token:'token-1',refreshToken:'refresh-1',userId:12,epoch:1,backendBaseUrl:'https://mindsoul.cn',profile:{id:12,username:'Test',email:'test@example.invalid',user_type:'DOCTOR',institution_id:4,institution_name:'Test Org'}};
 const context={Storage,localStorage,sessionStorage,console:{warn:()=>{}},document:{addEventListener:()=>{}},window:{location:{reload:()=>reloads++},__TAURI__:{core:{invoke:command=>{calls.push(command);if(command==='desktop_web_session')return new Promise(r=>resolve=r);return Promise.resolve()}}}}};
 vm.createContext(context);vm.runInContext(session,context);
 return {context,current,localStorage,sessionStorage,calls,apply:s=>context.window.__mindsoulApplySession(s),start:()=>vm.runInContext(lifecycle,context),resolve:s=>resolve(s),reloads:()=>reloads};
}
const flush=()=>new Promise(r=>setImmediate(r));
test('initial identity and backend role exist before page code reads them',()=>{const a=setup();a.apply(a.current);assert.equal(a.localStorage.getItem('userRole'),'org_admin');assert.equal(a.localStorage.getItem('backendRole'),'DOCTOR');assert.equal(a.localStorage.getItem('userEmail'),'test@example.invalid');assert.equal(a.localStorage.getItem('institutionId'),'4');});
test('token rotation preserves same account organization and login method',()=>{const a=setup();a.apply(a.current);a.localStorage.setItem('loginMethod','email');a.apply({...a.current,token:'token-2',profile:{id:12}});assert.equal(a.localStorage.getItem('orgName'),'Test Org');assert.equal(a.localStorage.getItem('backendRole'),'DOCTOR');assert.equal(a.localStorage.getItem('loginMethod'),'email');});
test('account switch clears old privileges and organization',()=>{const a=setup();a.apply(a.current);a.apply({...a.current,userId:13,epoch:2,profile:{id:13,user_type:'CUSTOMER'}});assert.equal(a.localStorage.getItem('userRole'),'member');assert.equal(a.localStorage.getItem('institutionId'),null);assert.equal(a.localStorage.getItem('userEmail'),null);});
test('explicit institution unlink clears cached organization for same account',()=>{const a=setup();a.apply(a.current);a.apply({...a.current,profile:{id:12,institution_id:null}});assert.equal(a.localStorage.getItem('orgName'),null);assert.equal(a.localStorage.getItem('institutionId'),null);});
test('mismatched identity cannot modify storage',()=>{const a=setup();a.apply(a.current);assert.throws(()=>a.apply({...a.current,profile:{id:90}}));assert.equal(a.localStorage.getItem('userId'),'12');});
test('unrecognized new account role never inherits administrator fields',()=>{const a=setup();a.apply(a.current);a.apply({...a.current,userId:14,profile:{id:14,user_type:'UNKNOWN'}});assert.equal(a.localStorage.getItem('backendRole'),null);assert.equal(a.localStorage.getItem('userRole'),null);});
test('stable restored profile does not reload in a loop',async()=>{const a=setup();a.apply(a.current);a.start();a.resolve(a.current);await flush();assert.equal(a.reloads(),0);});
test('changed token triggers one full reload',async()=>{const a=setup();a.apply(a.current);a.start();a.resolve({...a.current,token:'token-2'});await flush();assert.equal(a.reloads(),1);assert.equal(a.apply({...a.current,token:'token-2'}),false);});
test('logout while restore pending cannot restore credentials',async()=>{const a=setup();a.apply(a.current);a.start();a.localStorage.removeItem('authToken');a.resolve(a.current);await flush();assert.equal(a.localStorage.getItem('authToken'),null);assert.ok(a.calls.includes('logout_from_mindsoul'));assert.equal(a.localStorage.getItem('backendRole'),null);});
test('older in-flight document session cannot overwrite newly seeded account',async()=>{const a=setup();a.apply(a.current);a.start();a.apply({...a.current,userId:15,epoch:2,token:'new',profile:{id:15,user_type:'CUSTOMER'}});a.resolve(a.current);await flush();assert.equal(a.localStorage.getItem('userId'),'15');assert.equal(a.localStorage.getItem('authToken'),'new');});
test('new login epoch proceeds after logout of earlier epoch',async()=>{const a=setup();a.apply(a.current);a.sessionStorage.setItem('mindsoul-logout-epoch','0');a.start();a.resolve(a.current);await flush();assert.equal(a.localStorage.getItem('authToken'),'token-1');});
