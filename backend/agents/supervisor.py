from datetime import datetime, timezone

from backend.agents.base import Agent
from backend.agents.critic import Critic
from backend.agents.editor import Editor
from backend.agents.validator import Validator


MIN_CRITIC_SCORE = 7


def critic_score(state):
    scores = state.get("critic_scores")
    return round(sum(scores.values()) / len(scores), 2) if scores else None


class Supervisor(Agent):
    max_iterations = 2

    async def process(self):
        started = datetime.now(timezone.utc)
        s = self.state
        await Validator(s).process()
        await Critic(s).process()
        for _ in range(self.max_iterations):
            before = critic_score(s)
            if not s["errors"] and not s["exclude"] and (before is None or before >= MIN_CRITIC_SCORE):
                break
            previous = {key: s[key] for key in ("days", "errors", "assessment", "exclude", "critic_scores")}
            if not await Editor(s).process():
                break
            await Validator(s).process()
            await Critic(s).process()
            after = critic_score(s)
            if s["errors"] or (before is not None and after is not None and after <= before):
                s.update(previous)
                break
        self.log(started, "success" if not s["errors"] else "warning", "Проверка завершена.")
