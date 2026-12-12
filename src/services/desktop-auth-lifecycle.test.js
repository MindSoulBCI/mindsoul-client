import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import { dashboardForBackend, sameBackend } from './mindsoul';
const sessionScript = readFileSync(new URL('../../public/desktop-auth-session.js', import.meta.url), 'utf8');
const script = readFileSync(new URL('../../public/desktop-auth-lifecycle.js', import.meta.url), 'utf8');
function documentFor(snapshot, shared) {
    class Store {
        data = new Map();
        getItem(k) { return this.data.get(k) ?? null; }
        setItem(k, v) { this.data.set(k, String(v)); }
        removeItem(k) { this.data.delete(k); }
    }
    const localStorage = new Store(), sessionStorage = shared || new Store();
    let reloads = 0, logouts = 0;
    const window = { location: { reload: () => reloads++ }, __TAURI__: { core: { invoke: async (cmd) => { if (cmd === 'logout_from_mindsoul') {
                    logouts++;
                    return;
                } return snapshot; } } } };
    const ctx = vm.createContext({ window, Storage: Store, localStorage, sessionStorage, document: { addEventListener: () => { } } });
    vm.runInContext(sessionScript, ctx);
    vm.runInContext(script, ctx);
    return { window, localStorage, sessionStorage, get reloads() { return reloads; }, get logouts() { return logouts; } };
}
const tick = () => new Promise(resolve => setTimeout(resolve, 0));
describe('desktop account lifecycle', () => {
    it('routes a local backend to the local dashboard and separates production accounts', () => { expect(dashboardForBackend('http://127.0.0.1:8080')).toBe('http://127.0.0.1:3012/dashboard'); expect(sameBackend('http://localhost:8080', 'http://127.0.0.1:8080')).toBe(true); expect(sameBackend('https://mindsoul.cn', 'http://127.0.0.1:8080')).toBe(false); });
    it('logout clears refresh credentials and blocks re-injection after navigation', async () => {
        const snapshot = { token: 'yjy-jwt', refreshToken: 'refresh', userId: 481, epoch: 1, profile: {id:481, username:'test-user', userType:'CUSTOMER'} };
        const page = documentFor(snapshot);
        await tick();
        expect(page.localStorage.getItem('authToken')).toBe('yjy-jwt');
        page.localStorage.removeItem('authToken');
        await tick();
        expect(page.logouts).toBe(1);
        expect(page.localStorage.getItem('refreshToken')).toBe(null);
        const next = documentFor(snapshot, page.sessionStorage);
        await tick();
        expect(next.localStorage.getItem('authToken')).toBe(null);
        const switched = documentFor({ ...snapshot, token: 'local-admin-jwt', userId: 1, epoch: 3, profile: {id:1, username:'other-user', userType:'CUSTOMER'} }, page.sessionStorage);
        await tick();
        expect(switched.localStorage.getItem('authToken')).toBe('local-admin-jwt');
    });
    it('logout wins over an in-flight session restore', async () => {
        let finish;
        const promise = new Promise(r => { finish = r; });
        const page = documentFor(promise);
        page.localStorage.removeItem('authToken');
        finish({ token: 'stale', userId: 481, epoch: 1 });
        await tick();
        expect(page.localStorage.getItem('authToken')).toBe(null);
    });
    it('an unauthenticated native session never seeds a webpage', async () => { const page = documentFor({ token: null, userId: null, epoch: 2 }); await tick(); expect(page.localStorage.getItem('authToken')).toBe(null); expect(page.reloads).toBe(0); });
});
