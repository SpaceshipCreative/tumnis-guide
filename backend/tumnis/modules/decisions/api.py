"""decisions public functions and DTOs; the only file other modules may import.

P1-01: the typed answers every decisions provider returns, the decisions slot's provider
config (primary, fallback, pinned model and the credential sealed with the workspace data
key), and `ask_raw`, a bare call to one provider for a built request.

P1-02: `decide`, the one function every decision caller goes through. It routes a typed
answer to an outcome (applied, review, deterministic or approval required), falls back to
vLLM with a stricter threshold, honours the per-project local decisions only switch,
caches provider answers for 24 hours, waits on the Jev limiter before each Jev call, and
logs every decision (typed answers, never the inputs) with a `decision.made` event.
`put_threshold` sets a point's threshold; `record_outcome` stores what the human did.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Annotated, Any, Final, Literal, Self
from uuid import UUID

import structlog
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    TypeAdapter,
    model_validator,
)
from sqlalchemy import insert, null, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from tumnis.core import audit, tenancy
from tumnis.core.adapters.errors import AdapterError
from tumnis.core.adapters.registry import current_mode, resolve
from tumnis.core.cache import CacheKey, CacheSpec, invalidate_on_commit, register_cache
from tumnis.core.clock import Clock, SystemClock
from tumnis.core.errors import ProblemError
from tumnis.core.net import NetPolicy
from tumnis.core.outbox import emit
from tumnis.core.settings_store import (
    SettingSection,
    get_setting,
    open_for_workspace,
    register_section,
    seal_for_workspace,
)
from tumnis.core.tenancy import WorkspaceContext, session_for, tenant_session
from tumnis.modules.decisions import generation_config
from tumnis.modules.decisions.adapters.port import (
    ChoiceAnswer,
    DecisionsProvider,
    GenerationProvider,
    NoulAnswer,
    ProviderName,
    ProviderResponse,
    ScoreAnswer,
    TypedAnswer,
)
from tumnis.modules.decisions.catalog import (
    CATALOGUE,
    MAX_DUPLICATE_CANDIDATES,
    DecisionPoint,
    DecisionRequestTooLarge,
    OutboundRequest,
    QuestionSpec,
    build_request,
    input_hash,
)
from tumnis.modules.decisions.embeddings_slot import (
    EMBEDDINGS_SECTION,
    EmbedderInfo,
    Embedders,
    EmbeddingsWorkspaceSettings,
    EmbedResult,
    configure_embeddings,
    embed,
    embedders_for,
    hosted_embeddings_state,
    query_timeout_s,
    use_embedders,
)
from tumnis.modules.decisions.eval import (
    Evaluation,
    InvalidSet,
    dump_set,
    evaluate,
    load_set,
    set_sha256,
)
from tumnis.modules.decisions.limiter import credential_fingerprint, limiter_for
from tumnis.modules.decisions.models import DecisionEval, DecisionLog, ThresholdHistory
from tumnis.modules.decisions.models import ProviderConfig as ProviderConfigRow
from tumnis.modules.decisions.models import Threshold as ThresholdRow
from tumnis.modules.decisions.payloads import (
    DecisionMadeV1,
    DecisionUnavailablePayload,
    DecisionValueEdit,
)
from tumnis.modules.decisions.questions import approval_need as _approval_need
from tumnis.modules.decisions.questions import nudge_warranted as _nudge_warranted
from tumnis.modules.decisions.questions.approval_need import ApprovalNeed
from tumnis.modules.decisions.questions.nudge_warranted import NudgeWarranted
from tumnis.modules.decisions.rules import (
    DEFAULT_THRESHOLDS,
    MIN_LABELED,
    DecisionLogRow,
    HumanDecision,
    LabeledDecision,
    Metrics,
    Route,
    SpeechRoute,
    SweepRow,
    Threshold,
    VoiceSettings,
    answer_text,
    confidence_bar,
    effective_threshold,
    is_pinned_model,
    label_outcome,
    low_route,
    main_answer,
    option_key,
    route,
    speech_route,
    value_text,
)
from tumnis.modules.decisions.speech_slot import (
    CLIP_TTL_MIN,
    MAX_SPOKEN_CHARS,
    SPEECH_LIVE_ENTITY,
    TTS_TIMEOUT_S,
    VOICE_SECTION,
    Clip,
    ClipAudio,
    clip_ids,
    configure_speech,
    get_clip,
    hosted_speech_state,
    speak,
    use_speech,
    voice_settings,
)
from tumnis.modules.integrations import api as integrations
from tumnis.modules.projects import api as projects
from tumnis.modules.search import api as search
from tumnis.modules.tasks import api as tasks
from tumnis.settings import GenerationSettings

__all__ = [
    "CLIP_TTL_MIN",
    "EMBEDDINGS_SECTION",
    "MAX_SPOKEN_CHARS",
    "SPEECH_LIVE_ENTITY",
    "TTS_TIMEOUT_S",
    "VOICE_SECTION",
    "ApprovalNeed",
    "CalibrationOut",
    "CalibrationPoint",
    "ChoiceAnswer",
    "Clip",
    "ClipAudio",
    "Decision",
    "DecisionPoint",
    "DecisionsProvider",
    "EmbedResult",
    "EmbedderInfo",
    "Embedders",
    "EmbeddingsWorkspaceSettings",
    "Evaluation",
    "InvalidSet",
    "JevSettings",
    "LabeledDecision",
    "Metrics",
    "NoulAnswer",
    "NudgeWarranted",
    "ProviderConfig",
    "ProviderConfigIn",
    "ProviderResponse",
    "Providers",
    "Route",
    "ScoreAnswer",
    "Slot",
    "SpeechRoute",
    "SubjectRef",
    "SweepRow",
    "Threshold",
    "ThresholdEdit",
    "ThresholdIn",
    "ThresholdOut",
    "TriageSettings",
    "TypedAnswer",
    "VllmSettings",
    "VoiceSettings",
    "ask_approval_need",
    "ask_nudge_warranted",
    "ask_raw",
    "assess_blocking_impact",
    "calibration",
    "clip_ids",
    "configure_embeddings",
    "configure_generation",
    "configure_net_policy",
    "configure_speech",
    "decide",
    "dump_set",
    "edit_threshold",
    "embed",
    "embedders_for",
    "evaluate",
    "get_clip",
    "get_provider_config",
    "hosted_embeddings_state",
    "hosted_speech_state",
    "labeled_decisions",
    "load_set",
    "put_provider_config",
    "put_threshold",
    "query_timeout_s",
    "record_outcome",
    "set_sha256",
    "speak",
    "speech_route",
    "store_evaluations",
    "thresholds_in_force",
    "use_embedders",
    "use_providers",
    "use_speech",
    "voice_settings",
]

_log = structlog.get_logger(__name__)

Slot = Literal["decisions", "generation", "speech", "embeddings"]
# Slots whose hosted provider key lives on the server only (hosted-keys.env, decisions 75, 90):
# `SPEECH__HOSTED_API_KEY`, `EMBEDDINGS__HOSTED_API_KEY`. Never sealed into provider_configs.
ENV_KEY_SLOTS: Final = frozenset({"speech", "embeddings"})
PINNED_JEV_DEFAULT: Final = "jev-1.13.0"  # plan default; the row's model_version wins


def credential_aad(workspace_id: UUID, slot: str) -> bytes:
    """Binds a sealed credential to its workspace and slot: a blob copied elsewhere fails."""
    return f"tumnis:provider_config:v1:{workspace_id}:{slot}".encode()


class ProviderConfigIn(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    slot: Slot
    primary: ProviderName
    fallback: ProviderName | None = None
    model_version: str
    api_key: SecretStr | None = None

    @model_validator(mode="after")
    def _pinned(self) -> Self:
        if self.primary == "jev" and not is_pinned_model(self.model_version):
            raise ValueError(
                f"model_version must be a pinned versioned id, not {self.model_version!r}"
            )
        if self.slot in ENV_KEY_SLOTS and self.api_key is not None:
            raise ValueError(
                f"the {self.slot} slot's key lives in hosted-keys.env, not in the database"
            )
        return self


class ProviderConfig(ProviderConfigIn):
    version: int


_UPSERT: Final = text(
    """
    INSERT INTO provider_configs (slot, "primary", fallback, model_version, credentials_enc)
    VALUES (:slot, :primary, :fallback, :model_version, :credentials_enc)
    ON CONFLICT (workspace_id, slot)
    DO UPDATE SET "primary" = EXCLUDED."primary", fallback = EXCLUDED.fallback,
                  model_version = EXCLUDED.model_version,
                  credentials_enc = EXCLUDED.credentials_enc,
                  deleted_at = NULL,
                  version = provider_configs.version + 1
    RETURNING version
    """
)


async def put_provider_config(
    ctx: WorkspaceContext, config: ProviderConfigIn, *, session: AsyncSession | None = None
) -> int:
    """Store the slot's config (replacing any), sealing the key; returns the row version.
    A new pinned model for the decisions slot carries every point's threshold over to it,
    flagged `needs_recheck`, and clears the cached answers (P1-02, FR-11.5)."""
    async with session_for(ctx, session) as s:
        previous = None
        if config.slot == "decisions":
            previous = await s.scalar(
                select(ProviderConfigRow.model_version).where(
                    ProviderConfigRow.slot == "decisions", ProviderConfigRow.deleted_at.is_(None)
                )
            )
        sealed = None
        if config.api_key is not None:
            _, sealed = await seal_for_workspace(
                s,
                ctx.workspace_id,
                config.api_key.get_secret_value().encode(),
                aad=credential_aad(ctx.workspace_id, config.slot),
            )
        params = config.model_dump(include={"slot", "primary", "fallback", "model_version"})
        written = await s.execute(_UPSERT, {**params, "credentials_enc": sealed})
        version = int(written.scalar_one())
        if previous is not None and previous != config.model_version:
            await _carry_thresholds(s, ctx.workspace_id, previous, config.model_version)
        return version


async def get_provider_config(
    ctx: WorkspaceContext, slot: Slot, *, session: AsyncSession | None = None
) -> ProviderConfig | None:
    """The slot's config with its key opened, or None when the slot is not configured."""
    t = ProviderConfigRow
    async with session_for(ctx, session) as s:
        row = (
            await s.execute(select(t).where(t.slot == slot, t.deleted_at.is_(None)))
        ).scalar_one_or_none()
        if row is None:
            return None
        api_key = None
        if row.credentials_enc is not None:
            opened = await open_for_workspace(
                s,
                ctx.workspace_id,
                bytes(row.credentials_enc),
                aad=credential_aad(ctx.workspace_id, slot),
            )
            api_key = SecretStr(opened.decode())
        return ProviderConfig.model_validate(
            {
                "slot": row.slot,
                "primary": row.primary,
                "fallback": row.fallback,
                "model_version": row.model_version,
                "api_key": api_key,
                "version": row.version,
            }
        )


