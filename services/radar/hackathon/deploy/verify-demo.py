"""Проверка установленного демо без ключей и платных вызовов."""
import json
import sys
import time
from urllib.request import Request, urlopen


def main():
    base = sys.argv[1].rstrip("/")

    def get(path):
        with urlopen(base + path, timeout=30) as response:
            return json.load(response)

    health = get("/api/health")
    if health.get("demo") is not True:
        raise SystemExit("Проверка остановлена: экземпляр не находится в деморежиме")
    assert health["ok"] is True, health
    with urlopen(base + "/", timeout=30) as response:
        assert 'id="root"' in response.read().decode()
    limits = get("/api/limits")
    assert limits["demo"] is True
    request = Request(base + "/api/search", data=json.dumps({"query": "Edge", "demo": True}).encode(),
                      headers={"Content-Type": "application/json"}, method="POST")
    with urlopen(request, timeout=30) as response:
        started = json.load(response)
    for _ in range(30):
        result = get("/api/search/" + started["job_id"])
        if result["status"] != "running":
            break
        time.sleep(1)
    assert result["status"] == "completed", result.get("error", result["status"])
    assert result.get("cards_from_cache") and result.get("trends"), result["status"]
    assert result.get("demo") is True
    final_limits = get("/api/limits")
    assert final_limits["budget"] == limits["budget"], "Демо изменило бюджет"
    print(json.dumps({"url": base, "ok": True, "demo": True,
                      "cards": len(result["trends"]), "budget_unchanged": True}, ensure_ascii=False))


if __name__ == "__main__":
    main()
