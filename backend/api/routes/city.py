from hashlib import sha256
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from backend.api.routes.models import configured_models, describe_models, selected_preferences
from backend.db.course import reasoning_logs, review_queue
from backend.hitl.chat import chat_answer
from backend.hitl.route_review import needs_confirmation, review_prompt
from backend.services.city import CITY_NAMES, CityRequest, city_plan, replace_city_stop
from backend.services.place_copy import full_place, place_facts, present_stops

router = APIRouter()


@router.get("/api/v1/city/settings")
def city_settings(request: Request):
    catalog = request.app.state.city_catalog
    return {**describe_models(request),
            "cities": [{"id": key, "name": label} for key, label in CITY_NAMES.items()],
            "records": len(catalog.index.rows) if catalog else 0,
            "vector_backend": catalog.index.vector_backend if catalog else None}


@router.get("/api/v1/city/plans")
def city_history(request: Request):
    return request.app.state.city_store.list_plans(request.state.session)


@router.post("/api/v1/city/plans")
async def create_city_plan(request: Request, payload: CityRequest):
    return await build_city_plan(request, payload)


async def build_city_plan(request, payload, thread_id=None):
    if request.app.state.city_catalog is None:
        raise HTTPException(503, "Каталог TripTailor ещё не импортирован.")
    choices = configured_models(request)
    model = choices.get(payload.model or selected_preferences(request, choices)[0])
    if not model or not model.available:
        raise HTTPException(422, "Выберите доступную модель в настройках.")
    result = await city_plan(payload, model, request.app.state.city_catalog, request.app.state.city_llm,
                             request.app.state.city_routing)
    if result.get("id"):
        result["thread_id"] = thread_id or result["id"]
        request.app.state.city_store.save(result["id"], request.state.session, result)
        await request.app.state.course.insert(reasoning_logs, request_id=result["id"], payload=result["reasoning_log"])
        if needs_confirmation(result):
            await request.app.state.course.insert(review_queue, id=result["id"], state="pending", payload={
                "city": payload.city, "query": payload.prompt or payload.city, "score": result.get("critic_score"),
                "errors": result["errors"], "assessment": result["assessment"],
                "places": [{"id": v["place"]["id"], "name": v["place"]["name"]}
                           for day in result["days"] for v in day["visits"]],
            })
    return result


class EditStop(BaseModel):
    place_id: str = Field(min_length=1, max_length=250)
    action: Literal["remove", "replace"] = "remove"


@router.post("/api/v1/city/plans/{plan_id}/revise")
async def revise_city_plan(request: Request, plan_id: UUID, edit: EditStop):
    repository = request.app.state.city_store
    plan = repository.plan(str(plan_id), request.state.session)
    if plan is None:
        raise HTTPException(404, "Маршрут не найден.")
    if not any(visit["place"]["id"] == edit.place_id for day in plan["days"] for visit in day["visits"]):
        raise HTTPException(422, "В этом маршруте нет такой остановки.")
    excluded = list(dict.fromkeys([*plan["request"]["excluded"], edit.place_id]))
    if len(excluded) > 60:
        raise HTTPException(422, "Начните новый маршрут для дальнейших исключений.")
    if edit.action == "replace":
        catalog = request.app.state.city_catalog
        if catalog is None:
            raise HTTPException(503, "Каталог TripTailor ещё не импортирован.")
        result = await replace_city_stop(plan, edit.place_id, catalog, request.app.state.city_routing)
        if result.get("id"):
            result["thread_id"] = plan.get("thread_id", plan["id"])
            model = city_followup_model(request, plan)
            await present_stops(result, model, request.app.state.city_llm)
            repository.save(result["id"], request.state.session, result)
        return result
    payload = CityRequest.model_validate({
        **plan["request"], "excluded": excluded, "model": city_followup_model(request, plan).id,
        "start_after": plan["start_after"], "max_walk": plan["max_walk"],
    })
    return await build_city_plan(request, payload, plan.get("thread_id", plan["id"]))


def owned_city_plan(request, plan_id):
    plan = request.app.state.city_store.plan(str(plan_id), request.state.session)
    if plan is None:
        raise HTTPException(404, "Маршрут не найден.")
    return plan


def city_followup_model(request, plan):
    choices = configured_models(request)
    saved = request.app.state.city_store.city_preferences(request.state.session)
    model = choices.get(saved[0] if saved else plan["model"])
    return model if model and model.available else choices[selected_preferences(request, choices)[0]]


