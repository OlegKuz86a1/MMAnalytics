import base64
import argparse
import http.client
import json
import sys
import time
from pathlib import Path
from http.cookies import SimpleCookie
from urllib.parse import urlsplit


SESSION = "/api/demo/session"
EXAMPLE = "/api/demo/example"
DOCUMENTS = "/api/demo/documents/"


class CheckFailed(Exception):
    pass


def check(ok, message):
    if not ok:
        raise CheckFailed(message)


class Gateway:
    def __init__(self, port, origin):
        self.port = port
        self.origin = origin
        self.cookie = ""
        self.auth = None

    def call(self, path, method="GET", status=200, timeout=8):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        headers = {"Origin": self.origin}
        if method != "GET":
            headers["X-Demo"] = "1"
        if self.auth:
            headers["Authorization"] = self.auth
        if self.cookie:
            headers["Cookie"] = self.cookie
        try:
            conn.request(method, path, headers=headers)
            response = conn.getresponse()
            check(response.status == status, f"{method} {path}, HTTP {response.status}")
            body = response.read(2_000_001)
            check(len(body) <= 2_000_000, f"{path}, слишком большой ответ")
            if path == SESSION and method == "POST":
                cookies = SimpleCookie(response.getheader("Set-Cookie", ""))
                check(len(cookies) == 1, "Отсутствует cookie демосессии")
                session = next(iter(cookies.values()))
                check(session.value and session["httponly"] and session["samesite"].lower() == "strict",
                      "Не выполнены ограничения cookie демосессии")
                if self.origin.startswith("https://"):
                    check(session["secure"], "Для HTTPS требуется Secure")
                self.cookie = f"{session.key}={session.coded_value}"
            if status in (200, 202) and path not in ("/",) and not path.startswith(DOCUMENTS):
                return json.loads(body)
            return body
        finally:
            conn.close()

    def wait(self, args):
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            try:
                state = self.call("/health", timeout=min(7, max(0.1, deadline - time.monotonic())))
            except (OSError, http.client.HTTPException, CheckFailed):
                time.sleep(2)
                continue
            check(state["model"] == args.model, "На стенде выбран другой профиль модели")
            if getattr(args, "workspace", False):
                check(state.get("workspace") is True, "Ожидается закрытый кабинет")
            else:
                check(state["liveEnabled"] is args.live, "На стенде выбран другой режим запуска")
            check(type(state["busy"]) is bool, "Нет признака занятости")
            if state["ready"] is True and not state["busy"]:
                return
            time.sleep(2)
        raise CheckFailed("Стенд не готов или занят дольше 120 секунд")

    def infer(self, model):
        deadline = time.monotonic() + 230
        state = self.call("/api/demo/run", "POST", 202)
        while time.monotonic() < deadline:
            check(state["active"] is True and state["model"] == model, "Потеря сеанса или смена модели")
            if state["status"] == "done":
                check(state["report"]["model"] == model, "Профиль отчёта отличается от задания")
                verify_report(state["report"], live=True)
                return
            check(state["status"] in ("queued", "running"), "Обработка досье не завершилась успешно")
            time.sleep(1)
            state = self.call(SESSION, timeout=min(6, max(0.1, deadline - time.monotonic())))
        raise CheckFailed("Не удалось получить новый отчёт за 230 секунд")


def verify_report(report, *, live=False):
    check(len(report["versions"]) == 2, "Ожидаются две версии отчёта")
    for number, version in enumerate(report["versions"], 1):
        check(version["version"] == number, "Неверная последовательность версий")
        expected = {
            "delivery": ("confirmed", [1, 2]),
            "payment": ("unconfirmed", [1, 3]) if number == 1 else ("confirmed", [3, 4]),
            "plan": ("planned", [1]),
        }
        check(len(version["items"]) == len(expected), "Неполный список выводов")
        for item in version["items"]:
            check(item["key"] in expected, "Неизвестный или повторный вывод")
            status, sources = expected.pop(item["key"])
            check(item["status"] == status, f"Неверный статус, версия {number}")
            actual = sorted(item["sources"])
            plan_note = not live and number == 2 and item["key"] == "plan" and actual == [1, 4]
            check(plan_note or actual == sources, f"Неверные ссылки, версия {number}")
            check(item["text"].strip(), f"Отсутствует вывод, версия {number}")
        request = version["request"].strip()
        if number == 1:
            check(request, "Пропущен запрос подтверждения оплаты")
        elif live:
            check(not request, "После выписки остался лишний запрос")


def run(args):
    site = urlsplit(args.origin)
    check(1 <= args.port <= 65535, "Недопустимый порт")
    check(site.scheme in ("https", "http") and site.hostname and not site.username and not site.password
          and not site.path and not site.query and not site.fragment, "Недопустимый Origin")
    client = Gateway(args.port, args.origin)
    client.wait(args)
    if getattr(args, "workspace", False):
        check(args.origin == f"http://127.0.0.1:{args.port}", "Проверьте адрес кабинета")
        client.call("/", status=401)
        client.call("/api/v1/pitchdeck/status", status=401)
        password = (Path(__file__).resolve().parent.parent / "credentials/workspace_password").read_bytes()
        client.auth = "Basic " + base64.b64encode(b"analyst:" + password).decode("ascii")
        check(b"MacroMind" in client.call("/"), "Не найден интерфейс кабинета")
        check(isinstance(client.call("/api/v1/pitchdeck/status"), dict), "Обработка документов недоступна")
        print("Проверены авторизация, интерфейс рабочего кабинета и доступ к обработчику")
        return
    index = client.call("/")
    check(b"MacroMind" in index and b"<script" in index, "Интерфейс демоверсии не найден")
    check(client.call(SESSION)["active"] is False, "Неожиданная активная сессия")
    client.call(EXAMPLE, status=401)
    for i in range(1, 5):
        client.call(DOCUMENTS + str(i), status=401)
    try:
        session = client.call(SESSION, "POST")
        check(session["active"] is True and session["status"] == "idle", "Ошибка входа")
        check(session["model"] == args.model and session["liveEnabled"] is args.live, "Неверный профиль")
        verify_report(client.call(EXAMPLE))
        for i in range(1, 5):
            pdf = client.call(DOCUMENTS + str(i))
            check(pdf.startswith(b"%PDF-") and b"%%EOF" in pdf[-1024:], f"Проверьте PDF {i}")
        if args.infer and args.live:
            client.infer(args.model)
    finally:
        if client.cookie:
            client.call(SESSION, "DELETE", 204)
    check(client.call(SESSION)["active"] is False, "Сеанс не завершён")
    client.call(DOCUMENTS + "1", status=401)
    print("Д-17, вход, выход, 4 PDF и две версии проверены.",
          "Получен новый отчёт." if args.live and args.infer else "Генерация не запускалась.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--origin", required=True)
    parser.add_argument("--model", required=True, choices=["qwen4", "qwen3.5:27b-q4_K_M"])
    parser.add_argument("--live", required=True, choices=["true", "false"])
    parser.add_argument("--workspace", action="store_true")
    parser.add_argument("--infer", action="store_true")
    args = parser.parse_args()
    args.live = args.live == "true"
    try:
        run(args)
    except CheckFailed as error:
        print(f"Проверка Д-17 не пройдена. {error}", file=sys.stderr)
        return 1
    except (OSError, http.client.HTTPException, KeyError, TypeError, ValueError, AttributeError) as error:
        print(f"Не удалось проверить Д-17. {type(error).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
