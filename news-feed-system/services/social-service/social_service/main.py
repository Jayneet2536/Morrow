import os
from contextlib import asynccontextmanager
from typing import Annotated, Literal
from uuid import UUID

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from neo4j import GraphDatabase
from neo4j.exceptions import DriverError, Neo4jError
from pydantic import AwareDatetime, BaseModel, Field, TypeAdapter, ValidationError

from shared.fanout_signal import signal_fanout
from shared.internal import internal_request, protect_browser_request, require_internal
from .graph import Graph

PUBLIC = "/api/v1/social"
INTERNAL = [Depends(require_internal)]


class Person(BaseModel):
    id: UUID
    username: str
    display_name: str | None
    avatar_url: str | None


class SearchMatch(Person):
    relationship: Literal["none", "sent", "received", "friends"]


class Connection(Person):
    created_at: AwareDatetime


class ConnectionPage(BaseModel):
    items: list[Connection]
    next_cursor: UUID | None


class FriendRequest(BaseModel):
    user_id: UUID


class RelationshipLookup(BaseModel):
    user_ids: list[UUID] = Field(max_length=100)


class Identity(BaseModel):
    user_id: UUID


profiles = TypeAdapter(list[Person])


@asynccontextmanager
async def lifespan(app: FastAPI):
    with GraphDatabase.driver(
        os.environ["NEO4J_URI"], auth=("neo4j", os.environ["NEO4J_PASSWORD"]),
        connection_timeout=3, max_transaction_retry_time=5,
    ) as driver:
        graph = Graph(driver, os.getenv("NEO4J_DATABASE", "neo4j"))
        graph.initialize()
        app.state.graph = graph
        yield


app = FastAPI(title="NewsAgent Social Service", lifespan=lifespan)


def viewer(request: Request) -> UUID:
    authorization = request.headers.get("authorization")
    cookie = request.cookies.get("newsagent_session")
    if not authorization:
        protect_browser_request(request)
    if authorization:
        headers = {"Authorization": authorization}
    elif cookie:
        headers = {"Cookie": f"newsagent_session={cookie}"}
    else:
        raise HTTPException(401, "A valid session is required")
    try:
        result = httpx.get(os.environ["AUTH_SESSION_URL"], headers=headers, timeout=3, trust_env=False)
        if result.status_code in (401, 403):
            raise HTTPException(401, "A valid session is required")
        result.raise_for_status()
        return Identity.model_validate_json(result.content).user_id
    except (httpx.HTTPError, ValidationError) as exc:
        raise HTTPException(503, "Authentication is temporarily unavailable") from exc


def get_graph(request: Request) -> Graph:
    return request.app.state.graph


def directory(method, path, **kwargs):
    try:
        response = internal_request(method, os.environ["AUTH_SERVICE_URL"], "/internal/users" + path, **kwargs)
        return profiles.validate_json(response.content)
    except (httpx.HTTPError, ValidationError) as exc:
        raise HTTPException(503, "The user directory is temporarily unavailable") from exc


def page_from(rows, limit):
    cursor = rows[limit - 1]["id"] if len(rows) > limit else None
    page = rows[:limit]
    people = directory("POST", "/profiles", json={"ids": [row["id"] for row in page]}) if page else []
    by_id = {str(person.id): person for person in people}
    return ConnectionPage(items=[Connection(**by_id[row["id"]].model_dump(), created_at=row["created_at"])
                                 for row in page if row["id"] in by_id], next_cursor=cursor)


Viewer = Annotated[UUID, Depends(viewer)]
Social = Annotated[Graph, Depends(get_graph)]
Limit = Annotated[int, Query(ge=1, le=100)]