@router.get("/api/v1/city/plans/{plan_id}/place")
async def city_place(request: Request, plan_id: UUID, place_id: str):
    plan = owned_city_plan(request, plan_id)
    visit = next((v for day in plan["days"] for v in day["visits"] if v["place"]["id"] == place_id), None)
    if visit is None:
        raise HTTPException(404, "Остановка не найдена.")
    source = visit["place"]["guide_note"] or visit["place"]["description"]
    key = sha256(f"{place_id}\n{source}".encode()).hexdigest()
    repository = request.app.state.city_store
    guests = plan["request"]["guests"]
    if description := repository.translation(key):
        return {"description": description, "facts": place_facts(visit, guests), "translation_available": True}
    model = city_followup_model(request, plan)
    result = await full_place(visit, guests, model, request.app.state.city_llm, plan["id"])
    if result["translation_available"]:
        repository.save_translation(key, result["description"])
    return result


class ChatMessage(BaseModel):
    message: str = Field(min_length=1, max_length=600)


class ChatDecision(BaseModel):
    decision: Literal["accepted", "rejected"]


def chat_entry(entry):
    result = {key: entry[key] for key in ("id", "base_plan", "message", "reply", "decision")}
    if preview := entry.get("preview"):
        result["proposal"] = {
            "total": preview["total"], "budget": preview["request"]["budget"], "start_after": preview["start_after"],
            "walk_minutes": sum(day["walk_minutes"] for day in preview["days"]),
            "estimated_walk": any((day.get("routing") or preview["routing"]) != "osrm" for day in preview["days"]),
            "days": [{"number": day["number"], "places": [
                {"name": v.get("copy", {}).get("name") or v["place"]["name"], "starts": v["starts"]}
                for v in day["visits"]]} for day in preview["days"]],
        }
    return result


@router.get("/api/v1/city/plans/{plan_id}/chat")
def city_chat_history(request: Request, plan_id: UUID):
    plan = owned_city_plan(request, plan_id)
    repository = request.app.state.city_store
    session = request.state.session
    rows = [chat_entry(row) for row in repository.chat(session, plan.get("thread_id", plan["id"]))]
    if needs_confirmation(plan):
        rows.append(review_prompt(plan, repository.feedback_status(plan["id"], session)))
    return rows


class RouteReviewDecision(BaseModel):
    decision: Literal["confirmed", "rejected"]


@router.post("/api/v1/city/plans/{plan_id}/review")
def review_city_plan(request: Request, plan_id: UUID, payload: RouteReviewDecision):
    plan = owned_city_plan(request, plan_id)
    if not needs_confirmation(plan):
        raise HTTPException(409, "Этот маршрут не требует подтверждения.")
    repository = request.app.state.city_store
    repository.feedback(plan["id"], request.state.session, payload.decision, "")
    return review_prompt(plan, payload.decision)


@router.post("/api/v1/city/plans/{plan_id}/chat")
async def city_chat_message(request: Request, plan_id: UUID, payload: ChatMessage):
    plan = owned_city_plan(request, plan_id)
    message = payload.message.strip()
    if not message:
        raise HTTPException(422, "Напишите сообщение.")
    catalog = request.app.state.city_catalog
    if catalog is None:
        raise HTTPException(503, "Каталог TripTailor ещё не импортирован.")
    repository = request.app.state.city_store
    thread = plan.get("thread_id", plan["id"])
    recent = [{"message": row["message"], "reply": row["reply"], "decision": row["decision"]}
              for row in repository.chat(request.state.session, thread)[-6:]]
    model = city_followup_model(request, plan)
    llm = request.app.state.city_llm
    reply, preview = await chat_answer(message, plan, model, catalog, llm, request.app.state.city_routing, recent)
    if preview:
        preview["thread_id"] = thread
        await present_stops(preview, model, llm)
    entry = dict(id=str(uuid4()), base_plan=plan["id"], message=message, reply=reply, preview=preview, decision=None)
    repository.add_chat(entry["id"], request.state.session, thread, plan["id"], message, reply, preview)
    return chat_entry(entry)


@router.post("/api/v1/city/plans/{plan_id}/chat/{entry_id}")
def decide_city_chat(request: Request, plan_id: UUID, entry_id: UUID, payload: ChatDecision):
    owned_city_plan(request, plan_id)
    plan = request.app.state.city_store.decide_chat(str(entry_id), request.state.session, str(plan_id), payload.decision)
    if plan is None:
        raise HTTPException(409, "Это предложение уже обработано или относится к другой версии маршрута.")
    return {"decision": payload.decision, "plan": plan or None}


@router.get("/api/v1/city/plans/{plan_id}/log")
def city_log(request: Request, plan_id: UUID):
    repository = request.app.state.city_store
    plan = repository.plan(str(plan_id), request.state.session)
    if plan is None:
        raise HTTPException(404, "Маршрут не найден.")
    return {"steps": plan["reasoning_log"], "llm_calls": repository.calls(str(plan_id))}
