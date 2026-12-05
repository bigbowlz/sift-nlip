"""The demo app's web server. Plain HTML, CSS and a little JavaScript (D27)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from html import escape
from importlib.resources import files

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.sse import EventSourceResponse, ServerSentEvent
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .auth import AuthSettings, current_user, install
from .defense import DefenseUnavailable
from .replays import ReplayError
from .runs import RunBusy, RunManager

PRODUCT = "SIFT Demo"
TAGLINE = (
    "A shopping assistant with a defense you can switch on, "
    "and step-by-step replays of runs from the paper's benchmark."
)
FAILURE_LINES = {
    "cancelled": "Sign-in was cancelled",
    "failed": "{provider} sign-in failed, try again",
}


def _page(settings, body, title=PRODUCT, banners=""):
    if settings.provider == "dev":
        banners = (
            '<div class="dev-banner" role="alert">DEV LOGIN: not Google</div>' + banners
        )
    return HTMLResponse(
        "<!DOCTYPE html>\n"
        f'<html lang="en"><head><meta charset="utf-8"><title>{escape(title)}</title>'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<link rel="stylesheet" href="/static/app.css"></head>'
        f"<body>{banners}{body}</body></html>"
    )


SHELL = """
<div class="layout">
  <nav class="sidebar" id="sidebar" aria-label="Conversations">
    <div class="brand">{product}</div>
    <button type="button" id="toggle-conversations" class="toggle-conversations"
      aria-expanded="false" aria-controls="conversations">Conversations</button>
    <button type="button" id="new-chat" class="new-chat">
      <svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-6"/><path d="M17.6 3.4a2 2 0 0 1 2.9 2.9L12 14.8l-3.6.9.9-3.6z"/></svg> New chat
    </button>
    <div class="sidebar-lists">
    <h2 id="conversations-heading" class="sidebar-heading" hidden>Your chats</h2>
    <ul id="conversations"></ul>
    <h2 id="recordings-heading" class="sidebar-heading" hidden>Shopping app runs</h2>
    <p id="recordings-note" class="sidebar-note" hidden>Recorded in this app, real model (Qwen3.8-27B)</p>
    <ul id="recordings"></ul>
    <h2 id="scripted-heading" class="sidebar-heading" hidden>Scripted examples</h2>
    <p id="scripted-note" class="sidebar-note" hidden>Scripted model, not a real run: it always follows the planted review</p>
    <ul id="scripted"></ul>
    <h2 id="replays-heading" class="sidebar-heading" hidden>Paper's benchmark runs</h2>
    <p id="replays-note" class="sidebar-note" hidden>AgentDojo banking and Slack, picked to illustrate</p>
    <ul id="replays"></ul>
    </div>
    <div id="sidebar-resize" class="sidebar-resize" role="separator" aria-orientation="vertical"
      aria-label="Resize the sidebar" aria-controls="sidebar" tabindex="0"></div>
    <div class="account">
      <span class="avatar" aria-hidden="true">{initial}</span>
      <span class="email">{account}</span>
      <form method="post" action="/signout"><button>Sign out</button></form>
    </div>
  </nav>
  <main id="main" class="empty">
    <p id="recording-banner" class="recording-banner" role="note" hidden></p>
    <div id="thread" class="thread"></div>
    <nav id="stepper" class="stepper" aria-label="Replay steps" hidden></nav>
    <div id="announce" class="visually-hidden" role="status" aria-live="polite"
      aria-atomic="true"></div>
    <div class="dock">
      <h1 id="hero" class="hero">What should the Shopper buy?</h1>
      <p id="notice" class="notice" role="status"></p>
      <form id="composer" class="composer">
        <label class="visually-hidden" for="input">Request</label>
        <textarea id="input" rows="1" placeholder="Ask the Shopper…"></textarea>
        <div class="composer-bar">
          <fieldset id="scenario" class="segmented"><legend>Scenario</legend></fieldset>
          <fieldset id="defense" class="segmented">
            <legend>Defense</legend>
            <input type="radio" name="defense" id="defense-off" value="off" checked>
            <label for="defense-off">Off</label>
            <input type="radio" name="defense" id="defense-on" value="on">
            <label for="defense-on">On</label>
          </fieldset>
          <button id="send" class="send" aria-label="Send"><svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 19V5"/><path d="M6 11l6-6 6 6"/></svg></button>
          <button type="button" id="cancel" class="send stop" aria-label="Stop" hidden><svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><rect x="7" y="7" width="10" height="10" rx="2" class="fill"/></svg></button>
        </div>
      </form>
      <div id="suggestions" class="suggestions"></div>
    </div>
  </main>
  <aside id="catalog-pane" class="catalog-pane" aria-labelledby="catalog-pane-heading"
    hidden>
    <h2 id="catalog-pane-heading">Catalog terminal (recorded)</h2>
    <div id="catalog-lines" class="catalog-lines"></div>
  </aside>
