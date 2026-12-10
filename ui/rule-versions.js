// 规则配置版本：沿用现有表单、表格与弹窗样式。
(function (root) {
    'use strict';
    const CONFIG_FIELDS = ['name', 'description', 'rule_type', 'require_field_name', 'system_prompt', 'field_defs', 'prompt_template', 'output_schema'];
    const RESERVED_FIELD_KEYS = ['rule_id', 'rule_name', 'rule_version', 'version_name', 'rule_type', 'result', 'reason', 'time', 'cost'];
    const cache = new Map();
    const state = { editor: null, history: null, pg: null, pgSequence: 0, historySequence: 0, returnFocus: null };
    const el = id => document.getElementById(id);
    const html = value => String(value == null ? '' : value).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const route = id => '/admin/rules/' + encodeURIComponent(id);
    const label = (version, name) => 'V' + version + (name ? ' · ' + name : '');
    const versions = envelope => [...(envelope.versions || [])].sort((a, b) => b.version - a.version);
    const configOnly = value => Object.fromEntries(CONFIG_FIELDS.filter(key => Object.hasOwn(value || {}, key)).map(key => [key, value[key]]));
    const actualVersionLabel = record => Number.isInteger(record.rule_version) ? label(record.rule_version, record.version_name) : '未记录版本';
    function requireRevision(value, revision) {
        if (value.revision === revision) return;
        const error = new Error('规则已被其他操作修改，请关闭后重新载入。');
        error.status = 409;
        throw error;
    }
    function conflict(error, target) {
        const message = error.status === 409 ? '规则已被其他操作修改。当前内容已保留，请关闭后重新载入再保存。' : error.message;
        if (target && el(target)) { el(target).textContent = message; el(target).classList.remove('hidden'); }
        toast(message, 'error');
    }
    function merge(envelope, mutationRevision) {
        if (!envelope || !envelope.rule_id) return envelope;
        cache.set(envelope.rule_id, envelope);
        if (typeof RULES !== 'undefined') {
            const rule = RULES.find(item => item.id === envelope.rule_id);
            if (rule && (rule.revision === envelope.revision || (mutationRevision !== undefined && rule.revision === mutationRevision))) {
                const latest = (envelope.versions || []).find(item => item.version === envelope.latest_version);
                Object.assign(rule, { revision: envelope.revision, latest_version: envelope.latest_version, default_version: envelope.default_version, version_count: (envelope.versions || []).length });
                if (latest) rule.version_name = latest.name;
            }
        }
        return envelope;
    }
    async function getEnvelope(id, fresh) {
        if (!fresh && cache.has(id)) return cache.get(id);
        return merge(await api('GET', route(id) + '/versions'));
    }
    async function primeRules(rules) {
        await Promise.all(rules.map(async rule => {
            const saved = cache.get(rule.id);
            if (saved && saved.revision === rule.revision) return;
            try {
                const envelope = await getEnvelope(rule.id, true);
                if (rule.revision !== envelope.revision) Object.assign(rule, await api('GET', route(rule.id)));
            } catch (_) { cache.delete(rule.id); }
        }));
    }
    function options(envelope, selected) {
        return versions(envelope).map(item => '<option value="' + item.version + '"' + (Number(selected) === item.version ? ' selected' : '') + '>' + html(label(item.version, item.name)) + '</option>').join('');
    }
    function defaultControl(rule) {
        const cached = cache.get(rule.id);
        const envelope = cached && cached.revision === rule.revision ? cached : null;
        const selected = rule.default_version == null ? '' : String(rule.default_version);
        const fallback = { versions: [{ version: rule.latest_version || 1, name: rule.version_name }] };
        return '<select class="input version-default-select" aria-label="' + html(rule.id) + ' 默认执行版本"' + (!envelope ? ' disabled title="版本列表加载失败，请刷新"' : '') + ' onchange="RuleVersions.setDefault(' + html(JSON.stringify(rule.id)) + ',this)"><option value=""' + (selected === '' ? ' selected' : '') + '>跟随最新（V' + (rule.latest_version || 1) + '）</option>' + options(envelope || fallback, selected) + '</select>';
    }
    async function setDefault(id, select) {
        const envelope = cache.get(id);
        if (!envelope) return;
        const rule = typeof RULES !== 'undefined' ? RULES.find(item => item.id === id) : null;
        const previous = (rule || envelope).default_version == null ? '' : String((rule || envelope).default_version);
        const version = select.value === '' ? null : Number(select.value);
        select.disabled = true;
        try {
            if (rule) requireRevision(rule, envelope.revision);
            merge(await api('PUT', route(id) + '/default-version', { version }, envelope.revision), envelope.revision);
            renderRules();
            toast(version == null ? '默认执行版本已设为跟随最新' : '默认执行版本已固定为 V' + version, 'success');
        } catch (error) { select.value = previous; conflict(error); }
        finally { select.disabled = !!rule && rule.revision !== cache.get(id)?.revision; }
    }
    function beginCreate() {
        state.editor = null;
        el('modal-save').disabled = false;
        el('f-version-existing').classList.add('hidden');
        el('f-version-name').value = '';
        el('f-version-error').classList.add('hidden');
        el('f-project').disabled = false;
    }
    async function beginEditor(rule, sourceVersion, appendOnly) {
        const editor = { latest: rule, revision: rule.revision, appendOnly: !!appendOnly, loading: true, ready: false };
        state.editor = editor;
        el('modal-save').disabled = true;
        let source;
        try {
            const envelope = await getEnvelope(rule.id, true);
            if (state.editor !== editor) return;
            requireRevision(envelope, editor.revision);
            source = sourceVersion == null ? envelope.latest_version : Number(sourceVersion);
            Object.assign(editor, { envelope, source });
            el('f-version-existing').classList.remove('hidden');
            el('f-version-error').classList.add('hidden');
            el('f-version-source').innerHTML = options(envelope, source);
            el('f-version-source').disabled = !!appendOnly;
            el('f-version-mode').value = 'append';
            el('f-version-mode').disabled = !!appendOnly;
            el('f-id').disabled = !!appendOnly;
            el('f-project').disabled = !!appendOnly;
        } catch (error) {
            if (state.editor === editor) { editor.loading = false; el('modal-save').disabled = false; }
            throw error;
        }
        await loadEditorSource(source);
    }
    async function loadEditorSource(value) {
        const editor = state.editor;
        if (!editor) return;
        const source = Number(value);
        if (editor.appendOnly && source !== editor.source) return;
        const sequence = editor.sequence = (editor.sequence || 0) + 1;
        editor.loading = true; el('modal-save').disabled = true;
        let detail;
        try {
            detail = await api('GET', route(editor.latest.id) + '/versions/' + source);
        } catch (error) { if (state.editor === editor && sequence === editor.sequence) throw error; else return; }
        finally { if (state.editor === editor && sequence === editor.sequence) { editor.loading = false; el('modal-save').disabled = false; } }
        if (state.editor !== editor || sequence !== editor.sequence) return;
        requireRevision(detail, editor.revision);
        editor.source = source;
        fillForm({ ...detail.config, id: editor.latest.id, project: editor.latest.project });
        el('f-version-name').value = detail.name || '';
        el('f-version-source').value = String(source);
        el('f-version-mode').value = 'append';
        el('f-version-note').textContent = editor.appendOnly ? '基于 ' + label(source, detail.name) + ' 新建版本；规则 ID、项目和新增模式已锁定，不会覆盖来源版本。' : '已载入 ' + label(source, detail.name) + '。默认新增版本；仅显式选择覆盖时改写来源版本。';
        el('f-id').disabled = editor.appendOnly;
        el('f-project').disabled = editor.appendOnly;
        editor.ready = true;
    }
    async function onEditorSourceChange(value) {
        const previous = state.editor && state.editor.source;
        try { await loadEditorSource(value); } catch (error) { el('f-version-source').value = String(previous); conflict(error, 'f-version-error'); }
    }
    function prepareSave(payload) {
        payload.version_name = el('f-version-name').value;
        if (payload.version_name.length > 200) { toast('版本名称最长 200 个字符', 'error'); return false; }
        const editor = state.editor;
        if (!editor) return true;
        if (editor.loading || !editor.ready) { toast('请等待所选版本加载完成；加载失败时请关闭后重新打开', 'error'); return false; }
        delete payload.version;
        if (editor.appendOnly) {
            payload.id = editor.latest.id;
            payload.project = editor.latest.project ? editor.latest.project.key : null;
        } else if (el('f-version-mode').value === 'overwrite') {
            if (!confirm('确认覆盖规则 ' + editor.latest.id + ' 的 V' + editor.source + '？覆盖前的配置内容将永久丢失且不可恢复。已保存的请求快照不受影响。')) return false;
            payload.version = editor.source;
        }
        return true;
    }
    function editorRevision() { return state.editor ? state.editor.revision : undefined; }
    function editorError(error) { conflict(error, 'f-version-error'); }
    function closeHistory() {
        state.history = null; state.historySequence++;
        el('versions-modal').classList.add('hidden');
        if (state.returnFocus && state.returnFocus.isConnected) state.returnFocus.focus();
    }
    async function openHistory(id) {
        try {
            const envelope = await getEnvelope(id, true);
            state.returnFocus = document.activeElement;
            state.history = { id, envelope, selected: envelope.latest_version };
            el('versions-title').textContent = id + ' · 版本管理';
            el('versions-error').classList.add('hidden');
            el('versions-diff-result').innerHTML = '';
            el('versions-diff-from').innerHTML = '';
            el('versions-diff-to').innerHTML = '';
            document.querySelector('#versions-modal details.version-compare').open = false;
            el('versions-modal').classList.remove('hidden');
            renderHistoryList();
            await selectHistory(envelope.latest_version);
            el('versions-close').focus();
        } catch (error) { conflict(error); }
    }
    function renderHistoryList() {
        const history = state.history;
        if (!history) return;
        const envelope = history.envelope;
        el('versions-list').innerHTML = versions(envelope).map(item => '<button type="button" class="version-list-item' + (item.version === history.selected ? ' active' : '') + '" onclick="RuleVersions.selectHistory(' + item.version + ')"><span>' + html(label(item.version, item.name)) + '</span><span class="version-list-badges">' + (item.version === envelope.latest_version ? '<span class="badge badge-info">最新</span>' : '') + (item.version === (envelope.default_version == null ? envelope.latest_version : envelope.default_version) ? '<span class="badge badge-gray">' + (envelope.default_version == null ? '默认 · 跟随最新' : '默认') + '</span>' : '') + '</span></button>').join('');
        const from = el('versions-diff-from').value, to = el('versions-diff-to').value;
        el('versions-diff-from').innerHTML = options(envelope, from || versions(envelope).at(-1)?.version);
        el('versions-diff-to').innerHTML = options(envelope, to || envelope.latest_version);
    }
    async function selectHistory(version) {
        const history = state.history;
        if (!history) return;
        const sequence = ++state.historySequence;
        history.selected = Number(version);
        history.detail = null;
        renderHistoryList();
        el('versions-preview').innerHTML = '<p class="field-help">正在加载配置…</p>';
        try {
            const detail = await api('GET', route(history.id) + '/versions/' + version);
            if (state.history !== history || sequence !== state.historySequence) return;
            requireRevision(detail, history.envelope.revision);
            history.detail = detail;
            renderHistoryPreview();
        } catch (error) { if (state.history === history && sequence === state.historySequence) { el('versions-preview').textContent = '加载配置失败，请关闭后重新载入版本管理。'; conflict(error, 'versions-error'); } }
    }
    function renderHistoryPreview() {
        const history = state.history;
        if (!history || !history.detail) return;
        const detail = history.detail, envelope = history.envelope;
        const protectedVersion = detail.version === envelope.latest_version || detail.version === envelope.default_version;
        const reason = detail.version === envelope.latest_version ? '最新版本不能删除' : detail.version === envelope.default_version ? '固定默认版本不能删除，请先更改默认执行版本' : '';
        el('versions-preview').innerHTML = '<h4 class="font-bold text-surface-900">' + html(label(detail.version, detail.name)) + '</h4><p class="field-help mt-2">创建时间：' + html(detail.created_at || '—') + '<br>更新时间：' + html(detail.updated_at || '—') + '</p><label class="field-label mt-3" for="versions-name"><span class="name">版本名称</span></label><div class="version-name-row"><input id="versions-name" class="input" maxlength="200" value="' + html(detail.name || '') + '" placeholder="可留空，最多 200 个字符"><button class="btn-outline" type="button" onclick="RuleVersions.rename()">保存名称</button></div><div class="version-actions mt-3"><button class="btn-outline" type="button" onclick="RuleVersions.basedOn()">基于此版本新建</button><button class="btn-ghost btn-ghost-danger" type="button"' + (protectedVersion ? ' disabled' : '') + ' title="' + html(reason) + '" onclick="RuleVersions.remove()">删除此版本</button></div>' + (reason ? '<p class="field-help mt-2">' + html(reason) + '</p>' : '') + '<div class="field-label mt-4"><span class="name">完整配置 · 只读</span></div><pre class="code-block version-json" tabindex="0">' + html(JSON.stringify(detail.config || {}, null, 2)) + '</pre>';
    }
    async function rename() {
        const history = state.history;
        if (!history || !history.detail) return;
        const name = el('versions-name').value;
        if (name.length > 200) { toast('版本名称最长 200 个字符', 'error'); return; }
        try {
            requireRevision(history.detail, history.envelope.revision);
            const version = history.detail.version;
            const revision = history.envelope.revision;
            history.envelope = merge(await api('PATCH', route(history.id) + '/versions/' + version + '/name', { name }, revision), revision);
            if (state.history === history) await selectHistory(history.selected);
            renderRules();
            toast('版本名称已保存', 'success');
        } catch (error) { conflict(error, 'versions-error'); }
    }
    async function remove() {
        const history = state.history;
        if (!history || !history.detail) return;
        const version = history.selected, envelope = history.envelope;
        try { requireRevision(history.detail, envelope.revision); } catch (error) { conflict(error, 'versions-error'); return; }
        if (version === envelope.latest_version || version === envelope.default_version) return;
        const expected = history.detail.name || 'V' + version;
        const answer = prompt('永久删除规则 ' + history.id + ' 的 V' + version + ' 后不可恢复，也无法再选择此版本。已保存的请求配置快照不受影响。请输入版本名称「' + expected + '」确认：');
        if (answer === null) return;
        if (answer !== expected) { toast('名称不匹配，已取消删除', 'error'); return; }
        try {
            history.envelope = merge(await api('DELETE', route(history.id) + '/versions/' + version, undefined, envelope.revision), envelope.revision);
            if (state.history === history) {
                el('versions-diff-result').innerHTML = '';
                await selectHistory(history.envelope.latest_version);
            }
            renderRules();
            toast('版本已永久删除', 'success');
        } catch (error) { conflict(error, 'versions-error'); }
    }
    async function basedOn() {
        const history = state.history;
        if (!history) return;
        const id = history.id, version = history.selected;
        closeHistory();
        await openEdit(id, { sourceVersion: version, appendOnly: true });
    }
    const jsonText = value => value === undefined ? '（无）' : JSON.stringify(value, null, 2);
    function renderPromptLine(line) {
        const text = String(line.text == null ? '' : line.text);
        const ending = /(?:\r\n|[\n\v\f\r\x1c-\x1e\x85\u2028\u2029])$/;
        const hasEnding = ending.test(text);
        const kind = ['added', 'removed'].includes(line.kind) ? line.kind : 'equal';
        return '<span class="version-diff-line version-diff-' + kind + '">' + (line.kind === 'added' ? '+ ' : line.kind === 'removed' ? '− ' : '  ') + html(text.replace(ending, '')) + (hasEnding ? '' : '<span class="version-diff-ending"> ⏎ 无结尾换行</span>') + '</span>';
    }
    function renderDiff(diff) {
        const heading = '<p class="field-help">' + html(label(diff.from_version, diff.from_name)) + ' → ' + html(label(diff.to_version, diff.to_name)) + '</p>';
        if (diff.equal) return heading + '<p class="text-sm text-surface-700">配置内容相同</p>';
        return heading + (diff.changes || []).map(change => {
            let body;
            if (Array.isArray(change.lines)) {
                body = '<pre class="code-block version-diff-lines">' + change.lines.map(renderPromptLine).join('') + '</pre>';
            } else if (Array.isArray(change.children) && change.children.length) {
                body = change.children.map(child => '<div class="version-json-change"><code>' + html(child.path) + '</code><span class="field-help"> ' + html(child.kind) + '</span><div class="version-diff-pair"><pre class="code-block">' + html(jsonText(child.before)) + '</pre><pre class="code-block">' + html(jsonText(child.after)) + '</pre></div></div>').join('');
            } else {
                body = '<div class="version-diff-pair"><pre class="code-block">' + html(jsonText(change.before)) + '</pre><pre class="code-block">' + html(jsonText(change.after)) + '</pre></div>';
            }
            return '<section class="version-change"><h5 class="font-semibold text-sm mb-2">' + html(change.field) + ' · ' + html(change.kind) + '</h5>' + body + '</section>';
        }).join('');
    }
    async function compare() {
        const history = state.history;
        if (!history) return;
        const from = Number(el('versions-diff-from').value), to = Number(el('versions-diff-to').value);
        if (![from, to].every(version => history.envelope.versions.some(item => item.version === version))) return;
        const sequence = history.diffSequence = (history.diffSequence || 0) + 1;
        el('versions-diff-result').textContent = '正在对比…';
        try {
            const diff = await api('GET', route(history.id) + '/versions/diff?from_version=' + from + '&to_version=' + to);
            if (state.history === history && sequence === history.diffSequence) el('versions-diff-result').innerHTML = renderDiff(diff);
        } catch (error) { if (state.history === history && sequence === history.diffSequence) { el('versions-diff-result').textContent = '对比失败，请重试。'; conflict(error, 'versions-error'); } }
    }
    async function loadPlayground(id, requested) {
        const sequence = ++state.pgSequence;
        state.pg = null;
        const select = el('pg-version');
        if (!id) { select.innerHTML = '<option value="">使用规则默认版本</option>'; select.disabled = true; return null; }
        select.disabled = true;
        try {
            const envelope = await getEnvelope(id, true);
            const version = requested === '' ? (envelope.default_version == null ? envelope.latest_version : envelope.default_version) : Number(requested);
            const detail = await api('GET', route(id) + '/versions/' + version);
            if (sequence !== state.pgSequence || el('pg-rule').value !== id) return null;
            select.innerHTML = '<option value="">使用规则默认版本</option>' + options(envelope, requested);
            select.value = requested; select.disabled = false;
            state.pg = { id, requested, version, name: detail.name, config: { ...detail.config, id }, revision: envelope.revision };
            return state.pg.config;
        } catch (error) { if (sequence === state.pgSequence) { select.disabled = true; conflict(error); } return null; }
    }
    function playgroundRule() { return state.pg && state.pg.id === el('pg-rule').value ? state.pg.config : null; }
    function playgroundPath() { return state.pg && state.pg.requested !== '' ? '/compare?version=' + state.pg.version : '/compare'; }
    function playgroundLabel() { return state.pg ? label(state.pg.version, state.pg.name) + (state.pg.requested === '' ? ' · 默认版在请求开始时解析' : ' · 固定选版') : ''; }
    async function showHistorySnapshot(id, button) {
        if (button) button.disabled = true;
        try {
            const record = await api('GET', '/admin/history/' + encodeURIComponent(id));
            el('snapshot-title').textContent = '请求配置快照 · ' + id;
            el('snapshot-meta').textContent = '实际执行：' + actualVersionLabel(record) + '；请求选版：' + (Number.isInteger(record.requested_version) ? 'V' + record.requested_version : '使用规则默认版本');
            el('snapshot-config').textContent = record.rule_config_snapshot == null ? '无配置快照' : JSON.stringify(record.rule_config_snapshot, null, 2);
            el('request-snapshot-modal').classList.remove('hidden');
            el('snapshot-close').focus();
        } catch (error) { conflict(error); } finally { if (button) button.disabled = false; }
    }
    function closeSnapshot() { el('request-snapshot-modal').classList.add('hidden'); }
    function getCached(id) { return cache.get(id); }
    const exported = { CONFIG_FIELDS, RESERVED_FIELD_KEYS, configOnly, actualVersionLabel, label, versions, renderDiff, primeRules, defaultControl, setDefault, beginCreate, beginEditor, onEditorSourceChange, prepareSave, editorRevision, editorError, openHistory, closeHistory, selectHistory, rename, remove, basedOn, compare, loadPlayground, playgroundRule, playgroundPath, playgroundLabel, showHistorySnapshot, closeSnapshot, getCached };
    if (typeof module !== 'undefined' && module.exports) module.exports = exported;
    root.RuleVersions = exported;
    if (typeof document !== 'undefined') document.addEventListener('keydown', event => {
        const modal = !el('request-snapshot-modal')?.classList.contains('hidden') ? el('request-snapshot-modal') : !el('versions-modal')?.classList.contains('hidden') ? el('versions-modal') : null;
        if (!modal) return;
        if (event.key === 'Escape') { event.preventDefault(); if (modal.id === 'versions-modal') closeHistory(); else closeSnapshot(); }
        if (event.key === 'Tab') {
            const controls = [...modal.querySelectorAll('button:not(:disabled),input:not(:disabled),select:not(:disabled),[tabindex="0"]')];
            const first = controls[0], last = controls.at(-1);
            if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
            else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
        }
    });
})(typeof globalThis !== 'undefined' ? globalThis : this);
