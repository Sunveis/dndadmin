#!/usr/bin/env python3
"""Локальный API для DND Website + DND Admin. Только стандартная библиотека Python."""

from __future__ import annotations

import json
import mimetypes
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parent.parent
WEBSITE_DIR = ROOT / "dndwebsite"
ADMIN_DIR = ROOT / "dndadmin"
DATA_DIR = Path(__file__).resolve().parent / "data"
DB_PATH = DATA_DIR / "dnd.sqlite3"
HOST = os.environ.get("DND_HOST", "127.0.0.1")
PORT = int(os.environ.get("DND_PORT", "8000"))
ADMIN_USER = os.environ.get("DND_ADMIN_USER", "admin")
ADMIN_PASSWORD = os.environ.get("DND_ADMIN_PASSWORD", "admin123")
SESSION_HOURS = int(os.environ.get("DND_SESSION_HOURS", "8"))
MAX_BODY_BYTES = 1024 * 1024

# Для локального теста разрешаем localhost на любом порту. При публикации
# задайте DND_ALLOWED_ORIGINS точными адресами frontend-сайтов.
_configured_origins = os.environ.get("DND_ALLOWED_ORIGINS", "").strip()
ALLOWED_ORIGINS = {x.strip() for x in _configured_origins.split(",") if x.strip()}

_sessions: dict[str, tuple[str, float]] = {}
_sessions_lock = threading.Lock()

STATUSES = {"Новая", "В работе", "Подтверждена"}
REQUEST_TYPES = {"Обычная", "Одиночная", "Компания", "Событие"}


def connect_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    return conn


@contextmanager
def db_session():
    conn = connect_db()
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_db() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with db_session() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                contact TEXT NOT NULL,
                type TEXT NOT NULL,
                format TEXT NOT NULL DEFAULT '—',
                people INTEGER NOT NULL DEFAULT 1,
                status TEXT NOT NULL DEFAULT 'Новая',
                master TEXT NOT NULL DEFAULT '',
                date TEXT NOT NULL DEFAULT '',
                created TEXT NOT NULL,
                details_json TEXT NOT NULL DEFAULT '{}',
                deleted INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS questions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                contact TEXT NOT NULL,
                question TEXT NOT NULL,
                created TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS masters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE
            );
            """
        )

        # Демонстрационные записи из исходного JSON переносятся в SQLite
        # только при первом запуске, когда таблица заявок ещё пустая.
        if conn.execute("SELECT COUNT(*) FROM requests").fetchone()[0] == 0:
            seed_file = Path(__file__).resolve().parent / "seed" / "requests.json"
            if seed_file.exists():
                try:
                    seed_requests = json.loads(seed_file.read_text(encoding="utf-8"))
                except (json.JSONDecodeError, OSError):
                    seed_requests = []
                for item in seed_requests:
                    conn.execute(
                        """INSERT OR IGNORE INTO requests
                           (id, name, contact, type, format, people, status, master, date, created, details_json)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            item.get("id"), str(item.get("name", "")), str(item.get("contact", "")),
                            str(item.get("type", "Обычная")), str(item.get("format", "—")),
                            int(item.get("people") or 1), str(item.get("status", "Новая")),
                            str(item.get("master") or ""), str(item.get("date") or ""),
                            str(item.get("created") or datetime.now().astimezone().isoformat(timespec="minutes")),
                            "{}",
                        ),
                    )

        if conn.execute("SELECT COUNT(*) FROM masters").fetchone()[0] == 0:
            seed_file = Path(__file__).resolve().parent / "seed" / "masters.json"
            if seed_file.exists():
                try:
                    names = json.loads(seed_file.read_text(encoding="utf-8"))
                except (json.JSONDecodeError, OSError):
                    names = []
                for name in names:
                    if isinstance(name, str) and name.strip():
                        conn.execute("INSERT OR IGNORE INTO masters(name) VALUES (?)", (name.strip(),))


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="minutes")


def clean_text(value, max_length: int, field: str, required: bool = False) -> str:
    if value is None:
        result = ""
    elif isinstance(value, (str, int, float, bool)):
        result = str(value).strip()
    else:
        raise ValueError(f"Поле «{field}» имеет неверный формат.")
    if required and not result:
        raise ValueError(f"Заполните поле «{field}».")
    if len(result) > max_length:
        raise ValueError(f"Поле «{field}» слишком длинное (максимум {max_length} символов).")
    return result


