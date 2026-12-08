const TOKEN_KEY = 'dnd_admin_token';
const API_BASE = String(window.DND_API_BASE || '').replace(/\/$/, '');

async function checkLogin(event) {
    if (event) event.preventDefault();
    const login = document.getElementById('login').value.trim();
    const password = document.getElementById('password').value;
    const button = document.querySelector('.forma button');
    const oldText = button ? button.textContent : '';
    if (button) {
        button.disabled = true;
        button.textContent = 'Проверка...';
    }

    try {
        const response = await fetch(API_BASE + '/api/login', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ username: login, password })
        });
        const result = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(result.error || 'Не удалось войти.');

        sessionStorage.setItem(TOKEN_KEY, result.token);
        window.location.href = './admin/admin.html';
    } catch (error) {
        alert(error.message || 'Не удалось подключиться к серверу.');
        if (button) {
            button.disabled = false;
            button.textContent = oldText;
        }
    }
}

window.checkLogin = checkLogin;
document.querySelector('.forma')?.addEventListener('submit', checkLogin);