async def ask_raw(
    provider: DecisionsProvider,
    point: DecisionPoint,
    inputs: Mapping[str, Any],
    *,
    model: str,
    timeout_ms: int | None = None,
) -> ProviderResponse:
    """Build the whitelisted request for `point` (MissingDecisionInput,
    DecisionRequestTooLarge before any call) and ask `provider` with the pinned `model`.
    No routing, logging of the decision, caching or rate limiting: `decide` (P1-02) adds
    them around its own call."""
    req = build_request(point, inputs)
    timeout = CATALOGUE[point].timeout_ms if timeout_ms is None else timeout_ms
    return await provider.ask(req, model=model, timeout_ms=timeout)


def configure_generation(
    settings: GenerationSettings,
    *,
    net_policy: NetPolicy | None = None,
    provider: GenerationProvider | None = None,
) -> None:
    """Set the Generation slot's endpoint and timeouts for this process (P1-03): the worker
    calls it once at start; tests pass a `provider` (a fake). Only `generation_api` asks
    the slot; nothing here generates text."""
    generation_config.configure(settings, net_policy=net_policy, provider=provider)


# --- decide (P1-02) ------------------------------------------------------------------------


class SubjectRef(BaseModel):
    """What a decision is about."""

    model_config = ConfigDict(frozen=True)

    type: Literal["task", "message", "note", "review_item", "focus_session", "run", "proposal"]
    id: UUID


