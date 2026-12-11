import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.cookiejar import CookieJar
from pathlib import Path

from app import create_server
from school_assistant.core import Assistant
from school_assistant.storage import SessionStore
from test_workflows import FakePublic


class PersistentChats(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.database = Path(self.folder.name) / "chats.sqlite3"
        self.jar = CookieJar()
        self.client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.server = None
        self.start()

    def start(self, engine=None):
        self.server = create_server(0, engine or Assistant(FakePublic()), database_path=self.database)
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.worker.join()
            self.server = None

    def tearDown(self):
        self.stop()
        self.folder.cleanup()

    def get(self, path="/api/state", client=None):
        with (client or self.client).open(self.base + path) as response:
            return json.load(response)

    def post(self, path, body):
        request = urllib.request.Request(self.base+path, data=json.dumps(body).encode(),
            headers={"Content-Type":"application/json", "Origin":self.base})
        with self.client.open(request) as response:
            return json.load(response)

    def restart(self, engine=None):
        self.stop()
        self.start(engine)

    def test_pending_consent_and_task_survive_restart(self):
        before = self.post("/api/chat", {"text":"Проверь мой договор и составь запрос", "mode":"positive"})
        self.assertTrue(before["pending_consent"])
        self.assertEqual(before["stub_calls"], 0)
        self.assertTrue(next(iter(self.jar)).expires)
        self.restart()
        after = self.get()
        for field in ("messages", "pending_task", "pending_consent", "selected_docs", "mode"):
            self.assertEqual(after[field], before[field])
        result = self.post("/api/consent", {"allow":True})
        self.assertEqual(result["stub_calls"], 1)
        self.assertTrue(result["draft"])

    def test_confirmed_edited_draft_and_counter_survive_restart(self):
        self.post("/api/chat", {"text":"Проверь мой договор и составь запрос", "mode":"positive"})
        self.post("/api/consent", {"allow":True})
        before = self.post("/api/confirm", {"draft":"Прошу консультацию по функциям. Удобно в четверг после 18:00."})
        self.restart()
        after = self.get()
        for field in ("messages", "events", "draft", "confirmed", "grants", "conclusion", "stub_calls"):
            self.assertEqual(before[field], after[field])
        self.assertIsNone(after["pending_task"])

    def test_revoke_is_saved_and_cannot_restore_old_private_state(self):
        self.post("/api/chat", {"text":"Проверь мой договор и составь запрос", "mode":"positive"})
        self.post("/api/consent", {"allow":True})
        self.post("/api/revoke", {})
        self.restart()
        state = self.get()
        self.assertIsNone(state["draft"])
        self.assertIsNone(state["conclusion"])
        self.assertFalse(state["grants"])
        self.assertIn("Марина", str(state["messages"]))
        self.assertIn("Переписка сохранена", state["messages"][-1]["text"])
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.get("/api/document/contract")
        self.assertEqual(error.exception.code, 403)

    def test_new_dialogue_keeps_old_chat(self):
        old = self.post("/api/chat", {"text":"Проверь мой договор", "mode":"positive"})
        self.post("/api/reset", {})
        self.restart()
        state = self.get()
        self.assertEqual(state["messages"], [])
        self.assertIsNone(state["pending_consent"])
        self.assertEqual(state["mode"], "none")
        self.assertEqual(len(state["chats"]), 2)
        restored = self.post("/api/chats/select", {"chat_id":old["active_chat_id"]})
        self.assertEqual(restored["messages"], old["messages"])
        self.assertTrue(restored["pending_consent"])

    def test_document_change_invalidates_saved_consent_and_draft(self):
        self.post("/api/chat", {"text":"Проверь мой договор и составь запрос", "mode":"positive"})
        self.post("/api/consent", {"allow":True})
        engine = Assistant(FakePublic())
        engine.documents["addendum"]["fingerprint"] = "changed-document"
        self.restart(engine)
        state = self.get()
        self.assertIsNone(state["draft"])
        self.assertIsNone(state["conclusion"])
        self.assertFalse(state["grants"])
        self.assertIn("Документы изменились", state["messages"][-1]["text"])
        with self.assertRaises(urllib.error.HTTPError):
            self.post("/api/confirm", {})
        state = self.post("/api/chat", {"text":"Перепроверь мой договор и составь запрос"})
        self.assertTrue(state["pending_consent"])

    def test_sessions_stay_isolated_after_restart(self):
        self.post("/api/chat", {"text":"Проверь мой договор", "mode":"positive"})
        second = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
        self.get(client=second)
        self.restart()
        self.assertTrue(self.get()["messages"])
        self.assertFalse(self.get(client=second)["messages"])

    def test_parallel_requests_do_not_lose_messages(self):
        self.get()
        cookie = next(iter(self.jar))

        def send(i):
            request = urllib.request.Request(self.base+"/api/chat", data=json.dumps({"text":f"Неизвестный вопрос номер {i}"}).encode(),
                headers={"Content-Type":"application/json", "Origin":self.base, "Cookie":f"{cookie.name}={cookie.value}"})
            with urllib.request.urlopen(request) as response:
                return response.status

        with ThreadPoolExecutor(max_workers=5) as pool:
            self.assertEqual(list(pool.map(send, range(5))), [200]*5)
        self.restart()
        messages = self.get()["messages"]
        self.assertEqual(len([m for m in messages if m["role"] == "user"]), 5)

    def test_database_contains_state_but_not_raw_session_token(self):
        self.post("/api/chat", {"text":"Проверь мой договор", "mode":"positive"})
        sid = next(iter(self.jar)).value
        stored = SessionStore(self.database).load(sid)
        self.assertTrue(stored["messages"])
        with closing(sqlite3.connect(self.database)) as connection:
            row = connection.execute("SELECT session_hash, state_json FROM sessions").fetchone()
        self.assertNotIn(sid, str(row))
        self.assertNotIn("OPENAI_API_KEY", row[1])
        self.assertNotIn("api_configured", row[1])

    def test_named_scenarios_restore_independently(self):
        first = self.post("/api/chat", {"text":"Проверь мой договор и составь запрос", "mode":"positive"})
        first_id = first["active_chat_id"]
        self.post("/api/chats/rename", {"chat_id":first_id, "title":"01 — положительный исход"})
        positive = self.post("/api/consent", {"chat_id":first_id, "allow":True})
        second = self.post("/api/chats/new", {})
        second_id = second["active_chat_id"]
        self.assertFalse(second["grants"])
        self.post("/api/chats/rename", {"chat_id":second_id, "title":"02 — отрицательный исход"})
        self.post("/api/chat", {"chat_id":second_id,"text":"Проверь мой договор и составь запрос", "mode":"negative"})
        negative = self.post("/api/consent", {"chat_id":second_id,"allow":True})
        self.restart()
        state = self.get()
        self.assertEqual(state["active_chat_id"], second_id)
        self.assertEqual({c["title"] for c in state["chats"]}, {"01 — положительный исход", "02 — отрицательный исход"})
        for chat_id, expected in ((first_id,positive),(second_id,negative)):
            state = self.post("/api/chats/select", {"chat_id":chat_id})
            for key in ("messages","events","draft","mode","conclusion","stub_calls"):
                self.assertEqual(state[key], expected[key])

    def test_foreign_chat_cannot_be_read_selected_renamed_or_exported(self):
        own = self.post("/api/chat", {"text":"Проверь мой договор", "mode":"positive"})
        other = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
        self.get(client=other)
        chat_id = own["active_chat_id"]
        for path in ("/api/state", "/api/export", "/api/export-text", "/api/document/contract"):
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.get(path+"?chat_id="+chat_id,client=other)
            self.assertEqual(error.exception.code, 404)
        for path, body in (("/api/chats/select",{"chat_id":chat_id}),
                           ("/api/chats/rename",{"chat_id":chat_id,"title":"foreign"}),
                           ("/api/chat",{"chat_id":chat_id,"text":"Чужое сообщение"})):
            req=urllib.request.Request(self.base+path,data=json.dumps(body).encode(),headers={"Content-Type":"application/json","Origin":self.base})
            with self.assertRaises(urllib.error.HTTPError) as error:
                other.open(req)
            self.assertEqual(error.exception.code,404)
        exported = self.get("/api/export-all",client=other)
        self.assertNotIn(chat_id,str(exported))

    def test_explicit_chat_target_prevents_cross_tab_writes(self):
        old = self.post("/api/chat", {"text":"Первый неизвестный вопрос"})
        new = self.post("/api/chats/new", {})
        self.post("/api/chat", {"chat_id":old["active_chat_id"],"text":"Продолжение первого"})
        current = self.get()
        self.assertEqual(current["active_chat_id"], new["active_chat_id"])
        self.assertEqual(current["messages"], [])
        old_again = self.get("/api/state?chat_id="+old["active_chat_id"])
        self.assertEqual(len([m for m in old_again["messages"] if m["role"]=="user"]),2)

    def test_exports_include_full_transcript_and_all_chats(self):
        first=self.post("/api/chat",{"text":"Проверь мой договор и составь запрос","mode":"positive"})
        first_id=first["active_chat_id"]
        self.post("/api/consent",{"allow":False})
        self.post("/api/chats/new",{})
        self.restart()
        export=self.get("/api/export-all")
        self.assertEqual(len(export["chats"]),2)
        exported_first=next(c for c in export["chats"] if c["id"]==first_id)
        self.assertIn("Отказ принят",exported_first["state"]["messages"][-1]["text"])
        single=self.get("/api/export?chat_id="+first_id)
        self.assertEqual(single["chat"]["id"],first_id)
        with self.client.open(self.base+"/api/export-text?chat_id="+first_id) as response:
            text=response.read().decode("utf-8-sig")
        self.assertIn("Отказываюсь от обработки",text)
        self.assertIn("ПОЛНЫЙ ЖУРНАЛ",text)
        self.assertIn('"status": "refused"',text)

    def test_rename_validation_and_reading_do_not_reorder_history(self):
        first=self.post("/api/chat",{"text":"Первая тема"})
        second=self.post("/api/chats/new",{})
        before=second["chats"]
        restored=self.post("/api/chats/select",{"chat_id":first["active_chat_id"]})
        self.assertEqual(restored["chats"],before)
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.post("/api/chats/rename",{"title":" "})
        self.assertEqual(error.exception.code,400)
        self.assertEqual(len(self.get()["chats"]),2)


    def test_delete_active_chat_preserves_other_and_restores_after_restart(self):
        first=self.post("/api/chat",{"text":"Проверь мой договор и составь запрос","mode":"positive"})
        first_id=first["active_chat_id"]
        original=self.post("/api/consent",{"chat_id":first_id,"allow":True})
        second=self.post("/api/chats/new",{})
        second_id=second["active_chat_id"]
        self.post("/api/chats/select",{"chat_id":first_id})
        deleted=self.post("/api/chats/delete",{"chat_id":first_id,"confirm_delete":True})
        self.assertEqual(deleted["active_chat_id"],second_id)
        self.assertEqual([c["id"] for c in deleted["chats"]],[second_id])
        self.assertEqual([c["id"] for c in deleted["trash"]],[first_id])
        self.restart()
        self.assertEqual(self.get()["trash"],deleted["trash"])
        restored=self.post("/api/chats/restore",{"chat_id":first_id})
        self.assertEqual(restored["active_chat_id"],first_id)
        self.assertEqual(restored["trash"],[])
        for field in ("messages","events","grants","draft","conclusion","stub_calls"):
            self.assertEqual(restored[field],original[field])

    def test_delete_last_chat_creates_empty_replacement(self):
        original=self.post("/api/chat",{"text":"Первый вопрос"})
        old_id=original["active_chat_id"]
        deleted=self.post("/api/chats/delete",{"chat_id":old_id,"confirm_delete":True})
        self.assertNotEqual(deleted["active_chat_id"],old_id)
        self.assertEqual(len(deleted["chats"]),1)
        self.assertEqual(deleted["messages"],[])
        self.restart()
        self.assertEqual(self.get()["active_chat_id"],deleted["active_chat_id"])
        self.assertEqual(self.get()["trash"][0]["id"],old_id)

    def test_delete_inactive_chat_does_not_change_open_chat(self):
        first=self.post("/api/chat",{"text":"Первый вопрос"})
        second=self.post("/api/chats/new",{})
        deleted=self.post("/api/chats/delete",{"chat_id":first["active_chat_id"],"confirm_delete":True})
        self.assertEqual(deleted["active_chat_id"],second["active_chat_id"])
        self.assertEqual(deleted["messages"],second["messages"])

    def test_delete_requires_explicit_id_and_confirmation(self):
        original=self.get()
        for body in ({},{"chat_id":original["active_chat_id"]},{"confirm_delete":True},
                     {"chat_id":original["active_chat_id"],"confirm_delete":"true"}):
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.post("/api/chats/delete",body)
            self.assertEqual(error.exception.code,400)
        current=self.get()
        self.assertEqual(current["chats"],original["chats"])
        self.assertEqual(current["trash"],[])

    def test_deleted_chat_is_not_readable_exported_or_updated(self):
        first=self.post("/api/chat",{"text":"Проверь мой договор","mode":"positive"})
        old_id=first["active_chat_id"]
        self.post("/api/chats/delete",{"chat_id":old_id,"confirm_delete":True})
        for path in ("/api/state","/api/export","/api/export-text","/api/document/contract"):
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.get(path+"?chat_id="+old_id)
            self.assertEqual(error.exception.code,404)
        for path,body in (("/api/chat",{"text":"Продолжить"}),("/api/chats/select",{}),("/api/chats/rename",{"title":"test"})):
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.post(path,{"chat_id":old_id,**body})
            self.assertEqual(error.exception.code,404)
        self.assertNotIn(old_id,str(self.get("/api/export-all")))
        with self.assertRaises(LookupError):
            SessionStore(self.database).save(next(iter(self.jar)).value,Assistant(FakePublic()).new_session(),old_id)

    def test_foreign_chat_cannot_be_deleted_or_restored(self):
        original=self.get()
        old_id=original["active_chat_id"]
        other=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
        self.get(client=other)
        for path in ("/api/chats/delete","/api/chats/restore"):
            req=urllib.request.Request(self.base+path,data=json.dumps({"chat_id":old_id,"confirm_delete":True}).encode(),headers={"Content-Type":"application/json","Origin":self.base})
            with self.assertRaises(urllib.error.HTTPError) as error:
                other.open(req)
            self.assertEqual(error.exception.code,404)
        self.post("/api/chats/delete",{"chat_id":old_id,"confirm_delete":True})
        self.assertEqual(self.get(client=other)["trash"],[])
        req=urllib.request.Request(self.base+"/api/chats/restore",data=json.dumps({"chat_id":old_id}).encode(),headers={"Content-Type":"application/json","Origin":self.base})
        with self.assertRaises(urllib.error.HTTPError) as error:
            other.open(req)
        self.assertEqual(error.exception.code,404)


class LegacyMigration(unittest.TestCase):
    def test_old_database_migrates_once_without_losing_state(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"old.sqlite3"
            engine=Assistant(FakePublic())
            original=engine.new_session()
            engine.chat(original,"Проверь мой договор и составь запрос",mode="positive")
            sid="legacy-session-token"
            with closing(sqlite3.connect(path)) as connection,connection:
                connection.execute("CREATE TABLE sessions (session_hash TEXT PRIMARY KEY,state_json TEXT NOT NULL,updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
                connection.execute("INSERT INTO sessions(session_hash,state_json) VALUES (?,?)",(SessionStore.key(sid),json.dumps(original,ensure_ascii=False)))
            store=SessionStore(path)
            first_id=store.active_chat(sid)
            self.assertEqual(store.load(sid),original)
            self.assertEqual(len(store.list_chats(sid)),1)
            second_id=store.create_chat(sid,engine.new_session())
            reopened=SessionStore(path)
            self.assertEqual(len(reopened.list_chats(sid)),2)
            self.assertEqual(reopened.active_chat(sid),second_id)
            self.assertEqual(reopened.load(sid,first_id),original)
