from abc import ABC, abstractmethod
from datetime import datetime, timezone


class Agent(ABC):
    def __init__(self, state):
        self.state = state

    @abstractmethod
    async def process(self): ...

    def log(self, started, status, summary):
        self.state["log"].append({
            "agent": type(self).__name__, "status": status, "summary": summary,
            "input_summary": str(self.state.get("query") or getattr(self.state.get("trip"), "interests", ""))[:400],
            "model_parameters": {"temperature": self.state["model"].temperature, "top_p": self.state["model"].top_p,
                                 "max_tokens": self.state["model"].max_tokens},
            "started_at": started.isoformat(), "finished_at": datetime.now(timezone.utc).isoformat(),
            "model": self.state["model"].title,
        })
