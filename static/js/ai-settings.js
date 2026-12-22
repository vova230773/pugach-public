(() => {
    'use strict';
    const dialog = document.getElementById('ai-history-dialog');
    const historyContent = document.getElementById('ai-history-content');
    const more = document.getElementById('ai-history-more');
    let historyUrl = '';
    let nextPage = null;
    async function jsonRequest(url, options = {}) {
        const response = await fetch(url, {credentials:'same-origin', ...options});
        const data = await response.json().catch(() => ({error:'Не вдалося виконати запит. Оновіть сторінку та перевірте вхід.'}));
        if (!response.ok || !data.ok) {
            const messages = data.errors ? Object.values(data.errors).flat().map(e => e.message).join('\n') : data.error;
            throw new Error(messages || 'Не вдалося зберегти промпт.');
        }
        return data;
    }
    function applySaved(form, data) {
        for (const name of ['version','system_prompt','user_template','model_name']) {
            const field = form.elements[name];
            field.value = data[name];
            if (field.tagName === 'SELECT') {
                for (const option of field.options) option.defaultSelected = option.value === data[name];
            } else field.defaultValue = data[name];
        }
        form.querySelector('.ai-updated').textContent = 'Остання зміна: ' + data.updated_at + ' · ' + data.updated_by;
        form.closest('details').querySelector('.ai-model-label').textContent = data.model_name;
    }
    async function save(form, reset = false) {
        if (form.dataset.busy) return;
        const status = form.querySelector('.ai-save-status');
        status.classList.remove('text-danger');
        status.textContent = 'Зберігається…';
        const data = new FormData(form);
        form.dataset.busy = '1';
        const buttons = [...form.querySelectorAll('button')];
        buttons.forEach(b => b.disabled = true);
        try {
            const result = await jsonRequest(reset ? form.dataset.resetUrl : form.action, {method:'POST',body:data});
            applySaved(form, result.prompt);
            status.textContent = reset ? 'Початковий промпт і модель відновлено.' : 'Збережено. Нова редакція застосовується до наступного запиту ШІ.';
        } catch (error) {
            status.classList.add('text-danger'); status.textContent = error.message;
        } finally {
            delete form.dataset.busy; buttons.forEach(b => b.disabled = false);
        }
    }
    async function loadHistory(page = 1) {
        more.disabled = true;
        try {
            const data = await jsonRequest(historyUrl + '?page=' + page);
            document.getElementById('ai-history-title').textContent = 'Історія змін: ' + data.name;
            for (const revision of data.revisions) {
                const entry = document.createElement('section'); entry.className = 'ai-history-entry';
                const title = document.createElement('h3'); title.className = 'h6';
                title.textContent = 'Редакція ' + revision.version + ' · ' + revision.action;
                entry.append(title);
                const meta = document.createElement('p'); meta.className = 'small text-secondary';
                meta.textContent = revision.created_at + ' · ' + revision.created_by + ' · ' + revision.model_name;
                entry.append(meta);
                for (const [label, value] of [['Системний промпт',revision.system_prompt],['Користувацький шаблон',revision.user_template]]) {
                    const details = document.createElement('details'); const summary = document.createElement('summary');
                    summary.textContent = label; const pre = document.createElement('pre'); pre.textContent = value;
                    details.append(summary,pre); entry.append(details);
                }
                historyContent.append(entry);
            }
            nextPage = data.next_page; more.hidden = !nextPage;
        } catch (error) {
            const message = document.createElement('p'); message.className = 'text-danger'; message.textContent = error.message;
            historyContent.append(message);
        } finally {more.disabled = false;}
    }
    document.querySelectorAll('.ai-prompt-form').forEach(form => {
        form.addEventListener('submit', event => {event.preventDefault(); save(form);});
        form.querySelector('[data-action="cancel"]').addEventListener('click', () => {
            form.reset(); form.querySelector('.ai-save-status').textContent = 'Незбережені зміни скасовано.';
        });
        form.querySelector('[data-action="reset"]').addEventListener('click', () => {
            if (confirm('Відновити початковий промпт і модель для цієї операції? Поточні зміни зберігатимуться в історії.')) save(form,true);
        });
        form.querySelector('[data-action="history"]').addEventListener('click', () => {
            historyUrl = form.dataset.historyUrl; historyContent.replaceChildren(); more.hidden = true;
            dialog.showModal(); loadHistory();
        });
    });
    document.getElementById('ai-history-close').addEventListener('click', () => dialog.close());
    more.addEventListener('click', () => {if (nextPage) loadHistory(nextPage);});
    document.getElementById('ai-prompt-search').addEventListener('input', event => {
        const query = event.target.value.toLocaleLowerCase('uk').trim(); let count = 0;
        document.querySelectorAll('.ai-operation').forEach(card => {
            const content = card.querySelector('summary').textContent + ' ' + [...card.querySelectorAll('textarea')].map(e=>e.value).join(' ');
            card.hidden = !content.toLocaleLowerCase('uk').includes(query); if (!card.hidden) count++;
        });
        document.getElementById('ai-empty-search').hidden = count !== 0;
    });
})();