DecisionProvider = Literal["jev", "vllm", "fake", "none"]
FallbackReason = Literal["primary_failed", "local_only"]


class Decision(BaseModel):
    decision_id: UUID
    point: DecisionPoint
    route: Route
    value: Any | None
    answers: dict[str, TypedAnswer]
    provider: DecisionProvider
    fallback: bool
    fallback_reason: FallbackReason | None
    model_version: str | None
    cached: bool
    threshold: Threshold


@dataclass(frozen=True)
class Providers:
    """The provider chain `decide` asks: the primary (Jev) and the vLLM fallback."""

    jev: DecisionsProvider | None = None
    vllm: DecisionsProvider | None = None


class JevSettings(BaseModel):
    """Workspace setting `decisions.jev`: the request limit per 60 s (FR-11.9)."""

    rpm: int = 1_200


DEFAULT_VLLM_MODEL: Final = "vllm-local"

ReservedJudgment = Annotated[str, StringConstraints(min_length=1, max_length=120)]


class TriageSettings(BaseModel):
    """Workspace setting `triage` (P1-07): `reserved_judgments`, the short list of calls
    the user keeps for themselves (for example pricing, hiring); the quick-add label sends
    it to Jev so such tasks come back Human. Empty by default."""

    reserved_judgments: Annotated[list[ReservedJudgment], Field(max_length=10)] = []


TRIAGE_SECTION: Final = "triage"
register_section(SettingSection(TRIAGE_SECTION, TriageSettings))


class VllmSettings(BaseModel):
    """Workspace setting `decisions.vllm`: where the fallback runs and the model it serves.
    Without a `base_url` the real fallback is not built (a fake always is)."""

    base_url: str | None = None
    model: str = DEFAULT_VLLM_MODEL


DECISIONS_CACHE: Final = register_cache(
    CacheSpec(
        "decisions",
        "workspace",
        86_400,  # Caching NFR: 24 hours
        ("put_threshold", "put_provider_config (decisions model_version)"),
    )
)

DECISION_UNAVAILABLE: Final = tasks.ReviewKindSpec(
    kind="decision_unavailable",
    owner_module="decisions",
    payload_schema=DecisionUnavailablePayload,
    actions=("accept", "edit", "reject", "snooze"),  # accept asks again, edit sets by hand
    impact_scope="task",
    action_payloads=MappingProxyType({"edit": DecisionValueEdit}),  # P1-13
)
tasks.register_review_kind(DECISION_UNAVAILABLE)


def _context() -> WorkspaceContext:
    ctx = tenancy.current()
    if ctx is None:
        raise RuntimeError("decisions api called outside a workspace context")
    return ctx


def _tag(workspace_id: UUID, point: str) -> str:
    """Every cached answer of one point in one workspace."""
    return f"ws:{workspace_id}:decisions:{point}"


# --- Thresholds ------------------------------------------------------------------------------

_THRESHOLD_KEY: Final = ("workspace_id", "decision_point", "model_version")


async def _pinned_model(ctx: WorkspaceContext, s: AsyncSession) -> str:
    config = await get_provider_config(ctx, "decisions", session=s)
    return PINNED_JEV_DEFAULT if config is None else config.model_version


async def put_threshold(
    ctx: WorkspaceContext,
    point: DecisionPoint,
    threshold: Threshold,
    *,
    model_version: str | None = None,
    session: AsyncSession | None = None,
) -> None:
    """Set the point's threshold (source `user`) for the model (the pinned one when not
    given) and clear the point's cached answers."""
    t = ThresholdRow
    async with session_for(ctx, session) as s:
        model = model_version or await _pinned_model(ctx, s)
        stmt = pg_insert(t).values(
            decision_point=point.value,
            model_version=model,
            value=threshold.model_dump(mode="json"),
            source="user",
            needs_recheck=False,
        )
        await s.execute(
            stmt.on_conflict_do_update(
                index_elements=list(_THRESHOLD_KEY),
                set_={
                    "value": stmt.excluded.value,
                    "source": "user",
                    "needs_recheck": False,
                    "deleted_at": None,
                    "version": t.version + 1,
                },
            )
        )
        await invalidate_on_commit(s, tag=_tag(ctx.workspace_id, point.value))


async def _carry_thresholds(s: AsyncSession, workspace_id: UUID, old: str, new: str) -> None:
    """Every point gets a row for the new model holding the value in force for the old one
    (its row, else the default; the source kept), flagged `needs_recheck`; the old rows
    stay as they were. The points' cached answers are cleared."""
    t = ThresholdRow
    found = (
        (await s.execute(select(t).where(t.model_version == old, t.deleted_at.is_(None))))
        .scalars()
        .all()
    )
    carried = {row.decision_point: row for row in found}
    rows = []
    for point in DecisionPoint:
        prior = carried.get(point.value)
        rows.append(
            {
                "decision_point": point.value,
                "model_version": new,
                "value": (
                    DEFAULT_THRESHOLDS[point].model_dump(mode="json")
                    if prior is None
                    else prior.value
                ),
                "source": "default" if prior is None else prior.source,
                "needs_recheck": True,
            }
        )
    stmt = pg_insert(t).values(rows)
    await s.execute(
        stmt.on_conflict_do_update(
            index_elements=list(_THRESHOLD_KEY),
            set_={"needs_recheck": True, "version": t.version + 1},
        )
    )
    for point in DecisionPoint:
        await invalidate_on_commit(s, tag=_tag(workspace_id, point.value))


