"""Unified domain models, strict parsers, and read-only PartContext resolver."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field, replace
from enum import Enum, IntEnum
import re
import threading
import time
from typing import Any, Callable, Generic, Iterable, Protocol, TypeVar
import unicodedata
import uuid

from reference_state import (
    ReferenceState,
    parse_optional_bool,
    parse_reference_state,
)


T = TypeVar("T")

PROTOCOL_VERSION = 2

DEFAULT_SECTION_TTLS: dict[str, float] = {
    "basic": 300.0,
    "products": 180.0,
    "owner_chain": 180.0,
    "children_summary": 120.0,
    "children": 120.0,
    "documents": 60.0,
    "sizes": 600.0,
}

_QUERY_CODE_RE = re.compile(r"^([0-9A-Za-z][0-9A-Za-z._-]*)")
_DRAWING_EXTENSION_RE = re.compile(
    r"\.(?:pdf|exb|dwg|dxf|docx?|xlsx?)$",
    re.IGNORECASE,
)


class ReadState(str, Enum):
    NOT_REQUESTED = "not_requested"
    LOADED = "loaded"
    EMPTY = "empty"
    PARTIAL = "partial"
    ERROR = "error"
    CANCELLED = "cancelled"


class FreshnessState(str, Enum):
    FRESH = "fresh"
    STALE = "stale"
    UNKNOWN = "unknown"


class PathState(str, Enum):
    RESOLVED = "resolved"
    AMBIGUOUS = "ambiguous"
    NOT_FOUND = "not_found"
    INCOMPLETE = "incomplete"
    CYCLE = "cycle"
    CANCELLED = "cancelled"


class PathIntent(str, Enum):
    OWNER = "owner"
    BORROW_DISPLAY = "borrow_display"
    PRODUCT = "product"
    FOLDER = "folder"
    UPLOAD_ANCHOR = "upload_anchor"


class RequestPriority(IntEnum):
    INTERACTIVE = 0
    VISIBLE_PREFETCH = 1
    BACKGROUND = 2


class CommitStatus(str, Enum):
    COMMITTED = "committed"
    REJECTED_STALE = "rejected_stale"
    ACCOUNT_MISMATCH = "account_mismatch"
    INCOMPLETE = "incomplete"


class RequestCancelledError(Exception):
    """Raised when a per-request CancellationToken is triggered."""


def _text(value: Any) -> str:
    return str(value or "").strip()


def _int_id(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def normalize_folder_path(value: Any) -> str:
    """Keep canonical display segments while normalizing slashes and spacing."""
    return "/".join(
        part.strip()
        for part in _text(value).replace("\\", "/").split("/")
        if part.strip()
    )


def folder_path_key(value: Any) -> str:
    """Casefolded lookup key separate from canonical display path."""
    return normalize_folder_path(value).casefold()


def canonical_account_key(settings_or_key: dict | str | None) -> str:
    """Normalize account identity to ``ip|port|user_casefold``."""
    if settings_or_key is None:
        return ""
    if isinstance(settings_or_key, str):
        raw = settings_or_key.strip()
        if not raw:
            return ""
        parts = raw.split("|")
        if len(parts) == 3:
            ip, port, user = parts
            return "%s|%s|%s" % (
                ip.strip(),
                port.strip(),
                user.strip().casefold(),
            )
        if len(parts) == 2 and ":" in parts[0]:
            host, user = parts
            ip, port = host.rsplit(":", 1)
            return "%s|%s|%s" % (
                ip.strip(),
                port.strip(),
                user.strip().casefold(),
            )
        return raw.casefold()
    ip = _text(
        settings_or_key.get("server_ip") or settings_or_key.get("ip")
    )
    port_raw = settings_or_key.get("server_port")
    if port_raw is None or port_raw == "":
        port_raw = settings_or_key.get("port")
    port = _text(port_raw)
    user = _text(settings_or_key.get("user")).casefold()
    if not (ip or port or user):
        return ""
    return "%s|%s|%s" % (ip, port, user)


def normalize_query_input(value: Any) -> dict[str, Any]:
    """Extract a drawing code from a filename or free-form search query."""
    raw = _text(value)
    normalized = unicodedata.normalize("NFKC", raw).strip()
    without_extension = _DRAWING_EXTENSION_RE.sub("", normalized).strip()
    match = _QUERY_CODE_RE.match(without_extension)
    code = match.group(1).strip("._-").upper() if match else ""
    if code and any(character.isdigit() for character in code):
        next_char = (
            without_extension[match.end()]
            if match is not None and match.end() < len(without_extension)
            else ""
        )
        if (
            next_char
            and not next_char.isspace()
            and next_char not in "()[]{}（）【】/,;:|"
        ):
            return {
                "raw": raw,
                "code": "",
                "name_query": without_extension.casefold(),
                "has_display_name": False,
            }
        remainder = without_extension[match.end() :].strip(" ._-")
        return {
            "raw": raw,
            "code": code,
            "name_query": "",
            "has_display_name": bool(remainder),
        }
    return {
        "raw": raw,
        "code": "",
        "name_query": normalized.casefold(),
        "has_display_name": False,
    }


class CancellationToken:
    """Per-request cooperative cancellation token (never terminates helper)."""

    def __init__(self) -> None:
        self._cancelled = False
        self._lock = threading.Lock()
        self._callbacks: dict[int, Callable[[], None]] = {}
        self._next_callback_id = 0

    @property
    def is_cancelled(self) -> bool:
        with self._lock:
            return self._cancelled

    @property
    def callback_count(self) -> int:
        with self._lock:
            return len(self._callbacks)

    def cancel(self) -> None:
        with self._lock:
            if self._cancelled:
                return
            self._cancelled = True
            callbacks = list(self._callbacks.values())
            self._callbacks.clear()
        for callback in callbacks:
            try:
                callback()
            except Exception:
                pass

    def check(self) -> None:
        if self.is_cancelled:
            raise RequestCancelledError("请求已取消")

    def on_cancel(self, callback: Callable[[], None]) -> Callable[[], None]:
        run_now = False
        cb_id: int | None = None
        with self._lock:
            if self._cancelled:
                run_now = True
            else:
                self._next_callback_id += 1
                cb_id = self._next_callback_id
                self._callbacks[cb_id] = callback
        if run_now:
            try:
                callback()
            except Exception:
                pass
            return lambda: None

        def _unsubscribe() -> None:
            if cb_id is None:
                return
            with self._lock:
                self._callbacks.pop(cb_id, None)

        return _unsubscribe


@dataclass(frozen=True)
class PartRef:
    account_key: str
    part_id: int
    identity: str = ""
    name: str = ""


@dataclass(frozen=True)
class PartBasic:
    part_id: int
    identity: str = ""
    name: str = ""
    class_id: int = 1019
    material_no: str = ""
    description: str = ""
    creator: str = ""
    creation_date: str = ""
    last_modifier: str = ""
    last_modify_date: str = ""
    is_borrowed: bool | None = None

    def to_legacy_dict(self) -> dict[str, Any]:
        return {
            "object_id": self.part_id,
            "class_id": self.class_id,
            "identity": self.identity,
            "name": self.name,
            "MaterialNo": self.material_no,
            "description": self.description,
            "creator": self.creator,
            "creationdate": self.creation_date,
            "lastmodifier": self.last_modifier,
            "lastmodifydate": self.last_modify_date,
        }


@dataclass(frozen=True)
class ProductRef:
    product_id: int
    identity: str = ""
    name: str = ""
    folder_paths: tuple[str, ...] = ()
    class_id: int = 1012
    link_id: int = 0
    link_class_id: int = 0

    def to_legacy_dict(self) -> dict[str, Any]:
        return {
            "product_id": self.product_id,
            "object_id": self.product_id,
            "product_identity": self.identity,
            "identity": self.identity,
            "product_name": self.name,
            "name": self.name,
            "folder_paths": list(self.folder_paths),
            "class_id": self.class_id,
            "link_id": self.link_id,
            "link_class_id": self.link_class_id,
        }


@dataclass(frozen=True)
class PathEdge:
    parent_kind: str
    parent_id: int
    child_kind: str
    child_id: int
    reference_state: ReferenceState
    link_class_id: int = 0
    link_id: int = 0
    serial_no: int | None = None
    parent_identity: str = ""
    parent_name: str = ""
    child_identity: str = ""
    child_name: str = ""
    quantity: str = ""
    has_children: bool | None = None
    fallback_key: str = ""

    def stable_relation_key(self) -> str:
        if self.link_id > 0:
            cls = self.link_class_id or (
                1037 if self.parent_kind == "part" else 1012
            )
            return "%s:%s:%s" % (self.parent_kind, cls, self.link_id)
        if self.fallback_key:
            return self.fallback_key
        return ""


@dataclass(frozen=True)
class DesignPath:
    folder_path: str
    product_id: int
    root_part_id: int
    edges: tuple[PathEdge, ...] = ()
    kind: PathIntent = PathIntent.OWNER
    product_identity: str = ""
    product_name: str = ""
    root_identity: str = ""
    root_name: str = ""
    target_part_id: int = 0
    folder_node_id: str = ""
    product_node_id: str = ""
    target_node_id: str = ""


@dataclass(frozen=True)
class PageCursor:
    limit: int = 200
    after_serial: int | None = None
    after_link_id: int | None = None
    start: int = 0

    def cursor_key(self) -> tuple[int, int | None, int | None, int]:
        return (self.limit, self.after_serial, self.after_link_id, self.start)


@dataclass(frozen=True)
class ReadResult(Generic[T]):
    value: T | None = None
    state: ReadState = ReadState.NOT_REQUESTED
    source: str = ""
    complete: bool = False
    freshness: FreshnessState = FreshnessState.UNKNOWN
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    timing_ms: float = 0.0
    request_id: str = ""
    observed_at: float = 0.0
    protocol_version: int = PROTOCOL_VERSION
    session_generation: int = 0
    truncated: bool = False
    has_more: bool = False
    next_serial: int | None = None
    next_link_id: int | None = None
    total_count: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.state in (ReadState.LOADED, ReadState.EMPTY)

    def is_usable(self) -> bool:
        return self.state in (
            ReadState.LOADED,
            ReadState.EMPTY,
            ReadState.PARTIAL,
        )


@dataclass(frozen=True)
class PartSearchCandidate:
    part_id: int
    identity: str
    name: str = ""
    class_id: int = 1019
    match_reason: str = ""

    def to_legacy_dict(self) -> dict[str, Any]:
        return {
            "object_id": self.part_id,
            "part_id": self.part_id,
            "class_id": self.class_id,
            "identity": self.identity,
            "name": self.name,
            "match_reason": self.match_reason,
        }


@dataclass(frozen=True)
class PartSearchResult:
    query_text: str
    parsed_code: str = ""
    name_query: str = ""
    has_display_name: bool = False
    candidates: tuple[PartSearchCandidate, ...] = ()
    state: ReadState = ReadState.NOT_REQUESTED
    limit: int = 100
    truncated: bool = False
    has_more: bool = False
    total_count: int | None = None
    source: str = ""
    complete: bool = False
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    timing_ms: float = 0.0
    session_generation: int = 0

    def exact_identity_matches(self) -> tuple[PartSearchCandidate, ...]:
        if not self.parsed_code:
            return ()
        target = self.parsed_code.casefold()
        return tuple(
            item
            for item in self.candidates
            if item.identity.strip().casefold() == target
        )

    @property
    def unique_candidate(self) -> PartSearchCandidate | None:
        if self.state != ReadState.LOADED or not self.complete:
            return None
        if self.truncated or self.has_more:
            return None
        if self.parsed_code:
            exact = self.exact_identity_matches()
            if len(exact) == 1:
                return exact[0]
            if len(exact) > 1:
                return None
        if len(self.candidates) == 1:
            return self.candidates[0]
        return None

    def to_legacy_dict(self) -> dict[str, Any]:
        return {
            "query": {
                "raw": self.query_text,
                "code": self.parsed_code,
                "name_query": self.name_query,
                "has_display_name": self.has_display_name,
            },
            "matches": [item.to_legacy_dict() for item in self.candidates],
            "truncated": self.truncated,
            "has_more": self.has_more,
            "complete": self.complete,
            "source": self.source,
        }


@dataclass
class OwnerChainEvidence:
    path_state: PathState
    chain_nodes: tuple[tuple[int, str, str], ...] = ()
    edges: tuple[PathEdge, ...] = ()
    root_edges: tuple[PathEdge, ...] = ()
    root_part_id: int = 0
    matched_product_ids: tuple[int, ...] = ()
    products: tuple[ProductRef, ...] = ()
    candidate_chains: tuple[tuple[PathEdge, ...], ...] = ()
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()


@dataclass
class PartContext:
    ref: PartRef
    basic: ReadResult[PartBasic] = field(default_factory=ReadResult)
    products: ReadResult[tuple[ProductRef, ...]] = field(
        default_factory=ReadResult
    )
    owner_chain: ReadResult[OwnerChainEvidence] = field(
        default_factory=ReadResult
    )
    children_summary: ReadResult[dict[str, Any]] = field(
        default_factory=ReadResult
    )
    children: ReadResult[tuple[PathEdge, ...]] = field(
        default_factory=ReadResult
    )
    documents: ReadResult[tuple[dict[str, Any], ...]] = field(
        default_factory=ReadResult
    )
    sizes: ReadResult[dict[tuple[int, int], int]] = field(
        default_factory=ReadResult
    )
    session_generation: int = 0

    def section_result(self, name: str) -> ReadResult[Any]:
        return getattr(self, name)

    def to_legacy_navigation(self) -> dict[str, Any]:
        """Build legacy dict representation for Tk/Qt callers."""
        basic = self.basic.value
        part_dict: dict[str, Any] = (
            basic.to_legacy_dict()
            if basic is not None
            else {
                "object_id": self.ref.part_id,
                "class_id": 1019,
                "identity": self.ref.identity,
                "name": self.ref.name,
                "MaterialNo": "",
                "description": "",
                "creator": "",
                "creationdate": "",
                "lastmodifier": "",
                "lastmodifydate": "",
            }
        )
        oc: OwnerChainEvidence | None = (
            self.owner_chain.value
            if self.owner_chain.value is not None
            else None
        )
        raw_products = tuple(self.products.value or ())
        if not raw_products and oc is not None:
            raw_products = tuple(oc.products or ())
        products = [p.to_legacy_dict() for p in raw_products]

        own_parents: list[dict[str, Any]] = []
        if oc is not None and oc.edges:
            last_edge = oc.edges[-1]
            own_parents.append(
                {
                    "parent_id": last_edge.parent_id,
                    "parent_identity": last_edge.parent_identity,
                    "parent_name": last_edge.parent_name,
                    "reference": False,
                    "reference_state": ReferenceState.OWNER.value,
                    "link_id": last_edge.link_id,
                    "link_class_id": last_edge.link_class_id,
                }
            )

        children: list[dict[str, Any]] = []
        for edge in self.children.value or ():
            children.append(
                {
                    "parent_id": edge.parent_id,
                    "parent_identity": edge.parent_identity,
                    "parent_name": edge.parent_name,
                    "child_id": edge.child_id,
                    "child_identity": edge.child_identity,
                    "child_name": edge.child_name,
                    "reference": parse_optional_bool(edge.reference_state),
                    "reference_state": edge.reference_state.value,
                    "link_id": edge.link_id,
                    "link_class_id": edge.link_class_id,
                    "serial_no": edge.serial_no,
                }
            )

        warnings: list[str] = []
        for sec in (self.basic, self.products, self.owner_chain, self.children):
            for w in sec.warnings:
                if w and w not in warnings:
                    warnings.append(w)

        return {
            "part": part_dict,
            "own_parents": own_parents,
            "children": children,
            "products": products,
            "warnings": warnings,
            "children_summary": dict(self.children_summary.value or {}),
        }


@dataclass(frozen=True)
class LocateResult:
    state: PathState
    intent: PathIntent = PathIntent.OWNER
    design_path: DesignPath | None = None
    candidates: tuple[DesignPath, ...] = ()
    node_id: str = ""
    context: PartContext | None = None
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ResolveContext:
    request_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    account_key: str = ""
    cache_path: str = ""
    generation: int = 0
    force_refresh: bool = False
    cancel_token: CancellationToken | None = None


@dataclass(frozen=True)
class UpgradeDocumentRequest:
    part_id: int
    part_code: str
    part_name: str
    document: dict[str, Any]
    series_product_name: str = ""
    series_product_folder: str = ""
    source: str = "query_page"


@dataclass(frozen=True)
class CommitResult:
    status: CommitStatus
    account_key: str = ""
    cache_path: str = ""
    generation: int = 0
    written_nodes: int = 0
    reason: str = ""

    @property
    def ok(self) -> bool:
        return self.status == CommitStatus.COMMITTED


class PartReadPort(Protocol):
    """Typed read-only CAXA interface consumed by Resolver and Loader."""

    @property
    def session_generation(self) -> int: ...

    @property
    def account_key(self) -> str: ...

    def search_parts_read(
        self,
        query_text: str,
        *,
        limit: int = 100,
        token: CancellationToken | None = None,
        priority: RequestPriority = RequestPriority.INTERACTIVE,
    ) -> ReadResult[PartSearchResult]: ...

    def part_basic_by_id(
        self,
        part_id: int,
        *,
        token: CancellationToken | None = None,
        priority: RequestPriority = RequestPriority.INTERACTIVE,
    ) -> ReadResult[PartBasic]: ...

    def part_parents_read(
        self,
        part_id: int,
        *,
        expected_identity: str = "",
        allow_navigation_fallback: bool = False,
        token: CancellationToken | None = None,
        priority: RequestPriority = RequestPriority.INTERACTIVE,
    ) -> ReadResult[tuple[PathEdge, ...]]: ...

    def part_children_read(
        self,
        part_id: int,
        *,
        cursor: PageCursor | None = None,
        token: CancellationToken | None = None,
        priority: RequestPriority = RequestPriority.INTERACTIVE,
    ) -> ReadResult[tuple[PathEdge, ...]]: ...

    def product_folders_read(
        self,
        *,
        force_refresh: bool = False,
        token: CancellationToken | None = None,
        priority: RequestPriority = RequestPriority.INTERACTIVE,
    ) -> ReadResult[tuple[dict[str, Any], ...]]: ...

    def products_in_folder_read(
        self,
        folder_path: str,
        *,
        token: CancellationToken | None = None,
        priority: RequestPriority = RequestPriority.INTERACTIVE,
    ) -> ReadResult[tuple[ProductRef, ...]]: ...

    def product_folder_paths_read(
        self,
        product_id: int,
        *,
        force_refresh: bool = False,
        token: CancellationToken | None = None,
        priority: RequestPriority = RequestPriority.INTERACTIVE,
    ) -> ReadResult[tuple[str, ...]]: ...

    def product_root_parts_read(
        self,
        product_id: int,
        *,
        prefer_sql: bool = True,
        token: CancellationToken | None = None,
        priority: RequestPriority = RequestPriority.INTERACTIVE,
    ) -> ReadResult[tuple[PathEdge, ...]]: ...

    def part_products_read(
        self,
        part_id: int,
        *,
        token: CancellationToken | None = None,
        priority: RequestPriority = RequestPriority.INTERACTIVE,
    ) -> ReadResult[tuple[ProductRef, ...]]: ...

    def part_documents_read(
        self,
        part_id: int,
        *,
        token: CancellationToken | None = None,
        priority: RequestPriority = RequestPriority.INTERACTIVE,
    ) -> ReadResult[tuple[dict[str, Any], ...]]: ...

    def query_product_read(
        self,
        keyword: str,
        *,
        token: CancellationToken | None = None,
        priority: RequestPriority = RequestPriority.INTERACTIVE,
    ) -> ReadResult[tuple[ProductRef, ...]]: ...

    def document_sizes_read(
        self,
        documents: Iterable[dict[str, Any]],
        *,
        token: CancellationToken | None = None,
        priority: RequestPriority = RequestPriority.BACKGROUND,
    ) -> ReadResult[dict[tuple[int, int], int]]: ...


class _SingleFlightEntry:
    def __init__(self, key: tuple[Any, ...], sequence: int) -> None:
        self.key = key
        self.sequence = sequence
        self.event = threading.Event()
        self.waiters = 0
        self.started = False
        self.abandoned = False
        self.result: ReadResult[Any] | None = None
        self.shared_token = CancellationToken()


class PartContextResolver:
    """Resolve searches and per-section PartContext via PartReadPort."""

    ALL_SECTIONS = frozenset(
        {
            "basic",
            "products",
            "owner_chain",
            "children_summary",
            "children",
            "documents",
            "sizes",
        }
    )

    def __init__(
        self,
        port: PartReadPort,
        *,
        section_ttls: dict[str, float] | None = None,
        max_cache_entries: int = 512,
    ) -> None:
        self._port = port
        self._lock = threading.Lock()
        self._inflight: dict[tuple[Any, ...], _SingleFlightEntry] = {}
        self._section_cache: OrderedDict[tuple[Any, ...], ReadResult[Any]] = OrderedDict()
        self._latest_cache_sequence: dict[tuple[Any, ...], int] = {}
        self._sequence = 0
        merged_ttls = dict(DEFAULT_SECTION_TTLS)
        if section_ttls:
            for k, v in section_ttls.items():
                merged_ttls[str(k)] = float(v)
        self._section_ttls = merged_ttls
        self._max_cache_entries = max(16, int(max_cache_entries))

    def _is_cache_entry_fresh(
        self, section_name: str, entry: ReadResult[Any]
    ) -> bool:
        if entry.state not in (ReadState.LOADED, ReadState.EMPTY):
            return False
        if entry.freshness == FreshnessState.STALE:
            return False
        if entry.observed_at <= 0:
            return False
        ttl = self._section_ttls.get(section_name, 180.0)
        if ttl <= 0:
            return False
        return (time.time() - entry.observed_at) <= ttl

    def _store_section_cache_locked(
        self,
        cache_key: tuple[Any, ...],
        result: ReadResult[Any],
    ) -> None:
        if result.freshness == FreshnessState.STALE:
            return
        stored = result
        updates: dict[str, Any] = {}
        if stored.observed_at <= 0:
            updates["observed_at"] = time.time()
        if stored.freshness == FreshnessState.UNKNOWN:
            updates["freshness"] = FreshnessState.FRESH
        if updates:
            stored = replace(stored, **updates)
        self._section_cache[cache_key] = stored
        self._section_cache.move_to_end(cache_key)
        while len(self._section_cache) > self._max_cache_entries:
            self._section_cache.popitem(last=False)

    @property
    def port(self) -> PartReadPort:
        return self._port

    def _current_scope(self) -> tuple[str, int]:
        acct = canonical_account_key(getattr(self._port, "account_key", ""))
        gen = int(getattr(self._port, "session_generation", 0) or 0)
        return (acct, gen)

    def invalidate(
        self,
        *,
        part_id: int | None = None,
        account_key: str | None = None,
        sections: Iterable[str] | None = None,
    ) -> None:
        target_account = (
            canonical_account_key(account_key)
            if account_key is not None
            else None
        )
        section_set = set(sections) if sections is not None else None
        with self._lock:
            keys_to_drop = []
            for key in self._section_cache:
                key_acct, key_part_id, _key_gen, key_section = key[:4]
                if target_account is not None and key_acct != target_account:
                    continue
                if part_id is not None and key_part_id != int(part_id):
                    continue
                if section_set is not None and key_section not in section_set:
                    continue
                keys_to_drop.append(key)
            for key in keys_to_drop:
                self._section_cache.pop(key, None)
                self._latest_cache_sequence.pop(key, None)

    def search(
        self,
        query_text: str,
        *,
        limit: int = 100,
        token: CancellationToken | None = None,
        priority: RequestPriority = RequestPriority.INTERACTIVE,
    ) -> PartSearchResult:
        parsed = normalize_query_input(query_text)
        if token is not None and token.is_cancelled:
            return PartSearchResult(
                query_text=_text(query_text),
                parsed_code=parsed["code"],
                name_query=parsed["name_query"],
                has_display_name=bool(parsed["has_display_name"]),
                state=ReadState.CANCELLED,
                limit=max(1, int(limit)),
                session_generation=int(
                    getattr(self._port, "session_generation", 0) or 0
                ),
            )
        read = self._port.search_parts_read(
            query_text,
            limit=limit,
            token=token,
            priority=priority,
        )
        if isinstance(read.value, PartSearchResult):
            return replace(
                read.value,
                state=read.state,
                complete=read.complete,
                warnings=read.warnings,
                errors=read.errors,
                timing_ms=read.timing_ms,
                truncated=read.truncated or read.value.truncated,
                has_more=read.has_more or read.value.has_more,
                session_generation=read.session_generation,
            )
        return PartSearchResult(
            query_text=_text(query_text),
            parsed_code=parsed["code"],
            name_query=parsed["name_query"],
            has_display_name=bool(parsed["has_display_name"]),
            candidates=tuple(read.value or ()),
            state=read.state,
            limit=max(1, int(limit)),
            truncated=read.truncated,
            has_more=read.has_more,
            total_count=read.total_count,
            source=read.source,
            complete=read.complete,
            warnings=read.warnings,
            errors=read.errors,
            timing_ms=read.timing_ms,
            session_generation=read.session_generation,
        )

    def resolve(
        self,
        part_id: int,
        *,
        expected_identity: str = "",
        hints: dict[str, Any] | None = None,
        sections: Iterable[str] = frozenset({"basic"}),
        token: CancellationToken | None = None,
        priority: RequestPriority = RequestPriority.INTERACTIVE,
        resolve_ctx: ResolveContext | None = None,
    ) -> PartContext:
        pid = _int_id(part_id)
        hint_map = dict(hints or {})
        active_token = token or (
            resolve_ctx.cancel_token if resolve_ctx is not None else None
        )
        force_refresh = bool(
            (resolve_ctx is not None and resolve_ctx.force_refresh)
            or hint_map.get("force_refresh")
        )
        expected_ident = _text(
            expected_identity or hint_map.get("identity")
        ).upper()
        acct_hint = (
            canonical_account_key(resolve_ctx.account_key)
            if resolve_ctx is not None and resolve_ctx.account_key
            else ""
        )
        acct, sess_gen = self._current_scope()
        if acct_hint and acct and acct_hint != acct:
            err = ReadResult(
                state=ReadState.ERROR,
                errors=("当前账号上下文与查询会话不一致",),
                session_generation=sess_gen,
            )
            return PartContext(
                ref=PartRef(acct_hint, pid, expected_ident, _text(hint_map.get("name"))),
                basic=err,
                session_generation=sess_gen,
            )
        ref = PartRef(
            account_key=acct,
            part_id=pid,
            identity=expected_ident,
            name=_text(hint_map.get("name")),
        )
        ctx = PartContext(ref=ref, session_generation=sess_gen)
        if pid <= 0:
            ctx.basic = ReadResult(
                state=ReadState.ERROR,
                errors=("part_id 必须为正整数",),
                session_generation=sess_gen,
            )
            return ctx

        requested = {str(s) for s in sections if str(s) in self.ALL_SECTIONS}
        if not requested:
            requested = {"basic"}

        # Enforce ordering: basic first when expected_identity needs verification
        ordered = []
        for candidate_name in (
            "basic",
            "products",
            "owner_chain",
            "children_summary",
            "children",
            "documents",
            "sizes",
        ):
            if candidate_name in requested:
                ordered.append(candidate_name)

        for section_name in ordered:
            if active_token is not None and active_token.is_cancelled:
                setattr(
                    ctx,
                    section_name,
                    ReadResult(
                        state=ReadState.CANCELLED,
                        errors=("请求已取消",),
                        session_generation=self._current_scope()[1],
                    ),
                )
                continue

            if section_name == "sizes":
                docs_list = list(ctx.documents.value or ())
                if not docs_list and hint_map.get("documents"):
                    docs_list = list(hint_map.get("documents") or ())
                res = self._port.document_sizes_read(
                    docs_list,
                    token=active_token,
                    priority=RequestPriority.BACKGROUND,
                )
                ctx.sizes = res
                continue

            res = self._resolve_single_flight(
                part_id=pid,
                section_name=section_name,
                expected_identity=expected_ident,
                hints=hint_map,
                ctx=ctx,
                token=active_token,
                priority=priority,
                force_refresh=force_refresh,
            )
            setattr(ctx, section_name, res)

            if section_name == "basic" and res.value is not None:
                basic_obj: PartBasic = res.value
                ctx.ref = PartRef(
                    account_key=acct,
                    part_id=pid,
                    identity=basic_obj.identity or expected_ident,
                    name=basic_obj.name or ref.name,
                )
                if (
                    expected_ident
                    and basic_obj.identity
                    and basic_obj.identity.strip().casefold()
                    != expected_ident.casefold()
                ):
                    ctx.basic = replace(
                        res,
                        state=ReadState.ERROR,
                        complete=False,
                        errors=(
                            *res.errors,
                            "Part(%d) 实测图号 %s 与预期 %s 不一致"
                            % (pid, basic_obj.identity, expected_ident),
                        ),
                    )
                    for rem in ordered:
                        if rem != "basic":
                            setattr(
                                ctx,
                                rem,
                                ReadResult(
                                    state=ReadState.ERROR,
                                    errors=ctx.basic.errors,
                                    session_generation=self._current_scope()[1],
                                ),
                            )
                    return ctx

        ctx.session_generation = self._current_scope()[1]
        return ctx

    def _resolve_single_flight(
        self,
        *,
        part_id: int,
        section_name: str,
        expected_identity: str,
        hints: dict[str, Any],
        ctx: PartContext,
        token: CancellationToken | None,
        priority: RequestPriority,
        force_refresh: bool,
    ) -> ReadResult[Any]:
        acct, sess_gen = self._current_scope()
        # owner_chain may vary with root_ids hints if explicitly supplied
        extra_key = ()
        if section_name == "owner_chain" and hints.get("root_ids"):
            extra_key = (
                tuple(sorted(_int_id(v) for v in hints["root_ids"] if _int_id(v) > 0)),
            )
        cache_key = (acct, part_id, sess_gen, section_name, *extra_key)
        sf_key = (*cache_key, "force" if force_refresh else "cached")

        if not force_refresh:
            with self._lock:
                cached = self._section_cache.get(cache_key)
                if cached is not None:
                    if self._is_cache_entry_fresh(section_name, cached):
                        self._section_cache.move_to_end(cache_key)
                        return cached
                    self._section_cache.pop(cache_key, None)

        if token is not None and token.is_cancelled:
            return ReadResult(
                state=ReadState.CANCELLED,
                errors=("请求已取消",),
                session_generation=sess_gen,
            )

        is_leader = False
        with self._lock:
            existing = self._inflight.get(sf_key)
            if (
                existing is not None
                and not existing.abandoned
                and not existing.shared_token.is_cancelled
            ):
                entry = existing
            else:
                self._sequence += 1
                entry = _SingleFlightEntry(sf_key, self._sequence)
                self._inflight[sf_key] = entry
                self._latest_cache_sequence[cache_key] = entry.sequence
                is_leader = True
            entry.waiters += 1

        # Waiter cancellation detaches this subscriber; once all subscribers
        # drop (waiters == 0), shared_token is cancelled so pagination or next
        # sections stop cleanly while allowing a fresh entry for new callers.
        cancelled_self = False
        detached = False

        def _detach_waiter(*, cancelled: bool) -> None:
            nonlocal detached
            should_cancel_shared = False
            with self._lock:
                if detached:
                    return
                detached = True
                entry.waiters = max(0, entry.waiters - 1)
                if cancelled and entry.waiters == 0:
                    entry.abandoned = True
                    if self._inflight.get(sf_key) is entry:
                        self._inflight.pop(sf_key, None)
                    should_cancel_shared = True
            if should_cancel_shared:
                entry.shared_token.cancel()

        unsubscribe: Callable[[], None] | None = None
        if token is not None:

            def _on_waiter_cancel() -> None:
                nonlocal cancelled_self
                cancelled_self = True
                _detach_waiter(cancelled=True)

            unsubscribe = token.on_cancel(_on_waiter_cancel)

        try:
            if is_leader:
                try:
                    with self._lock:
                        if entry.shared_token.is_cancelled:
                            entry.result = ReadResult(
                                state=ReadState.CANCELLED,
                                errors=("请求已取消",),
                                session_generation=sess_gen,
                            )
                        else:
                            entry.started = True
                    if entry.result is None:
                        result = self._compute_section(
                            part_id=part_id,
                            section_name=section_name,
                            expected_identity=expected_identity,
                            hints=hints,
                            ctx=ctx,
                            token=entry.shared_token,
                            priority=priority,
                        )
                        entry.result = result
                        now_acct, now_gen = self._current_scope()
                        if (
                            result.state in (ReadState.LOADED, ReadState.EMPTY)
                            and result.complete
                            and result.freshness != FreshnessState.STALE
                            and now_acct == acct
                            and now_gen == sess_gen
                        ):
                            with self._lock:
                                if (
                                    self._latest_cache_sequence.get(cache_key)
                                    == entry.sequence
                                ):
                                    self._store_section_cache_locked(cache_key, result)
                except Exception as exc:
                    entry.result = ReadResult(
                        state=ReadState.ERROR,
                        errors=(str(exc),),
                        session_generation=self._current_scope()[1],
                    )
                finally:
                    with self._lock:
                        if self._inflight.get(sf_key) is entry:
                            self._inflight.pop(sf_key, None)
                    entry.event.set()
            else:
                while not entry.event.is_set():
                    if (token is not None and token.is_cancelled) or cancelled_self:
                        return ReadResult(
                            state=ReadState.CANCELLED,
                            errors=("请求已取消",),
                            session_generation=self._current_scope()[1],
                        )
                    entry.event.wait(0.02)

            if (token is not None and token.is_cancelled) or cancelled_self:
                return ReadResult(
                    state=ReadState.CANCELLED,
                    errors=("请求已取消",),
                    session_generation=self._current_scope()[1],
                )
            return entry.result or ReadResult(
                state=ReadState.ERROR,
                errors=("未知读取状态",),
                session_generation=self._current_scope()[1],
            )
        finally:
            if unsubscribe is not None:
                unsubscribe()
            _detach_waiter(cancelled=False)

    def _compute_section(
        self,
        *,
        part_id: int,
        section_name: str,
        expected_identity: str,
        hints: dict[str, Any],
        ctx: PartContext,
        token: CancellationToken,
        priority: RequestPriority,
    ) -> ReadResult[Any]:
        if section_name == "basic":
            return self._port.part_basic_by_id(
                part_id, token=token, priority=priority
            )
        if section_name == "products":
            return self._port.part_products_read(
                part_id, token=token, priority=priority
            )
        if section_name == "documents":
            return self._port.part_documents_read(
                part_id, token=token, priority=priority
            )
        if section_name == "children":
            return self._collect_all_children(
                part_id, token=token, priority=priority
            )
        if section_name == "children_summary":
            children_res = ctx.children
            if children_res.state == ReadState.NOT_REQUESTED:
                children_res = self._resolve_single_flight(
                    part_id=part_id,
                    section_name="children",
                    expected_identity=expected_identity,
                    hints=hints,
                    ctx=ctx,
                    token=token,
                    priority=priority,
                    force_refresh=False,
                )
                ctx.children = children_res
            edges = tuple(children_res.value or ())
            own_count = sum(
                1 for edge in edges if edge.reference_state == ReferenceState.OWNER
            )
            borrow_count = sum(
                1 for edge in edges if edge.reference_state == ReferenceState.BORROW
            )
            unknown_count = sum(
                1
                for edge in edges
                if edge.reference_state == ReferenceState.UNKNOWN
            )
            summary = {
                "total": len(edges),
                "own": own_count,
                "borrow": borrow_count,
                "unknown": unknown_count,
                "has_children": bool(edges),
            }
            return ReadResult(
                value=summary,
                state=children_res.state,
                source=children_res.source,
                complete=children_res.complete,
                freshness=children_res.freshness,
                warnings=children_res.warnings,
                errors=children_res.errors,
                timing_ms=children_res.timing_ms,
                observed_at=children_res.observed_at,
                session_generation=children_res.session_generation,
            )
        if section_name == "owner_chain":
            return self._compute_owner_chain(
                part_id=part_id,
                expected_identity=expected_identity,
                hints=hints,
                ctx=ctx,
                token=token,
                priority=priority,
            )
        return ReadResult(
            state=ReadState.ERROR,
            errors=("未知 section: %s" % section_name,),
            session_generation=self._current_scope()[1],
        )

    def _collect_all_children(
        self,
        part_id: int,
        *,
        token: CancellationToken,
        priority: RequestPriority,
    ) -> ReadResult[tuple[PathEdge, ...]]:
        started = time.monotonic()
        collected: list[PathEdge] = []
        seen_keys: set[str] = set()
        warnings: list[str] = []
        errors: list[str] = []
        sources: list[str] = []
        cursor = PageCursor(limit=200)
        complete = True
        last_gen = self._current_scope()[1]

        completed_all_pages = False
        for _page in range(500):
            if token.is_cancelled:
                return ReadResult(
                    value=tuple(collected),
                    state=ReadState.CANCELLED,
                    source=sources[-1] if sources else "",
                    complete=False,
                    warnings=tuple(warnings),
                    errors=("请求已取消",),
                    timing_ms=(time.monotonic() - started) * 1000.0,
                    session_generation=last_gen,
                )
            res = self._port.part_children_read(
                part_id, cursor=cursor, token=token, priority=priority
            )
            last_gen = res.session_generation
            if res.source:
                sources.append(res.source)
            warnings.extend(res.warnings)
            errors.extend(res.errors)
            if res.state == ReadState.CANCELLED:
                return ReadResult(
                    value=tuple(collected),
                    state=ReadState.CANCELLED,
                    source=res.source,
                    complete=False,
                    warnings=tuple(warnings),
                    errors=tuple(errors),
                    timing_ms=(time.monotonic() - started) * 1000.0,
                    session_generation=last_gen,
                )
            for edge in res.value or ():
                rel_key = (
                    edge.stable_relation_key()
                    or "child:%d:%s" % (edge.child_id, len(collected))
                )
                if rel_key in seen_keys:
                    continue
                seen_keys.add(rel_key)
                collected.append(edge)
            if res.state == ReadState.ERROR:
                complete = False
                break
            if res.state == ReadState.PARTIAL or not res.complete:
                complete = False
                if not res.has_more:
                    break
            if not res.has_more:
                completed_all_pages = True
                break
            next_cursor = PageCursor(
                limit=cursor.limit,
                after_serial=res.next_serial,
                after_link_id=res.next_link_id,
                start=cursor.start + len(res.value or ()),
            )
            if next_cursor.cursor_key() == cursor.cursor_key():
                warnings.append("分页游标未前进，停止翻页")
                complete = False
                break
            cursor = next_cursor
        if not completed_all_pages and complete:
            warnings.append("children 分页达到最大页数限制，结果标记为不完整")
            complete = False

        elapsed = (time.monotonic() - started) * 1000.0
        if errors and not collected:
            state = ReadState.ERROR
        elif not complete or errors:
            state = ReadState.PARTIAL
        elif not collected:
            state = ReadState.EMPTY
        else:
            state = ReadState.LOADED
        return ReadResult(
            value=tuple(collected),
            state=state,
            source="+".join(dict.fromkeys(sources)),
            complete=complete and not errors,
            freshness=FreshnessState.FRESH if complete and not errors else FreshnessState.UNKNOWN,
            warnings=tuple(dict.fromkeys(warnings)),
            errors=tuple(dict.fromkeys(errors)),
            timing_ms=elapsed,
            observed_at=time.time(),
            session_generation=last_gen,
            has_more=False,
        )

    def _compute_owner_chain(
        self,
        *,
        part_id: int,
        expected_identity: str,
        hints: dict[str, Any],
        ctx: PartContext,
        token: CancellationToken,
        priority: RequestPriority,
    ) -> ReadResult[OwnerChainEvidence]:
        started = time.monotonic()
        warnings: list[str] = []
        errors: list[str] = []
        sources: list[str] = []

        root_ids: set[int] = {
            _int_id(v)
            for v in (hints.get("root_ids") or ())
            if _int_id(v) > 0
        }
        root_product_map: dict[int, list[int]] = {}
        discovered_products: list[ProductRef] = list(ctx.products.value or ())

        start_ident = expected_identity or ctx.ref.identity
        start_name = ctx.ref.name
        chain_nodes: list[tuple[int, str, str]] = [
            (part_id, start_ident, start_name)
        ]
        edges: list[PathEdge] = []
        visited = {part_id}
        path_state = PathState.RESOLVED
        incomplete = False
        candidate_chains: list[tuple[PathEdge, ...]] = []
        discovered_root_edges: list[PathEdge] = []

        while chain_nodes[-1][0] not in root_ids:
            cur_id, cur_ident, _cur_name = chain_nodes[-1]
            if token.is_cancelled:
                return ReadResult(
                    value=OwnerChainEvidence(path_state=PathState.CANCELLED),
                    state=ReadState.CANCELLED,
                    errors=("请求已取消",),
                    session_generation=self._current_scope()[1],
                )
            par_res = self._port.part_parents_read(
                cur_id,
                expected_identity=cur_ident,
                allow_navigation_fallback=False,
                token=token,
                priority=priority,
            )
            if par_res.source:
                sources.append(par_res.source)
            warnings.extend(par_res.warnings)
            errors.extend(par_res.errors)
            if par_res.state == ReadState.CANCELLED:
                return ReadResult(
                    value=OwnerChainEvidence(path_state=PathState.CANCELLED),
                    state=ReadState.CANCELLED,
                    errors=("请求已取消",),
                    session_generation=par_res.session_generation,
                )
            if par_res.state == ReadState.ERROR or not par_res.complete:
                path_state = PathState.INCOMPLETE
                incomplete = True
                break

            all_parent_edges = tuple(par_res.value or ())
            unknown_edges = [
                e
                for e in all_parent_edges
                if e.reference_state == ReferenceState.UNKNOWN
            ]
            if unknown_edges:
                warnings.append(
                    "Part(%d) 存在未知 reference 状态的父关系，无法证明归属唯一性"
                    % cur_id
                )
                path_state = PathState.INCOMPLETE
                incomplete = True
                break

            own_edges = [
                e
                for e in all_parent_edges
                if e.reference_state == ReferenceState.OWNER
            ]
            if not own_edges:
                # Reached a candidate root part: resolve Products linked to cur_id.
                prod_res = self._port.part_products_read(
                    cur_id, token=token, priority=priority
                )
                if prod_res.source:
                    sources.append(prod_res.source)
                warnings.extend(prod_res.warnings)
                errors.extend(prod_res.errors)
                if prod_res.state == ReadState.CANCELLED:
                    return ReadResult(
                        value=OwnerChainEvidence(path_state=PathState.CANCELLED),
                        state=ReadState.CANCELLED,
                        errors=("请求已取消",),
                        session_generation=prod_res.session_generation,
                    )
                if prod_res.state == ReadState.ERROR or not prod_res.complete:
                    path_state = PathState.INCOMPLETE
                    incomplete = True
                    break
                cur_products = tuple(prod_res.value or ())
                if not cur_products:
                    path_state = PathState.NOT_FOUND
                    break
                for prod in cur_products:
                    if token.is_cancelled:
                        return ReadResult(
                            value=OwnerChainEvidence(path_state=PathState.CANCELLED),
                            state=ReadState.CANCELLED,
                            errors=("请求已取消",),
                            session_generation=self._current_scope()[1],
                        )
                    if not any(p.product_id == prod.product_id for p in discovered_products):
                        discovered_products.append(prod)
                    root_res = self._port.product_root_parts_read(
                        prod.product_id, token=token, priority=priority
                    )
                    if root_res.source:
                        sources.append(root_res.source)
                    warnings.extend(root_res.warnings)
                    errors.extend(root_res.errors)
                    if root_res.state == ReadState.CANCELLED:
                        return ReadResult(
                            value=OwnerChainEvidence(path_state=PathState.CANCELLED),
                            state=ReadState.CANCELLED,
                            errors=("请求已取消",),
                            session_generation=root_res.session_generation,
                        )
                    if not root_res.is_usable() or not root_res.complete:
                        path_state = PathState.INCOMPLETE
                        incomplete = True
                        break
                    for redge in root_res.value or ():
                        root_ids.add(redge.child_id)
                        if redge.child_id == cur_id:
                            discovered_root_edges.append(redge)
                        root_product_map.setdefault(redge.child_id, []).append(
                            prod.product_id
                        )
                if incomplete:
                    break
                if cur_id in root_ids:
                    path_state = PathState.RESOLVED
                    break
                path_state = PathState.NOT_FOUND
                break

            distinct_by_rel: dict[str, PathEdge] = {}
            for idx, edge in enumerate(own_edges):
                rkey = edge.stable_relation_key() or (
                    "p:%d:l:%d:%d" % (edge.parent_id, edge.link_id, idx)
                )
                distinct_by_rel.setdefault(rkey, edge)
            unique_edges = list(distinct_by_rel.values())
            if len(unique_edges) > 1:
                path_state = PathState.AMBIGUOUS
                candidate_chains = [
                    tuple(reversed([*edges, cand])) for cand in unique_edges
                ]
                break

            chosen = unique_edges[0]
            if chosen.parent_id <= 0:
                warnings.append("父关系缺少有效 parent_id")
                path_state = PathState.INCOMPLETE
                incomplete = True
                break
            if chosen.parent_id in visited:
                path_state = PathState.CYCLE
                errors.append(
                    "检测到归属父链成环：%d -> %d" % (cur_id, chosen.parent_id)
                )
                break

            edges.append(chosen)
            chain_nodes.append(
                (chosen.parent_id, chosen.parent_identity, chosen.parent_name)
            )
            visited.add(chosen.parent_id)
            if len(chain_nodes) > 64:
                path_state = PathState.CYCLE
                errors.append("归属父链超过最大深度 64")
                break

        ordered_nodes = tuple(reversed(chain_nodes))
        ordered_edges = tuple(reversed(edges))
        root_id = ordered_nodes[0][0] if path_state == PathState.RESOLVED else 0
        matched_products = tuple(root_product_map.get(root_id, ()))
        if path_state == PathState.RESOLVED and discovered_products:
            existing_products = {
                p.product_id: p for p in tuple(ctx.products.value or ())
            }
            for product in discovered_products:
                existing_products.setdefault(product.product_id, product)
            product_warnings = tuple(
                dict.fromkeys([*ctx.products.warnings, *warnings])
            )
            product_errors = tuple(dict.fromkeys(ctx.products.errors))
            products_partial = (
                ctx.products.state in (ReadState.ERROR, ReadState.PARTIAL)
                or (
                    ctx.products.state != ReadState.NOT_REQUESTED
                    and not ctx.products.complete
                )
            )
            ctx.products = ReadResult(
                value=tuple(existing_products.values()),
                state=(
                    ReadState.PARTIAL
                    if products_partial
                    else ReadState.LOADED
                ),
                source="+".join(
                    dict.fromkeys(
                        value
                        for value in (ctx.products.source, *sources)
                        if value
                    )
                ),
                complete=not products_partial,
                freshness=(
                    FreshnessState.UNKNOWN
                    if products_partial
                    else FreshnessState.FRESH
                ),
                warnings=product_warnings,
                errors=product_errors,
                timing_ms=ctx.products.timing_ms
                + (time.monotonic() - started) * 1000.0,
                observed_at=time.time(),
                session_generation=self._current_scope()[1],
            )
        evidence = OwnerChainEvidence(
            path_state=path_state,
            chain_nodes=ordered_nodes,
            edges=ordered_edges,
            root_edges=tuple(discovered_root_edges),
            root_part_id=root_id,
            matched_product_ids=matched_products,
            products=tuple(discovered_products),
            candidate_chains=tuple(candidate_chains),
            warnings=tuple(dict.fromkeys(warnings)),
            errors=tuple(dict.fromkeys(errors)),
        )
        if path_state == PathState.RESOLVED:
            read_state = ReadState.LOADED
            is_complete = True
        elif path_state == PathState.NOT_FOUND and not errors and not incomplete:
            read_state = ReadState.EMPTY
            is_complete = True
        elif incomplete or path_state == PathState.INCOMPLETE:
            read_state = ReadState.PARTIAL if ordered_edges else ReadState.ERROR
            is_complete = False
        elif path_state == PathState.CYCLE:
            read_state = ReadState.ERROR
            is_complete = False
        else:
            # AMBIGUOUS
            read_state = ReadState.LOADED
            is_complete = True

        return ReadResult(
            value=evidence,
            state=read_state,
            source="+".join(dict.fromkeys(sources)),
            complete=is_complete,
            freshness=FreshnessState.FRESH if is_complete else FreshnessState.UNKNOWN,
            warnings=evidence.warnings,
            errors=evidence.errors,
            timing_ms=(time.monotonic() - started) * 1000.0,
            observed_at=time.time(),
            session_generation=self._current_scope()[1],
        )
