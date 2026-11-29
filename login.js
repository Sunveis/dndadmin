function checkLogin() {
    const login = document.getElementById('login').value;
    const password = document.getElementById('password').value;

    if (login === 'admin' && password === 'admin') {
        window.location.href = './admin/admin.html';
    } else {
        alert('Неверный логин или пароль!');
    }
}