async def _threshold(s: AsyncSession, point: DecisionPoint, model: str) -> Threshold:
    t = ThresholdRow
    value = await s.scalar(
        select(t.value).where(
            t.decision_point == point.value, t.model_version == model, t.deleted_at.is_(None)
        )
    )
    return DEFAULT_THRESHOLDS[point] if value is None else Threshold.model_validate(value)


# --- Providers -------------------------------------------------------------------------------

_net_policy: list[NetPolicy] = [NetPolicy(mode="hosted")]  # the strictest until configured
_built: dict[tuple[str, str], DecisionsProvider] = {}
_override: list[Providers | None] = [None]
_override_generation: list[int] = [0]  # bumped by use_providers (cache key)


def use_providers(providers: Providers | None) -> None:
    """Every `decide` in this process that is not handed providers asks these instead of
    the configured ones (tests: the fakes the queued workflows must see); None restores
    the configured providers."""
    _override[0] = providers
    _override_generation[0] += 1  # a cached answer of other providers is a miss


def configure_net_policy(policy: NetPolicy) -> None:
    """The worker sets its deployment's SSRF policy for the real vLLM fallback."""
    _net_policy[0] = policy


def _build(name: str, identity: str, **deps: Any) -> DecisionsProvider:
    """One instance per (adapter, credential or endpoint) in this process, so one
    workspace's broken token does not open the circuit for another."""
    key = (name, identity)
    if key not in _built:
        _built[key] = resolve(name, current_mode(), **deps)
    return _built[key]


def _production_providers(config: ProviderConfig | None, vllm: VllmSettings) -> Providers:
    if current_mode() == "fake":
        return Providers(jev=_build("decisions.jev", "fake"), vllm=_build("decisions.vllm", "fake"))
    jev = None
    if config is not None and config.api_key is not None:
        jev = _build(
            "decisions.jev",
            f"{credential_fingerprint(config.api_key)}:{config.model_version}",
            api_key=config.api_key,
            pinned_model=config.model_version,
            clock=SystemClock(),
        )
    fallback = None
    if vllm.base_url is not None:
        fallback = _build(
            "decisions.vllm",
            vllm.base_url,
            base_url=vllm.base_url,
            clock=SystemClock(),
            net_policy=_net_policy[0],
        )
    return Providers(jev=jev, vllm=fallback)


@dataclass(frozen=True)
class _Slot:
    name: Literal["jev", "vllm", "fake"]
    provider: DecisionsProvider | None
    model: str
    fallback_reason: FallbackReason | None


def _chain(
    config: ProviderConfig | None,
    providers: Providers,
    *,
    vllm_model: str,
    local_only: bool,
) -> list[_Slot]:
    """The providers to ask, in order. A local-only project asks vLLM alone, so nothing
    reaches Jev (Data flow rule 6)."""
    jev_model = PINNED_JEV_DEFAULT if config is None else config.model_version

    def slot(name: ProviderName, reason: FallbackReason | None) -> _Slot:
        if name == "vllm":
            return _Slot("vllm", providers.vllm, vllm_model, reason)
        return _Slot(name, providers.jev, jev_model, reason)

    if local_only:
        return [slot("vllm", "local_only")]
    primary: ProviderName = "jev" if config is None else config.primary
    fallback: ProviderName | None = "vllm" if config is None else config.fallback
    chain = [slot(primary, None)]
    if fallback is not None and fallback != primary:
        chain.append(slot(fallback, "primary_failed"))
    return chain


async def _acquire_jev(ctx: WorkspaceContext, config: ProviderConfig | None, clock: Clock) -> None:
    """Wait for a slot on the limiter of the Jev credential (R-32, FR-11.9); without a
    stored key, the workspace stands in for it."""
    credential: SecretStr | str = (
        config.api_key
        if config is not None and config.api_key is not None
        else f"workspace:{ctx.workspace_id}"
    )
    setting = await get_setting(ctx, "decisions.jev", JevSettings)
    rpm = JevSettings().rpm if setting is None else setting.value.rpm
    await limiter_for(credential_fingerprint(credential), rpm=rpm, clock=clock).acquire()


class _CacheEntry(BaseModel):
    """A cached answer and the provider that gave it: the key is the plan's (point and input
    hash), so the entry itself says whose answer it is."""

    slot: str
    response: ProviderResponse


@dataclass(frozen=True)
class _Asked:
    response: ProviderResponse | None
    slot: _Slot | None
    cached: bool


async def _ask(  # noqa: PLR0917  # the pieces of one decision, spelled out
    ctx: WorkspaceContext,
    config: ProviderConfig | None,
    chain: Sequence[_Slot],
    req: OutboundRequest,
    spec: QuestionSpec,
    clock: Clock,
) -> _Asked:
    """The cache (the first provider's answers only: never a fallback's), then each
    provider of the chain until one answers."""
    first = chain[0]
    swapped = "" if _override[0] is None else f":providers-{_override_generation[0]}"
    key = CacheKey.for_workspace(
        ctx.workspace_id,
        "decisions",
        spec.point.value,
        input_hash(req, first.model).hex() + swapped,
    )
    hit = await DECISIONS_CACHE.get(key)
    if hit is not None:
        entry = _CacheEntry.model_validate_json(hit)
        if entry.slot == first.name:  # another provider's answer is a miss (Data flow rule 6)
            return _Asked(entry.response, first, cached=True)
    token = DECISIONS_CACHE.token()  # an invalidation during the call skips the fill
    for slot in chain:
        if slot.provider is None:
            continue
        if slot.name != "vllm":
            await _acquire_jev(ctx, config, clock)
        try:
            response = await slot.provider.ask(req, model=slot.model, timeout_ms=spec.timeout_ms)
        except AdapterError as exc:
            _log.warning(
                "decisions.provider_failed",
                point=spec.point.value,
                provider=slot.name,
                error=type(exc).__name__,
            )
            continue
        if slot is first:
            await DECISIONS_CACHE.fill(
                key,
                _CacheEntry(slot=first.name, response=response).model_dump_json().encode(),
                since=token,
                tags=(_tag(ctx.workspace_id, spec.point.value),),
            )
        return _Asked(response, slot, cached=False)
    return _Asked(None, None, cached=False)


