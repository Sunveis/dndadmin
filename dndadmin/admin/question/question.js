(() => {
    const tbody = document.querySelector('.question_table tbody');

    function render(questions) {
        if (!questions.length) {
            DND.messageRow(tbody, 'Вопросов пока нет');
            return;
        }
        tbody.textContent = '';
        questions.forEach(question => {
            const row = document.createElement('tr');
            [question.name, question.contact, question.question, DND.fmtCreated(question.created)].forEach(value => {
                const cell = document.createElement('td');
                cell.textContent = value || '—';
                row.appendChild(cell);
            });
            const actionCell = document.createElement('td');
            const deleteButton = document.createElement('button');
            deleteButton.type = 'button';
            deleteButton.textContent = 'Удалить';
            deleteButton.addEventListener('click', async () => {
                if (!confirm('Удалить вопрос от «' + question.name + '»?')) return;
                deleteButton.disabled = true;
                try {
                    await DND.deleteQuestion(question);
                    loadQuestions();
                } catch (error) {
                    alert(error.message);
                    deleteButton.disabled = false;
                }
            });
            actionCell.appendChild(deleteButton);
            row.appendChild(actionCell);
            tbody.appendChild(row);
        });
    }

    async function loadQuestions() {
        try {
            const questions = await DND.loadQuestions();
            render(questions);
        } catch (error) {
            DND.messageRow(tbody, error.message || DND.LOAD_ERROR);
        }
    }

    loadQuestions();
})();
