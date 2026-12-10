from datetime import datetime, timezone

from backend.agents.base import Agent
from backend.services.city_schedule import validate_days


class Validator(Agent):
    async def process(self):
        s = self.state
        started = datetime.now(timezone.utc)
        s["errors"] = validate_days(s["request"], s["days"], s["places"], s["matrix"], s["start"], s["walk_limit"])
        self.log(started, "warning" if s["errors"] else "success",
                 " ".join(s["errors"]) or "Проверены часы, переходы и бюджет.")