def _confidence(answer: TypedAnswer) -> float:
    """Choice and Score confidence; a Noul's distance from 0.5 scaled to 0..1."""
    if isinstance(answer, NoulAnswer):
        return abs(answer.noul - 0.5) * 2
    return answer.confidence


async def decide(  # the plan's signature plus the injected providers and clock
    point: DecisionPoint,
    inputs: Mapping[str, Any],
    *,
    subject: SubjectRef,
    project_id: UUID | None,
    providers: Providers | None = None,
    clock: Clock | None = None,
    queue_unavailable: bool = True,
    force_local: bool = False,
) -> Decision:
    """Worker-only. Order: local-only check, cache, limiter before each Jev call (R-32),
    primary, fallback, route, log, emit. Runs in the current workspace context."""
    ctx = _context()
    clock = clock or SystemClock()
    spec = CATALOGUE[point]
    req = build_request(point, inputs)  # refuses a bad request before anything is asked
    config = await get_provider_config(ctx, "decisions")
    local_only = force_local or (
        project_id is not None and await projects.local_decisions_only(project_id)
    )
    vllm_setting = await get_setting(ctx, "decisions.vllm", VllmSettings)
    vllm = VllmSettings() if vllm_setting is None else vllm_setting.value
    if providers is None:
        providers = _override[0] or _production_providers(config, vllm)
    chain = _chain(config, providers, vllm_model=vllm.model, local_only=local_only)
    asked = await _ask(ctx, config, chain, req, spec, clock)

    async with tenant_session(ctx) as s:
        pinned = PINNED_JEV_DEFAULT if config is None else config.model_version
        threshold = await _threshold(s, point, pinned)
        answer: TypedAnswer | None = None
        if asked.response is None or asked.slot is None:
            # Nobody answered: judged as strictly as the last provider tried would be.
            reason: FallbackReason | None = chain[-1].fallback_reason
            fallback = any(x.fallback_reason for x in chain)
            eff = effective_threshold(threshold, fallback=fallback)
            outcome, value = low_route(spec), None
            provider: DecisionProvider = "none"
            answers: dict[str, TypedAnswer] = {}
        else:
            reason = asked.slot.fallback_reason
            fallback = reason is not None
            eff = effective_threshold(threshold, fallback=fallback)
            answers = dict(asked.response.answers)
            answer = main_answer(spec.main_question, answers)
            outcome, value = route(spec, answer, threshold, fallback=fallback)
            provider = asked.slot.name
        latency = None if asked.cached or asked.response is None else asked.response.latency_ms
        model_version = None if asked.response is None else asked.response.model
        decision_id: UUID = await s.scalar(  # type: ignore[assignment]  # RETURNING id is never null
            insert(DecisionLog)
            .values(
                decision_point=point.value,
                project_id=project_id,
                subject_type=subject.type,
                subject_id=subject.id,
                provider=provider,
                fallback=fallback,
                fallback_reason=reason,
                model_version=model_version,
                input_hash=input_hash(req, chain[0].model),
                fields_sent=list(req.fields_sent),
                answer=(
                    null()
                    if not answers
                    else {qid: a.model_dump(mode="json") for qid, a in answers.items()}
                ),
                confidence=None if answer is None else _confidence(answer),
                threshold=eff.model_dump(mode="json"),
                outcome=outcome.value,
                cached=asked.cached,
                latency_ms=latency,
            )
            .returning(DecisionLog.id)
        )
        if queue_unavailable and provider == "none" and outcome is Route.REVIEW:
            await tasks.add_review_item(
                "decision_unavailable",
                target=tasks.TargetRef(type=subject.type, id=subject.id),
                project_id=project_id,
                payload=DecisionUnavailablePayload(decision_id=decision_id, point=point).model_dump(
                    mode="json"
                ),
                dedupe_key=f"decision:{point.value}:{subject.id}",
                session=s,
            )
        await emit(
            s,
            DecisionMadeV1(
                decision_id=decision_id,
                decision_point=point,
                outcome=outcome,
                provider=provider,
                fallback=fallback,
                cached=asked.cached,
            ),
            occurred_at=clock.now(),
        )
    _log.info(  # typed facts only; never the inputs (Data flow rule 6)
        "decisions.decision",
        decision_id=str(decision_id),
        point=point.value,
        outcome=outcome.value,
        provider=provider,
        fallback=fallback,
        fallback_reason=reason,
        cached=asked.cached,
        model_version=model_version,
        latency_ms=latency,
    )
    return Decision(
        decision_id=decision_id,
        point=point,
        route=outcome,
        value=value,
        answers=answers,
        provider=provider,
        fallback=fallback,
        fallback_reason=reason,
        model_version=model_version,
        cached=asked.cached,
        threshold=eff,
    )


async def record_outcome(
    decision_id: UUID,
    *,
    overridden: bool,
    final_value: Any,
    outcome_at: datetime | None = None,
    session: AsyncSession | None = None,
) -> None:
    """Record what the human did with the decision on its log row (FR-11.5): whether they
    overrode it, the value they chose and when (`outcome_at`, now when not given).
    Idempotent: writing the same outcome again changes nothing."""
    t = DecisionLog
    stmt = (
        update(t)
        .where(t.id == decision_id, t.deleted_at.is_(None))
        .values(
            overridden=overridden,
            final_value=null() if final_value is None else final_value,
            outcome_at=outcome_at or SystemClock().now(),
        )
    )
    if session is not None:
        await session.execute(stmt)
        return
    async with tenant_session(_context()) as s:
        await s.execute(stmt)


