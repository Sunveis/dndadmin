(() => {
    const API_BASE = String(window.DND_API_BASE || '').replace(/\/$/, '');
    const TOKEN_KEY = 'dnd_admin_token';
    const STATUSES = ['Новая', 'В работе', 'Подтверждена', 'Отклонена'];
    const LOAD_ERROR = 'Не удалось получить данные от Backend API. Убедитесь, что сервер запущен и вы вошли в панель.';
    const scriptUrl = document.currentScript ? document.currentScript.src : window.location.href;
    const LOGIN_URL = new URL('../main.html', scriptUrl).href;

    function getToken() {
        return sessionStorage.getItem(TOKEN_KEY) || '';
    }

    async function api(path, options = {}) {
        const headers = Object.assign({}, options.headers || {});
        if (options.body && !headers['Content-Type']) headers['Content-Type'] = 'application/json';
        const token = getToken();
        if (token) headers.Authorization = 'Bearer ' + token;

        let response;
        try {
            response = await fetch(API_BASE + path, Object.assign({}, options, { headers }));
        } catch (error) {
            throw new Error('Нет соединения с Backend API. Проверьте, запущен ли сервер.');
        }
        const result = await response.json().catch(() => ({}));
        if (!response.ok) {
            if (response.status === 401) sessionStorage.removeItem(TOKEN_KEY);
            throw new Error(result.error || 'Ошибка сервера (' + response.status + ').');
        }
        return result;
    }

    function el(tag, text) {
        const element = document.createElement(tag);
        if (text !== undefined && text !== null) element.textContent = String(text);
        return element;
    }

    function fmtCreated(iso) {
        const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}:\d{2})/.exec(iso || '');
        return match ? match[3] + '.' + match[2] + '.' + match[1] + ', ' + match[4] : (iso || '');
    }

    function fmtDate(iso) {
        const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || '');
        return match ? match[3] + '.' + match[2] + '.' + match[1] : (iso || '—');
    }

    function makeSelect(options, value, onChange, emptyLabel) {
        const select = el('select');
        const list = options.slice();
        if (value && !list.includes(value)) list.push(value);
        if (emptyLabel) {
            const empty = el('option', emptyLabel);
            empty.value = '';
            select.appendChild(empty);
        }
        list.forEach(item => {
            const option = el('option', item);
            option.value = item;
            select.appendChild(option);
        });
        select.value = value || '';
        select.addEventListener('change', () => onChange(select.value));
        return select;
    }

    function detailsCell(request) {
        const cell = el('td');
        const details = el('details');
        const summary = el('summary', 'Подробнее');
        details.appendChild(summary);

        const isEvent = request.type === 'Событие';
        const labels = {
            company: 'Компания',
            experience: 'Опыт',
            first_time: 'Играет впервые',
            persona: 'Подготовка персонажа',
            taboo: 'Запрещённые темы и пожелания',
            comment: isEvent ? 'Пожелания по сценарию' : 'Комментарий',
            source: 'Страница сайта'
        };
        // Значения из формы приходят кодами (novice, prepare...), администратору показываем текст формы.
        const valueNames = {
            experience: { novice: 'Новичок', experienced: 'Опытный', mixed: 'Смешанная группа' },
            persona: { prepare: 'Создам заранее', onsite: 'Выберу на месте' }
        };
        const data = request.details || {};
        let hasContent = false;
        Object.keys(data).forEach(key => {
            const value = data[key];
            if (value === '' || value === null || value === undefined || value === false) return;
            hasContent = true;
            const line = el('p');
            const names = valueNames[key] || {};
            const displayValue = value === true ? 'Да' : (names[value] || value);
            line.textContent = (labels[key] || key) + ': ' + displayValue;
            details.appendChild(line);
        });
        if (!hasContent) details.appendChild(el('p', 'Дополнительных данных нет'));
        cell.appendChild(details);
        return cell;
    }

    // Строка используется и на странице заявок, и на странице групп.
    function requestRow(request, masters, handlers) {
        handlers = handlers || {};
        const row = el('tr');
        const addCell = value => row.appendChild(el('td', value));

        addCell(request.name);
        addCell(request.contact);
        addCell(request.type);
        addCell(request.format || '—');
        if (handlers.showDate) addCell(fmtDate(request.date));
        addCell(request.people);

        const statusCell = el('td');
        if (handlers.onStatus) {
            statusCell.appendChild(makeSelect(STATUSES, request.status, value => handlers.onStatus(request, value)));
        } else {
            statusCell.appendChild(el('span', request.status));
        }
        row.appendChild(statusCell);

        const masterCell = el('td');
        if (handlers.onMaster) {
            masterCell.appendChild(makeSelect(masters, request.master, value => handlers.onMaster(request, value), '---'));
        } else {
            masterCell.textContent = request.master || '—';
        }
        row.appendChild(masterCell);

        addCell(fmtCreated(request.created));
        if (handlers.showDetails) row.appendChild(detailsCell(request));
        return row;
    }

    function messageRow(tbody, message) {
        tbody.textContent = '';
        const row = el('tr');
        const cell = el('td', message);
        const table = tbody.closest('table');
        cell.colSpan = table ? table.querySelectorAll('thead th').length : 1;
        row.appendChild(cell);
        tbody.appendChild(row);
    }

    async function requireAuth() {
        if (!getToken()) {
            window.location.replace(LOGIN_URL);
            return;
        }
        try {
            await api('/api/me');
        } catch (error) {
            window.location.replace(LOGIN_URL);
        }
    }

    async function logout() {
        try { await api('/api/logout', { method: 'POST', body: '{}' }); } catch (error) { /* токен всё равно удаляем в браузере */ }
        sessionStorage.removeItem(TOKEN_KEY);
        window.location.replace(LOGIN_URL);
    }

    document.querySelectorAll('.admin_and_exit button').forEach(button => {
        button.addEventListener('click', logout);
    });

    window.DND = {
        LOAD_ERROR,
        api,
        requireAuth,
        logout,
        loadRequests: () => api('/api/requests'),
        loadMasters: () => api('/api/masters'),
        loadQuestions: () => api('/api/questions'),
        setMaster: (request, master) => api('/api/requests/' + request.id, {
            method: 'PATCH', body: JSON.stringify({ master })
        }),
        setStatus: (request, status) => api('/api/requests/' + request.id, {
            method: 'PATCH', body: JSON.stringify({ status })
        }),
        deleteRequest: request => api('/api/requests/' + request.id, { method: 'DELETE' }),
        deleteQuestion: question => api('/api/questions/' + question.id, { method: 'DELETE' }),
        requestRow,
        messageRow,
        fmtCreated
    };

    requireAuth();
})();
