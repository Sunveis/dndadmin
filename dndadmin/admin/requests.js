/* Страница «Заявки»: данные и изменения теперь хранятся в SQLite через Backend API. */
(() => {
    const tbody = document.querySelector('.tablereq tbody');
    let all = [];
    let masters = [];
    let statusFilter = 'Все статусы';
    let typeFilter = 'Все типы';

    function render() {
        const rows = all.filter(request =>
            request.status !== 'Подтверждена' &&
            (statusFilter === 'Все статусы' || request.status === statusFilter) &&
            (typeFilter === 'Все типы' || request.type === typeFilter)
        );
        if (!rows.length) {
            DND.messageRow(tbody, 'Заявок нет');
            return;
        }
        tbody.textContent = '';
        const handlers = {
            showDate: true,
            showDetails: true,
            onMaster: onMasterChange,
            onStatus: onStatusChange
        };
        rows.forEach(request => tbody.appendChild(DND.requestRow(request, masters, handlers)));
    }

    async function onMasterChange(request, master) {
        try {
            const result = await DND.setMaster(request, master);
            Object.assign(request, result.request);
            render();
        } catch (error) {
            alert(error.message);
            render();
        }
    }

    async function onStatusChange(request, status) {
        if (status === 'Подтверждена' && !request.master) {
            alert('Сначала выберите мастера, потом подтверждайте заявку.');
            render();
            return;
        }
        if (status === 'Отклонена') {
            if (!confirm('Отклонить и удалить заявку «' + request.name + '»?')) {
                render();
                return;
            }
            try {
                await DND.deleteRequest(request);
                all = all.filter(item => item.id !== request.id);
            } catch (error) {
                alert(error.message);
            }
            render();
            return;
        }
        try {
            const result = await DND.setStatus(request, status);
            Object.assign(request, result.request);
            render();
        } catch (error) {
            alert(error.message);
            render();
        }
    }

    function bindFilter(selector, apply) {
        const buttons = document.querySelectorAll(selector);
        if (buttons.length) buttons[0].classList.add('active');
        buttons.forEach(button => button.addEventListener('click', () => {
            buttons.forEach(item => item.classList.remove('active'));
            button.classList.add('active');
            apply(button.textContent.trim());
            render();
        }));
    }

    bindFilter('.status button', value => { statusFilter = value; });
    bindFilter('.tips button', value => { typeFilter = value; });

    Promise.all([DND.loadRequests(), DND.loadMasters()])
        .then(([requests, masterList]) => {
            all = requests.sort((a, b) => b.created.localeCompare(a.created));
            masters = masterList;
            render();
        })
        .catch(error => DND.messageRow(tbody, error.message || DND.LOAD_ERROR));
})();