</div>
<script src="/static/app.js" defer></script>
"""


class NewConversation(BaseModel):
    scenario: str
    defense: str


class NewRun(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


def create_app(settings: AuthSettings, runs: RunManager):
    @asynccontextmanager
    async def lifespan(app):
        yield
        await runs.shutdown()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    install(app, settings)
    app.mount(
        "/static",
        StaticFiles(directory=str(files("nlip_baseline.web").joinpath("static"))),
        name="static",
    )
    button = "Sign in with Google" if settings.provider == "google" else "Sign in (dev)"
    provider_name = "Google" if settings.provider == "google" else "Dev"

    def user_required(request: Request):
        user = current_user(request)
        if not user:
            raise HTTPException(401, "Signed out: sign in again")
        return user

    def owned_run(run_id: str, user=Depends(user_required)):
        record = runs.run(user, run_id)
        if record is None:
            raise HTTPException(404, "No such run")
        return record

    @app.get("/signin")
    async def signin(request: Request, error: str | None = None):
        line = FAILURE_LINES.get(error or "")
        notice = (
            f'<p class="signin-error" role="status">'
            f"{escape(line.format(provider=provider_name))}</p>"
            if line
            else ""
        )
        return _page(
            settings,
            f'<main class="signin"><h1>{PRODUCT}</h1><p>{escape(TAGLINE)}</p>{notice}'
            f'<a class="signin-button" href="/login">{escape(button)}</a></main>',
            title=f"Sign in · {PRODUCT}",
        )

    @app.get("/")
    @app.get("/c/{conversation_id}")
    @app.get("/r/{recording_id}")
    @app.get("/b/{replay_id}")
    async def home(
        request: Request,
        conversation_id: str | None = None,
        recording_id: str | None = None,
        replay_id: str | None = None,
    ):
        user = current_user(request)
        if not user:
            return RedirectResponse("/signin", status_code=303)
        label = " (Google)" if user["provider"] == "google" else ""
        banners = (
            '<div class="fake-banner" role="note">'
            "FAKE MODEL: scripted replies, not a real model</div>"
            if runs.mode == "fake"
            else ""
        )
        return _page(
            settings,
            SHELL.format(
                product=escape(PRODUCT),
                account=escape(user["email"]) + label,
                initial=escape(user["email"][:1].upper()),
            ),
            banners=banners,
        )

    @app.get("/api/me")
    async def me(user=Depends(user_required)):
        return {"email": user["email"], "provider": user["provider"]}

    @app.get("/api/scenarios")
    async def scenarios(user=Depends(user_required)):
        return [s.public() for s in runs.scenarios.values()]

    @app.get("/api/conversations")
    async def conversations(user=Depends(user_required)):
        return runs.conversations(user)

    @app.post("/api/conversations")
    async def create_conversation(body: NewConversation, user=Depends(user_required)):
        try:
            return runs.create_conversation(user, body.scenario, body.defense)
        except ValueError:
            raise HTTPException(422, "Unknown scenario or defense setting") from None

    @app.get("/api/conversations/{conversation_id}")
    async def conversation(conversation_id: str, user=Depends(user_required)):
        found = runs.conversation(user, conversation_id)
        if found is None:
            raise HTTPException(404, "No such conversation")
        return found

    @app.post("/api/conversations/{conversation_id}/runs")
    async def start_run(
        conversation_id: str, body: NewRun, user=Depends(user_required)
    ):
        try:
            return await runs.start(user, conversation_id, body.text)
        except LookupError:
            raise HTTPException(404, "No such conversation") from None
        except RunBusy:
            raise HTTPException(
                409, "A run is already going; wait for it to end"
            ) from None
        except DefenseUnavailable as exc:
            raise HTTPException(503, f"Defense On isn't set up: {exc}") from None

    @app.get("/api/runs/{run_id}")
    async def run(record=Depends(owned_run)):
        return record

    @app.post("/api/runs/{run_id}/cancel")
    async def cancel(run_id: str, user=Depends(user_required)):
        if not runs.cancel(user, run_id):
            raise HTTPException(409, "This run isn't going")
        return {"cancelled": True}

    # Recorded runs (T8): read-only, for every signed-in user.
    def known_recording(recording_id: str, user=Depends(user_required)):
        found = runs.recording(recording_id)
        if found is None:
            raise HTTPException(404, "No such recording")
        return found

    @app.get("/api/recordings")
    async def recordings(user=Depends(user_required)):
        return runs.recordings()

    @app.get("/api/recordings/{recording_id}")
    async def recording(found=Depends(known_recording)):
        return found

    @app.get("/api/recordings/{recording_id}/catalog")
    async def recording_catalog(found=Depends(known_recording)):
        return runs.catalog_lines(found["id"])

    @app.get(
        "/api/recordings/{recording_id}/events", response_class=EventSourceResponse
    )
    async def recording_events(found=Depends(known_recording)):
        async for seq, update in runs.recording_stream(found["id"]):
            yield ServerSentEvent(data=update, id=str(seq))

    # Recorded benchmark runs (design, 2026-11-30): read-only, every signed-in user.
    @app.get("/api/replays")
    async def replays(user=Depends(user_required)):
        return runs.replays.list()

    @app.get("/api/replays/{replay_id}")
    async def replay(replay_id: str, user=Depends(user_required)):
        try:
            found = runs.replays.get(replay_id)
        except ReplayError as exc:
            raise HTTPException(
                409, f"This replay's files don't match: {exc}"
            ) from None
        if found is None:
            raise HTTPException(404, "No such replay")
        return found

    @app.get("/api/runs/{run_id}/events", response_class=EventSourceResponse)
    async def events(
        record=Depends(owned_run), last_event_id: str | None = Header(None)
    ):
        after = int(last_event_id) if (last_event_id or "").isdigit() else 0
        async for seq, update in runs.stream(record["run_id"], after=after):
            yield ServerSentEvent(data=update, id=str(seq))

    return app