# --- Blocking impact of a review item (P1-13, FR-11.4) -----------------------------------


async def assess_blocking_impact(
    item_id: UUID, *, providers: Providers | None = None, clock: Clock | None = None
) -> Decision | None:
    """Worker-only. Asks `blocking_impact` about an open review item (subject
    `review_item`) with what it blocks (tasks' `review_impact_facts`), and stores the
    factor the answer gives the item's order (`tasks.jev_factor`: 1.0 unless the decision
    applied) with the decision's id. With no provider answering nothing is written, so the
    factor stays 1.0 and the deterministic impact alone orders the queue. None when the
    item is no longer open."""
    ctx = _context()
    clock = clock or SystemClock()
    async with tenant_session(ctx) as s:
        facts = await tasks.review_impact_facts(s, item_id)
    if facts is None:
        return None
    inputs: dict[str, Any] = {
        "item_kind": facts.kind,
        "item_summary": facts.target_title or facts.kind.replace("_", " "),
        "downstream_task_count": facts.tasks,
        "downstream_human_minutes": facts.minutes,
    }
    if facts.project_name is not None:
        inputs["project_name"] = facts.project_name
    if facts.nearest_due is not None:
        inputs["nearest_due_in_days"] = (facts.nearest_due - clock.now().date()).days
    decision = await decide(
        DecisionPoint.BLOCKING_IMPACT,
        inputs,
        subject=SubjectRef(type="review_item", id=item_id),
        project_id=facts.project_id,
        providers=providers,
        clock=clock,
    )
    if decision.provider == "none":
        return decision
    answer = decision.answers.get(CATALOGUE[DecisionPoint.BLOCKING_IMPACT].main_question)
    score = answer if isinstance(answer, ScoreAnswer) else None
    await tasks.set_review_jev(
        item_id,
        jev_factor=tasks.jev_factor(score, decision.route.value),
        decision_id=decision.decision_id,
    )
    return decision


# --- Calibration (P3-08, FR-11.5) -------------------------------------------------------------

THRESHOLD_CHANGED: Final = "threshold.changed"
_ANSWERS: Final = TypeAdapter(dict[str, TypedAnswer])


class ThresholdIn(BaseModel):
    """A threshold a human sets: `min_confidence` for a Choice or Score point, the yes and
    no bands for a Noul point (no yes band for `approval_need`). The fallback margin is
    kept as it is."""

    model_config = ConfigDict(extra="forbid")

    min_confidence: float | None = Field(default=None, ge=0, le=1)
    t_yes: float | None = Field(default=None, ge=0, le=1)
    t_no: float | None = Field(default=None, ge=0, le=1)


class ThresholdEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    threshold: ThresholdIn
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class ThresholdOut(BaseModel):
    decision_point: DecisionPoint
    model_version: str
    threshold: Threshold
    source: Literal["default", "user"]
    needs_recheck: bool
    bar: float  # the threshold on the logged confidence scale (`rules.confidence_bar`)


class CalibrationPoint(ThresholdOut):
    primitive: Literal["choice", "score", "noul"]
    evaluations: list[Evaluation]  # one per provider and model with labeled decisions


class CalibrationOut(BaseModel):
    model_version: str  # the pinned model the thresholds are for
    min_labeled: int
    points: list[CalibrationPoint]


async def _pinned_version(s: AsyncSession) -> str:
    """The decisions slot's pinned model, without opening its credential."""
    t = ProviderConfigRow
    found = await s.scalar(
        select(t.model_version).where(t.slot == "decisions", t.deleted_at.is_(None))
    )
    return PINNED_JEV_DEFAULT if found is None else found


async def _threshold_rows(s: AsyncSession, model: str) -> dict[str, ThresholdRow]:
    t = ThresholdRow
    stmt = select(t).where(t.model_version == model, t.deleted_at.is_(None))
    # Fresh values even for rows already in the session (an upsert changes them in SQL).
    found = await s.execute(stmt.execution_options(populate_existing=True))
    return {row.decision_point: row for row in found.scalars()}


def _in_force(point: DecisionPoint, row: ThresholdRow | None) -> Threshold:
    return DEFAULT_THRESHOLDS[point] if row is None else Threshold.model_validate(row.value)


def _threshold_out(point: DecisionPoint, model: str, row: ThresholdRow | None) -> ThresholdOut:
    threshold = _in_force(point, row)
    return ThresholdOut(
        decision_point=point,
        model_version=model,
        threshold=threshold,
        source="user" if row is not None and row.source == "user" else "default",
        needs_recheck=row is not None and row.needs_recheck,
        bar=confidence_bar(threshold),
    )


async def thresholds_in_force(
    ctx: WorkspaceContext, *, session: AsyncSession | None = None
) -> dict[str, Threshold]:
    """Every point's threshold for the pinned model (its row, else the plan default)."""
    async with session_for(ctx, session) as s:
        rows = await _threshold_rows(s, await _pinned_version(s))
    return {point.value: _in_force(point, rows.get(point.value)) for point in DecisionPoint}


def _log_row(row: DecisionLog) -> DecisionLogRow | None:
    """The row as labeling reads it; None without a usable main answer."""
    if row.answer is None:
        return None
    try:  # a point the catalogue no longer knows is skipped, like an unusable answer
        spec = CATALOGUE[DecisionPoint(row.decision_point)]
        main = main_answer(spec.main_question, _ANSWERS.validate_python(row.answer))
    except (KeyError, ValueError):
        return None
    return DecisionLogRow(
        decision_point=row.decision_point,
        model_version=row.model_version or "unknown",
        provider=row.provider,
        route=row.outcome,
        answer=answer_text(main),
        confidence=row.confidence,
        decided_at=row.created_at,
        input_hash=bytes(row.input_hash).hex(),
    )


