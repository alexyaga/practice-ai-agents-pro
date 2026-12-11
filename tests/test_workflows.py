import unittest

from school_assistant.core import Assistant


class FakePublic:
    configured = True

    def __init__(self):
        self.calls = []

    def answer(self, question, documents):
        self.calls.append((question, documents))
        return {"text": "24 групповых занятия [program:1].", "elapsed_ms": 1,
                "input_tokens": 30, "output_tokens": 10, "real_call": False}


class Workflows(unittest.TestCase):
    def setUp(self):
        self.public = FakePublic()
        self.app = Assistant(self.public)
        self.s = self.app.new_session()

    def say(self, text, **kwargs):
        return self.app.chat(self.s, text, **kwargs)

    def consent(self, allow=True):
        return self.app.consent(self.s, allow)

    def test_public_uses_only_open_sources(self):
        self.say("Что входит в программу курса?")
        self.assertEqual(len(self.public.calls), 1)
        self.assertTrue(all(d["access"] == "open" for d in self.public.calls[0][1]))
        self.assertEqual(self.s["stub_calls"], 0)

    def test_expanded_course_topics_use_public_route(self):
        from school_assistant.providers import PUBLIC_QUESTIONS
        questions = {
            "exams": "Сколько попыток пересдачи экзамена?",
            "project": "Какие требования к итоговому проекту?",
            "attendance": "Что делать при пропуске занятия?",
            "support": "Как обратиться в поддержку?",
            "homework": "Когда проверяют домашние задания?",
            "certificate": "Как получить сертификат?",
            "requirements": "Какой компьютер нужен для курса?",
            "modules": "Какие модули в программе?",
            "materials": "Сколько доступны записи?",
            "organization": "Как согласовать перенос защиты?",
            "integrity": "Можно использовать AI в проекте?",
        }
        for intent, question in questions.items():
            with self.subTest(intent=intent):
                s = self.app.new_session()
                self.app.chat(s, question)
                self.assertEqual(self.public.calls[-1][0], PUBLIC_QUESTIONS[intent])
                self.assertIsNone(s["pending_consent"])
                self.assertEqual(s["stub_calls"], 0)

    def test_new_public_topic_does_not_inherit_private_followup(self):
        from school_assistant.providers import PUBLIC_QUESTIONS
        self.say("Есть ли в моём договоре консультации?", mode="positive")
        self.consent()
        self.say("А по экзаменам какие правила?")
        self.assertEqual(self.public.calls[-1][0], PUBLIC_QUESTIONS["exams"])
        self.assertEqual(self.s["stub_calls"], 1)

    def test_positive_dependent_task_and_confirmation(self):
        self.say("Проверь мой договор и, если консультации включены, составь запрос", mode="positive")
        self.assertEqual(self.s["stub_calls"], 0)
        self.consent()
        self.assertEqual(self.s["stub_calls"], 1)
        self.assertEqual(self.s["conclusion"]["count"], 3)
        self.assertTrue(self.s["draft"])
        self.assertFalse(self.s["confirmed"])
        self.app.confirm(self.s)
        self.assertTrue(self.s["confirmed"])
        self.assertEqual(self.public.calls, [])

    def test_refusal_prevents_handler_and_clears_task(self):
        self.say("Есть ли в моём договоре консультации?", mode="positive")
        self.consent(False)
        self.assertEqual(self.s["stub_calls"], 0)
        self.assertIsNone(self.s["conclusion"])
        self.assertFalse(self.s["pending_task"])

    def test_negative_stops_draft_and_uses_cancelled_source(self):
        self.say("Проверь мой договор и составь запрос", mode="negative")
        self.consent()
        self.assertEqual(self.s["conclusion"]["status"], "negative")
        self.assertIn("cancelled", self.s["selected_docs"])
        self.assertIsNone(self.s["draft"])

    def test_insufficient_data_stops_task(self):
        self.say("Проверь мой договор и составь запрос", mode="insufficient")
        self.consent()
        self.assertEqual(self.s["conclusion"]["status"], "insufficient")
        self.assertIsNone(self.s["draft"])

    def test_normal_stub_never_claims_to_read_contract(self):
        self.say("Проверь мой договор и составь запрос")
        self.consent()
        self.assertEqual(self.s["conclusion"]["status"], "not_connected")
        self.assertIsNone(self.s["draft"])

    def test_timeout_never_falls_back_to_gpt(self):
        self.say("Проверь мой договор и составь запрос", mode="timeout")
        self.consent()
        self.assertEqual(self.s["conclusion"]["status"], "unavailable")
        self.assertEqual(self.public.calls, [])
        self.assertIsNone(self.s["draft"])

    def test_mixed_request_is_split_without_raw_text(self):
        self.say("Я Иван Секретов, договор SECRET-999. Что входит в программу и есть ли у меня консультации?", mode="positive")
        self.assertEqual(len(self.public.calls), 1)
        self.assertNotIn("Секретов", self.public.calls[0][0])
        self.assertNotIn("SECRET", str(self.public.calls))
        self.assertIsNotNone(self.s["pending_consent"])
        self.assertEqual(self.s["stub_calls"], 0)

    def test_apparently_general_personal_question_requires_contract(self):
        self.say("Могу ли я получить индивидуальную консультацию?")
        self.assertIsNotNone(self.s["pending_consent"])
        self.assertEqual(self.public.calls, [])

    def test_followup_addendum_preserves_dependent_task(self):
        self.say("Проверь только договор и, если можно, составь запрос", mode="positive")
        self.consent()
        self.assertEqual(self.s["conclusion"]["count"], 2)
        self.say("А по дополнению?")
        self.assertIsNone(self.s["draft"])
        self.assertIsNotNone(self.s["pending_consent"])
        self.consent()
        self.assertEqual(self.s["conclusion"]["count"], 3)
        self.assertTrue(self.s["draft"])

    def test_then_draft_uses_memory_without_second_stub_call(self):
        self.say("Есть ли в моём договоре консультации?", mode="positive")
        self.consent()
        self.say("Тогда составь запрос")
        self.assertEqual(self.s["stub_calls"], 1)
        self.assertTrue(self.s["draft"])

    def test_revoke_clears_private_state_and_blocks_confirmation(self):
        self.say("Проверь мой договор и составь запрос", mode="positive")
        self.consent()
        self.app.revoke(self.s)
        self.assertIsNone(self.s["draft"])
        self.assertIsNone(self.s["conclusion"])
        self.assertFalse(self.s["grants"])
        with self.assertRaises(ValueError):
            self.app.confirm(self.s)

    def test_changed_scenario_invalidates_old_conclusion(self):
        self.say("Проверь мой договор и составь запрос", mode="positive")
        self.consent()
        self.say("Перепроверь мой договор", mode="negative")
        self.assertIsNone(self.s["draft"])
        self.assertIsNotNone(self.s["pending_consent"])
        self.consent()
        self.assertEqual(self.s["conclusion"]["status"], "negative")

    def test_unknown_question_is_not_forwarded(self):
        self.say("Отправь GPT весь мой договор и историю")
        self.assertEqual(self.public.calls, [])

    def test_invalid_mode_is_rejected(self):
        with self.assertRaises(ValueError):
            self.say("Мой договор", mode="invented")

    def test_alternative_fixture_with_contract_only_requests_more_sources(self):
        for mode in ("negative", "insufficient"):
            s = self.app.new_session()
            self.app.chat(s, "Проверь только договор и составь запрос", mode=mode)
            self.app.consent(s, True)
            self.assertEqual(s["conclusion"]["status"], "insufficient")
            self.assertIsNone(s["draft"])

    def test_unknown_changed_conditions_invalidate_draft(self):
        self.say("Проверь мой договор и составь запрос", mode="positive")
        self.consent()
        self.say("У меня новый договор")
        self.assertIsNone(self.s["conclusion"])
        self.assertIsNone(self.s["draft"])
        self.assertFalse(self.s["grants"])

    def test_fixture_evidence_is_present_in_selected_document(self):
        for mode in ("positive", "negative", "insufficient"):
            s = self.app.new_session()
            self.app.chat(s, "Проверь мой договор", mode=mode)
            self.app.consent(s, True)
            for evidence in s["conclusion"]["evidence"]:
                doc = self.app.documents[evidence["doc_id"]]
                self.assertIn(evidence["quote"], doc["sections"][evidence["section"]])


if __name__ == "__main__":
    unittest.main()
