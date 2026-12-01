from __future__ import annotations

import asyncio
import hmac
import json
import re
import secrets
from decimal import Decimal
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field, SecretStr
from starlette.concurrency import run_in_threadpool

from . import __version__
from .actions import checklist, deadline_calendar
from .config import Settings
from .connectors.github import GithubBountyConnector
from .connectors.gov24 import Gov24Connector
from .connectors.ocr import extract_redacted_text, redact_sensitive_text
from .coupons import CouponCalculationRequest, calculate_coupon
from .engine import Planner
from .llm import LlmService
from .managed import ensure_local_auth, load_managed_settings
from .models import Evidence, Opportunity, OutcomeRequest, RunRequest, StrictModel, utcnow
from .goals import GoalRequest, GoalService
from .sessions import OAUTH_COOKIE, SESSION_COOKIE, SESSION_SECONDS, check_origin, is_local_request, make_session, valid_session
from .setup import SetupManager
from .store import Store


class DiscoveryRequest(StrictModel):
    sources: list[Literal["gov24", "github"]] = Field(default_factory=lambda: ["gov24", "github"], max_length=2)
    keyword: str = Field(default="", max_length=100)
    page: int = Field(default=1, ge=1, le=100)
    per_page: int = Field(default=20, ge=1, le=100)


class AssistRequest(StrictModel):
    mode: Literal["checklist", "draft"] = "checklist"


class SetupRequest(StrictModel):
    provider_preference: Literal["auto", "openrouter_free", "ollama"] = "auto"


class Gov24ConnectionRequest(StrictModel):
    key: SecretStr = Field(min_length=8, max_length=512)


class AssessmentRequest(StrictModel):
    evidence_index: int = Field(ge=0, le=19)
    source_quote: str = Field(min_length=3, max_length=6000)
    confirmed_against_source: Literal[True]
    reward_amount: Decimal = Field(ge=0, max_digits=18, decimal_places=6)
    payout_probability: Decimal | None = Field(default=None, ge=0, le=1, max_digits=7, decimal_places=6)
    probability_reason: str = Field(default="", max_length=1000)
    upfront_cost: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=6)
    fee: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=6)
    human_minutes: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=6)
    estimated_execution_cost_krw: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=6)
    eligibility: Literal["unknown", "eligible", "ineligible"] = "unknown"
    eligibility_reason: str = Field(default="", max_length=1000)
    automation_permission: Literal["unknown", "allowed", "prohibited"] = "unknown"
    automation_reason: str = Field(default="", max_length=1000)