async def labeled_decisions(
    ctx: WorkspaceContext,
    *,
    now: datetime,
    since: datetime | None = None,
    session: AsyncSession | None = None,
) -> list[LabeledDecision]:
    """The logged decisions (made at or after `since`) that have a truth at `now`, oldest
    first (`rules.label_outcome`)."""
    t = DecisionLog
    stmt = select(t).where(t.deleted_at.is_(None), t.answer.is_not(None))
    if since is not None:
        stmt = stmt.where(t.created_at >= since)
    async with session_for(ctx, session) as s:
        found = (await s.execute(stmt.order_by(t.created_at, t.id))).scalars().all()
    labeled = []
    for row in found:
        log_row = _log_row(row)
        if log_row is None:
            continue
        human = (
            None
            if row.outcome_at is None
            else HumanDecision(
                overridden=bool(row.overridden),
                value=value_text(row.final_value),
                at=row.outcome_at,
            )
        )
        label = label_outcome(log_row, human, now)
        if label is not None:
            labeled.append(label)
    return labeled


async def calibration(
    ctx: WorkspaceContext, *, now: datetime, session: AsyncSession | None = None
) -> CalibrationOut:
    """Settings > Calibration: every point's threshold for the pinned model, its recheck
    flag, and the evaluation of its labeled decisions (`eval.evaluate`, as the CLI)."""
    async with session_for(ctx, session) as s:
        model = await _pinned_version(s)
        rows = await _threshold_rows(s, model)
        labeled = await labeled_decisions(ctx, now=now, session=s)
    in_force = {point.value: _in_force(point, rows.get(point.value)) for point in DecisionPoint}
    evaluations = evaluate(labeled, in_force)
    points = [
        CalibrationPoint(
            **_threshold_out(point, model, rows.get(point.value)).model_dump(),
            primitive=CATALOGUE[point].primitive,
            evaluations=[e for e in evaluations if e.decision_point == point.value],
        )
        for point in DecisionPoint
    ]
    return CalibrationOut(model_version=model, min_labeled=MIN_LABELED, points=points)


def _noul_problem(point: DecisionPoint, given: ThresholdIn) -> str | None:
    if given.min_confidence is not None:
        return "a yes-or-no point takes t_yes and t_no, not min_confidence"
    if given.t_yes is None and given.t_no is None:
        return "set t_yes, t_no or both"
    if point is DecisionPoint.APPROVAL_NEED and given.t_yes is not None:
        return "approval_need has no yes band"
    if given.t_yes is not None and given.t_no is not None and given.t_no >= given.t_yes:
        return "t_no must be below t_yes"
    return None


def _edited(point: DecisionPoint, given: ThresholdIn, before: Threshold) -> Threshold:
    """The new threshold, or 422 `invalid_threshold` when its shape does not fit the point."""
    primitive = CATALOGUE[point].primitive
    if primitive == "noul":
        problem = _noul_problem(point, given)
    elif given.min_confidence is None:
        problem = "set min_confidence"
    elif given.t_yes is not None or given.t_no is not None:
        problem = f"a {primitive} point takes only min_confidence"
    else:
        problem = None
    if problem is not None:
        raise ProblemError(422, "invalid_threshold", problem)
    return Threshold(**given.model_dump(), fallback_margin=before.fallback_margin)


async def edit_threshold(
    ctx: WorkspaceContext,
    point: DecisionPoint,
    edit: ThresholdEdit,
    *,
    now: datetime,
    session: AsyncSession,
) -> ThresholdOut:
    """A human sets the point's threshold for the pinned model, with a reason: the row
    (source `user`, recheck cleared, cached answers dropped), a `thresholds_history` row
    and the `threshold.changed` audit row, in the caller's transaction (SEC-3). Nothing
    else ever changes a threshold's value (design decision 8)."""
    model = await _pinned_version(session)
    before = _in_force(point, (await _threshold_rows(session, model)).get(point.value))
    after = _edited(point, edit.threshold, before)
    await put_threshold(ctx, point, after, model_version=model, session=session)
    values = {"before": before.model_dump(mode="json"), "after": after.model_dump(mode="json")}
    await session.execute(
        insert(ThresholdHistory).values(
            decision_point=point.value, model_version=model, reason=edit.reason, **values
        )
    )
    await audit.record(
        session,
        THRESHOLD_CHANGED,
        reason=edit.reason,
        details={"decision_point": point.value, "model_version": model, **values},
        occurred_at=now,
    )
    rows = await _threshold_rows(session, model)
    return _threshold_out(point, model, rows.get(point.value))


async def store_evaluations(
    ctx: WorkspaceContext,
    evaluations: Sequence[Evaluation],
    *,
    set_sha256: str,
    run_at: datetime,
    session: AsyncSession | None = None,
) -> None:
    """One `decision_evals` row per evaluation of a `tumnis decisions eval` run."""
    if not evaluations:
        return
    async with session_for(ctx, session) as s:
        await s.execute(
            insert(DecisionEval),
            [
                {
                    "decision_point": e.decision_point,
                    "provider": e.provider,
                    "model_version": e.model_version,
                    "set_sha256": set_sha256,
                    "metrics": None if e.metrics is None else e.metrics.model_dump(mode="json"),
                    "run_at": run_at,
                }
                for e in evaluations
            ],
        )


async def ask_approval_need(  # the Noul's fields, spelled out
    *,
    action_class: str,
    description: str,
    target: str | None,
    gated: Iterable[str],
    allowed: Iterable[str],
    subject: SubjectRef,
    project_id: UUID | None,
) -> ApprovalNeed | None:
    """Worker-only (P2-05): asks the approval-need Noul (`questions/approval_need.py`) and
    reads its answer with the confidence a "not gated" answer needs; None when nobody
    answered (Decisions unavailable). Runs in the current workspace context."""
    ctx = _context()
    decision = await decide(
        DecisionPoint.APPROVAL_NEED,
        _approval_need.inputs(
            action_class=action_class,
            description=description,
            target=target,
            gated=gated,
            allowed=allowed,
        ),
        subject=subject,
        project_id=project_id,
    )
    if decision.provider == "none":
        return None
    threshold = (await thresholds_in_force(ctx))[DecisionPoint.APPROVAL_NEED.value]
    eff = effective_threshold(threshold, fallback=decision.fallback)
    return _approval_need.read_answer(decision.answers, fallback=decision.fallback, t_no=eff.t_no)


