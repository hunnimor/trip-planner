"""Ask the traveler to confirm a route flagged by the planner."""
from backend.agents.supervisor import MIN_CRITIC_SCORE


def needs_confirmation(plan):
    score = plan.get("critic_score")
    return plan["status"] == "review" or (score is not None and score < MIN_CRITIC_SCORE)


def review_prompt(plan, decision):
    score = plan.get("critic_score")
    if plan["status"] == "review":
        reason = "В маршруте есть замечания после проверки расписания и ограничений."
    else:
        reason = f"Маршрут получил {score:g} из 10. Порог уверенного подбора — {MIN_CRITIC_SCORE}."
    return {
        "kind": "route_review",
        "decision": decision,
        "reason": reason,
        "assessment": plan.get("assessment") or "",
        "errors": plan.get("errors") or [],
    }
