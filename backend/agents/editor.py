from datetime import datetime, timezone

from backend.agents.base import Agent
from backend.data.llm import ProviderError
from backend.services.city_schedule import plan_days, validate_days


class Editor(Agent):
    async def process(self):
        s = self.state
        started = datetime.now(timezone.utc)
        excluded = set(s["exclude"])
        if s["model"].provider != "local":
            try:
                response = await s["llm"].json(s["model"], s["id"], "Editor",
                    "Выбери до двух индексов остановок, которые стоит заменить по рекомендации критика. "
                    "Верни объект JSON с массивом exclude из доступных индексов.",
                    {"interests": s["query"], "critique": s["assessment"],
                     "stops": {v["index"]: s["places"][v["index"]].name for day in s["days"] for v in day["visits"]}})
                indices = {v["index"] for day in s["days"] for v in day["visits"]}
                if isinstance(response.get("exclude"), list):
                    excluded.update(i for i in response["exclude"][:2] if type(i) is int and i in indices)
            except ProviderError:
                self.log(started, "warning", "Модель редактора недоступна. Используем предложения критика.")
        proposal = plan_days(s["request"], s["places"], s["matrix"], s["start"], s["walk_limit"], excluded)
        improved = sum(len(d["visits"]) for d in proposal) >= sum(len(d["visits"]) for d in s["days"])
        accepted = proposal != s["days"] and improved and not validate_days(
            s["request"], proposal, s["places"], s["matrix"], s["start"], s["walk_limit"])
        if accepted:
            s["days"] = proposal
        self.log(started, "success", "Остановки заменены." if accepted else "Сохранён предыдущий план.")
        return accepted