async def ask_nudge_warranted(  # the Noul's fields, spelled out
    *,
    level: str,
    event_kind: str,
    minutes_into_block: int | None,
    task_status: str | None,
    recent_responses: Iterable[str],
    minutes_since_last_nudge: int | None,
    subject: SubjectRef,
    project_id: UUID | None,
) -> NudgeWarranted | None:
    """Worker-only (P2-15): asks the nudge-warranted Noul (`questions/nudge_warranted.py`)
    before a gateable focus event fires, and reads its answer with the confidence a "no"
    needs to suppress it; None when nobody answered (Decisions unavailable). Runs in the
    current workspace context."""
    ctx = _context()
    decision = await decide(
        DecisionPoint.NUDGE_WARRANTED,
        _nudge_warranted.inputs(
            level=level,
            event_kind=event_kind,
            minutes_into_block=minutes_into_block,
            task_status=task_status,
            recent_responses=recent_responses,
            minutes_since_last_nudge=minutes_since_last_nudge,
        ),
        subject=subject,
        project_id=project_id,
    )
    if decision.provider == "none":
        return None
    threshold = (await thresholds_in_force(ctx))[DecisionPoint.NUDGE_WARRANTED.value]
    eff = effective_threshold(threshold, fallback=decision.fallback)
    return _nudge_warranted.read_answer(decision.answers, fallback=decision.fallback, t_no=eff.t_no)


async def _assess_communication(q: integrations.Questions, clock: Clock) -> integrations.Assessment:
    """Worker callback. Project options are positional. Never resolve a key
    against a new read of the project list or route by the source mailbox."""
    if not q.options:
        return integrations.Assessment()
    subject = SubjectRef(
        type="note" if q.source.item.kind == "note" else "message", id=q.source.subject_id
    )
    try:
        match = await decide(
            DecisionPoint.PROJECT_MATCH,
            q.matching(),
            subject=subject,
            project_id=q.local_hint,
            clock=clock,
            queue_unavailable=False,
            force_local=q.local_hint is not None,
        )
    except DecisionRequestTooLarge:
        return integrations.Assessment()
    answer = match.answers.get("project")
    if not isinstance(answer, ChoiceAnswer):
        return integrations.Assessment(match_id=match.decision_id)
    project = next(
        (
            p.id
            for index, p in enumerate(q.options, 1)
            if match.route == Route.APPLY and option_key(index) == answer.choice
        ),
        None,
    )
    action = None
    if not q.source.outgoing:
        action = await decide(
            DecisionPoint.ACTIONABILITY,
            q.actionability(),
            subject=subject,
            project_id=project or q.local_hint,
            clock=clock,
            queue_unavailable=False,
            force_local=q.local_hint is not None,
        )
    prob = action.answers.get("actionable") if action else None
    return integrations.Assessment(
        project_id=project,
        confidence=answer.confidence,
        threshold=match.threshold.min_confidence
        if match.threshold.min_confidence is not None
        else 1,
        probability=prob.noul if isinstance(prob, NoulAnswer) else None,
        yes=action.threshold.t_yes if action and action.threshold.t_yes is not None else 1,
        no=action.threshold.t_no if action and action.threshold.t_no is not None else 0,
        provider=match.provider,
        match_id=match.decision_id,
        action_id=action.decision_id if action else None,
    )


integrations.register_assessor(_assess_communication)


async def _duplicates(
    draft: integrations.ProposalDraft, project_id: UUID
) -> list[integrations.DuplicateHit]:
    """One numbered Noul per open task. Re-read candidates to discard stale
    search results and keep their project and status boundaries intact."""
    now = SystemClock().now()
    # Search terms are conjunctive. A different first step must not hide an exact
    # title match. Fill the remaining candidate slots from the first action.
    queries = dict.fromkeys(q.strip() for q in (draft.title, draft.first_action) if q and q.strip())
    candidates: list[tasks.TaskOut] = []
    async with tenant_session(_context()) as s:
        seen: set[UUID] = set()
        for text_query in queries:
            if len(candidates) >= MAX_DUPLICATE_CANDIDATES:
                break
            cursor = None
            while True:
                page = await search.search(
                    s, text_query, scope="tasks", project_ids={project_id}, cursor=cursor, now=now
                )
                ids = [hit.entity_id for hit in page.items if hit.entity_id not in seen]
                seen.update(ids)
                live = {
                    t.id: t
                    for t in await tasks.tasks_by_ids(s, ids)
                    if t.project_id == project_id and t.status != "done"
                }
                candidates.extend(live[i] for i in ids if i in live)
                cursor = page.next_cursor
                if len(candidates) >= MAX_DUPLICATE_CANDIDATES or cursor is None:
                    break
    if not candidates:
        return []
    candidates = candidates[:MAX_DUPLICATE_CANDIDATES]
    decision = await decide(
        DecisionPoint.DUPLICATE,
        {
            "proposal_title": draft.title,
            "proposal_first_action": draft.first_action or "",
            "candidates": [
                {"title": task.title, "acceptance_criteria": task.acceptance_criteria or ""}
                for task in candidates
            ],
        },
        project_id=project_id,
        subject=SubjectRef(type="proposal", id=draft.id),
    )
    return [
        integrations.DuplicateHit(task_id=task.id, probability=answer.noul)
        for n, task in enumerate(candidates, 1)
        if isinstance((answer := decision.answers.get(f"dup_{n}")), NoulAnswer)
        and decision.threshold.t_yes is not None
        and answer.noul >= decision.threshold.t_yes
    ]


integrations.register_duplicate_check(_duplicates)
