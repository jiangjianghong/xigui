const assert = require('node:assert/strict');
const test = require('node:test');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const os = require('node:os');
const versions = require('../ui/rule-versions.js');

test('version helpers keep global identity out of snapshots and distinguish legacy history', () => {
    assert.deepEqual(versions.configOnly({ id: 'R1', project: 'P1', name: '名称', prompt_template: '{field_a}', revision: 'x' }), { name: '名称', prompt_template: '{field_a}' });
    assert.equal(versions.actualVersionLabel({}), '未记录版本');
    assert.equal(versions.actualVersionLabel({ rule_version: 2, version_name: '正式版' }), 'V2 · 正式版');
    assert.deepEqual(versions.versions({ versions: [{ version: 1 }, { version: 3 }, { version: 2 }] }).map(v => v.version), [3, 2, 1]);
    assert.equal(versions.RESERVED_FIELD_KEYS.includes('version'), false);
    assert.deepEqual(versions.RESERVED_FIELD_KEYS, ['rule_id', 'rule_name', 'rule_version', 'version_name', 'rule_type', 'result', 'reason', 'time', 'cost']);
});

test('diff renders identical configuration, prompt lines, and escaped JSON hierarchy paths', () => {
    assert.match(versions.renderDiff({ from_version: 1, to_version: 2, from_name: '前', to_name: '后', equal: true }), /配置内容相同/);
    const result = versions.renderDiff({ from_version: 1, to_version: 2, equal: false, changes: [
        { field: 'prompt_template', kind: 'changed', lines: [{ kind: 'removed', text: '<old>' }, { kind: 'added', text: '<new>' }] },
        { field: 'output_schema', kind: 'changed', children: [{ path: '$.properties.<key>', kind: 'added', after: { type: 'string' } }] },
    ] });
    assert.match(result, /− &lt;old&gt;/);
    assert.ok(result.includes('+ &lt;new&gt;'));
    assert.ok(result.includes('$.properties.&lt;key&gt;'));
    assert.doesNotMatch(result, /<old>|<new>|<key>/);
    assert.equal((result.match(/class="version-diff-line /g) || []).length, 2);
    assert.equal((result.match(/无结尾换行/g) || []).length, 2);
});

let chromium;
try { ({ chromium } = require('playwright')); } catch (_) { /* Optional local browser QA dependency. */ }

test('browser regression: defaults, old-version append, conflict preservation, diffs, playground and request snapshots', { skip: !chromium, timeout: 90000 }, async t => {
    const config = n => ({ name: ' 规则名称' + n + ' ', description: ' 说明' + n + ' ', rule_type: n === 1 ? 'custom' : 'judge', require_field_name: false, system_prompt: ' system ' + n + String.fromCharCode(10), field_defs: [n === 1 ? 'legacy_input' : 'latest_input'], prompt_template: String.fromCharCode(10) + '检查 {' + (n === 1 ? 'legacy_input' : 'latest_input') + '}  ' + String.fromCharCode(10), output_schema: null });
    const db = { revision: 1, latest: 3, default: null, names: { 1: '旧口径', 2: '中间版', 3: '最新版' }, configs: { 1: config(1), 2: config(2), 3: config(3) }, writes: [], conflict: false };
    const revision = () => 'revision-' + db.revision;
    const rule = () => ({ id: 'R1', ...db.configs[db.latest], project: { key: 'P1', name: '原项目' }, revision: revision(), latest_version: db.latest, default_version: db.default, version_name: db.names[db.latest], version_count: Object.keys(db.configs).length });
    const envelope = () => ({ rule_id: 'R1', revision: revision(), latest_version: db.latest, default_version: db.default, versions: Object.keys(db.configs).map(Number).map(version => ({ version, name: db.names[version], created_at: '2026-11-01T10:00:00', updated_at: '2026-11-30T10:00:00' })) });
    const pauses = new Map();
    const pauseNext = key => {
        let reach, release;
        const reached = new Promise(resolve => { reach = resolve; });
        const gate = new Promise(resolve => { release = resolve; });
        pauses.set(key, { reach, gate });
        return { reached, release };
    };
    const hold = async key => { const pause = pauses.get(key); if (pause) { pauses.delete(key); pause.reach(); await pause.gate; } };
    const server = http.createServer((req, res) => {
        let pathname = new URL(req.url, 'http://localhost').pathname;
        if (pathname === '/' || pathname === '/ui/' || pathname === '/ui') pathname = '/ui/index.html';
        const file = path.join(__dirname, '..', pathname);
        if (!pathname.startsWith('/ui/') || !fs.existsSync(file)) { res.writeHead(404); res.end(); return; }
        const mime = { '.html': 'text/html', '.js': 'application/javascript', '.css': 'text/css', '.woff2': 'font/woff2', '.woff': 'font/woff' }[path.extname(file)] || 'application/octet-stream';
        res.writeHead(200, { 'Content-Type': mime }); fs.createReadStream(file).pipe(res);
    });
    await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
    t.after(() => new Promise(resolve => server.close(resolve)));
    const browser = await chromium.launch({ channel: 'msedge', headless: true });
    t.after(() => browser.close());
    const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
    const pageErrors = []; page.on('pageerror', error => pageErrors.push(error.message));
    await page.route('https://fonts.googleapis.com/**', route => route.abort());
    await page.route('**/auth/session', route => route.fulfill({ json: { authorized: true, authenticated: false, identity: '测试会话' } }));
    await page.route('**/admin/**', async route => {
        const request = route.request(), url = new URL(request.url()), method = request.method(), pathname = url.pathname;
        const payload = request.postData() ? JSON.parse(request.postData()) : undefined;
        const respond = (json, status = 200) => route.fulfill({ status, json });
        if (method !== 'GET') {
            db.writes.push({ method, pathname, payload, revision: request.headers()['x-rule-revision'] });
            if (db.conflict) return respond({ detail: '规则已被修改' }, 409);
            if (request.headers()['x-rule-revision'] !== revision()) return respond({ detail: 'revision mismatch' }, 409);
        }
        if (pathname === '/admin/projects') return respond({ projects: [{ key: 'P1', name: '原项目', count: 1 }, { key: 'P2', name: '其他项目', count: 0 }] });
        if (pathname === '/admin/rules') {
            const result = { rules: [rule()], count: 1 };
            if (db.advanceAfterList) { db.advanceAfterList = false; db.configs[db.latest] = { ...db.configs[db.latest], name: '并发修改后的名称' }; db.revision++; }
            return respond(result);
        }
        if (pathname === '/admin/rules/R1' && method === 'GET') { const result = rule(); if (db.advanceAfterRule) { db.advanceAfterRule = false; db.revision++; } return respond(result); }
        if (pathname === '/admin/rules/R1/versions') { const result = envelope(); if (db.advanceAfterEnvelope) { db.advanceAfterEnvelope = false; db.revision++; } return respond(result); }
        if (pathname === '/admin/rules/R2/versions') return respond({ rule_id: 'R2', revision: 'other-rule', latest_version: 1, default_version: null, versions: [{ version: 1, name: '另一规则版本' }] });
        if (pathname === '/admin/rules/R2/versions/1') return respond({ rule_id: 'R2', revision: 'other-rule', latest_version: 1, default_version: null, version: 1, name: '另一规则版本', config: { ...config(1), name: '另一规则配置' } });
        if (pathname.endsWith('/versions/diff')) {
            const from = Number(url.searchParams.get('from_version')), to = Number(url.searchParams.get('to_version'));
            const result = { rule_id: 'R1', from_version: from, to_version: to, from_name: db.names[from], to_name: db.names[to], equal: false, changes: [{ field: 'prompt_template', kind: 'changed', lines: [{ kind: 'removed', text: 'old prompt ' + from + String.fromCharCode(10) }, { kind: 'added', text: 'new prompt ' + to + String.fromCharCode(10) }] }] };
            await hold('diff'); return respond(result);
        }
        if (pathname.endsWith('/default-version')) { db.default = payload.version; db.revision++; return respond(envelope()); }
        const named = pathname.match(/versions[/]([0-9]+)[/]name$/);
        if (named) { await hold('name'); db.names[Number(named[1])] = payload.name; db.revision++; return respond(envelope()); }
        const detail = pathname.match(/versions[/]([0-9]+)$/);
        if (detail) {
            const version = Number(detail[1]);
            if (method === 'DELETE') { await hold('delete'); delete db.configs[version]; delete db.names[version]; db.revision++; return respond(envelope()); }
            const fail = db.failDetailOnce === version; if (fail) db.failDetailOnce = null;
            await hold('detail:' + version);
            if (fail) return respond({ detail: 'old request failed' }, 404);
            return respond({ rule_id: 'R1', revision: revision(), latest_version: db.latest, default_version: db.default, version, name: db.names[version], created_at: '2026-11-01T10:00:00', updated_at: '2026-11-30T10:00:00', config: db.configs[version] });
        }
        if (pathname === '/admin/rules/R1' && method === 'PUT') return respond({ ...rule(), rule_version: 4, changed: false });
        if (pathname === '/admin/history') return respond({ total: 2, items: [{ id: 'H1', rule_id: 'R1', rule_name: '历史规则', rule_type: 'custom', rule_version: 1, version_name: '旧口径', requested_version: 1, result: '历史结果', fields: [], raw_request: {}, created_at: '2026-11-30' }, { id: 'H0', rule_id: 'R1', result: true, fields: [] }] });
        if (pathname === '/admin/history/H1') return respond({ id: 'H1', rule_version: 1, version_name: '旧口径', requested_version: 1, rule_config_snapshot: db.configs[1] });
        if (pathname === '/admin/history/H0') return respond({ id: 'H0', rule_version: null, requested_version: null, rule_config_snapshot: null });
        return respond({ detail: pathname }, 404);
    });
    const compares = [];
    await page.route('**/compare*', async route => {
        const request = route.request(), url = new URL(request.url());
        const selected = url.searchParams.has('version') ? Number(url.searchParams.get('version')) : db.default || db.latest;
        compares.push({ url: request.url(), body: JSON.parse(request.postData()) });
        await route.fulfill({ json: { rule_id: 'R1', rule_name: db.configs[selected].name, rule_version: selected, version_name: db.names[selected], rule_type: db.configs[selected].rule_type, result: '已生成', reason: '依据', time: 1, cost: { total_tokens: 5 } } });
    });
    const select = async (id, value) => page.evaluate(({ id, value }) => { const target = document.getElementById(id); target.value = value; target.dispatchEvent(new Event('change', { bubbles: true })); }, { id, value });
    const wait = expression => page.waitForFunction(expression);
    const latestName = db.configs[3].name;
    db.advanceAfterList = true;
    await page.goto('http://127.0.0.1:' + server.address().port + '/ui/');
    await page.locator('#rules-tbody tr').waitFor();
    assert.equal(await page.locator('.version-default-select option').count(), 4);
    assert.match(await page.locator('#rules-tbody').innerText(), /并发修改后的名称/);
    assert.equal(await page.evaluate(() => RULES[0].revision), revision());
    assert.equal(await page.locator('.version-default-select').isDisabled(), false);
    db.configs[3] = { ...db.configs[3], name: latestName }; db.revision++;
    await page.evaluate(() => loadRules());
    await select('pg-version', '');
    const defaultRevision = revision();
    await page.evaluate(() => RuleVersions.setDefault('R1', Object.assign(document.querySelector('.version-default-select'), { value: '1' })));
    assert.equal(db.default, 1); assert.equal(db.writes.at(-1).revision, defaultRevision);
    assert.match(await page.locator('#rules-tbody').innerText(), /规则名称3/);
    await page.evaluate(() => RuleVersions.openHistory('R1'));
    assert.equal(await page.locator('#versions-list .version-list-item').count(), 3);
    assert.equal(await page.locator('#versions-preview button[disabled]').count(), 1);
    const oldDetail = pauseNext('detail:1'); db.failDetailOnce = 1;
    const oldDetailTask = page.evaluate(() => RuleVersions.selectHistory(1));
    await oldDetail.reached;
    await page.evaluate(() => RuleVersions.selectHistory(3));
    oldDetail.release(); await oldDetailTask;
    assert.match(await page.locator('#versions-preview').innerText(), /最新版/);
    assert.equal(await page.locator('#versions-name').inputValue(), '最新版');
    await page.evaluate(() => RuleVersions.selectHistory(1));
    assert.match(await page.locator('#versions-preview').innerText(), /固定默认版本不能删除/);
    assert.equal(db.default, 1);
    await page.locator('#versions-name').fill(' 名称保留空白 ');
    const pendingName = pauseNext('name');
    const renameTask = page.evaluate(() => RuleVersions.rename());
    await pendingName.reached;
    await page.evaluate(() => RuleVersions.selectHistory(3));
    pendingName.release(); await renameTask;
    assert.equal(db.names[1], ' 名称保留空白 ');
    assert.equal(await page.locator('#versions-name').inputValue(), '最新版');
    assert.match(await page.locator('#versions-preview').innerText(), /规则名称3/);
    await page.evaluate(() => RuleVersions.selectHistory(1));
    await page.locator('#versions-name').fill('');
    await page.evaluate(() => RuleVersions.rename());
    assert.equal(db.names[1], ''); assert.equal(db.writes.at(-1).payload.name, '');
    await page.locator('details.version-compare').evaluate(node => { node.open = true; });
    await page.evaluate(() => RuleVersions.compare());
    assert.match(await page.locator('#versions-diff-result').innerText(), /old prompt/);
    const pendingDiff = pauseNext('diff');
    const oldDiffTask = page.evaluate(() => RuleVersions.compare());
    await pendingDiff.reached;
    await page.evaluate(() => { document.getElementById('versions-diff-from').value = '3'; document.getElementById('versions-diff-to').value = '1'; return RuleVersions.compare(); });
    pendingDiff.release(); await oldDiffTask;
    assert.match(await page.locator('#versions-diff-result').innerText(), /new prompt 1/);
    assert.doesNotMatch(await page.locator('#versions-diff-result').innerText(), /new prompt 3/);
    const promptLines = await page.evaluate(() => {
        const host = document.createElement('div');
        host.innerHTML = RuleVersions.renderDiff({ from_version: 1, to_version: 3, equal: false, changes: [{ field: 'prompt_template', kind: 'changed', lines: [{ kind: 'removed', text: ' old  ' }, { kind: 'added', text: 'new' }, { kind: 'equal', text: String.fromCharCode(10) }, { kind: 'equal', text: 'line' + String.fromCharCode(13, 10) }] }] });
        document.body.appendChild(host);
        const rows = [...host.querySelectorAll('.version-diff-line')];
        const result = { text: rows.map(row => row.firstChild.textContent), displays: rows.map(row => getComputedStyle(row).display), tops: rows.map(row => row.getBoundingClientRect().top), noEnding: host.querySelectorAll('.version-diff-ending').length };
        host.remove(); return result;
    });
    assert.deepEqual(promptLines.text, ['−  old  ', '+ new', '  ', '  line']);
    assert.deepEqual(promptLines.displays, ['block', 'block', 'block', 'block']);
    assert.equal(promptLines.noEnding, 2);
    assert.ok(promptLines.tops.every((top, index) => index === 0 || top > promptLines.tops[index - 1]));
    await page.evaluate(() => RuleVersions.selectHistory(2));
    const beforeDelete = db.writes.length;
    page.once('dialog', dialog => dialog.accept('错误名称'));
    await page.evaluate(() => RuleVersions.remove());
    assert.equal(db.writes.length, beforeDelete);
    page.once('dialog', dialog => dialog.accept('中间版'));
    const pendingDelete = pauseNext('delete');
    const deleteTask = page.evaluate(() => RuleVersions.remove());
    await pendingDelete.reached;
    await page.evaluate(async () => { RuleVersions.closeHistory(); await RuleVersions.openHistory('R2'); });
    pendingDelete.release(); await deleteTask;
    assert.equal(db.configs[2], undefined);
    assert.equal(db.writes.at(-1).method, 'DELETE');
    assert.equal(await page.locator('#versions-title').innerText(), 'R2 · 版本管理');
    assert.equal(await page.locator('#versions-name').inputValue(), '另一规则版本');
    assert.match(await page.locator('#versions-preview').innerText(), /另一规则配置/);
    assert.equal(await page.locator('#versions-diff-result').innerText(), '');
    assert.equal(await page.locator('#versions-diff-from').inputValue(), '1');
    assert.equal(await page.locator('#versions-diff-to').inputValue(), '1');
    await page.evaluate(async () => { RuleVersions.closeHistory(); await RuleVersions.openHistory('R1'); });
    await page.evaluate(() => RuleVersions.selectHistory(1));
    await page.evaluate(() => RuleVersions.basedOn());
    assert.equal(await page.locator('#f-id').isDisabled(), true);
    assert.equal(await page.locator('#f-project').isDisabled(), true);
    assert.equal(await page.locator('#f-version-mode').inputValue(), 'append');
    await page.evaluate(() => { document.getElementById('f-id').value = 'BAD'; document.getElementById('f-project').value = 'P2'; document.getElementById('f-version-mode').value = 'overwrite'; });
    await page.evaluate(() => saveRule());
    assert.equal(db.writes.at(-1).payload.id, 'R1'); assert.equal(db.writes.at(-1).payload.project, 'P1');
    assert.equal(Object.hasOwn(db.writes.at(-1).payload, 'version'), false);
    assert.equal(db.writes.at(-1).payload.name, db.configs[1].name);
    assert.equal(db.writes.at(-1).payload.description, db.configs[1].description);
    assert.equal(db.writes.at(-1).payload.prompt_template, db.configs[1].prompt_template);
    assert.equal(db.writes.at(-1).payload.system_prompt, db.configs[1].system_prompt);
    for (const advance of ['advanceAfterRule', 'advanceAfterEnvelope']) {
        const expectedRevision = revision(), before = db.writes.length;
        db[advance] = true;
        await page.evaluate(() => openEdit('R1'));
        assert.equal(await page.locator('#rule-modal').evaluate(node => node.classList.contains('hidden')), true);
        assert.equal(await page.evaluate(() => RuleVersions.editorRevision()), expectedRevision);
        await page.evaluate(() => saveRule());
        assert.equal(db.writes.length, before);
    }
    await page.evaluate(() => openEdit('R1'));
    const sourceRevision = revision();
    await page.locator('#f-name').fill('切换来源前的草稿');
    db.revision++;
    await page.evaluate(() => RuleVersions.onEditorSourceChange('1'));
    assert.equal(await page.locator('#f-name').inputValue(), '切换来源前的草稿');
    assert.equal(await page.locator('#f-version-source').inputValue(), '3');
    assert.equal(await page.evaluate(() => RuleVersions.editorRevision()), sourceRevision);
    assert.match(await page.locator('#f-version-error').innerText(), /已保留/);
    await page.evaluate(() => closeModal());
    await page.evaluate(() => openEdit('R1'));
    assert.equal(await page.locator('#f-version-mode').inputValue(), 'append');
    assert.equal(await page.locator('#f-version-name').inputValue(), '最新版');
    await page.locator('#f-name').fill('未提交的草稿');
    db.conflict = true; await page.evaluate(() => saveRule()); db.conflict = false;
    assert.equal(await page.locator('#rule-modal').evaluate(node => node.classList.contains('hidden')), false);
    assert.equal(await page.locator('#f-name').inputValue(), '未提交的草稿');
    assert.match(await page.locator('#f-version-error').innerText(), /已保留/);
    await page.evaluate(() => closeModal());
    await page.evaluate(() => openEdit('R1'));
    await page.evaluate(() => RuleVersions.onEditorSourceChange('1'));
    await page.evaluate(() => { document.getElementById('f-version-mode').value = 'overwrite'; });
    let overwriteMessage = '';
    page.once('dialog', dialog => { overwriteMessage = dialog.message(); return dialog.accept(); });
    await page.evaluate(() => saveRule());
    assert.match(overwriteMessage, /R1.*V1/); assert.match(overwriteMessage, /不可恢复/);
    assert.equal(db.writes.at(-1).payload.version, 1);
    db.advanceAfterEnvelope = true;
    await page.evaluate(() => RuleVersions.openHistory('R1'));
    assert.equal(await page.locator('#versions-name').count(), 0);
    assert.match(await page.locator('#versions-error').innerText(), /已保留/);
    await page.evaluate(() => RuleVersions.closeHistory());
    await page.evaluate(() => switchTab('playground'));
    await select('pg-rule', 'R1');
    await wait(() => !document.getElementById('pg-run').disabled);
    assert.equal(await page.locator('.pg-field-value').getAttribute('data-key'), 'legacy_input');
    assert.match(await page.locator('#pg-prompt-preview').innerText(), /legacy_input/);
    await page.locator('.pg-field-value').fill('input'); await page.evaluate(() => runPlayground());
    assert.equal(new URL(compares.at(-1).url).searchParams.has('version'), false);
    await select('pg-version', '3'); await wait(() => !document.getElementById('pg-run').disabled);
    assert.equal(await page.locator('.pg-field-value').getAttribute('data-key'), 'latest_input');
    await page.locator('.pg-field-value').fill('input'); await page.evaluate(() => runPlayground());
    assert.equal(new URL(compares.at(-1).url).searchParams.get('version'), '3');
    const legacyConfig = db.configs[1];
    db.configs[1] = { ...legacyConfig, field_defs: [], prompt_template: '仅按系统提示回答。' };
    await select('pg-version', '1'); await wait(() => !document.getElementById('pg-run').disabled);
    assert.equal(await page.locator('.pg-field-value').count(), 0);
    await page.evaluate(() => runPlayground());
    assert.deepEqual(compares.at(-1).body, { rule_id: 'R1' });
    assert.equal(new URL(compares.at(-1).url).searchParams.get('version'), '1');
    db.configs[1] = { ...legacyConfig, field_defs: [], prompt_template: '' };
    await select('pg-version', '1'); await wait(() => !document.getElementById('pg-run').disabled);
    assert.equal(await page.locator('.pg-field-value').count(), 2);
    assert.deepEqual(await page.locator('.pg-field-value').evaluateAll(nodes => nodes.map(node => node.dataset.key)), ['field_a', 'field_b']);
    db.configs[1] = legacyConfig;
    await page.evaluate(() => switchTab('history'));
    await page.locator('.history-record').first().waitFor();
    assert.match(await page.locator('#history-list').innerText(), /未记录版本/);
    await page.evaluate(() => RuleVersions.showHistorySnapshot('H1'));
    assert.match(await page.locator('#snapshot-config').innerText(), /legacy_input/);
    await page.evaluate(() => RuleVersions.closeSnapshot());
    await page.evaluate(() => RuleVersions.showHistorySnapshot('H0'));
    assert.equal(await page.locator('#snapshot-config').innerText(), '无配置快照');
    await page.evaluate(() => { RuleVersions.closeSnapshot(); switchTab('rules'); });
    await page.evaluate(() => RuleVersions.openHistory('R1'));
    await page.locator('details.version-compare').evaluate(node => { node.open = true; });
    await page.evaluate(() => RuleVersions.compare());
    const screenshotRoot = path.join(os.tmpdir(), 'codex-rule-versions-qa');
    fs.mkdirSync(screenshotRoot, { recursive: true });
    await page.evaluate(() => document.getElementById('toast-area').replaceChildren());
    await page.screenshot({ path: path.join(screenshotRoot, 'versions-desktop.png'), animations: 'disabled' });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.screenshot({ path: path.join(screenshotRoot, 'versions-mobile.png'), animations: 'disabled' });
    assert.equal(await page.locator('#versions-modal').evaluate(node => node.scrollWidth <= node.clientWidth), true);
    assert.equal(await page.locator('.version-management-modal').evaluate(node => node.getBoundingClientRect().right <= innerWidth), true);
    await page.evaluate(() => RuleVersions.closeHistory());
    const listRevision = await page.evaluate(() => RULES[0].revision);
    db.revision++;
    await page.evaluate(async () => { await RuleVersions.openHistory('R1'); renderRules(); });
    assert.equal(await page.evaluate(() => RULES[0].revision), listRevision);
    assert.equal(await page.locator('.version-default-select').isDisabled(), true);
    const writesBeforeStaleDefault = db.writes.length;
    await page.evaluate(() => RuleVersions.setDefault('R1', document.querySelector('.version-default-select')));
    assert.equal(db.writes.length, writesBeforeStaleDefault);
    await page.evaluate(async () => { RuleVersions.closeHistory(); await loadRules(); });
    assert.equal(await page.locator('.version-default-select').isDisabled(), false);
    const quotedId = `R'"<unsafe>`;
    await page.evaluate(id => { RULES = [{ id, name: '安全测试' }]; renderRules(); RuleVersions.openHistory = value => { window.capturedVersionRuleId = value; }; }, quotedId);
    await page.locator('#rules-tbody button').filter({ hasText: '版本管理' }).click();
    assert.equal(await page.evaluate(() => window.capturedVersionRuleId), quotedId);
    assert.deepEqual(pageErrors, []);
});