class FieldError(ValueError):
    """Ошибка проверки конкретного поля формы: клиент покажет её под этим полем."""

    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field


CONTACT_HINT = "Укажите телефон или Telegram-ник, например: +7 900 123-45-67 или @nickname"
TELEGRAM_RE = re.compile(r"@[A-Za-z0-9_]{5,32}")
PHONE_CHARS_RE = re.compile(r"[+\d\s\-().]+")
PHONE_RE = re.compile(r"\+?\d{10,15}")
# Повторная заявка с теми же данными за это время считается двойным нажатием кнопки.
DUPLICATE_WINDOW = timedelta(minutes=2)


def validate_contact(value: str) -> str:
    if TELEGRAM_RE.fullmatch(value):
        return value
    if PHONE_CHARS_RE.fullmatch(value) and PHONE_RE.fullmatch(re.sub(r"[\s\-().]", "", value)):
        return value
    raise FieldError("contact", "Неверный формат контакта. " + CONTACT_HINT)


def parse_people(raw, default: int) -> int:
    message = "Количество человек должно быть целым числом не меньше 1."
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return default
    if isinstance(raw, bool):
        raise FieldError("people", message)
    if isinstance(raw, float):
        if not raw.is_integer():
            raise FieldError("people", message)
        raw = int(raw)
    if isinstance(raw, str):
        text = raw.strip()
        if not re.fullmatch(r"-?\d+", text):
            raise FieldError("people", message)
        raw = int(text)
    if not isinstance(raw, int) or raw < 1:
        raise FieldError("people", message)
    if raw > 30:
        raise FieldError("people", "Количество человек должно быть от 1 до 30.")
    return raw


def find_recent_duplicate(conn: sqlite3.Connection, values: tuple):
    """Ищет такую же заявку, созданную только что (двойной клик, повторная отправка)."""
    rows = conn.execute(
        """SELECT * FROM requests
           WHERE deleted = 0 AND name = ? AND contact = ? AND type = ? AND format = ?
             AND people = ? AND date = ?
           ORDER BY id DESC LIMIT 3""",
        values,
    ).fetchall()
    now = datetime.now().astimezone()
    for row in rows:
        try:
            created = datetime.fromisoformat(row["created"])
        except (TypeError, ValueError):
            continue
        if created.tzinfo is not None and timedelta(0) <= now - created <= DUPLICATE_WINDOW:
            return row
    return None


def row_to_request(row: sqlite3.Row) -> dict:
    try:
        details = json.loads(row["details_json"] or "{}")
    except json.JSONDecodeError:
        details = {}
    return {
        "id": row["id"],
        "name": row["name"],
        "contact": row["contact"],
        "type": row["type"],
        "format": row["format"],
        "people": row["people"],
        "status": row["status"],
        "master": row["master"],
        "date": row["date"],
        "created": row["created"],
        "details": details,
    }


