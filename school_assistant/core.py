"""Маршрутизатор, три роли и структурированная память учебной сессии."""
import copy
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from .providers import PUBLIC_QUESTIONS, PublicGPT

ROOT = Path(__file__).resolve().parents[1]
MODES = {"none", "positive", "negative", "insufficient", "timeout"}
MODE_LABELS = {"none": "Обычный режим — Qwen не подключена", "positive": "Тест заглушки: положительный",
               "negative": "Тест заглушки: отрицательный", "insufficient": "Тест заглушки: недостаточно данных",
               "timeout": "Тест заглушки: нет ответа"}
PROFILES = {"negative": ["contract", "cancelled"], "insufficient": ["contract", "registry"]}


class Assistant:
    def __init__(self, public=None):
        self.public = public if public is not None else PublicGPT()
        self.documents = {d["id"]: d for d in json.loads((ROOT / "data/documents.json").read_text(encoding="utf-8"))}
        for doc in self.documents.values():
            doc["fingerprint"] = hashlib.sha256(json.dumps(doc, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]

    def new_session(self):
        return {"messages": [], "events": [], "mode": "none", "topic": None, "selected_docs": [],
                "grants": [], "pending_consent": None, "pending_task": None, "conclusion": None,
                "draft": None, "confirmed": False, "stub_calls": 0, "public_calls": 0,
                "public_attempts": 0, "metrics": [], "comparison": None, "turn": 0,
                "source_fingerprints": {}}

    def restore_session(self, saved):
        if not isinstance(saved, dict):
            raise ValueError("Сохранённый диалог не найден или повреждён")
        state = self.new_session()
        # Восстанавливаем только поля памяти, а не поля интерфейсного экспорта.
        state.update({key: saved[key] for key in state if key in saved})
        ids = state["selected_docs"]
        current = {i: self.documents[i]["fingerprint"] for i in ids if i in self.documents}
        if ids and (len(current) != len(ids) or state["source_fingerprints"] != current):
            self.reset_result(state)
            state["grants"] = []
            state["selected_docs"] = list(current)
            state["source_fingerprints"] = current
            self.message(state, "Документы изменились с момента сохранения диалога. Прежний вывод и черновик сброшены; для продолжения повторите поручение и разрешите обработку актуальных источников.")
            self.event(state, "Координатор", "закрытый", current, status="sources_changed")
        return state

    def message(self, s, text):
        s["messages"].append({"role": "assistant", "text": text})

    def event(self, s, role, route, sources=(), handler="код", status="ok", **extra):
        s["events"].append({"step": len(s["events"])+1, "turn": s["turn"], "role": role,
                            "route": route, "sources": list(sources), "handler": handler, "status": status, **extra})

    def grants_for(self, ids):
        return [f"{i}:{self.documents[i]['fingerprint']}:{purpose}" for i in ids
                for purpose in ("contract_analysis", "draft_minimal_fields")]

    def reset_result(self, s):
        s.update(conclusion=None, draft=None, confirmed=False, pending_consent=None)

    def classify(self, text, s):
        t = text.lower().replace("ё", "е")
        public = None
        if re.search(r"перенос|продл.*срок|продл.*дедлайн|длительн.*(пропуск|отсутств)", t):
            public = "organization"
        elif re.search(r"\bai\b|\bии\b|нейросет|chatgpt|списыван|плагиат|самостоятельност|чуж.*решени", t):
            public = "integrity"
        elif re.search(r"поддержк|технич.*(проблем|сбой)|связаться|написать.*(преподавател|координатор)|преподавател.*ответ|учебн.*чат", t):
            public = "support"
        elif re.search(r"сертификат|справк.*участ", t):
            public = "certificate"
        elif re.search(r"экзамен|пересда|промежуточн.*тест|итогов.*тест|проходн.*балл", t):
            public = "exams"
        elif re.search(r"проект|защит|доработ", t):
            public = "project"
        elif re.search(r"пропус|посещ|отсутств.*занят|наверст|наверстать|прогул", t):
            public = "attendance"
        elif re.search(r"домашн|практическ.*задан|\bдз\b|дедлайн|провер.*задан|исправ.*задан", t):
            public = "homework"
        elif re.search(r"оборудован|компьютер|установ|подготов.*курс|требован.*курс|опыт.*программирован|самостоятельн.*работ", t):
            public = "requirements"
        elif re.search(r"запис[ьи]|материал|конспект|доступ.*(запис|личн.*кабинет)", t):
            public = "materials"
        elif re.search(r"модул|тем[ыа].*изуч|недел.*изуч|что изуч", t):
            public = "modules"
        elif re.search(r"программ|что входит|чему уч|содержани.*курс", t):
            public = "program"
        elif re.search(r"расписан|когда.*заняти|запис[ьи].*доступ|время.*заняти", t):
            public = "schedule"
        elif re.search(r"стоим|цен[аыу]|сколько.*курс", t):
            public = "price"
        elif re.search(r"общие.*(правил|услов)|как.*(запросить|записаться)|входят ли.*общ", t):
            public = "consultations"
        personal = bool(re.search(r"договор|дополнени|соглашени|у меня|мо[йяеию]\b|могу ли я|мне.*консультац|положен.*мне|включен.*мне|для меня", t))
        draft = bool(re.search(r"состав|подготов|напиш|сделай.*(запрос|обращени)", t)) and bool(re.search(r"запрос|обращени|черновик|письм", t))
        follow = bool(re.search(r"а по|тогда|а сколько|а они|а мне|а можно", t))
        if s["topic"] == "consultations" and follow and not public:
            personal = True
        if draft:
            personal = True
        return public, personal, draft

    def chat(self, s, text, mode=None):
        if not isinstance(text, str) or not text.strip() or len(text) > 4000:
            raise ValueError("Введите сообщение от 1 до 4000 символов")
        if mode is not None and mode not in MODES:
            raise ValueError("Неизвестный режим")
        s["turn"] += 1
        s["messages"].append({"role": "user", "text": text.strip()})
        if mode is not None and mode != s["mode"]:
            s["mode"] = mode
            self.reset_result(s)
            s["grants"] = []
            self.event(s, "Координатор", "локальный", status="conditions_changed")
        t = text.lower().replace("ё", "е")
        if re.search(r"отзываю|отозвать|отмен.*согласи", t):
            return self.revoke(s)
        public, personal, draft = self.classify(text, s)
        self.event(s, "Маршрутизатор", "смешанный" if public and personal else "закрытый" if personal else "публичный" if public else "уточнение")
        if s["pending_consent"] and not personal:
            # Новая тема отменяет ожидавшее согласия поручение; поздний клик не выполнит его.
            s["pending_consent"] = None
            s["pending_task"] = None
            self.message(s, "Предыдущее неподтверждённое поручение отменено при смене темы.")
        if public:
            self.public_answer(s, public)
        if not personal:
            if not public:
                self.message(s, "Уточните вопрос: программа, экзамены, проект, пропуски, задания, сертификат, поддержка или индивидуальные консультации по договору? Неизвестные вопросы во внешний API не отправляются.")
            return self.view(s)
        s["topic"] = "consultations"
        if draft:
            s["pending_task"] = "draft_consultation"
        only_contract = "только договор" in t or "без дополнени" in t
        ids = ["contract"] if only_contract else PROFILES.get(s["mode"], ["contract", "addendum"])
        changed = ids != s["selected_docs"]
        # Неизвестные новые личные условия требуют уточнения, а не использования старого вывода.
        if re.search(r"друг(?:ой|ого).*договор|смен.*договор|новый договор|консультаци.*использовал|уже.*использовал|потратил", t):
            self.reset_result(s)
            s["grants"] = []
            self.message(s, "Исходные условия изменились. В проекте есть только учебный договор УЦ-2026-014; сведения об использовании консультаций отсутствуют. Уточните документ и остаток. Черновик остановлен.")
            self.event(s, "Координатор", "закрытый", status="clarification_required")
            return self.view(s)
        reuse = draft and not changed and s["conclusion"] and s["conclusion"]["status"] == "positive" and not re.search(r"перепровер|заново|дополнени", t)
        if reuse and set(self.grants_for(ids)).issubset(s["grants"]):
            self.make_draft(s)
            return self.view(s)
        self.reset_result(s)
        s["selected_docs"] = list(ids)
        s["source_fingerprints"] = {i: self.documents[i]["fingerprint"] for i in ids}
        if changed:
            self.event(s, "Координатор", "закрытый", ids, status="sources_changed")
        required = self.grants_for(ids)
        self.event(s, "Специалист по договору", "закрытый", ids, status="sources_selected")
        if not set(required).issubset(s["grants"]):
            s["pending_consent"] = {"docs": list(ids), "grants": required}
            self.message(s, "Выбран закрытый маршрут — «Заглушка Qwen». Нужны документы: " + "; ".join(self.documents[i]["title"] for i in ids) + ". Разрешаете специалисту обработку этих версий документов и помощнику по обращению — получение минимального итога (имя, номер договора, количество и основания) для черновика? Обработка внутри приложения; во внешний GPT эти данные не передаются.")
            self.event(s, "Контроль согласия", "закрытый", ids, status="awaiting_consent")
        else:
            self.run_contract(s)
        return self.view(s)

    def public_answer(self, s, intent):
        docs = [copy.deepcopy(self.documents["program"])]
        s["public_attempts"] += 1
        result = self.public.answer(PUBLIC_QUESTIONS[intent], docs)
        s["public_calls"] += int(result.get("real_call", False))
        self.message(s, result["text"])
        s["metrics"].append({"intent": intent, **{k: v for k, v in result.items() if k != "text"}})
        self.event(s, "Общий консультант", "публичный", ["program"], "GPT API" if result.get("real_call") else "GPT API: вызова нет", result.get("status", "test_double"), intent=intent)

    def consent(self, s, allow):
        pending = s["pending_consent"]
        if not pending:
            raise ValueError("Нет ожидающего согласия")
        if type(allow) is not bool:
            raise ValueError("Согласие должно быть true или false")
        s["messages"].append({"role": "user", "text": "Разрешаю обработку выбранных документов" if allow else "Отказываюсь от обработки"})
        s["pending_consent"] = None
        if not allow:
            self.reset_result(s)
            s["pending_task"] = None
            self.message(s, "Отказ принят. Заглушка Qwen не вызывалась, счётчик не изменился. Личное поручение остановлено.")
            self.event(s, "Контроль согласия", "закрытый", pending["docs"], status="refused")
            return self.view(s)
        if pending["docs"] != s["selected_docs"] or pending["grants"] != self.grants_for(s["selected_docs"]):
            raise ValueError("Документы изменились; требуется новое согласие")
        s["grants"] = sorted(set(s["grants"] + pending["grants"]))
        self.event(s, "Контроль согласия", "закрытый", pending["docs"], status="granted")
        self.run_contract(s)
        return self.view(s)

    def run_contract(self, s):
        ids = s["selected_docs"]
        if not set(self.grants_for(ids)).issubset(s["grants"]):
            raise ValueError("Нет разрешения на выбранный объём обработки")
        # Место будущего подключения Qwen: заменить только вызов closed_stub.
        s["stub_calls"] += 1
        result = self.closed_stub(s["mode"], ids)
        s["conclusion"] = result
        self.event(s, "Специалист по договору", "закрытый", ids, "Заглушка Qwen", result["status"], test_result=result["test_result"])
        self.message(s, result["text"])
        if result["status"] == "positive" and s["pending_task"]:
            self.make_draft(s)
        elif result["status"] != "positive":
            self.event(s, "Координатор", "закрытый", status="dependent_task_stopped")

    def closed_stub(self, mode, ids):
        """Заданные результаты теста. Чтения/анализа документа моделью здесь нет."""
        status, count, evidence = "not_connected", None, []
        text = "Выбран локальный маршрут. Здесь будет ответ Qwen после подключения. Qwen не подключена; анализ договора и зависимое поручение остановлены."
        if mode == "timeout":
            status, text = "unavailable", "ТЕСТ ЗАГЛУШКИ: закрытый обработчик не ответил (имитация тайм-аута). Черновик не создаётся. Передачи документов в GPT нет."
        elif mode in ("negative", "insufficient") and ids == ["contract"]:
            status = "insufficient"
            text = "ТЕСТОВЫЙ ОТВЕТ ЗАГЛУШКИ: недостаточно данных для выбранного альтернативного сценария. Разрешена проверка только договора; изменяющее условия дополнение или реестр не выбраны. Уточните: «А по дополнению?». Черновик остановлен."
        elif mode == "insufficient":
            status = "insufficient"
            evidence = [self.evidence("registry", "1")]
            text = "ТЕСТОВЫЙ ОТВЕТ ЗАГЛУШКИ: недостаточно данных. По реестру есть дополнение, но его текста нет [registry:1]. Нужен отсутствующий документ. Черновик остановлен."
        elif mode == "negative":
            status, count = "negative", 0
            evidence = [self.evidence("cancelled", "2")]
            text = "ТЕСТОВЫЙ ОТВЕТ ЗАГЛУШКИ: консультации не включены. В альтернативном подписанном дополнении они отменены [cancelled:2]. Черновик не создаётся."
        elif mode == "positive":
            status, count = "positive", 2 if ids == ["contract"] else 3
            doc_id = "contract" if count == 2 else "addendum"
            evidence = [self.evidence(doc_id, "2")]
            text = f"ТЕСТОВЫЙ ОТВЕТ ЗАГЛУШКИ: включены {count} индивидуальные консультации по 45 минут [{doc_id}:2]." + (" Дополнение заменяет количество: 3, а не 2+3." if count == 3 else " Проверен только договор; дополнение в этот объём проверки не входило.")
        for item in evidence:
            if item["doc_id"] not in ids or item["quote"] not in self.documents[item["doc_id"]]["sections"][item["section"]]:
                raise ValueError("Тестовое основание не подтверждено выбранными источниками")
        return {"status": status, "count": count, "duration_minutes": 45 if count else None,
                "evidence": evidence, "text": text, "test_result": mode != "none"}

    def evidence(self, doc_id, section):
        return {"doc_id": doc_id, "section": section, "quote": self.documents[doc_id]["sections"][section]}

    def make_draft(self, s):
        result = s["conclusion"]
        if not result or result["status"] != "positive" or not set(self.grants_for(s["selected_docs"])).issubset(s["grants"]):
            raise ValueError("Нет положительного разрешённого результата")
        # Агент получает минимальный результат; полные документы ему не копируются.
        handoff = {"student_name": "Марина Соколова", "contract_number": "УЦ-2026-014",
                   "count": result["count"], "duration_minutes": result["duration_minutes"],
                   "evidence_refs": [f"{x['doc_id']}:{x['section']}" for x in result["evidence"]],
                   "test_result": result["test_result"]}
        s["draft"] = ("Черновик учебного обращения (основан на тестовом результате заглушки)\n\n"
                      f"Здравствуйте! Я {handoff['student_name']}, договор {handoff['contract_number']}. "
                      f"По проверенным в этом сценарии условиям предусмотрены {handoff['count']} индивидуальные консультации по {handoff['duration_minutes']} минут. "
                      "Прошу согласовать одну консультацию.\nТема: [укажите тему].\nУдобное время: [укажите варианты].\n"
                      "Прошу подтвердить возможность и время проведения. Спасибо!")
        s["confirmed"] = False
        self.message(s, s["draft"] + "\n\nПроверьте и отредактируйте черновик, затем подтвердите. Сообщение никуда не отправляется.")
        self.event(s, "Помощник по обращению", "локальный шаблон", handler="код, без LLM", fields=list(handoff), status="awaiting_confirmation")

    def confirm(self, s, draft=None):
        if not s["draft"] or not s["conclusion"] or s["conclusion"]["status"] != "positive" or not set(self.grants_for(s["selected_docs"])).issubset(s["grants"]):
            raise ValueError("Нет черновика для подтверждения")
        if draft is not None:
            if not isinstance(draft, str) or not 1 <= len(draft.strip()) <= 6000:
                raise ValueError("Черновик должен содержать от 1 до 6000 символов")
            s["draft"] = draft.strip()
        s["confirmed"] = True
        s["pending_task"] = None
        self.message(s, "Черновик подтверждён пользователем. Реальная отправка не выполнялась.")
        self.event(s, "Клиент", "локальный", status="draft_confirmed")
        return self.view(s)

    def revoke(self, s):
        # Отзыв останавливает дальнейшую обработку; переписка остаётся для проверки сценария.
        s.update(grants=[], pending_consent=None, pending_task=None, conclusion=None,
                 draft=None, confirmed=False, selected_docs=[], source_fingerprints={}, topic=None)
        self.message(s, "Согласие отозвано. Дальнейшая закрытая обработка остановлена, активный вывод и черновик сброшены. Переписка сохранена в истории чата. Новая обработка потребует согласия.")
        self.event(s, "Контроль согласия", "локальный", status="revoked")
        return self.view(s)

    def compare_context(self, s):
        full = copy.deepcopy(self.documents["program"])
        short = copy.deepcopy(full)
        short["sections"] = {k: full["sections"][k] for k in ("1", "3")}
        rows = []
        for label, doc in (("Полная карточка", full), ("Только пункты 1 и 3", short)):
            result = self.public.answer(PUBLIC_QUESTIONS["program"], [doc])
            s["public_attempts"] += 1
            s["public_calls"] += int(result.get("real_call", False))
            # Эвристические проверки помогают ревью, но не заменяют оценку смысла человеком.
            text = result["text"]
            rows.append({"variant": label, "context_chars": len(json.dumps([doc], ensure_ascii=False)),
                         **result, "source_ref_present": "[program:" in text,
                         "consultation_mentioned": "консультац" in text.lower(),
                         "human_quality": "Требует проверки: 24 занятия, личные консультации только по договору, верные ссылки"})
            self.event(s, "Общий консультант", "публичный", ["program"], "GPT API" if result.get("real_call") else "GPT API: вызова нет", result.get("status", "test_double"), variant=label)
        s["comparison"] = {"question": PUBLIC_QUESTIONS["program"], "rows": rows,
                           "note": "Один прогон на вариант; время зависит от сети и нагрузки. Стоимость не вычисляется без проверенного тарифа. Закрытые документы не использованы."}
        return self.view(s)

    def view(self, s):
        return {**copy.deepcopy(s), "mode_label": MODE_LABELS[s["mode"]],
                "api_configured": self.public.configured,
                "documents": [{k: d[k] for k in ("id", "title", "access", "version", "fingerprint")} for d in self.documents.values()]}

    def export(self, s):
        return {"exported_at": datetime.now(timezone.utc).isoformat(), "warning": "Экспорт содержит личные сведения из диалога и выполнен пользователем.", **self.view(s)}