@app.middleware("http")
async def private_responses(request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.exception_handler(Neo4jError)
@app.exception_handler(DriverError)
def graph_unavailable(_request, _error):
    return JSONResponse(status_code=503, content={"detail": "Friendships are temporarily unavailable"})


@app.get("/health")
def health(graph: Social):
    graph.read("RETURN 1")
    return {"status": "ok"}


@app.get(PUBLIC + "/people")
def search_people(user_id: Viewer, graph: Social,
                  q: Annotated[str, Query(min_length=2, max_length=30, pattern=r"^[A-Za-z0-9_]+$")]) -> list[SearchMatch]:
    people = directory("GET", "/search", params={"q": q, "exclude": str(user_id)})
    states = graph.statuses(user_id, [person.id for person in people])
    return [SearchMatch(**person.model_dump(), relationship=states.get(str(person.id), "none")) for person in people]


@app.get(PUBLIC + "/friends")
def friends(user_id: Viewer, graph: Social, after: UUID | None = None, limit: Limit = 25) -> ConnectionPage:
    return page_from(graph.accepted_friends(user_id, after, limit + 1), limit)


@app.post(PUBLIC + "/relationships")
def relationships(request: RelationshipLookup, user_id: Viewer, graph: Social) -> dict[str, str]:
    others = set(request.user_ids) - {user_id}
    states = graph.statuses(user_id, others) if others else {}
    return {str(other): states.get(str(other), "none") for other in others}


@app.get(PUBLIC + "/requests")
def requests(user_id: Viewer, graph: Social, direction: Literal["incoming", "outgoing"] = "incoming",
             after: UUID | None = None, limit: Limit = 25) -> ConnectionPage:
    return page_from(graph.requests(user_id, direction == "incoming", after, limit + 1), limit)


@app.get(PUBLIC + "/requests/count")
def request_count(user_id: Viewer, graph: Social):
    return {"count": graph.incoming_count(user_id)}


@app.post(PUBLIC + "/requests", status_code=204)
def send_request(request: FriendRequest, user_id: Viewer, graph: Social):
    if request.user_id == user_id:
        raise HTTPException(400, "Choose another user")
    if not directory("POST", "/profiles", json={"ids": [str(request.user_id)]}):
        raise HTTPException(404, "User not found")
    graph.change(user_id, request.user_id, "send")


@app.post(PUBLIC + "/requests/{sender_id}/accept", status_code=204)
def accept_request(sender_id: UUID, user_id: Viewer, graph: Social):
    graph.change(user_id, sender_id, "accept")
    signal_fanout()


@app.post(PUBLIC + "/requests/{sender_id}/ignore", status_code=204)
def ignore_request(sender_id: UUID, user_id: Viewer, graph: Social):
    graph.change(user_id, sender_id, "ignore")


@app.delete(PUBLIC + "/requests/{recipient_id}", status_code=204)
def cancel_request(recipient_id: UUID, user_id: Viewer, graph: Social):
    graph.change(user_id, recipient_id, "cancel")


@app.delete(PUBLIC + "/friends/{friend_id}", status_code=204)
def remove_friend(friend_id: UUID, user_id: Viewer, graph: Social):
    graph.change(user_id, friend_id, "remove")
    signal_fanout()


@app.get("/internal/users/{user_id}/accepted-friends", dependencies=INTERNAL)
def accepted_friends(user_id: UUID, graph: Social):
    return {"friend_ids": [friend["id"] for friend in graph.accepted_friends(user_id)]}


@app.get("/internal/relationship-events", dependencies=INTERNAL)
def events(graph: Social):
    return graph.read("""
        MATCH (e:RelationshipEvent) RETURN e.id AS id, e.first_id AS first_id, e.second_id AS second_id
        ORDER BY e.created_at, e.id LIMIT 25
        """)


@app.delete("/internal/relationship-events/{event_id}", status_code=204, dependencies=INTERNAL)
def acknowledge(event_id: UUID, graph: Social):
    graph.write(lambda tx: tx.run("MATCH (e:RelationshipEvent {id: $id}) DELETE e", id=str(event_id)).consume())