def create_app(settings: Settings | None = None, store: Store | None = None) -> FastAPI:
    settings = ensure_local_auth(load_managed_settings(settings or Settings()))
    store = store or Store(settings.data_dir / "zero.sqlite3")
    app = FastAPI(title="ZERO Agent", version=__version__, description="근거 기반 경제활동 준비 Agent")
    app.state.settings, app.state.store = settings, store
    app.state.llm = LlmService(settings, store)
    app.state.gov24 = Gov24Connector(settings.gov24_api_key.get_secret_value())
    app.state.github = GithubBountyConnector(settings.github_token.get_secret_value(), settings.bounty_repos)
    app.state.setup = SetupManager(settings, store)
    app.state.work_lock = asyncio.Lock()

    def refresh_runtime():
        nonlocal settings
        settings = app.state.setup.settings
        app.state.settings = settings
        if isinstance(app.state.llm, LlmService):
            app.state.llm = LlmService(settings, store, client=app.state.llm.client)
        if isinstance(app.state.gov24, Gov24Connector):
            app.state.gov24 = Gov24Connector(settings.gov24_api_key.get_secret_value(), client=app.state.gov24._client)
        if isinstance(app.state.github, GithubBountyConnector):
            app.state.github = GithubBountyConnector(settings.github_token.get_secret_value(), settings.bounty_repos,
                                                     client=app.state.github._client)

    def goal_service():
        return GoalService(settings, store, setup=app.state.setup, github=app.state.github,
                           gov24=app.state.gov24, llm=app.state.llm)

    async def authorize(request: Request, authorization: str | None = Header(default=None)):
        check_origin(request)
        expected = settings.api_auth_token.get_secret_value()
        if expected:
            received = authorization[7:] if authorization and authorization.startswith("Bearer ") else ""
            local_session = is_local_request(request) and valid_session(request.cookies.get(SESSION_COOKIE, ""), expected)
            if not local_session and not hmac.compare_digest(expected.encode(), received.encode()):
                raise HTTPException(401, "앱에 다시 연결하세요. 로컬 화면에서는 자동으로 연결됩니다.")
        elif not is_local_request(request):
            raise HTTPException(403, "로컬 접속 주소가 아닙니다. 외부 접속은 앱 인증이 필요합니다.")

    router = APIRouter(prefix="/api", dependencies=[Depends(authorize)])

    @app.exception_handler(RequestValidationError)
    async def safe_validation_error(request: Request, exc: RequestValidationError):
        # FastAPI's default 422 response echoes the invalid input, including API credentials.
        return JSONResponse(status_code=422, content={"detail": [
            {"type": error["type"], "loc": error["loc"], "msg": error["msg"]}
            for error in exc.errors()
        ]})

    def lookup(opportunity_id: str) -> Opportunity:
        value = store.get("opportunity", opportunity_id)
        if value is None:
            raise HTTPException(404, "항목을 찾을 수 없습니다.")
        return Opportunity.model_validate(value)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        if request.url.path in {"/", "/assets/app.js", "/assets/style.css"}:
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                "connect-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
            )
        return response

    @app.get("/health", tags=["system"])
    def health():
        return {"status": "ok", "version": __version__,
                "authentication_required": bool(settings.api_auth_token.get_secret_value())}

    @app.post("/api/session/local", tags=["system"])
    def local_session(request: Request):
        check_origin(request)
        if not is_local_request(request) or request.headers.get("x-zero-local") != "1":
            raise HTTPException(403, "이 컴퓨터의 ZERO 화면에서 연결하세요.")
        response = JSONResponse({"status": "connected", "mode": "local_browser"})
        secret = settings.api_auth_token.get_secret_value()
        if secret:
            response.set_cookie(SESSION_COOKIE, make_session(secret), max_age=SESSION_SECONDS,
                                httponly=True, secure=request.url.scheme == "https", samesite="strict", path="/")
        return response

    @app.get("/api/setup/openrouter/callback", include_in_schema=False)
    async def openrouter_callback(request: Request, state: str = "", code: str = ""):
        browser_nonce = request.cookies.get(OAUTH_COOKIE, "")
        if not state or not code or len(state) > 200 or len(code) > 4096 or not browser_nonce:
            raise HTTPException(400, "연결 요청이 만료되었거나 일치하지 않습니다. 앱에서 다시 연결하세요.")
        async with app.state.work_lock:
            try:
                result = await app.state.setup.complete_openrouter(state, code, browser_nonce)
                refresh_runtime()
                connected = result.get("status") == "ready"
            except ValueError:
                connected = False
        response = RedirectResponse("/?connection=" + ("connected" if connected else "pending"), status_code=303)
        response.delete_cookie(OAUTH_COOKIE, path="/api/setup/openrouter/callback")
        return response

    @router.get("/setup/status", tags=["onboarding"])
    def setup_status():
        return app.state.setup.status()

    @router.post("/setup/prepare", tags=["onboarding"])
    async def prepare_setup(request: SetupRequest):
        async with app.state.work_lock:
            result = await app.state.setup.prepare(request.provider_preference)
            refresh_runtime()
            return result

    @router.post("/setup/openrouter/start", tags=["onboarding"])
    def start_openrouter(request: Request):
        browser_nonce = secrets.token_urlsafe(32)
        try:
            result = app.state.setup.begin_openrouter(str(request.base_url).rstrip("/"), browser_nonce)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        response = JSONResponse(result)
        response.set_cookie(OAUTH_COOKIE, browser_nonce, max_age=600, httponly=True,
                            secure=request.url.scheme == "https", samesite="lax",
                            path="/api/setup/openrouter/callback")
        return response

    @router.post("/setup/gov24", tags=["onboarding"])
    async def connect_gov24(request: Gov24ConnectionRequest):
        async with app.state.work_lock:
            try:
                result = await app.state.setup.connect_gov24(request.key.get_secret_value())
            except ValueError as exc:
                raise HTTPException(422, "인증키 형식을 확인하세요. 공백 없이 발급받은 키를 연결하세요.") from exc
            refresh_runtime()
            return result

    @router.get("/goals", tags=["execution"])
    def goals():
        return goal_service().list()

    @router.post("/goals", tags=["execution"], status_code=201)
    async def start_goal(request: GoalRequest):
        async with app.state.work_lock:
            try:
                result = await goal_service().run(request)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            finally:
                refresh_runtime()
            return result

    @router.get("/goals/{goal_id}", tags=["execution"])
    def get_goal(goal_id: str):
        result = goal_service().get(goal_id)
        if result is None:
            raise HTTPException(404, "요청한 작업을 찾을 수 없습니다.")
        return result

    @router.post("/goals/{goal_id}/resume", tags=["execution"])
    async def resume_goal(goal_id: str):
        get_goal(goal_id)
        async with app.state.work_lock:
            try:
                result = await goal_service().resume(goal_id)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            finally:
                refresh_runtime()
            return result

    @router.get("/artifacts/{artifact_id}", tags=["execution"])
    def get_artifact(artifact_id: str):
        result = store.get("artifact", artifact_id)
        if result is None:
            raise HTTPException(404, "준비한 결과물을 찾을 수 없습니다.")
        return result

    @router.get("/status", tags=["system"])
    def status():
        return {**settings.public_status(), "version": __version__, "timestamp": utcnow().isoformat()}

    @router.get("/opportunities", tags=["opportunities"])
    def opportunities():
        return store.opportunities()

    @router.post("/opportunities", tags=["opportunities"], status_code=201)
    def add_opportunity(value: Opportunity):
        # A caller cannot turn self-entered text into authenticated official API evidence.
        value.id = uuid4().hex
        value.source, value.source_id = "manual", value.id
        value.reward_basis = "user_reported" if value.reward_amount is not None else "unknown"
        value.title = redact_sensitive_text(value.title)[0]
        value.summary = redact_sensitive_text(value.summary)[0]
        value.metadata = {"origin": "user_input", "financial_facts_verified_by_service": False}
        value.evidence = [Evidence(url=e.url, title=redact_sensitive_text(e.title)[0],
                                   excerpt=redact_sensitive_text(e.excerpt)[0], source_kind="user_provided")
                          for e in value.evidence]
        if not value.evidence and value.summary:
            value.evidence = [Evidence(url=value.source_url, title=value.title, excerpt=value.summary)]
        return store.upsert_opportunity(value)

    @router.get("/opportunities/{opportunity_id}", tags=["opportunities"])
    def get_opportunity(opportunity_id: str):
        return lookup(opportunity_id)

    @router.post("/opportunities/{opportunity_id}/assessment", tags=["opportunities"])
    def assess_opportunity(opportunity_id: str, request: AssessmentRequest):
        opportunity = lookup(opportunity_id)
        if request.evidence_index >= len(opportunity.evidence):
            raise HTTPException(422, "선택한 원문 증빙이 없습니다.")
        source = opportunity.evidence[request.evidence_index]
        if request.source_quote not in source.excerpt:
            raise HTTPException(422, "인용문은 저장된 원문에 그대로 존재해야 합니다.")
        numbers = set()
        for number, scale in re.findall(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(만|천|억)?", request.source_quote.replace(",", "")):
            numbers.add(Decimal(number) * {"": 1, "천": 1000, "만": 10000, "억": 100000000}[scale])
        if request.reward_amount not in numbers:
            raise HTTPException(422, "입력한 금액을 인용문에서 확인할 수 없습니다. 명시된 금액과 단위를 확인하세요.")
        if request.payout_probability is not None and len(request.probability_reason.strip()) < 8:
            raise HTTPException(422, "지급 확률의 근거를 적으세요. 모르면 확률을 비워두세요.")
        if request.eligibility != "unknown" and not request.eligibility_reason.strip():
            raise HTTPException(422, "자격 판단 근거가 필요합니다.")
        if request.automation_permission != "unknown" and not request.automation_reason.strip():
            raise HTTPException(422, "자동화 허용·금지 판단 근거가 필요합니다.")
        updates = request.model_dump(exclude={"evidence_index", "source_quote", "confirmed_against_source",
                                             "probability_reason", "eligibility_reason", "automation_reason"})
        updates.update({"reward_basis": "source_stated", "updated_at": utcnow(),
                        "eligibility_reasons": [redact_sensitive_text(request.eligibility_reason)[0]] if request.eligibility_reason else [],
                        "metadata": {**opportunity.metadata, "human_assessment": {
                            "confirmed_by": "user", "source_authenticity": "not_independently_verified",
                            "quote": redact_sensitive_text(request.source_quote)[0],
                            "probability_reason": redact_sensitive_text(request.probability_reason)[0],
                            "automation_reason": redact_sensitive_text(request.automation_reason)[0],
                            "assessed_at": utcnow().isoformat(),
                        }}})
        updated = Opportunity.model_validate({**opportunity.model_dump(), **updates})
        store.upsert_opportunity(updated)
        store.put("assessment", uuid4().hex, {"opportunity_id": opportunity_id,
                                             "assessment": updated.metadata["human_assessment"]})
        return updated

    @router.post("/discover", tags=["opportunities"])
    async def discover(request: DiscoveryRequest):
        connectors = {"gov24": app.state.gov24, "github": app.state.github}
        results = await asyncio.gather(*[
            connectors[source].fetch(request.keyword, request.page, request.per_page)
            for source in dict.fromkeys(request.sources)
        ])
        for result in results:
            if result.status == "ok":
                result.opportunities = [store.upsert_opportunity(item) for item in result.opportunities]
        report = {"id": uuid4().hex, "results": [r.model_dump(mode="json") for r in results],
                  "created_at": utcnow().isoformat()}
        store.put("discovery", report["id"], report)
        return report

    @router.post("/runs", tags=["planning"], status_code=201)
    async def create_run(request: RunRequest):
        all_items = store.opportunities()
        if request.opportunity_ids:
            indexed = {item.id: item for item in all_items}
            if any(key not in indexed for key in request.opportunity_ids):
                raise HTTPException(404, "선택한 항목 중 존재하지 않는 항목이 있습니다.")
            all_items = [indexed[key] for key in dict.fromkeys(request.opportunity_ids)]
        if not all_items:
            raise HTTPException(400, "공식 API에서 데이터를 가져오거나 실제 공고를 먼저 등록하세요.")
        result = await run_in_threadpool(Planner(settings.usd_krw).run, all_items, request)
        store.save_run(result)
        return result

    @router.get("/runs", tags=["planning"])
    def runs():
        return store.list("run", 50)

    @router.get("/runs/{run_id}", tags=["planning"])
    def get_run(run_id: str):
        result = store.get("run", run_id)
        if result is None:
            raise HTTPException(404, "실행 기록을 찾을 수 없습니다.")
        return result

    @router.get("/runs/{run_id}/events", tags=["planning"])
    async def run_events(run_id: str):
        result = get_run(run_id)
        async def replay():
            for index, event in enumerate(result["events"]):
                yield f"id: {index}\nevent: stage\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
            yield 'event: done\ndata: {"mode":"recorded_event_replay"}\n\n'
        return StreamingResponse(replay(), media_type="text/event-stream")

    @router.post("/opportunities/{opportunity_id}/checklist", tags=["preparation"])
    def prepare_checklist(opportunity_id: str):
        opportunity = lookup(opportunity_id)
        result = {"id": uuid4().hex, "opportunity_id": opportunity.id, "kind": "checklist",
                  "status": "prepared", "external_action_performed": False,
                  "content": checklist(opportunity), "created_at": utcnow().isoformat()}
        store.put("artifact", result["id"], result)
        return result

    @router.get("/opportunities/{opportunity_id}/deadline.ics", tags=["preparation"])
    def export_calendar(opportunity_id: str):
        try:
            value = deadline_calendar(lookup(opportunity_id))
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return Response(value, media_type="text/calendar; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="zero-deadline.ics"'})

    @router.post("/opportunities/{opportunity_id}/assist", tags=["preparation"])
    async def assist(opportunity_id: str, request: AssistRequest):
        result = await app.state.llm.assist(lookup(opportunity_id), request.mode)
        result["opportunity_id"] = opportunity_id
        result["external_action_performed"] = False
        result["id"] = uuid4().hex
        store.put("artifact", result["id"], result)
        return result

    @router.post("/coupons/calculate", tags=["preparation"])
    def coupon_calculate(request: CouponCalculationRequest):
        return calculate_coupon(request)

    @router.post("/documents/ocr", tags=["preparation"])
    async def ocr(file: UploadFile = File(...)):
        raw = await file.read(5 * 1024 * 1024 + 1)
        await file.close()
        if len(raw) > 5 * 1024 * 1024:
            raise HTTPException(413, "이미지는 5MB 이하로 준비하세요.")
        result = await run_in_threadpool(extract_redacted_text, raw, settings.ocr_language)
        return result

    @router.post("/outcomes", tags=["outcomes"], status_code=201)
    def record_outcome(request: OutcomeRequest):
        lookup(request.opportunity_id)
        request.evidence_note = redact_sensitive_text(request.evidence_note)[0]
        try:
            return store.record_outcome(request)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.get("/outcomes", tags=["outcomes"])
    def outcomes():
        return store.outcomes()

    @router.get("/dashboard", tags=["system"])
    def dashboard():
        totals = {}
        for item in store.outcomes():
            value = item["request"]
            totals[value["currency"]] = totals.get(value["currency"], Decimal("0")) + Decimal(value["amount"])
        costs = store.cost_summary()
        return {"opportunity_count": len(store.opportunities()), "run_count": len(store.list("run")),
                "reported_outcomes_by_currency": {key: str(value) for key, value in totals.items()},
                "outcome_verification": "user_reported", "costs": costs,
                "reported_net_krw": str(totals.get("KRW", Decimal("0")) - Decimal(costs["measured_cost_krw"]))
                if not costs["unknown_cost_calls"] else None,
                "net_scope": "recorded KRW outcomes minus recorded LLM costs; excludes all external costs"}

    app.include_router(router)
    web_dir = Path(__file__).parent / "web"
    app.mount("/assets", StaticFiles(directory=web_dir), name="assets")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(web_dir / "index.html")

    return app
