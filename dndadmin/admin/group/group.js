/* Страница «Группы»: заявки с назначенным мастером на выбранную дату, по времени игры */
(function () {
  const dateInput = document.querySelector('input[name="date"]');
  const dayBody = document.querySelector('.grouptable_day tbody');
  const eveningBody = document.querySelector('.grouptable_evening tbody');
  let all = [];

  function fill(tbody, rows, emptyText) {
    if (!rows.length) { DND.messageRow(tbody, emptyText); return; }
    tbody.textContent = '';
    rows.forEach(r => tbody.appendChild(DND.requestRow(r, [], {})));
  }

  function render() {
    if (!dateInput.value) {
      DND.messageRow(dayBody, 'Выберите дату');
      DND.messageRow(eveningBody, 'Выберите дату');
      return;
    }
    const rows = all.filter(r => r.master && r.status !== 'Отклонена' && r.date === dateInput.value);
    fill(dayBody, rows.filter(r => r.format === 'День'), 'На это время заявок нет');
    fill(eveningBody, rows.filter(r => r.format === 'Вечер'), 'На это время заявок нет');
  }

  dateInput.addEventListener('change', render);
  render();

  DND.loadRequests()
    .then(list => {
      all = list.sort((a, b) => a.created.localeCompare(b.created));
      render();
    })
    .catch(() => {
      DND.messageRow(dayBody, DND.LOAD_ERROR);
      DND.messageRow(eveningBody, DND.LOAD_ERROR);
    });
})();
