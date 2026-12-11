"""Локальный HTTP-сервер. Python 3.10+, внешние зависимости не нужны."""
import argparse
import json
import re
import secrets
import threading
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

from school_assistant.core import Assistant
from school_assistant.storage import SessionStore, now

ROOT = Path(__file__).resolve().parent


def create_server(port=8088, assistant=None, database_path=None):
    engine = assistant or Assistant()
    store = SessionStore(database_path if database_path is not None else ROOT / "runtime/chats.sqlite3")
    session_locks = {}
    session_lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass  # Не журналируем запросы и содержимое личного диалога.

        def send(self, code, payload, kind="application/json; charset=utf-8", cookie=None):
            data = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            if cookie:
                self.send_header("Set-Cookie", f"school_session={cookie}; Max-Age=31536000; HttpOnly; SameSite=Strict; Path=/")
            self.end_headers()
            self.wfile.write(data)

        def valid_host(self):
            return self.headers.get("Host") in (f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}")

        def session(self):
            jar = cookies.SimpleCookie()
            try:
                jar.load(self.headers.get("Cookie", ""))
            except cookies.CookieError:
                pass
            sid = jar["school_session"].value if "school_session" in jar else None
            with session_lock:
                if not sid or not re.fullmatch(r"[A-Za-z0-9_-]{20,128}", sid) or store.load(sid) is None:
                    sid = secrets.token_urlsafe(32)
                    store.save(sid, engine.new_session())
                lock = session_locks.setdefault(sid, threading.Lock())
                return sid, lock

        def target_chat(self, sid, requested=None):
            if requested is None:
                return store.active_chat(sid)
            if not isinstance(requested, str) or not re.fullmatch(r"[a-f0-9]{32}", requested):
                raise ValueError("Некорректный идентификатор чата")
            return requested

        def load_session(self, sid, chat_id):
            # Вызывается после захвата блокировки: параллельный запрос не прочитает устаревший снимок.
            saved = store.load(sid, chat_id)
            state = engine.restore_session(saved)
            if state != saved:
                store.save(sid, state, chat_id)
            return state

        def interface_state(self, sid, state, chat_id):
            chats = store.list_chats(sid)
            title = next(c["title"] for c in chats if c["id"] == chat_id)
            return {**engine.view(state), "active_chat_id": chat_id, "chat_title": title,
                    "chats": chats, "trash": store.list_deleted(sid)}

        def exported_chat(self, sid, state, chat_id):
            metadata = next(c for c in store.list_chats(sid) if c["id"] == chat_id)
            return {**engine.export(state), "chat": metadata}

        def do_GET(self):
            if not self.valid_host():
                return self.send(403, {"error": "Недопустимый Host"})
            path = urlparse(self.path).path
            if path in ("/", "/styles.css", "/app.js"):
                file = ROOT / "static" / ("index.html" if path == "/" else path[1:])
                kind = {".html": "text/html", ".css": "text/css", ".js": "text/javascript"}[file.suffix]
                return self.send(200, file.read_bytes(), kind + "; charset=utf-8")
            try:
                query = parse_qs(urlparse(self.path).query)
                self.get_session_response(path, query)
            except LookupError:
                self.send(404, {"error": "Чат не найден"})
            except (ValueError, TypeError) as error:
                self.send(400, {"error": str(error)})
            except Exception:
                self.send(500, {"error": "Не удалось загрузить сохранённый диалог. Проверьте доступ к локальной базе; её содержимое в журнал не выводится."})

        def get_session_response(self, path, query):
            sid, lock = self.session()
            with lock:
                if path == "/api/export-all":
                    return self.send(200, {"format_version": 1, "exported_at": now(),
                                           "chats": store.export_all(sid)}, cookie=sid)
                chat_id = self.target_chat(sid, query.get("chat_id", [None])[0])
                s = self.load_session(sid, chat_id)
                if path == "/api/state":
                    return self.send(200, self.interface_state(sid, s, chat_id), cookie=sid)
                if path == "/api/export":
                    return self.send(200, self.exported_chat(sid, s, chat_id), cookie=sid)
                if path == "/api/export-text":
                    metadata = next(c for c in store.list_chats(sid) if c["id"] == chat_id)
                    lines = [metadata["title"], "Режим: " + engine.view(s)["mode_label"], ""]
                    for message in s["messages"]:
                        lines.extend([("КЛИЕНТ" if message["role"] == "user" else "ПРИЛОЖЕНИЕ") + ":", message["text"], ""])
                    lines.append("ПОЛНЫЙ ЖУРНАЛ ВЫПОЛНЕНИЯ:")
                    lines.extend(json.dumps(event, ensure_ascii=False) for event in s["events"])
                    lines.append(f"Вызовы заглушки: {s['stub_calls']}; реальные обращения к GPT API: {s['public_calls']}")
                    lines.append(f"Черновик подтверждён: {s['confirmed']}")
                    if s["draft"]:
                        lines.extend(["ТЕКУЩИЙ ЧЕРНОВИК:", s["draft"]])
                    if s["comparison"]:
                        lines.extend(["СРАВНЕНИЕ КОНТЕКСТА:", json.dumps(s["comparison"], ensure_ascii=False, indent=2)])
                    return self.send(200, "\n".join(lines).encode("utf-8-sig"), "text/plain; charset=utf-8", cookie=sid)
                if path.startswith("/api/document/"):
                    doc_id = path.rsplit("/", 1)[-1]
                    doc = engine.documents.get(doc_id)
                    if not doc:
                        return self.send(404, {"error": "Источник не найден"})
                    if doc["access"] == "closed" and not set(engine.grants_for([doc_id])).issubset(s["grants"]):
                        return self.send(403, {"error": "Для просмотра закрытого источника сначала дайте согласие на обработку в чате"})
                    return self.send(200, doc, cookie=sid)
            self.send(404, {"error": "Не найдено"})

        def do_POST(self):
            origin = self.headers.get("Origin")
            expected = f"http://{self.headers.get('Host')}"
            if not self.valid_host() or origin != expected:
                return self.send(403, {"error": "Запрос допускается только из локального интерфейса"})
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                return self.send(415, {"error": "Требуется JSON"})
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 64000:
                    raise ValueError("Недопустимый размер запроса")
                body = json.loads(self.rfile.read(size))
                if not isinstance(body, dict):
                    raise ValueError("Ожидается объект JSON")
                sid, lock = self.session()
                path = urlparse(self.path).path
                with lock:
                    chat_id = self.target_chat(sid, body.get("chat_id"))
                    if path in ("/api/reset", "/api/chats/new"):
                        s = engine.new_session()
                        chat_id = store.create_chat(sid, s)
                    elif path == "/api/chats/select":
                        if "chat_id" not in body:
                            raise ValueError("Укажите чат")
                        store.select_chat(sid, chat_id)
                        s = self.load_session(sid, chat_id)
                    elif path == "/api/chats/rename":
                        store.rename_chat(sid, chat_id, body.get("title"))
                        s = self.load_session(sid, chat_id)
                    elif path == "/api/chats/delete":
                        if "chat_id" not in body or body.get("confirm_delete") is not True:
                            raise ValueError("Подтвердите удаление выбранного чата")
                        store.delete_chat(sid, chat_id, engine.new_session())
                        chat_id = store.active_chat(sid)
                        s = self.load_session(sid, chat_id)
                    elif path == "/api/chats/restore":
                        if "chat_id" not in body:
                            raise ValueError("Укажите чат")
                        store.restore_chat(sid, chat_id)
                        store.select_chat(sid, chat_id)
                        s = self.load_session(sid, chat_id)
                    else:
                        s = self.load_session(sid, chat_id)
                    if path == "/api/chat":
                        engine.chat(s, body.get("text"), body.get("mode"))
                    elif path == "/api/consent":
                        engine.consent(s, body.get("allow"))
                    elif path == "/api/confirm":
                        engine.confirm(s, body.get("draft"))
                    elif path == "/api/revoke":
                        engine.revoke(s)
                    elif path == "/api/compare":
                        engine.compare_context(s)
                    elif path not in ("/api/reset", "/api/chats/new", "/api/chats/select", "/api/chats/rename", "/api/chats/delete", "/api/chats/restore"):
                        return self.send(404, {"error": "Не найдено"})
                    # Отвечаем об успехе только после фиксации данных на диске.
                    if path not in ("/api/reset", "/api/chats/new", "/api/chats/select", "/api/chats/rename", "/api/chats/delete", "/api/chats/restore"):
                        store.save(sid, s, chat_id)
                    result = self.interface_state(sid, s, chat_id)
                self.send(200, result, cookie=sid)
            except LookupError:
                self.send(404, {"error": "Чат не найден"})
            except (ValueError, TypeError) as error:
                self.send(400, {"error": str(error)})
            except Exception:
                self.send(500, {"error": "Внутренняя ошибка. Содержимое документов и секреты в журнал не записаны."})

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Учебный центр: Pro-помощник")
    parser.add_argument("--port", type=int, default=8088)
    args = parser.parse_args()
    try:
        server = create_server(args.port)
    except OSError:
        parser.exit(1, "Не удалось открыть локальный порт. Попробуйте: python app.py --port 8089\n")
    print(f"Откройте http://127.0.0.1:{server.server_port}", flush=True)
    print("Остановка: Ctrl+C. Диалоги сохраняются в runtime/chats.sqlite3.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