class DNDHandler(BaseHTTPRequestHandler):
    server_version = "DNDLocalAPI/1.0"

    def log_message(self, fmt, *args):
        # Не записываем тела запросов и контакты посетителей в консоль.
        super().log_message(fmt, *args)

    def _origin_allowed(self, origin: str) -> bool:
        if not origin:
            return True
        if ALLOWED_ORIGINS:
            return origin in ALLOWED_ORIGINS
        host = urlsplit(origin).hostname or ""
        return host in {"localhost", "127.0.0.1"}

    def _cors_headers(self) -> None:
        origin = self.headers.get("Origin", "")
        if origin and self._origin_allowed(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, DELETE, OPTIONS")
            self.send_header("Access-Control-Max-Age", "600")

    def _send_json(self, status: int, payload: dict | list) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._cors_headers()
        self.end_headers()
        self.wfile.write(body)

    def _send_error_json(self, status: int, message: str, field: str | None = None) -> None:
        payload = {"error": message}
        if field:
            payload["field"] = field
        self._send_json(status, payload)

    def _read_json(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ValueError("Некорректный Content-Length.")
        if length <= 0 or length > MAX_BODY_BYTES:
            raise ValueError("Пустой запрос или слишком большой размер данных.")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError("Ожидался корректный JSON.")
        if not isinstance(data, dict):
            raise ValueError("Ожидался JSON-объект.")
        return data

    def _current_user(self) -> str | None:
        header = self.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            return None
        token = header[7:].strip()
        now = time.time()
        with _sessions_lock:
            session = _sessions.get(token)
            if not session:
                return None
            username, expires = session
            if expires <= now:
                _sessions.pop(token, None)
                return None
            return username

    def _require_auth(self) -> str | None:
        username = self._current_user()
        if not username:
            self._send_error_json(401, "Требуется авторизация. Войдите в панель администратора.")
            return None
        return username

    def do_OPTIONS(self):
        origin = self.headers.get("Origin", "")
        if origin and not self._origin_allowed(origin):
            self.send_error(403, "Origin is not allowed")
            return
        self.send_response(204)
        self._cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_HEAD(self):
        path = unquote(urlsplit(self.path).path)
        if path.startswith("/api/"):
            self.send_error(405, "HEAD is not supported for API routes")
            return
        self._serve_static(path, head_only=True)

    def do_GET(self):
        path = unquote(urlsplit(self.path).path)
        if path == "/api/health":
            self._send_json(200, {"ok": True, "service": "DND API"})
            return
        if path == "/api/me":
            username = self._require_auth()
            if username:
                self._send_json(200, {"username": username})
            return
        if path == "/api/requests":
            if not self._require_auth():
                return
            with db_session() as conn:
                rows = conn.execute(
                    "SELECT * FROM requests WHERE deleted = 0 AND status != 'Отклонена' ORDER BY created DESC, id DESC"
                ).fetchall()
            self._send_json(200, [row_to_request(row) for row in rows])
            return
        if path == "/api/masters":
            if not self._require_auth():
                return
            with db_session() as conn:
                rows = conn.execute("SELECT name FROM masters ORDER BY id").fetchall()
            self._send_json(200, [row["name"] for row in rows])
            return
        if path == "/api/questions":
            if not self._require_auth():
                return
            with db_session() as conn:
                rows = conn.execute("SELECT * FROM questions ORDER BY created DESC, id DESC").fetchall()
            self._send_json(200, [dict(row) for row in rows])
            return
        self._serve_static(path)

    def do_POST(self):
        path = unquote(urlsplit(self.path).path)
        try:
            data = self._read_json()
            if path == "/api/login":
                username = clean_text(data.get("username"), 100, "логин", True)
                password = clean_text(data.get("password"), 500, "пароль", True)
                import hmac
                if not (hmac.compare_digest(username, ADMIN_USER) and hmac.compare_digest(password, ADMIN_PASSWORD)):
                    self._send_error_json(401, "Неверный логин или пароль.")
                    return
                token = secrets.token_urlsafe(36)
                with _sessions_lock:
                    _sessions[token] = (username, time.time() + SESSION_HOURS * 3600)
                self._send_json(200, {"token": token, "username": username, "expires_in": SESSION_HOURS * 3600})
                return

            if path == "/api/requests":
                self._create_request(data)
                return
            if path == "/api/questions":
                self._create_question(data)
                return
            if path == "/api/logout":
                if not self._require_auth():
                    return
                header = self.headers.get("Authorization", "")
                token = header[7:].strip() if header.startswith("Bearer ") else ""
                with _sessions_lock:
                    _sessions.pop(token, None)
                self._send_json(200, {"ok": True})
                return
            self._send_error_json(404, "Маршрут не найден.")
        except ValueError as exc:
            self._send_error_json(400, str(exc), getattr(exc, "field", None))
        except Exception:
            self._send_error_json(500, "Внутренняя ошибка сервера.")

    def _create_request(self, data: dict) -> None:
        try:
            name = clean_text(data.get("name"), 100, "имя", True)
        except ValueError as exc:
            raise FieldError("name", str(exc))
        try:
            contact = clean_text(data.get("contact"), 150, "контакт", True)
        except ValueError as exc:
            raise FieldError("contact", str(exc))
        validate_contact(contact)

        if clean_text(data.get("company"), 200, "название события"):
            request_type = "Событие"
        else:
            raw_type = data.get("typerecord", "standard")
            type_map = {
                "standard": "Обычная",
                "ialone": "Одиночная",
                "yourowncompany": "Компания",
            }
            request_type = type_map.get(raw_type, data.get("type", "Обычная"))
            if request_type not in REQUEST_TYPES:
                raise ValueError("Неизвестный тип заявки.")

        # Форма «Обсудить событие» (страница «Стоимость») формата не имеет, а дата в ней
        # необязательна: событие обсуждается с организатором. Обычным заявкам нужны оба поля,
        # иначе заявка не попадёт ни в одну группу.
        is_event = request_type == "Событие"
        raw_format = data.get("format")
        format_map = {"day": "День", "evening": "Вечер", "День": "День", "Вечер": "Вечер"}
        if is_event and raw_format in (None, ""):
            session_format = "—"
        else:
            session_format = format_map.get(raw_format) if isinstance(raw_format, str) else None
            if session_format is None:
                raise ValueError("Выберите формат игры: день или вечер.")

        # Ноль и отрицательные числа больше не превращаются молча в «2 человека» (карточка 17.4).
        if request_type == "Одиночная":
            people = 1
        else:
            people = parse_people(data.get("people"), 2)
        if request_type == "Компания" and people < 5:
            raise FieldError("people", "Вариант «Своя компания» доступен от 5 человек. Для меньшей группы выберите обычную запись.")

        request_date = clean_text(data.get("date"), 10, "дата")
        if request_date:
            try:
                parsed_date = date.fromisoformat(request_date)
            except ValueError:
                raise ValueError("Дата должна быть в формате ГГГГ-ММ-ДД.")
            # Запас в один день: у посетителя и сервера могут быть разные часовые пояса.
            if parsed_date < date.today() - timedelta(days=1):
                raise ValueError("Дата игры не может быть в прошлом.")
            request_date = parsed_date.isoformat()
        elif not is_event:
            raise ValueError("Выберите дату игры.")

        # Сохраняем дополнительные ответы формы целиком, не теряя пожелания клиента.
        details = {}
        for key, value in data.items():
            if key in {"name", "contact", "type", "typerecord", "format", "people", "date"}:
                continue
            if isinstance(value, bool):
                details[key] = value
            elif isinstance(value, (str, int, float)):
                details[key] = str(value)[:3000]

        with db_session() as conn:
            # Блокируем базу до проверки, чтобы две одинаковые заявки, пришедшие одновременно,
            # не прошли проверку обе (карточка 16.3).
            conn.execute("BEGIN IMMEDIATE")
            duplicate = find_recent_duplicate(
                conn, (name, contact, request_type, session_format, people, request_date))
            if duplicate is not None:
                row = duplicate
                created_new = False
            else:
                cursor = conn.execute(
                    """INSERT INTO requests
                       (name, contact, type, format, people, status, master, date, created, details_json)
                       VALUES (?, ?, ?, ?, ?, 'Новая', '', ?, ?, ?)""",
                    (name, contact, request_type, session_format, people, request_date, now_iso(), json.dumps(details, ensure_ascii=False)),
                )
                row = conn.execute("SELECT * FROM requests WHERE id = ?", (cursor.lastrowid,)).fetchone()
                created_new = True
        # Повтор отвечает так же, как успех: игроку не нужно знать, что заявка уже была.
        self._send_json(201 if created_new else 200,
                        {"ok": True, "duplicate": not created_new, "request": row_to_request(row)})

    def _create_question(self, data: dict) -> None:
        name = clean_text(data.get("name"), 100, "имя", True)
        contact = clean_text(data.get("contact"), 150, "контакт", True)
        question = clean_text(data.get("question"), 4000, "вопрос", True)
        if len(question) < 5:
            raise ValueError("Вопрос должен содержать минимум 5 символов.")
        with db_session() as conn:
            cursor = conn.execute(
                "INSERT INTO questions(name, contact, question, created) VALUES (?, ?, ?, ?)",
                (name, contact, question, now_iso()),
            )
            item = conn.execute("SELECT * FROM questions WHERE id = ?", (cursor.lastrowid,)).fetchone()
        self._send_json(201, {"ok": True, "question": dict(item)})

    def do_PATCH(self):
        path = unquote(urlsplit(self.path).path)
        if not path.startswith("/api/requests/"):
            self._send_error_json(404, "Маршрут не найден.")
            return
        if not self._require_auth():
            return
        try:
            data = self._read_json()
            request_id = int(path.rsplit("/", 1)[1])
            allowed = {"master", "status"}
            if not data or any(key not in allowed for key in data):
                raise ValueError("Можно изменить только статус или назначенного мастера.")
            with db_session() as conn:
                row = conn.execute("SELECT * FROM requests WHERE id = ? AND deleted = 0", (request_id,)).fetchone()
                if not row:
                    self._send_error_json(404, "Заявка не найдена.")
                    return
                master = row["master"]
                status = row["status"]
                if "master" in data:
                    master = clean_text(data["master"], 120, "мастер")
                    if master:
                        known = conn.execute("SELECT 1 FROM masters WHERE name = ?", (master,)).fetchone()
                        if not known:
                            raise ValueError("Выбранный мастер отсутствует в списке мастеров.")
                if "status" in data:
                    status = clean_text(data["status"], 40, "статус", True)
                    if status not in STATUSES:
                        raise ValueError("Недопустимый статус заявки.")
                if status == "Подтверждена" and not master:
                    raise ValueError("Сначала назначьте мастера, затем подтверждайте заявку.")
                conn.execute("UPDATE requests SET master = ?, status = ? WHERE id = ?", (master, status, request_id))
                updated = conn.execute("SELECT * FROM requests WHERE id = ?", (request_id,)).fetchone()
            self._send_json(200, {"ok": True, "request": row_to_request(updated)})
        except ValueError as exc:
            self._send_error_json(400, str(exc))
        except Exception:
            self._send_error_json(500, "Не удалось обновить заявку.")

    def do_DELETE(self):
        path = unquote(urlsplit(self.path).path)
        if not self._require_auth():
            return
        try:
            if path.startswith("/api/requests/"):
                request_id = int(path.rsplit("/", 1)[1])
                with db_session() as conn:
                    cursor = conn.execute("DELETE FROM requests WHERE id = ?", (request_id,))
                if cursor.rowcount == 0:
                    self._send_error_json(404, "Заявка не найдена.")
                else:
                    self._send_json(200, {"ok": True})
                return
            if path.startswith("/api/questions/"):
                question_id = int(path.rsplit("/", 1)[1])
                with db_session() as conn:
                    cursor = conn.execute("DELETE FROM questions WHERE id = ?", (question_id,))
                if cursor.rowcount == 0:
                    self._send_error_json(404, "Вопрос не найден.")
                else:
                    self._send_json(200, {"ok": True})
                return
            self._send_error_json(404, "Маршрут не найден.")
        except ValueError:
            self._send_error_json(400, "Некорректный идентификатор.")
        except Exception:
            self._send_error_json(500, "Не удалось удалить запись.")

    def _serve_static(self, url_path: str, head_only: bool = False) -> None:
        # Website доступен от корня /, админка — из /admin/.
        if url_path == "/admin":
            self.send_response(302)
            self.send_header("Location", "/admin/")
            self.end_headers()
            return
        if url_path.startswith("/admin/"):
            base = ADMIN_DIR
            relative = url_path[len("/admin/"):]
            if relative == "db" or relative.startswith("db/"):
                self.send_error(404, "Not found")
                return
            if not relative:
                relative = "main.html"
        elif url_path in {"/", ""}:
            base = WEBSITE_DIR
            relative = "main.html"
        else:
            base = WEBSITE_DIR
            relative = url_path.lstrip("/")

        try:
            candidate = (base / relative).resolve()
            if candidate != base.resolve() and base.resolve() not in candidate.parents:
                self.send_error(403, "Forbidden")
                return
            if candidate.is_dir():
                candidate = candidate / "index.html"
            if not candidate.is_file():
                self.send_error(404, "File not found")
                return
            body = candidate.read_bytes()
            content_type = mimetypes.guess_type(str(candidate))[0] or "application/octet-stream"
            if content_type.startswith("text/") or content_type in {"application/javascript", "application/json", "image/svg+xml"}:
                content_type += "; charset=utf-8"
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            if not head_only:
                self.wfile.write(body)
        except OSError:
            self.send_error(404, "File not found")


def main() -> None:
    init_db()
    server = ThreadingHTTPServer((HOST, PORT), DNDHandler)
    print("=" * 58)
    print("DND local test server is running")
    print(f"Website:  http://localhost:{PORT}/")
    print(f"Admin:    http://localhost:{PORT}/admin/")
    print(f"API:      http://localhost:{PORT}/api/health")
    print(f"Login:    {ADMIN_USER}")
    if ADMIN_PASSWORD == "admin123":
        print("WARNING: using test password 'admin123'. Change it before hosting online.")
    print(f"SQLite:   {DB_PATH}")
    print("Press Ctrl+C to stop the server.")
    print("=" * 58)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping server...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
